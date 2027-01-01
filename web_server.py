"""NovelWriter V1 Reborn - 独立 Web 创作工坊 & 局域网服务端 (默认 0.0.0.0:10086)

特性：
- 零前端构建依赖，开箱即用，支持局域网手机/平板/电脑访问；
- 原生 SSE 流式写作 + 中断取消；
- 积木块设定增删改查 + 实时 Token 估算；
- Tool Calling 细纲规划 + 人工可编辑细纲卡片 + 单段重写；
- Prose-as-Code 零成本静态 Linter + 局部微创手术 Harness + Unified Diff；
- 按需单次读者吐槽诊断（独立按钮，绝不绑架主循环）；
- 章节存档与 TXT/MD/JSON 导出。
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import shutil
import socket
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import yaml
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.code_harness import ProseCodeHarness
from core.context_blocks import ContextBlockManager
from core.keyword_bank import FOCUS_PRESETS, KeywordBankManager, draw_from_keywords
from core.llm_client import LLMClient, estimate_tokens, normalize_reasoning_effort
from core.pipeline import NovelPipeline, PipelineConfig
from core.planner import SUBMIT_OUTLINE_TOOL, OutlinePlan, OutlinePlanner, OutlineSegment
from core.prose_harness import HumanAnnotation, ProseHarness
from core.prose_linter import LinterConfig, ProseLinter, count_prose_chars, split_paragraphs

# 加载环境变量
ENV_PATH = ROOT_DIR / ".env"
if ENV_PATH.exists():
    load_dotenv(ENV_PATH, override=False)

WORKSPACE_DIR = ROOT_DIR / "workspace"
BLOCKS_DIR = WORKSPACE_DIR / "blocks"
CHAPTERS_DIR = WORKSPACE_DIR / "chapters"
KEYWORD_BANKS_DIR = WORKSPACE_DIR / "keyword_banks"
PASSCODES_PATH = WORKSPACE_DIR / "passcodes.json"
TENANTS_DIR = WORKSPACE_DIR / "tenants"
PREFS_PATH = WORKSPACE_DIR / "studio_prefs.json"
WEB_DIR = ROOT_DIR / "web"
API_CONFIG_PATH = ROOT_DIR / "config" / "api_config.yaml"

DEFAULT_TENANT_ID = "default"
DEFAULT_TENANT_LABEL = "主空间（管理员）"
_PASSCODES_LOCK = threading.Lock()

BLOCKS_DIR.mkdir(parents=True, exist_ok=True)
CHAPTERS_DIR.mkdir(parents=True, exist_ok=True)
KEYWORD_BANKS_DIR.mkdir(parents=True, exist_ok=True)


# =======================
# 工具函数
# =======================

_LAN_IPS_CACHE: tuple[float, list[str]] | None = None
_CHAPTER_META_CACHE: dict[str, tuple[int, int, dict[str, Any]]] = {}


def get_lan_ips() -> list[str]:
    """获取本机常见局域网 IPv4 地址（带 60 秒内存缓存，避免每次请求阻塞 DNS 查询）。"""
    global _LAN_IPS_CACHE
    now = time.perf_counter()
    if _LAN_IPS_CACHE is not None and (now - _LAN_IPS_CACHE[0]) < 60.0:
        return list(_LAN_IPS_CACHE[1])
    ips: list[str] = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        if ip and not ip.startswith("127."):
            ips.append(ip)
    except Exception:
        pass
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            addr = info[4][0]
            if addr and not addr.startswith("127.") and addr not in ips:
                ips.append(addr)
    except Exception:
        pass
    # 优先把 192.168.* / 10.* 排在前面
    ips.sort(key=lambda x: (0 if x.startswith("192.168.") else 1 if x.startswith("10.") else 2, x))
    _LAN_IPS_CACHE = (now, ips)
    return list(ips)


def _sanitize_slug(name: str) -> str:
    """将文件名/ID 严格清洗为安全单段名称，防止路径遍历。"""
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "_", name.strip())
    cleaned = cleaned.strip("._")
    if not cleaned:
        cleaned = f"item_{uuid.uuid4().hex[:6]}"
    return cleaned[:64]


def _safe_child_path(base_dir: Path, filename: str) -> Path:
    base = base_dir.resolve()
    target = (base / os.path.basename(filename)).resolve()
    if not str(target).startswith(str(base) + os.sep):
        raise HTTPException(status_code=400, detail="非法文件名")
    return target


def _load_recommended_models() -> list[dict[str, Any]]:
    if API_CONFIG_PATH.exists():
        try:
            data = yaml.safe_load(API_CONFIG_PATH.read_text(encoding="utf-8")) or {}
            models = data.get("recommended_models", [])
            if isinstance(models, list) and models:
                return models
        except Exception:
            pass
    return [
        {"id": "claude-opus-4-6", "label": "Claude Opus 4.6（综合文笔第1）", "role": "writer"},
        {"id": "claude-sonnet-5-6", "label": "Claude Sonnet 5.6（质感均衡主力）", "role": "writer"},
        {"id": "kimi-k3.1-pro", "label": "Kimi K3.1 Pro（对话灵气第1）", "role": "writer"},
        {"id": "kimi-k3.2-flash", "label": "Kimi K3.2 Flash（极速主力 & 手术）", "role": "all"},
        {"id": "glm-5.4", "label": "GLM-5.4（起点网文味 & 铺量）", "role": "writer"},
        {"id": "deepseek-v4-pro-0813", "label": "DeepSeek V4 Pro 0813（15秒极速黑马）", "role": "all"},
        {"id": "deepseek-v4.1-flash", "label": "DeepSeek V4.1 Flash（低成本备选）", "role": "planner_harness"},
    ]


def _mask_key(key: str | None) -> str:
    if not key:
        return ""
    if len(key) <= 10:
        return "*" * len(key)
    return f"{key[:6]}...{key[-4:]}"


# =======================
# 运行时状态（内存配置，不把密钥写进源码）
# =======================

class RuntimeState:
    def __init__(self, port: int = 10086) -> None:
        self.port = port
        self.base_url: str = os.getenv("OPENAI_BASE_URL") or os.getenv("DEEPSEEK_BASE_URL") or "https://api.openai.com/v1"
        self.api_key: str = os.getenv("OPENAI_API_KEY") or os.getenv("DEEPSEEK_API_KEY") or ""
        default_model = os.getenv("OPENAI_MODEL") or os.getenv("DEEPSEEK_MODEL") or "deepseek-v4-pro-0813"
        self.writer_model: str = default_model
        self.tool_model: str = default_model
        self.surgery_model: str = os.getenv("OPENAI_SURGERY_MODEL") or "deepseek-v4-pro-0813"
        self.bank_model: str = os.getenv("OPENAI_BANK_MODEL") or "deepseek-v4-pro-0813"
        self.writer_temperature: float = 0.78
        self.tail_context_chars: int = 0  # 0 = 带入本章全部已写前文
        self.writer_reasoning_effort: str = normalize_reasoning_effort(os.getenv("OPENAI_REASONING_EFFORT", "auto"))
        self.tool_reasoning_effort: str = normalize_reasoning_effort(os.getenv("OPENAI_TOOL_REASONING_EFFORT", "auto"))
        self.surgery_reasoning_effort: str = normalize_reasoning_effort(os.getenv("OPENAI_SURGERY_REASONING_EFFORT", "auto"))
        self.bank_reasoning_effort: str = normalize_reasoning_effort(os.getenv("OPENAI_BANK_REASONING_EFFORT", "low"))
        self.writer_stream: bool = True
        self.tool_stream: bool = True
        self.surgery_stream: bool = True
        self.bank_stream: bool = True
        self.thinking_budget: int = max(0, min(int(os.getenv("OPENAI_THINKING_BUDGET", "0") or 0), 32768))
        self._models_cache_key: tuple[str, str] | None = None
        self._models_cache: list[str] = []
        self._models_cache_ts: float = 0.0
        self.billing_baseline_used: float | None = None
        self._billing_cache_ts: float = 0.0
        self._billing_cache_data: dict[str, Any] | None = None
        self.total_metrics: dict[str, Any] = {
            "calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "cached_tokens": 0,
            "cache_hit_rate_pct": 0.0,
            "cost_usd": 0.0,
            "elapsed_sec": 0.0,
            "by_stage": {},
        }
        self._load_persisted_prefs()

    def _load_persisted_prefs(self) -> None:
        """启动时恢复本地持久化的非敏感偏好（绝不读写 API Key）。"""
        if not PREFS_PATH.exists():
            return
        try:
            data = json.loads(PREFS_PATH.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return
            if isinstance(data.get("base_url"), str) and data["base_url"].strip():
                self.base_url = data["base_url"].strip().rstrip("/")
            if isinstance(data.get("writer_model"), str) and data["writer_model"].strip():
                self.writer_model = data["writer_model"].strip()
            if isinstance(data.get("tool_model"), str) and data["tool_model"].strip():
                self.tool_model = data["tool_model"].strip()
            if isinstance(data.get("surgery_model"), str) and data["surgery_model"].strip():
                self.surgery_model = data["surgery_model"].strip()
            if isinstance(data.get("bank_model"), str) and data["bank_model"].strip():
                self.bank_model = data["bank_model"].strip()
            if isinstance(data.get("writer_temperature"), (int, float)):
                self.writer_temperature = max(0.0, min(float(data["writer_temperature"]), 1.5))
            if isinstance(data.get("tail_context_chars"), int):
                self.tail_context_chars = max(0, min(data["tail_context_chars"], 30000))
            if isinstance(data.get("writer_reasoning_effort"), str):
                self.writer_reasoning_effort = normalize_reasoning_effort(data["writer_reasoning_effort"])
            if isinstance(data.get("tool_reasoning_effort"), str):
                self.tool_reasoning_effort = normalize_reasoning_effort(data["tool_reasoning_effort"])
            if isinstance(data.get("surgery_reasoning_effort"), str):
                self.surgery_reasoning_effort = normalize_reasoning_effort(data["surgery_reasoning_effort"])
            if isinstance(data.get("bank_reasoning_effort"), str):
                self.bank_reasoning_effort = normalize_reasoning_effort(data["bank_reasoning_effort"])
            if isinstance(data.get("writer_stream"), bool):
                self.writer_stream = data["writer_stream"]
            if isinstance(data.get("tool_stream"), bool):
                self.tool_stream = data["tool_stream"]
            if isinstance(data.get("surgery_stream"), bool):
                self.surgery_stream = data["surgery_stream"]
            if isinstance(data.get("bank_stream"), bool):
                self.bank_stream = data["bank_stream"]
            if isinstance(data.get("thinking_budget"), int):
                self.thinking_budget = max(0, min(data["thinking_budget"], 32768))
        except Exception:
            pass

    def save_persisted_prefs(self) -> None:
        """将模型路由、思考参数与衔接上限持久化到本地 JSON（不含 API Key）。"""
        payload = {
            "base_url": self.base_url,
            "writer_model": self.writer_model,
            "tool_model": self.tool_model,
            "surgery_model": self.surgery_model,
            "bank_model": self.bank_model,
            "writer_temperature": self.writer_temperature,
            "tail_context_chars": self.tail_context_chars,
            "writer_reasoning_effort": self.writer_reasoning_effort,
            "tool_reasoning_effort": self.tool_reasoning_effort,
            "surgery_reasoning_effort": self.surgery_reasoning_effort,
            "bank_reasoning_effort": self.bank_reasoning_effort,
            "writer_stream": self.writer_stream,
            "tool_stream": self.tool_stream,
            "surgery_stream": self.surgery_stream,
            "bank_stream": self.bank_stream,
            "thinking_budget": self.thinking_budget,
        }
        try:
            PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
            PREFS_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    def make_client(
        self,
        model: str | None = None,
        *,
        for_tool: bool = False,
        for_surgery: bool = False,
        for_bank: bool = False,
        reasoning_effort: str | None = None,
        thinking_budget: int | None = None,
    ) -> LLMClient:
        if for_bank:
            default_m = self.bank_model
            default_eff = self.bank_reasoning_effort
            default_stream = self.bank_stream
        elif for_surgery:
            default_m = self.surgery_model
            default_eff = self.surgery_reasoning_effort
            default_stream = self.surgery_stream
        elif for_tool:
            default_m = self.tool_model
            default_eff = self.tool_reasoning_effort
            default_stream = self.tool_stream
        else:
            default_m = self.writer_model
            default_eff = self.writer_reasoning_effort
            default_stream = self.writer_stream
        chosen = model or default_m
        if not self.api_key:
            raise HTTPException(status_code=400, detail="尚未配置 API Key，请点击右上角「API 设置」填写。")
        eff = normalize_reasoning_effort(reasoning_effort if reasoning_effort is not None else default_eff)
        budget = self.thinking_budget if thinking_budget is None else max(0, min(int(thinking_budget), 32768))
        client = LLMClient(
            api_key=self.api_key,
            base_url=self.base_url,
            model=chosen,
            timeout=180.0 if for_bank else 150.0,
            reasoning_effort=eff,
            thinking_budget=budget,
            stream_enabled=default_stream,
        )
        client._billing_mode = "host"  # type: ignore[attr-defined]
        client._billing_tenant_id = DEFAULT_TENANT_ID  # type: ignore[attr-defined]
        return client

    def make_client_for_request(
        self,
        request: Request,
        model: str | None = None,
        *,
        for_tool: bool = False,
        for_surgery: bool = False,
        for_bank: bool = False,
        reasoning_effort: str | None = None,
        thinking_budget: int | None = None,
    ) -> LLMClient:
        tenant_id = getattr(request.state, "tenant_id", DEFAULT_TENANT_ID)
        is_admin = bool(getattr(request.state, "is_admin", tenant_id == DEFAULT_TENANT_ID))
        if is_admin or not tenant_id or tenant_id == DEFAULT_TENANT_ID:
            return self.make_client(
                model,
                for_tool=for_tool,
                for_surgery=for_surgery,
                for_bank=for_bank,
                reasoning_effort=reasoning_effort,
                thinking_budget=thinking_budget,
            )

        entry = _get_passcode_entry(tenant_id)
        if entry is None:
            raise HTTPException(status_code=401, detail="租户口令已失效，请重新登录")

        quota_usd = float(entry.get("quota_usd", 0.0))
        used_usd = float(entry.get("used_usd", 0.0))
        tcfg = _load_tenant_api_config(tenant_id, quota_usd=quota_usd)

        if for_bank:
            default_m = tcfg["bank_model"]
            default_eff = tcfg["bank_reasoning_effort"]
            default_stream = tcfg["bank_stream"]
        elif for_surgery:
            default_m = tcfg["surgery_model"]
            default_eff = tcfg["surgery_reasoning_effort"]
            default_stream = tcfg["surgery_stream"]
        elif for_tool:
            default_m = tcfg["tool_model"]
            default_eff = tcfg["tool_reasoning_effort"]
            default_stream = tcfg["tool_stream"]
        else:
            default_m = tcfg["writer_model"]
            default_eff = tcfg["writer_reasoning_effort"]
            default_stream = tcfg["writer_stream"]

        chosen = model or default_m
        eff = normalize_reasoning_effort(reasoning_effort if reasoning_effort is not None else default_eff)
        budget = tcfg["thinking_budget"] if thinking_budget is None else max(0, min(int(thinking_budget), 32768))

        own_base_url = tcfg["base_url"]
        own_api_key = tcfg["api_key"]
        if tcfg["use_own_api"] and own_api_key and own_base_url:
            client = LLMClient(
                api_key=own_api_key,
                base_url=own_base_url,
                model=chosen,
                timeout=180.0 if for_bank else 150.0,
                reasoning_effort=eff,
                thinking_budget=budget,
                stream_enabled=default_stream,
            )
            client._billing_mode = "own"  # type: ignore[attr-defined]
            client._billing_tenant_id = tenant_id  # type: ignore[attr-defined]
            return client

        if quota_usd <= 0:
            raise HTTPException(
                status_code=402,
                detail="当前空间未分配主号额度，请点击右上角「设置」填写你自己的 Base URL 与 API Key 后使用。",
            )
        if used_usd >= quota_usd:
            raise HTTPException(
                status_code=402,
                detail="主号赠送额度已用完，请在右上角「设置」切换到你自己的 API Key，或联系主号追加额度。",
            )
        if not self.api_key:
            raise HTTPException(status_code=400, detail="主空间尚未配置 API Key，请联系管理员。")

        client = LLMClient(
            api_key=self.api_key,
            base_url=self.base_url,
            model=chosen,
            timeout=180.0 if for_bank else 150.0,
            reasoning_effort=eff,
            thinking_budget=budget,
            stream_enabled=default_stream,
        )
        client._billing_mode = "host_quota"  # type: ignore[attr-defined]
        client._billing_tenant_id = tenant_id  # type: ignore[attr-defined]
        return client

    def record_client_metrics(self, llm: LLMClient) -> dict[str, Any]:
        summary = llm.get_metrics_summary()
        billing_mode = getattr(llm, "_billing_mode", "host")
        tenant_id = getattr(llm, "_billing_tenant_id", DEFAULT_TENANT_ID)
        if billing_mode == "host":
            self.accumulate_metrics(summary)
        elif billing_mode == "host_quota":
            self.accumulate_metrics(summary)
            if tenant_id and tenant_id != DEFAULT_TENANT_ID:
                _record_tenant_usage(tenant_id, summary)
        return summary

    def accumulate_metrics(self, summary: dict[str, Any]) -> None:
        self._billing_cache_ts = 0.0
        self.total_metrics["calls"] += int(summary.get("total_calls", 0))
        self.total_metrics["prompt_tokens"] += int(summary.get("total_prompt_tokens", 0))
        self.total_metrics["completion_tokens"] += int(summary.get("total_completion_tokens", 0))
        self.total_metrics["total_tokens"] += int(summary.get("total_tokens", 0))
        self.total_metrics["cached_tokens"] += int(summary.get("total_cached_tokens", 0))
        self.total_metrics["cost_usd"] = round(
            self.total_metrics["cost_usd"] + float(summary.get("total_cost_usd", 0.0)), 6
        )
        tot_p = self.total_metrics["prompt_tokens"]
        self.total_metrics["cache_hit_rate_pct"] = (
            round(self.total_metrics["cached_tokens"] / max(tot_p, 1) * 100, 1) if tot_p > 0 else 0.0
        )
        self.total_metrics["elapsed_sec"] = round(
            self.total_metrics["elapsed_sec"] + float(summary.get("total_elapsed_sec", 0.0)), 2
        )
        by_stage = self.total_metrics.setdefault("by_stage", {})
        for st, info in (summary.get("by_stage") or {}).items():
            b = by_stage.setdefault(
                st,
                {
                    "calls": 0,
                    "elapsed_sec": 0.0,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "cached_tokens": 0,
                    "cost_usd": 0.0,
                },
            )
            b["calls"] += int(info.get("calls", 0))
            b["elapsed_sec"] = round(b["elapsed_sec"] + float(info.get("elapsed_sec", 0.0)), 2)
            b["prompt_tokens"] += int(info.get("prompt_tokens", 0))
            b["completion_tokens"] += int(info.get("completion_tokens", 0))
            b["total_tokens"] += int(info.get("total_tokens", 0))
            b["cached_tokens"] += int(info.get("cached_tokens", 0))
            b["cost_usd"] = round(b["cost_usd"] + float(info.get("cost_usd", 0.0)), 6)


STATE = RuntimeState(port=int(os.getenv("NOVELWRITER_PORT", "10086")))


# =======================
# Pydantic 请求模型
# =======================

class ConfigUpdateReq(BaseModel):
    base_url: str | None = None
    api_key: str | None = None
    use_own_api: bool | None = None
    writer_model: str | None = None
    tool_model: str | None = None
    surgery_model: str | None = None
    bank_model: str | None = None
    writer_temperature: float | None = Field(default=None, ge=0.0, le=1.5)
    tail_context_chars: int | None = Field(default=None, ge=0, le=30000)
    writer_reasoning_effort: str | None = None
    tool_reasoning_effort: str | None = None
    surgery_reasoning_effort: str | None = None
    bank_reasoning_effort: str | None = None
    writer_stream: bool | None = None
    tool_stream: bool | None = None
    surgery_stream: bool | None = None
    bank_stream: bool | None = None
    thinking_budget: int | None = Field(default=None, ge=0, le=32768)


class BlockUpsertReq(BaseModel):
    name: str | None = None
    title: str = Field(..., min_length=1)
    content: str = ""
    enabled: bool = True
    priority: int = 100


class BlockToggleReq(BaseModel):
    enabled: bool


class BlockReorderReq(BaseModel):
    order: list[str] = Field(..., min_length=1)


class ImportFileItem(BaseModel):
    filename: str = Field(..., min_length=1)
    content: str = ""


class BlockImportReq(BaseModel):
    files: list[ImportFileItem] = Field(..., min_length=1)
    enabled_by_default: bool = False
    split_json_keys: bool = False


class PlanReq(BaseModel):
    user_prompt: str = Field(..., min_length=1)
    segment_count: int = Field(default=2, ge=1, le=12)
    total_words: int = Field(default=3000, ge=300, le=30000)
    model: str | None = None
    reasoning_effort: str | None = None
    thinking_budget: int | None = Field(default=None, ge=0, le=32768)
    seed_keywords: list[str] = Field(default_factory=list)
    seed_number: int | None = None
    plan_seed_enabled: bool = False
    plan_seed_mode: str = Field(default="realtime")  # "realtime" | "static"
    plan_focus_preset: str = Field(default="plot_variables")
    plan_custom_instruction: str = ""
    plan_target_count: int = Field(default=100, ge=30, le=200)
    plan_skip_head: int = Field(default=20, ge=0, le=100)
    plan_draw_count: int = Field(default=3, ge=1, le=8)
    bank_model: str | None = None
    bank_reasoning_effort: str | None = None
    inter_segment_surgery: str = Field(default="off")  # "off" | "fast" | "deep"
    surgery_model: str | None = None
    surgery_reasoning_effort: str | None = None


class WriteStreamReq(BaseModel):
    plan: OutlinePlan
    user_prompt: str = ""
    segment_index: int | None = None  # 若指定，仅重写单个细纲段
    prev_tail_override: str | None = None
    prior_segments: list[dict[str, Any]] = Field(default_factory=list)  # 单段重写时传入前面各段原文以复用多轮前缀缓存
    custom_banned_words: list[str] = Field(default_factory=list)
    writer_temperature: float | None = None
    model: str | None = None
    reasoning_effort: str | None = None
    thinking_budget: int | None = Field(default=None, ge=0, le=32768)
    seed_keywords: list[str] = Field(default_factory=list)
    seed_number: int | None = None
    write_seed_enabled: bool = False
    write_seed_mode: str = Field(default="realtime")  # "realtime" | "static"
    write_focus_preset: str = Field(default="scene_life")
    write_custom_instruction: str = ""
    write_target_count: int = Field(default=120, ge=30, le=200)
    write_draw_count: int = Field(default=3, ge=1, le=8)
    write_skip_head: int = Field(default=25, ge=0, le=100)
    bank_model: str | None = None
    bank_reasoning_effort: str | None = None
    inter_segment_surgery: str = Field(default="off")  # "off" | "fast" | "deep"
    surgery_model: str | None = None
    surgery_reasoning_effort: str | None = None


class WriteJobStartReq(WriteStreamReq):
    chapter_id: str | None = None
    title: str = ""
    start_from_segment: int | None = None  # 断点续写：从第 k 段一直续写到结尾（保留 <k 已有前文）
    existing_segment_texts: dict[str, str] = Field(default_factory=dict)


class KeywordBankGenReq(BaseModel):
    stage: str = Field(default="write")
    user_prompt: str = ""
    plan: OutlinePlan | None = None
    focus_preset: str = ""
    custom_instruction: str = ""
    target_count: int = Field(default=120, ge=30, le=200)
    model: str | None = None
    reasoning_effort: str | None = None


class KeywordBankSaveReq(BaseModel):
    stage: str = Field(default="write")
    items: list[str] = Field(default_factory=list)
    focus_preset: str = ""
    custom_instruction: str = ""


class KeywordBankDrawReq(BaseModel):
    stage: str = Field(default="write")
    seed: int | None = None
    count: int = Field(default=3, ge=1, le=8)
    skip_head: int = Field(default=25, ge=0, le=100)


class LintReq(BaseModel):
    text: str
    custom_banned_words: list[str] = Field(default_factory=list)
    max_paragraph_chars: int = Field(default=320, ge=80, le=1200)
    ignore_repeat_terms: list[str] = Field(default_factory=list)
    character_typos: dict[str, str] = Field(default_factory=dict)


class AnnotationIn(BaseModel):
    para_index: int = Field(..., ge=0)
    comment: str = Field(..., min_length=1)


class SurgeryReq(BaseModel):
    text: str = Field(..., min_length=1)
    chapter_id: str | None = None
    annotations: list[AnnotationIn] = Field(default_factory=list)
    custom_banned_words: list[str] = Field(default_factory=list)
    max_paragraph_chars: int = Field(default=320, ge=80, le=1200)
    max_rounds: int = Field(default=2, ge=1, le=2)
    max_steps: int = Field(default=0, ge=0)
    mode: str = Field(default="agent")
    chapter_title: str = Field(default="")
    user_prompt: str = Field(default="")
    plan: dict[str, Any] | None = None
    model: str | None = None
    reasoning_effort: str | None = None
    thinking_budget: int | None = Field(default=None, ge=0, le=32768)


class SurgeryFollowupReq(BaseModel):
    message: str = Field(..., min_length=1)
    current_text: str | None = None
    model: str | None = None
    reasoning_effort: str | None = None
    thinking_budget: int | None = Field(default=None, ge=0, le=32768)


class DiagnoseReq(BaseModel):
    text: str = Field(..., min_length=1)
    platform_style: str = Field(default="起点都市奇幻/轻小说")
    model: str | None = None
    reasoning_effort: str | None = None
    thinking_budget: int | None = Field(default=None, ge=0, le=32768)


class ChapterSaveReq(BaseModel):
    chapter_id: str | None = None
    title: str = Field(default="未命名章节")
    user_prompt: str = ""
    plan: dict[str, Any] | None = None
    text: str = ""
    banned_words: list[str] = Field(default_factory=list)


class PasscodeCreateReq(BaseModel):
    label: str = Field(..., min_length=1, max_length=64)
    passcode: str | None = None
    clone_default_blocks: bool = False
    quota_usd: float = Field(default=0.0, ge=0.0)


class PasscodeUpdateReq(BaseModel):
    label: str | None = None
    quota_usd: float | None = Field(default=None, ge=0.0)
    reset_used: bool = False


# =======================
# 可选远程访问口令保护 & 动态多口令租户隔离
# =======================

_ACCESS_COOKIE_NAME = "nw_studio_auth"
_ACCESS_COOKIE_MAX_AGE = 30 * 24 * 3600  # 30 天
_ADMIN_SUDO_COOKIE_NAME = "nw_admin_sudo"
_ADMIN_SUDO_COOKIE_MAX_AGE = 1800  # 30 分钟
_AUTH_EXEMPT_PATHS = frozenset({"/api/health", "/__auth/login", "/__auth/logout", "/favicon.ico"})
_PASSCODE_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"


class _AdminVerifyRequiredError(Exception):
    """管理台高危操作需先通过主号二级密码验证。"""


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        num = float(val)
        return num if num == num else default
    except (TypeError, ValueError):
        return default


def _get_access_password() -> str:
    return os.getenv("NOVELWRITER_ACCESS_PASSWORD", "").strip()


def _get_admin_password() -> str:
    return os.getenv("NOVELWRITER_ADMIN_PASSWORD", "").strip()


def _make_admin_sudo_token(admin_password: str, ts: int | None = None) -> str:
    issued = int(time.time()) if ts is None else int(ts)
    sig = hmac.new(
        admin_password.encode("utf-8"),
        f"nw_admin_sudo:{issued}:v1".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{issued}.{sig}"


def _verify_admin_sudo_token(cookie_val: str, admin_password: str) -> bool:
    if not admin_password:
        return True
    if not cookie_val or "." not in cookie_val:
        return False
    ts_str, _, _ = cookie_val.partition(".")
    if not ts_str.isdigit():
        return False
    issued = int(ts_str)
    age = time.time() - issued
    if age < -60 or age > _ADMIN_SUDO_COOKIE_MAX_AGE:
        return False
    expected = _make_admin_sudo_token(admin_password, issued)
    return hmac.compare_digest(cookie_val.encode("utf-8"), expected.encode("utf-8"))


def _is_admin_unlocked(request: Request) -> bool:
    if not bool(getattr(request.state, "is_admin", False)):
        return False
    admin_password = _get_admin_password()
    if not admin_password:
        return True
    header_pwd = request.headers.get("x-admin-password", "").strip()
    if header_pwd and hmac.compare_digest(header_pwd.encode("utf-8"), admin_password.encode("utf-8")):
        return True
    cookie_val = request.cookies.get(_ADMIN_SUDO_COOKIE_NAME, "")
    return _verify_admin_sudo_token(cookie_val, admin_password)


def _hash_passcode(salt: str, passcode: str) -> str:
    return hashlib.sha256((salt + passcode).encode("utf-8")).hexdigest()


def _generate_passcode() -> str:
    p1 = "".join(secrets.choice(_PASSCODE_ALPHABET) for _ in range(4))
    p2 = "".join(secrets.choice(_PASSCODE_ALPHABET) for _ in range(4))
    return f"nw-{p1}-{p2}"


def _generate_tenant_id(existing_ids: set[str]) -> str:
    while True:
        tid = f"t_{secrets.token_hex(3)}"
        if tid != DEFAULT_TENANT_ID and tid not in existing_ids:
            return tid


def _load_passcodes() -> list[dict[str, Any]]:
    if not PASSCODES_PATH.exists():
        return []
    try:
        raw = json.loads(PASSCODES_PATH.read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(raw, list):
        return []
    valid: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        tid = str(item.get("tenant_id", "")).strip()
        salt = str(item.get("salt", ""))
        p_hash = str(item.get("passcode_hash", ""))
        if not tid or tid == DEFAULT_TENANT_ID or not salt or not p_hash:
            continue
        valid.append(
            {
                "tenant_id": tid,
                "label": str(item.get("label", tid)).strip() or tid,
                "salt": salt,
                "passcode_hash": p_hash,
                "created_at": str(item.get("created_at", "")),
                "quota_usd": round(max(0.0, _safe_float(item.get("quota_usd"), 0.0)), 6),
                "used_usd": round(max(0.0, _safe_float(item.get("used_usd"), 0.0)), 6),
            }
        )
    return valid


def _get_passcode_entry(tenant_id: str) -> dict[str, Any] | None:
    if not tenant_id or tenant_id == DEFAULT_TENANT_ID:
        return None
    for entry in _load_passcodes():
        if entry["tenant_id"] == tenant_id:
            return entry
    return None


def _save_passcodes(items: list[dict[str, Any]]) -> None:
    PASSCODES_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = PASSCODES_PATH.with_name(f".{PASSCODES_PATH.name}.{uuid.uuid4().hex[:6]}.tmp")
    tmp_path.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_path, PASSCODES_PATH)


def _estimate_usage_cost_usd(summary: dict[str, Any]) -> float:
    raw_cost = _safe_float(summary.get("total_cost_usd"), 0.0)
    if raw_cost > 0:
        return round(raw_cost, 6)
    prompt_tokens = max(0, int(summary.get("total_prompt_tokens") or 0))
    completion_tokens = max(0, int(summary.get("total_completion_tokens") or 0))
    cached_tokens = min(max(0, int(summary.get("total_cached_tokens") or 0)), prompt_tokens)
    est = prompt_tokens * 0.0000006 + completion_tokens * 0.0000024 - cached_tokens * 0.0000004
    if est <= 0 and (prompt_tokens > 0 or completion_tokens > 0 or int(summary.get("total_calls") or 0) > 0):
        est = 0.000001
    return round(max(0.0, est), 6)


def _record_tenant_usage(tenant_id: str, summary: dict[str, Any]) -> float:
    if not tenant_id or tenant_id == DEFAULT_TENANT_ID:
        return 0.0
    cost = _estimate_usage_cost_usd(summary)
    if cost <= 0:
        return 0.0
    with _PASSCODES_LOCK:
        items = _load_passcodes()
        updated = False
        for entry in items:
            if entry["tenant_id"] == tenant_id:
                entry["used_usd"] = round(max(0.0, float(entry.get("used_usd", 0.0)) + cost), 6)
                updated = True
                break
        if updated:
            _save_passcodes(items)
    return cost


def _tenant_api_path(tenant_id: str) -> Path:
    safe_tid = _sanitize_slug(tenant_id)
    base = TENANTS_DIR.resolve()
    tenant_root = (base / safe_tid).resolve()
    if not str(tenant_root).startswith(str(base) + os.sep):
        raise HTTPException(status_code=400, detail="非法租户标识")
    return tenant_root / "tenant_api.json"


def _load_tenant_api_raw(tenant_id: str) -> dict[str, Any]:
    path = _tenant_api_path(tenant_id)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _load_tenant_api_config(tenant_id: str, quota_usd: float | None = None) -> dict[str, Any]:
    raw = _load_tenant_api_raw(tenant_id)
    if quota_usd is None:
        entry = _get_passcode_entry(tenant_id)
        quota_usd = float(entry.get("quota_usd", 0.0)) if entry else 0.0
    default_use_own = quota_usd <= 0
    use_own_api = raw["use_own_api"] if isinstance(raw.get("use_own_api"), bool) else default_use_own
    return {
        "use_own_api": bool(use_own_api),
        "base_url": str(raw.get("base_url") or "").strip().rstrip("/"),
        "api_key": str(raw.get("api_key") or "").strip(),
        "writer_model": raw["writer_model"].strip() if isinstance(raw.get("writer_model"), str) and raw["writer_model"].strip() else STATE.writer_model,
        "tool_model": raw["tool_model"].strip() if isinstance(raw.get("tool_model"), str) and raw["tool_model"].strip() else STATE.tool_model,
        "surgery_model": raw["surgery_model"].strip() if isinstance(raw.get("surgery_model"), str) and raw["surgery_model"].strip() else STATE.surgery_model,
        "bank_model": raw["bank_model"].strip() if isinstance(raw.get("bank_model"), str) and raw["bank_model"].strip() else STATE.bank_model,
        "writer_temperature": max(0.0, min(float(raw["writer_temperature"]), 1.5)) if isinstance(raw.get("writer_temperature"), (int, float)) else STATE.writer_temperature,
        "tail_context_chars": max(0, min(int(raw["tail_context_chars"]), 30000)) if isinstance(raw.get("tail_context_chars"), int) else STATE.tail_context_chars,
        "writer_reasoning_effort": normalize_reasoning_effort(raw["writer_reasoning_effort"]) if isinstance(raw.get("writer_reasoning_effort"), str) and raw["writer_reasoning_effort"].strip() else STATE.writer_reasoning_effort,
        "tool_reasoning_effort": normalize_reasoning_effort(raw["tool_reasoning_effort"]) if isinstance(raw.get("tool_reasoning_effort"), str) and raw["tool_reasoning_effort"].strip() else STATE.tool_reasoning_effort,
        "surgery_reasoning_effort": normalize_reasoning_effort(raw["surgery_reasoning_effort"]) if isinstance(raw.get("surgery_reasoning_effort"), str) and raw["surgery_reasoning_effort"].strip() else STATE.surgery_reasoning_effort,
        "bank_reasoning_effort": normalize_reasoning_effort(raw["bank_reasoning_effort"]) if isinstance(raw.get("bank_reasoning_effort"), str) and raw["bank_reasoning_effort"].strip() else STATE.bank_reasoning_effort,
        "writer_stream": raw["writer_stream"] if isinstance(raw.get("writer_stream"), bool) else STATE.writer_stream,
        "tool_stream": raw["tool_stream"] if isinstance(raw.get("tool_stream"), bool) else STATE.tool_stream,
        "surgery_stream": raw["surgery_stream"] if isinstance(raw.get("surgery_stream"), bool) else STATE.surgery_stream,
        "bank_stream": raw["bank_stream"] if isinstance(raw.get("bank_stream"), bool) else STATE.bank_stream,
        "thinking_budget": max(0, min(int(raw["thinking_budget"]), 32768)) if isinstance(raw.get("thinking_budget"), int) else STATE.thinking_budget,
    }


def _save_tenant_api_config(tenant_id: str, payload: dict[str, Any]) -> None:
    path = _tenant_api_path(tenant_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex[:6]}.tmp")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_path, path)


def _get_session_metrics_for_request(request: Request) -> dict[str, Any]:
    tenant_id = getattr(request.state, "tenant_id", DEFAULT_TENANT_ID)
    is_admin = bool(getattr(request.state, "is_admin", tenant_id == DEFAULT_TENANT_ID))
    if is_admin or not tenant_id or tenant_id == DEFAULT_TENANT_ID:
        return STATE.total_metrics
    entry = _get_passcode_entry(tenant_id)
    used_usd = round(max(0.0, float(entry.get("used_usd", 0.0))), 6) if entry else 0.0
    return {
        "calls": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "cached_tokens": 0,
        "cache_hit_rate_pct": 0.0,
        "cost_usd": used_usd,
        "elapsed_sec": 0.0,
        "by_stage": {},
    }


def _passcode_conflicts(candidate: str, master_password: str, items: list[dict[str, Any]]) -> bool:
    cand_bytes = candidate.encode("utf-8")
    if master_password and hmac.compare_digest(cand_bytes, master_password.encode("utf-8")):
        return True
    matched = False
    for entry in items:
        calc = _hash_passcode(entry["salt"], candidate)
        if hmac.compare_digest(calc.encode("utf-8"), entry["passcode_hash"].encode("utf-8")):
            matched = True
    return matched


def _make_auth_token(tenant_id: str, tenant_secret: str) -> str:
    sig = hmac.new(
        tenant_secret.encode("utf-8"),
        f"{tenant_id}:v2".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{tenant_id}.{sig}"


def _resolve_token_tenant(cookie_val: str, master_password: str) -> dict[str, Any] | None:
    if not cookie_val or "." not in cookie_val:
        return None
    tenant_id, _, _ = cookie_val.partition(".")
    if not tenant_id:
        return None
    if tenant_id == DEFAULT_TENANT_ID:
        if not master_password:
            return None
        expected = _make_auth_token(DEFAULT_TENANT_ID, master_password)
        if hmac.compare_digest(cookie_val.encode("utf-8"), expected.encode("utf-8")):
            return {
                "tenant_id": DEFAULT_TENANT_ID,
                "label": DEFAULT_TENANT_LABEL,
                "is_admin": True,
            }
        return None
    for entry in _load_passcodes():
        if entry["tenant_id"] == tenant_id:
            expected = _make_auth_token(tenant_id, entry["passcode_hash"])
            if hmac.compare_digest(cookie_val.encode("utf-8"), expected.encode("utf-8")):
                return {
                    "tenant_id": entry["tenant_id"],
                    "label": entry["label"],
                    "is_admin": False,
                }
            return None
    return None


def _match_passcode_tenant(candidate: str, master_password: str) -> tuple[dict[str, Any], str] | None:
    if not candidate:
        return None
    cand_bytes = candidate.encode("utf-8")
    if master_password and hmac.compare_digest(cand_bytes, master_password.encode("utf-8")):
        return (
            {
                "tenant_id": DEFAULT_TENANT_ID,
                "label": DEFAULT_TENANT_LABEL,
                "is_admin": True,
            },
            master_password,
        )
    matched: tuple[dict[str, Any], str] | None = None
    for entry in _load_passcodes():
        calc = _hash_passcode(entry["salt"], candidate)
        if hmac.compare_digest(calc.encode("utf-8"), entry["passcode_hash"].encode("utf-8")) and matched is None:
            matched = (
                {
                    "tenant_id": entry["tenant_id"],
                    "label": entry["label"],
                    "is_admin": False,
                },
                entry["passcode_hash"],
            )
    return matched


def _resolve_request_tenant(request: Request, master_password: str) -> dict[str, Any] | None:
    cookie_val = request.cookies.get(_ACCESS_COOKIE_NAME, "")
    if cookie_val:
        tenant = _resolve_token_tenant(cookie_val, master_password)
        if tenant is not None:
            return tenant
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        bearer = auth_header[7:].strip()
        matched = _match_passcode_tenant(bearer, master_password)
        if matched is not None:
            return matched[0]
    return None


def _is_https_request(request: Request) -> bool:
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return proto == "https" or request.url.scheme == "https"


def _resolve_tenant_dirs_readonly(tenant_id: str) -> tuple[Path, Path, Path]:
    if not tenant_id or tenant_id == DEFAULT_TENANT_ID:
        return (BLOCKS_DIR, CHAPTERS_DIR, KEYWORD_BANKS_DIR)
    safe_tid = _sanitize_slug(tenant_id)
    base = TENANTS_DIR.resolve()
    tenant_root = (base / safe_tid).resolve()
    if not str(tenant_root).startswith(str(base) + os.sep):
        raise HTTPException(status_code=400, detail="非法租户标识")
    return (
        tenant_root / "blocks",
        tenant_root / "chapters",
        tenant_root / "keyword_banks",
    )


def _get_tenant_dirs_by_id(tenant_id: str) -> tuple[Path, Path, Path]:
    blocks_dir, chapters_dir, banks_dir = _resolve_tenant_dirs_readonly(tenant_id)
    blocks_dir.mkdir(parents=True, exist_ok=True)
    chapters_dir.mkdir(parents=True, exist_ok=True)
    banks_dir.mkdir(parents=True, exist_ok=True)
    return (blocks_dir, chapters_dir, banks_dir)


def _get_tenant_dirs(request: Request) -> tuple[Path, Path, Path]:
    tenant_id = getattr(request.state, "tenant_id", DEFAULT_TENANT_ID)
    return _get_tenant_dirs_by_id(tenant_id)


def _get_auth_info(request: Request) -> dict[str, Any]:
    is_admin = bool(getattr(request.state, "is_admin", not _get_access_password()))
    has_second_password = bool(_get_admin_password())
    return {
        "enabled": bool(_get_access_password()),
        "tenant_id": getattr(request.state, "tenant_id", DEFAULT_TENANT_ID),
        "label": getattr(request.state, "tenant_label", DEFAULT_TENANT_LABEL),
        "is_admin": is_admin,
        "has_second_password": has_second_password,
        "admin_unlocked": _is_admin_unlocked(request) if is_admin else False,
    }


def _require_admin(request: Request) -> None:
    if not bool(getattr(request.state, "is_admin", False)):
        raise HTTPException(status_code=403, detail="仅管理员口令可执行此操作")


def _require_admin_sudo(request: Request) -> None:
    if not bool(getattr(request.state, "is_admin", False)):
        raise HTTPException(status_code=403, detail="仅管理员口令可执行此操作")
    if not _is_admin_unlocked(request):
        raise _AdminVerifyRequiredError()


def _serialize_passcodes() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for entry in _load_passcodes():
        tid = entry["tenant_id"]
        blocks_dir, chapters_dir, _ = _resolve_tenant_dirs_readonly(tid)
        blocks_count = sum(1 for _ in blocks_dir.glob("*.md")) if blocks_dir.exists() else 0
        chapters_count = sum(1 for _ in chapters_dir.glob("*.json")) if chapters_dir.exists() else 0
        quota_usd = round(max(0.0, float(entry.get("quota_usd", 0.0))), 6)
        used_usd = round(max(0.0, float(entry.get("used_usd", 0.0))), 6)
        remaining_usd = round(max(0.0, quota_usd - used_usd), 6)
        tcfg = _load_tenant_api_config(tid, quota_usd=quota_usd)
        has_own_api = bool(tcfg["api_key"] and tcfg["base_url"])
        out.append(
            {
                "tenant_id": tid,
                "label": entry["label"],
                "created_at": entry["created_at"],
                "blocks_count": blocks_count,
                "chapters_count": chapters_count,
                "quota_usd": quota_usd,
                "used_usd": used_usd,
                "remaining_usd": remaining_usd,
                "has_own_api": has_own_api,
            }
        )
    return out


def _render_login_html(error: str = "", *, require_second_password: bool = False) -> str:
    err_block = f'<div class="err" id="err">{html.escape(error)}</div>' if error else '<div class="err" id="err" hidden></div>'
    second_hidden = "" if require_second_password else " hidden"
    second_req = " required" if require_second_password else ""
    pwd_autofocus = "" if require_second_password else " autofocus"
    second_autofocus = " autofocus" if require_second_password else ""
    btn_label = "验证并进入" if require_second_password else "解锁进入"
    return f"""<!DOCTYPE html>
<html lang="zh-CN" data-theme="dark">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
<meta name="robots" content="noindex, nofollow" />
<title>NovelWriter V1 Studio — 口令解锁</title>
<style>
  :root {{
    color-scheme: dark;
    --bg: #0c0c0f;
    --surface: #15151a;
    --surface-elev: #1b1b22;
    --border: rgba(255, 255, 255, 0.08);
    --border-strong: rgba(255, 255, 255, 0.16);
    --ink: #eae6de;
    --ink-secondary: #a5a097;
    --accent: #d89b52;
    --accent-hover: #e5ab64;
    --accent-ink: #1a1208;
    --danger: #df6974;
    --danger-soft: rgba(223, 105, 116, 0.14);
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    min-height: 100dvh;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 24px 16px;
    background: radial-gradient(circle at top, #17151a 0%, var(--bg) 60%);
    color: var(--ink);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
  }}
  .card {{
    width: 100%;
    max-width: 380px;
    background: var(--surface);
    border: 1px solid var(--border-strong);
    border-radius: 16px;
    padding: 28px 24px;
    box-shadow: 0 18px 48px rgba(0, 0, 0, 0.55);
  }}
  .brand {{
    font-size: 13px;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: var(--accent);
    margin-bottom: 6px;
    font-weight: 600;
  }}
  h1 {{
    margin: 0 0 8px;
    font-size: 22px;
    font-weight: 650;
  }}
  p {{
    margin: 0 0 20px;
    font-size: 14px;
    line-height: 1.5;
    color: var(--ink-secondary);
  }}
  label {{
    display: block;
    font-size: 13px;
    color: var(--ink-secondary);
    margin-bottom: 8px;
  }}
  .input-wrap {{
    position: relative;
    margin-bottom: 14px;
  }}
  input[type="password"], input[type="text"] {{
    width: 100%;
    padding: 12px 44px 12px 14px;
    border-radius: 10px;
    border: 1px solid var(--border-strong);
    background: var(--surface-elev);
    color: var(--ink);
    font-size: 16px;
    outline: none;
    transition: border-color 0.15s ease;
  }}
  input:focus {{
    border-color: var(--accent);
  }}
  .toggle {{
    position: absolute;
    right: 8px;
    top: 50%;
    transform: translateY(-50%);
    background: transparent;
    border: none;
    color: var(--ink-secondary);
    font-size: 12px;
    padding: 6px 8px;
    cursor: pointer;
  }}
  .err {{
    margin-bottom: 14px;
    padding: 10px 12px;
    border-radius: 10px;
    background: var(--danger-soft);
    color: var(--danger);
    font-size: 13px;
    border: 1px solid rgba(223, 105, 116, 0.25);
  }}
  button.submit {{
    width: 100%;
    padding: 12px 16px;
    border: none;
    border-radius: 10px;
    background: var(--accent);
    color: var(--accent-ink);
    font-size: 15px;
    font-weight: 650;
    cursor: pointer;
    transition: background 0.15s ease;
  }}
  button.submit:hover {{ background: var(--accent-hover); }}
  button.submit:disabled {{ opacity: 0.65; cursor: wait; }}
  .second-group {{
    overflow: hidden;
    transition: opacity 0.2s ease, transform 0.2s ease;
  }}
  .second-group[hidden] {{
    display: none;
  }}
  .hint {{
    margin-top: 16px;
    font-size: 12px;
    color: var(--ink-secondary);
    text-align: center;
    opacity: 0.85;
  }}
</style>
</head>
<body>
  <form class="card" id="loginForm" method="post" action="/__auth/login">
    <div class="brand">NovelWriter V1 Studio</div>
    <h1>远程访问解锁</h1>
    <p>当前工坊已启用访问口令保护，验证后本设备将记住 30 天。</p>
    {err_block}
    <label for="pwd">访问口令</label>
    <div class="input-wrap">
      <input id="pwd" name="password" type="password" placeholder="输入访问口令" autocomplete="current-password" required{pwd_autofocus} />
      <button class="toggle" type="button" id="togglePwd">显示</button>
    </div>
    <div class="second-group" id="secondPwdGroup"{second_hidden}>
      <label for="secondPwd">主号二级密码</label>
      <div class="input-wrap">
        <input id="secondPwd" name="second_password" type="password" placeholder="输入主号二级密码 (NOVELWRITER_ADMIN_PASSWORD)" autocomplete="current-password"{second_req}{second_autofocus} />
        <button class="toggle" type="button" id="toggleSecondPwd">显示</button>
      </div>
    </div>
    <button class="submit" type="submit" id="submitBtn">{btn_label}</button>
    <div class="hint">HttpOnly Cookie · 30 天有效 · /api/health 保持放行</div>
  </form>
<script>
  const form = document.getElementById("loginForm");
  const pwd = document.getElementById("pwd");
  const secondGroup = document.getElementById("secondPwdGroup");
  const secondPwd = document.getElementById("secondPwd");
  const err = document.getElementById("err");
  const btn = document.getElementById("submitBtn");
  const toggle = document.getElementById("togglePwd");
  const toggleSecond = document.getElementById("toggleSecondPwd");
  let needSecond = {str(require_second_password).lower()};
  toggle.addEventListener("click", () => {{
    const isPwd = pwd.type === "password";
    pwd.type = isPwd ? "text" : "password";
    toggle.textContent = isPwd ? "隐藏" : "显示";
    pwd.focus();
  }});
  toggleSecond.addEventListener("click", () => {{
    const isPwd = secondPwd.type === "password";
    secondPwd.type = isPwd ? "text" : "password";
    toggleSecond.textContent = isPwd ? "隐藏" : "显示";
    secondPwd.focus();
  }});
  form.addEventListener("submit", async (e) => {{
    e.preventDefault();
    err.hidden = true;
    btn.disabled = true;
    btn.textContent = "验证中...";
    try {{
      const payload = {{ password: pwd.value }};
      if (needSecond || secondPwd.value) {{
        payload.second_password = secondPwd.value;
      }}
      const res = await fetch("/__auth/login", {{
        method: "POST",
        headers: {{ "Content-Type": "application/json", "Accept": "application/json" }},
        body: JSON.stringify(payload),
      }});
      if (res.ok) {{
        window.location.replace("/");
        return;
      }}
      const data = await res.json().catch(() => ({{}}));
      err.textContent = data.detail || "口令错误，请重试";
      err.hidden = false;
      if (data.require_second_password) {{
        needSecond = true;
        secondGroup.hidden = false;
        secondPwd.required = true;
        btn.textContent = "验证并进入";
        if (secondPwd.value) {{
          secondPwd.select();
        }} else {{
          secondPwd.focus();
        }}
      }} else {{
        pwd.select();
      }}
    }} catch (_) {{
      err.textContent = "网络异常，请重试";
      err.hidden = false;
    }} finally {{
      btn.disabled = false;
      btn.textContent = needSecond ? "验证并进入" : "解锁进入";
    }}
  }});
</script>
</body>
</html>"""


# =======================
# FastAPI 应用
# =======================

app = FastAPI(title="NovelWriter V1 Studio", version="1.2.0")


@app.exception_handler(_AdminVerifyRequiredError)
async def _admin_verify_required_handler(_request: Request, _exc: _AdminVerifyRequiredError):
    return JSONResponse(
        status_code=403,
        content={"detail": "管理操作需先验证主号二级密码", "require_admin_verify": True},
    )

class _SmartGZipMiddleware:
    """对常规 HTML/CSS/JS/JSON 启用 GZip 压缩，对 SSE 流式接口透明直通防止块缓冲延迟。"""

    def __init__(self, app: Any, minimum_size: int = 500) -> None:
        self.raw_app = app
        self.gzip_app = GZipMiddleware(app, minimum_size=minimum_size)

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope.get("type") == "http" and str(scope.get("path", "")).endswith("/stream"):
            await self.raw_app(scope, receive, send)
            return
        await self.gzip_app(scope, receive, send)


app.add_middleware(_SmartGZipMiddleware, minimum_size=500)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def access_password_middleware(request: Request, call_next):
    password = _get_access_password()
    if not password:
        request.state.tenant_id = DEFAULT_TENANT_ID
        request.state.tenant_label = DEFAULT_TENANT_LABEL
        request.state.is_admin = True
    elif request.method != "OPTIONS" and request.url.path not in _AUTH_EXEMPT_PATHS:
        tenant = _resolve_request_tenant(request, password)
        if tenant is None:
            if request.url.path.startswith("/api/") or request.url.path.startswith("/static/"):
                return JSONResponse(status_code=401, content={"detail": "需要访问口令，请先登录"})
            return HTMLResponse(
                content=_render_login_html(),
                status_code=200,
                headers={"Cache-Control": "no-store"},
            )
        request.state.tenant_id = tenant["tenant_id"]
        request.state.tenant_label = tenant["label"]
        request.state.is_admin = bool(tenant["is_admin"])
    else:
        tenant = _resolve_request_tenant(request, password)
        if tenant is not None:
            request.state.tenant_id = tenant["tenant_id"]
            request.state.tenant_label = tenant["label"]
            request.state.is_admin = bool(tenant["is_admin"])
        else:
            request.state.tenant_id = DEFAULT_TENANT_ID
            request.state.tenant_label = DEFAULT_TENANT_LABEL
            request.state.is_admin = False

    response = await call_next(request)
    # 带 ?v= 版本号的静态资源允许手机浏览器长缓存（7天），刷新 0KB 秒开；入口 HTML 保持协商校验
    if request.url.path.startswith("/static/") and request.query_params.get("v"):
        response.headers["Cache-Control"] = "public, max-age=604800, immutable"
    elif request.url.path == "/":
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.post("/__auth/login")
async def auth_login(request: Request):
    password = _get_access_password()
    admin_password = _get_admin_password()
    if not password:
        return JSONResponse(
            {
                "ok": True,
                "auth_required": False,
                "tenant_id": DEFAULT_TENANT_ID,
                "label": DEFAULT_TENANT_LABEL,
                "is_admin": True,
                "has_second_password": bool(admin_password),
                "admin_unlocked": not bool(admin_password),
            }
        )

    content_type = request.headers.get("content-type", "").lower()
    accepts_json = "application/json" in request.headers.get("accept", "").lower() or "application/json" in content_type
    candidate = ""
    second_candidate = ""
    if "application/json" in content_type:
        try:
            body = await request.json()
            if isinstance(body, dict):
                candidate = str(body.get("password", "")).strip()
                second_candidate = str(body.get("second_password", "") or "").strip()
        except Exception:
            candidate = ""
            second_candidate = ""
    else:
        raw_body = (await request.body()).decode("utf-8", errors="ignore")
        parsed = parse_qs(raw_body)
        candidate = (parsed.get("password") or [""])[0].strip()
        second_candidate = (parsed.get("second_password") or [""])[0].strip()

    matched = _match_passcode_tenant(candidate, password)
    if matched is None:
        if accepts_json:
            return JSONResponse(status_code=401, content={"ok": False, "detail": "口令错误，请重试"})
        return HTMLResponse(
            content=_render_login_html("口令错误，请重试"),
            status_code=401,
            headers={"Cache-Control": "no-store"},
        )

    tenant, token_secret = matched
    if tenant["is_admin"] and admin_password:
        if not second_candidate:
            msg = "主号已启用二级密码，请输入二级密码"
            if accepts_json:
                return JSONResponse(
                    status_code=401,
                    content={"ok": False, "require_second_password": True, "detail": msg},
                )
            return HTMLResponse(
                content=_render_login_html(msg, require_second_password=True),
                status_code=401,
                headers={"Cache-Control": "no-store"},
            )
        if not hmac.compare_digest(second_candidate.encode("utf-8"), admin_password.encode("utf-8")):
            msg = "二级密码错误，请重试"
            if accepts_json:
                return JSONResponse(
                    status_code=401,
                    content={"ok": False, "require_second_password": True, "detail": msg},
                )
            return HTMLResponse(
                content=_render_login_html(msg, require_second_password=True),
                status_code=401,
                headers={"Cache-Control": "no-store"},
            )

    token = _make_auth_token(tenant["tenant_id"], token_secret)
    resp = (
        JSONResponse(
            {
                "ok": True,
                "tenant_id": tenant["tenant_id"],
                "label": tenant["label"],
                "is_admin": tenant["is_admin"],
                "has_second_password": bool(admin_password),
                "admin_unlocked": (not bool(admin_password)) if tenant["is_admin"] else False,
            }
        )
        if accepts_json
        else RedirectResponse(url="/", status_code=303)
    )
    resp.set_cookie(
        key=_ACCESS_COOKIE_NAME,
        value=token,
        max_age=_ACCESS_COOKIE_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=_is_https_request(request),
        path="/",
    )
    return resp


@app.post("/__auth/admin-verify")
async def auth_admin_verify(request: Request):
    if not bool(getattr(request.state, "is_admin", False)):
        return JSONResponse(status_code=403, content={"ok": False, "detail": "仅管理员口令可执行此操作"})

    admin_password = _get_admin_password()
    if not admin_password:
        return JSONResponse({"ok": True, "admin_unlocked": True})

    content_type = request.headers.get("content-type", "").lower()
    candidate = ""
    if "application/json" in content_type:
        try:
            body = await request.json()
            if isinstance(body, dict):
                candidate = str(body.get("password", "") or "").strip()
        except Exception:
            candidate = ""
    else:
        raw_body = (await request.body()).decode("utf-8", errors="ignore")
        parsed = parse_qs(raw_body)
        candidate = (parsed.get("password") or [""])[0].strip()

    if not candidate or not hmac.compare_digest(candidate.encode("utf-8"), admin_password.encode("utf-8")):
        return JSONResponse(status_code=401, content={"ok": False, "detail": "二级密码错误"})

    sudo_token = _make_admin_sudo_token(admin_password)
    resp = JSONResponse({"ok": True, "admin_unlocked": True})
    resp.set_cookie(
        key=_ADMIN_SUDO_COOKIE_NAME,
        value=sudo_token,
        max_age=_ADMIN_SUDO_COOKIE_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=_is_https_request(request),
        path="/",
    )
    return resp


@app.post("/__auth/admin-lock")
async def auth_admin_lock():
    resp = JSONResponse({"ok": True, "admin_unlocked": False})
    resp.delete_cookie(key=_ADMIN_SUDO_COOKIE_NAME, path="/")
    return resp


@app.post("/__auth/logout")
async def auth_logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(key=_ACCESS_COOKIE_NAME, path="/")
    resp.delete_cookie(key=_ADMIN_SUDO_COOKIE_NAME, path="/")
    return resp

if WEB_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")


def _load_block_manager(request: Request) -> ContextBlockManager:
    blocks_dir, _, _ = _get_tenant_dirs(request)
    return ContextBlockManager(blocks_dir)


def _load_bank_manager(request: Request) -> KeywordBankManager:
    _, _, banks_dir = _get_tenant_dirs(request)
    return KeywordBankManager(banks_dir)


def _write_block_markdown(path: Path, *, name: str, title: str, enabled: bool, priority: int, content: str) -> None:
    fm = yaml.safe_dump(
        {"name": name, "title": title, "enabled": enabled, "priority": priority},
        allow_unicode=True,
        sort_keys=False,
    ).strip()
    body = f"---\n{fm}\n---\n\n{content.strip()}\n"
    path.write_text(body, encoding="utf-8")


@app.get("/")
async def index():
    index_file = WEB_DIR / "index.html"
    if not index_file.exists():
        raise HTTPException(status_code=404, detail="前端页面缺失")
    return FileResponse(str(index_file))


@app.get("/api/health")
async def health():
    return {"status": "ok", "port": STATE.port, "lan_ips": get_lan_ips()}


@app.get("/api/passcodes")
async def list_passcodes(request: Request):
    _require_admin_sudo(request)
    return {"passcodes": _serialize_passcodes()}


@app.post("/api/passcodes")
async def create_passcode(req: PasscodeCreateReq, request: Request):
    _require_admin_sudo(request)
    label = req.label.strip()
    if not label:
        raise HTTPException(status_code=400, detail="空间名称不能为空")
    master_password = _get_access_password()
    requested_passcode = req.passcode.strip() if req.passcode is not None else ""
    quota_usd = round(max(0.0, float(req.quota_usd)), 6)

    with _PASSCODES_LOCK:
        items = _load_passcodes()
        if requested_passcode:
            if _passcode_conflicts(requested_passcode, master_password, items):
                raise HTTPException(status_code=400, detail="该口令与主口令或已有口令冲突，请更换")
            actual_passcode = requested_passcode
        else:
            actual_passcode = _generate_passcode()
            while _passcode_conflicts(actual_passcode, master_password, items):
                actual_passcode = _generate_passcode()

        existing_ids = {entry["tenant_id"] for entry in items}
        tenant_id = _generate_tenant_id(existing_ids)
        salt = secrets.token_hex(16)
        passcode_hash = _hash_passcode(salt, actual_passcode)
        created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        items.append(
            {
                "tenant_id": tenant_id,
                "label": label,
                "salt": salt,
                "passcode_hash": passcode_hash,
                "created_at": created_at,
                "quota_usd": quota_usd,
                "used_usd": 0.0,
            }
        )
        _save_passcodes(items)

        blocks_dir, _, _ = _get_tenant_dirs_by_id(tenant_id)
        if req.clone_default_blocks and BLOCKS_DIR.exists():
            for src in BLOCKS_DIR.glob("*.md"):
                if src.is_file():
                    shutil.copy2(src, blocks_dir / src.name)

    return {
        "ok": True,
        "tenant_id": tenant_id,
        "label": label,
        "passcode": actual_passcode,
        "quota_usd": quota_usd,
        "used_usd": 0.0,
        "remaining_usd": quota_usd,
        "created_at": created_at,
        "passcodes": _serialize_passcodes(),
    }


@app.patch("/api/passcodes/{tenant_id}")
async def update_passcode(tenant_id: str, req: PasscodeUpdateReq, request: Request):
    _require_admin_sudo(request)
    if tenant_id == DEFAULT_TENANT_ID:
        raise HTTPException(status_code=400, detail="禁止修改主管理员口令")
    with _PASSCODES_LOCK:
        items = _load_passcodes()
        target = next((entry for entry in items if entry["tenant_id"] == tenant_id), None)
        if target is None:
            raise HTTPException(status_code=404, detail=f"未找到口令租户: {tenant_id}")
        if req.label is not None:
            new_label = req.label.strip()
            if not new_label:
                raise HTTPException(status_code=400, detail="空间名称不能为空")
            target["label"] = new_label[:64]
        if req.quota_usd is not None:
            target["quota_usd"] = round(max(0.0, float(req.quota_usd)), 6)
        if req.reset_used:
            target["used_usd"] = 0.0
        _save_passcodes(items)
        updated_quota = round(max(0.0, float(target.get("quota_usd", 0.0))), 6)
        updated_used = round(max(0.0, float(target.get("used_usd", 0.0))), 6)
        updated_label = target["label"]
    return {
        "ok": True,
        "tenant_id": tenant_id,
        "label": updated_label,
        "quota_usd": updated_quota,
        "used_usd": updated_used,
        "remaining_usd": round(max(0.0, updated_quota - updated_used), 6),
        "passcodes": _serialize_passcodes(),
    }


@app.delete("/api/passcodes/{tenant_id}")
async def delete_passcode(tenant_id: str, request: Request):
    _require_admin_sudo(request)
    if tenant_id == DEFAULT_TENANT_ID:
        raise HTTPException(status_code=400, detail="禁止删除主管理员口令")
    with _PASSCODES_LOCK:
        items = _load_passcodes()
        remaining = [entry for entry in items if entry["tenant_id"] != tenant_id]
        if len(remaining) == len(items):
            raise HTTPException(status_code=404, detail=f"未找到口令租户: {tenant_id}")
        _save_passcodes(remaining)
    return {"ok": True, "passcodes": _serialize_passcodes()}


@app.get("/api/bootstrap")
async def get_bootstrap_bundle(request: Request):
    """首屏聚合接口：1 次请求返回配置、积木、长尾词库与历史章节列表，大幅减少移动端 RTT。"""
    cfg = await get_config(request)
    blocks = await list_blocks(request)
    banks = await get_keyword_banks(request)
    chapters = await list_chapters(request)
    return {
        "config": cfg,
        "blocks_data": blocks,
        "keyword_banks": banks,
        "chapters": chapters.get("chapters", []),
    }


@app.get("/api/config")
async def get_config(request: Request):
    lan_ips = get_lan_ips()
    auth_info = _get_auth_info(request)
    tenant_id = auth_info["tenant_id"]
    is_admin = auth_info["is_admin"]
    if is_admin or not tenant_id or tenant_id == DEFAULT_TENANT_ID:
        return {
            "base_url": STATE.base_url,
            "has_api_key": bool(STATE.api_key),
            "api_key_masked": _mask_key(STATE.api_key),
            "writer_model": STATE.writer_model,
            "tool_model": STATE.tool_model,
            "surgery_model": STATE.surgery_model,
            "bank_model": STATE.bank_model,
            "writer_temperature": STATE.writer_temperature,
            "tail_context_chars": STATE.tail_context_chars,
            "writer_reasoning_effort": STATE.writer_reasoning_effort,
            "tool_reasoning_effort": STATE.tool_reasoning_effort,
            "surgery_reasoning_effort": STATE.surgery_reasoning_effort,
            "bank_reasoning_effort": STATE.bank_reasoning_effort,
            "writer_stream": STATE.writer_stream,
            "tool_stream": STATE.tool_stream,
            "surgery_stream": STATE.surgery_stream,
            "bank_stream": STATE.bank_stream,
            "thinking_budget": STATE.thinking_budget,
            "recommended_models": _load_recommended_models(),
            "port": STATE.port,
            "local_url": f"http://127.0.0.1:{STATE.port}",
            "lan_urls": [f"http://{ip}:{STATE.port}" for ip in lan_ips],
            "session_metrics": STATE.total_metrics,
            "auth": auth_info,
            "quota": None,
        }

    entry = _get_passcode_entry(tenant_id) or {"quota_usd": 0.0, "used_usd": 0.0}
    quota_usd = round(max(0.0, float(entry.get("quota_usd", 0.0))), 6)
    used_usd = round(max(0.0, float(entry.get("used_usd", 0.0))), 6)
    remaining_usd = round(max(0.0, quota_usd - used_usd), 6)
    tcfg = _load_tenant_api_config(tenant_id, quota_usd=quota_usd)
    own_key = tcfg["api_key"]
    own_url = tcfg["base_url"]
    own_masked = _mask_key(own_key)
    return {
        "base_url": own_url,
        "has_api_key": bool(own_key),
        "api_key_masked": own_masked,
        "writer_model": tcfg["writer_model"],
        "tool_model": tcfg["tool_model"],
        "surgery_model": tcfg["surgery_model"],
        "bank_model": tcfg["bank_model"],
        "writer_temperature": tcfg["writer_temperature"],
        "tail_context_chars": tcfg["tail_context_chars"],
        "writer_reasoning_effort": tcfg["writer_reasoning_effort"],
        "tool_reasoning_effort": tcfg["tool_reasoning_effort"],
        "surgery_reasoning_effort": tcfg["surgery_reasoning_effort"],
        "bank_reasoning_effort": tcfg["bank_reasoning_effort"],
        "writer_stream": tcfg["writer_stream"],
        "tool_stream": tcfg["tool_stream"],
        "surgery_stream": tcfg["surgery_stream"],
        "bank_stream": tcfg["bank_stream"],
        "thinking_budget": tcfg["thinking_budget"],
        "recommended_models": _load_recommended_models(),
        "port": STATE.port,
        "local_url": f"http://127.0.0.1:{STATE.port}",
        "lan_urls": [f"http://{ip}:{STATE.port}" for ip in lan_ips],
        "session_metrics": _get_session_metrics_for_request(request),
        "auth": auth_info,
        "quota": {
            "quota_usd": quota_usd,
            "used_usd": used_usd,
            "remaining_usd": remaining_usd,
            "has_host_quota": quota_usd > 0,
            "use_own_api": bool(tcfg["use_own_api"]),
            "has_own_api_key": bool(own_key),
            "own_api_key_masked": own_masked,
            "own_base_url": own_url,
        },
    }


@app.post("/api/config")
async def update_config(req: ConfigUpdateReq, request: Request):
    tenant_id = getattr(request.state, "tenant_id", DEFAULT_TENANT_ID)
    is_admin = bool(getattr(request.state, "is_admin", tenant_id == DEFAULT_TENANT_ID))
    if not is_admin and tenant_id and tenant_id != DEFAULT_TENANT_ID:
        entry = _get_passcode_entry(tenant_id)
        if entry is None:
            raise HTTPException(status_code=401, detail="租户口令已失效，请重新登录")
        raw = _load_tenant_api_raw(tenant_id)
        quota_usd = float(entry.get("quota_usd", 0.0))
        if req.use_own_api is not None:
            raw["use_own_api"] = bool(req.use_own_api)
        elif not isinstance(raw.get("use_own_api"), bool):
            raw["use_own_api"] = quota_usd <= 0
        if req.base_url is not None and req.base_url.strip():
            raw["base_url"] = req.base_url.strip().rstrip("/")
        if req.api_key is not None and req.api_key.strip():
            raw["api_key"] = req.api_key.strip()
        if req.writer_model is not None and req.writer_model.strip():
            raw["writer_model"] = req.writer_model.strip()
        if req.tool_model is not None and req.tool_model.strip():
            raw["tool_model"] = req.tool_model.strip()
        if req.surgery_model is not None and req.surgery_model.strip():
            raw["surgery_model"] = req.surgery_model.strip()
        if req.bank_model is not None and req.bank_model.strip():
            raw["bank_model"] = req.bank_model.strip()
        if req.writer_temperature is not None:
            raw["writer_temperature"] = max(0.0, min(float(req.writer_temperature), 1.5))
        if req.tail_context_chars is not None:
            raw["tail_context_chars"] = max(0, min(int(req.tail_context_chars), 30000))
        if req.writer_reasoning_effort is not None:
            raw["writer_reasoning_effort"] = normalize_reasoning_effort(req.writer_reasoning_effort)
        if req.tool_reasoning_effort is not None:
            raw["tool_reasoning_effort"] = normalize_reasoning_effort(req.tool_reasoning_effort)
        if req.surgery_reasoning_effort is not None:
            raw["surgery_reasoning_effort"] = normalize_reasoning_effort(req.surgery_reasoning_effort)
        if req.bank_reasoning_effort is not None:
            raw["bank_reasoning_effort"] = normalize_reasoning_effort(req.bank_reasoning_effort)
        if req.writer_stream is not None:
            raw["writer_stream"] = bool(req.writer_stream)
        if req.tool_stream is not None:
            raw["tool_stream"] = bool(req.tool_stream)
        if req.surgery_stream is not None:
            raw["surgery_stream"] = bool(req.surgery_stream)
        if req.bank_stream is not None:
            raw["bank_stream"] = bool(req.bank_stream)
        if req.thinking_budget is not None:
            raw["thinking_budget"] = max(0, min(int(req.thinking_budget), 32768))
        _save_tenant_api_config(tenant_id, raw)
        return await get_config(request)

    gateway_changed = False
    if req.base_url is not None and req.base_url.strip():
        cleaned_url = req.base_url.strip().rstrip("/")
        if cleaned_url != STATE.base_url:
            STATE.base_url = cleaned_url
            gateway_changed = True
    if req.api_key is not None and req.api_key.strip():
        cleaned_key = req.api_key.strip()
        if cleaned_key != STATE.api_key:
            STATE.api_key = cleaned_key
            gateway_changed = True
    if gateway_changed:
        STATE._models_cache_key = None
        STATE._models_cache = []
        STATE._models_cache_ts = 0.0
        STATE.billing_baseline_used = None
        STATE._billing_cache_ts = 0.0
        STATE._billing_cache_data = None
    if req.writer_model is not None and req.writer_model.strip():
        STATE.writer_model = req.writer_model.strip()
    if req.tool_model is not None and req.tool_model.strip():
        STATE.tool_model = req.tool_model.strip()
    if req.surgery_model is not None and req.surgery_model.strip():
        STATE.surgery_model = req.surgery_model.strip()
    if req.bank_model is not None and req.bank_model.strip():
        STATE.bank_model = req.bank_model.strip()
    if req.writer_temperature is not None:
        STATE.writer_temperature = float(req.writer_temperature)
    if req.tail_context_chars is not None:
        STATE.tail_context_chars = max(0, min(int(req.tail_context_chars), 30000))
    if req.writer_reasoning_effort is not None:
        STATE.writer_reasoning_effort = normalize_reasoning_effort(req.writer_reasoning_effort)
    if req.tool_reasoning_effort is not None:
        STATE.tool_reasoning_effort = normalize_reasoning_effort(req.tool_reasoning_effort)
    if req.surgery_reasoning_effort is not None:
        STATE.surgery_reasoning_effort = normalize_reasoning_effort(req.surgery_reasoning_effort)
    if req.bank_reasoning_effort is not None:
        STATE.bank_reasoning_effort = normalize_reasoning_effort(req.bank_reasoning_effort)
    if req.writer_stream is not None:
        STATE.writer_stream = bool(req.writer_stream)
    if req.tool_stream is not None:
        STATE.tool_stream = bool(req.tool_stream)
    if req.surgery_stream is not None:
        STATE.surgery_stream = bool(req.surgery_stream)
    if req.bank_stream is not None:
        STATE.bank_stream = bool(req.bank_stream)
    if req.thinking_budget is not None:
        STATE.thinking_budget = max(0, min(int(req.thinking_budget), 32768))
    STATE.save_persisted_prefs()
    return await get_config(request)


def _fetch_gateway_models(
    base_url: str,
    api_key: str,
    *,
    force_refresh: bool = False,
    allow_host_cache: bool = True,
) -> tuple[list[str], int, bool]:
    """拉取当前 OpenAI 兼容网关的全部模型（无截断），带短时内存缓存。"""
    import urllib.request

    cache_key = (base_url, api_key)
    now = time.perf_counter()
    if (
        allow_host_cache
        and not force_refresh
        and STATE._models_cache_key == cache_key
        and STATE._models_cache
        and (now - STATE._models_cache_ts) < 180.0
    ):
        return list(STATE._models_cache), 0, True

    url = f"{base_url}/models" if base_url.endswith("/v1") else f"{base_url}/v1/models"
    t0 = time.perf_counter()
    r = urllib.request.Request(
        url,
        headers={"Authorization": f"Bearer {api_key}", "User-Agent": "NovelWriterV1/1.2"},
    )
    with urllib.request.urlopen(r, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8", "ignore"))
    raw_items = data.get("data", []) if isinstance(data, dict) else []
    seen: set[str] = set()
    models: list[str] = []
    for item in raw_items:
        mid = str(item.get("id", "")).strip() if isinstance(item, dict) else ""
        if mid and mid not in seen:
            seen.add(mid)
            models.append(mid)
    models.sort(key=lambda s: s.lower())
    elapsed_ms = int((time.perf_counter() - t0) * 1000)

    if allow_host_cache and base_url == STATE.base_url and api_key == STATE.api_key:
        STATE._models_cache_key = cache_key
        STATE._models_cache = list(models)
        STATE._models_cache_ts = time.perf_counter()
    return models, elapsed_ms, False


@app.get("/api/models")
async def list_all_models(request: Request, refresh: bool = False):
    """返回当前网关的全部可用模型列表 + 推荐列表（不截断、不限制模型范围）。"""
    recommended = _load_recommended_models()
    tenant_id = getattr(request.state, "tenant_id", DEFAULT_TENANT_ID)
    is_admin = bool(getattr(request.state, "is_admin", tenant_id == DEFAULT_TENANT_ID))
    allow_host_cache = True
    if is_admin or not tenant_id or tenant_id == DEFAULT_TENANT_ID:
        base_url = (STATE.base_url or "").strip().rstrip("/")
        api_key = (STATE.api_key or "").strip()
    else:
        entry = _get_passcode_entry(tenant_id) or {"quota_usd": 0.0, "used_usd": 0.0}
        quota_usd = float(entry.get("quota_usd", 0.0))
        used_usd = float(entry.get("used_usd", 0.0))
        tcfg = _load_tenant_api_config(tenant_id, quota_usd=quota_usd)
        if tcfg["use_own_api"] and tcfg["api_key"] and tcfg["base_url"]:
            base_url = tcfg["base_url"]
            api_key = tcfg["api_key"]
            allow_host_cache = False
        elif quota_usd > 0 and used_usd < quota_usd:
            base_url = (STATE.base_url or "").strip().rstrip("/")
            api_key = (STATE.api_key or "").strip()
        else:
            return {
                "ok": False,
                "models": [m["id"] for m in recommended if m.get("id")],
                "recommended_models": recommended,
                "total_count": len(recommended),
                "from_cache": False,
                "elapsed_ms": 0,
                "error": "当前空间未配置自有 API Key 且无可用主号额度，当前仅显示推荐列表。",
            }
    if not base_url or not api_key:
        return {
            "ok": False,
            "models": [m["id"] for m in recommended if m.get("id")],
            "recommended_models": recommended,
            "total_count": len(recommended),
            "from_cache": False,
            "elapsed_ms": 0,
            "error": "尚未配置 API 网关或 API Key，当前仅显示推荐列表。",
        }
    try:
        models, elapsed_ms, from_cache = await asyncio.to_thread(
            _fetch_gateway_models,
            base_url,
            api_key,
            force_refresh=refresh,
            allow_host_cache=allow_host_cache,
        )
        return {
            "ok": True,
            "models": models,
            "recommended_models": recommended,
            "total_count": len(models),
            "from_cache": from_cache,
            "elapsed_ms": elapsed_ms,
            "error": "",
        }
    except Exception as e:
        return {
            "ok": False,
            "models": [m["id"] for m in recommended if m.get("id")],
            "recommended_models": recommended,
            "total_count": len(recommended),
            "from_cache": False,
            "elapsed_ms": 0,
            "error": f"拉取网关模型列表失败，已回退显示推荐模型：{e}",
        }


class TestConnReq(BaseModel):
    base_url: str | None = None
    api_key: str | None = None


def _fetch_billing_sync(base_url: str, api_key: str, *, update_host_baseline: bool = True) -> dict[str, Any]:
    import urllib.request

    root_url = base_url[:-3] if base_url.endswith("/v1") else base_url
    headers = {"Authorization": f"Bearer {api_key}", "User-Agent": "NovelWriterV1/1.2"}

    def _get_json(url: str) -> dict[str, Any] | None:
        try:
            r = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(r, timeout=6) as resp:
                data = json.loads(resp.read().decode("utf-8", "ignore"))
                return data if isinstance(data, dict) else None
        except Exception:
            return None

    grants = _get_json(f"{base_url}/dashboard/billing/credit_grants")
    tok_info = _get_json(f"{root_url}/api/usage/token")

    if grants and isinstance(grants.get("total_available"), (int, float)):
        total_granted = float(grants.get("total_granted") or 0.0)
        total_used = float(grants.get("total_used") or 0.0)
        total_available = float(grants.get("total_available") or 0.0)
        if update_host_baseline:
            if STATE.billing_baseline_used is None:
                STATE.billing_baseline_used = total_used
            session_spent = max(0.0, round(total_used - STATE.billing_baseline_used, 6))
        else:
            session_spent = 0.0
        tok_data = (tok_info or {}).get("data") if isinstance((tok_info or {}).get("data"), dict) else {}
        return {
            "ok": True,
            "total_granted": round(total_granted, 5),
            "total_used": round(total_used, 5),
            "total_available": round(total_available, 5),
            "session_spent_usd": session_spent,
            "token_name": tok_data.get("name", ""),
            "unlimited_quota": bool(tok_data.get("unlimited_quota", False)),
        }

    return {"ok": False, "error": "当前网关不支持标准余额查询接口"}


@app.get("/api/billing")
async def get_billing_info(request: Request, refresh: bool = False):
    """查询当前账户余额：主号查主网关，子号按 mode 严格隔离（host_quota 绝不查主号余额）。"""
    tenant_id = getattr(request.state, "tenant_id", DEFAULT_TENANT_ID)
    is_admin = bool(getattr(request.state, "is_admin", tenant_id == DEFAULT_TENANT_ID))
    if not is_admin and tenant_id and tenant_id != DEFAULT_TENANT_ID:
        entry = _get_passcode_entry(tenant_id) or {"quota_usd": 0.0, "used_usd": 0.0}
        quota_usd = round(max(0.0, float(entry.get("quota_usd", 0.0))), 6)
        used_usd = round(max(0.0, float(entry.get("used_usd", 0.0))), 6)
        remaining_usd = round(max(0.0, quota_usd - used_usd), 6)
        tcfg = _load_tenant_api_config(tenant_id, quota_usd=quota_usd)
        if tcfg["use_own_api"] and tcfg["api_key"]:
            if not tcfg["base_url"]:
                return {"ok": False, "mode": "own_api", "error": "尚未填写自有 Base URL"}
            res = await asyncio.to_thread(
                _fetch_billing_sync,
                tcfg["base_url"],
                tcfg["api_key"],
                update_host_baseline=False,
            )
            res.setdefault("mode", "own_api")
            return res
        return {
            "ok": True,
            "mode": "host_quota",
            "total_granted": quota_usd,
            "total_used": used_usd,
            "total_available": remaining_usd,
            "session_spent_usd": used_usd,
        }

    base_url = (STATE.base_url or "").strip().rstrip("/")
    api_key = (STATE.api_key or "").strip()
    if not base_url or not api_key:
        return {"ok": False, "error": "尚未配置 API Key"}

    now = time.perf_counter()
    if not refresh and STATE._billing_cache_data is not None and (now - STATE._billing_cache_ts) < 30.0:
        return STATE._billing_cache_data

    res = await asyncio.to_thread(_fetch_billing_sync, base_url, api_key, update_host_baseline=True)
    STATE._billing_cache_data = res
    STATE._billing_cache_ts = time.perf_counter()
    return res


@app.post("/api/test-connection")
async def test_connection(req: TestConnReq, request: Request):
    """测试当前或待保存 API 网关连通性，并拉取全部可用模型列表。"""
    tenant_id = getattr(request.state, "tenant_id", DEFAULT_TENANT_ID)
    is_admin = bool(getattr(request.state, "is_admin", tenant_id == DEFAULT_TENANT_ID))
    if is_admin or not tenant_id or tenant_id == DEFAULT_TENANT_ID:
        base_url = (req.base_url or STATE.base_url or "").strip().rstrip("/")
        api_key = (req.api_key or STATE.api_key or "").strip()
        allow_host_cache = True
    else:
        tcfg = _load_tenant_api_config(tenant_id)
        base_url = (req.base_url or tcfg["base_url"] or "").strip().rstrip("/")
        api_key = (req.api_key or tcfg["api_key"] or "").strip()
        allow_host_cache = False
    if not base_url or not api_key:
        raise HTTPException(status_code=400, detail="请先填写 Base URL 和 API Key")

    try:
        models, elapsed_ms, _ = await asyncio.to_thread(
            _fetch_gateway_models,
            base_url,
            api_key,
            force_refresh=True,
            allow_host_cache=allow_host_cache,
        )
        return {
            "ok": True,
            "elapsed_ms": elapsed_ms,
            "model_count": len(models),
            "models": models,
        }
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"连接失败: {e}")


# =======================
# 设定积木块 API
# =======================

@app.get("/api/blocks")
async def list_blocks(request: Request):
    mgr = _load_block_manager(request)
    blocks = []
    for b in mgr.list_blocks():
        d = b.to_dict()
        d["content"] = b.content
        d["filename"] = b.path.name if b.path else f"{b.name}.md"
        blocks.append(d)
    return {
        "blocks": blocks,
        "total_blocks": len(blocks),
        "enabled_count": sum(1 for b in blocks if b["enabled"]),
        "enabled_token_estimate": mgr.estimate_tokens(only_enabled=True),
    }


@app.post("/api/blocks")
async def upsert_block(req: BlockUpsertReq, request: Request):
    blocks_dir, _, _ = _get_tenant_dirs(request)
    mgr = _load_block_manager(request)
    existing = next((b for b in mgr.list_blocks() if b.name == req.name), None) if req.name else None
    if existing and existing.path:
        slug = existing.name
        fpath = existing.path
    else:
        slug = _sanitize_slug(req.name or req.title)
        fpath = _safe_child_path(blocks_dir, f"{slug}.md")

    _write_block_markdown(
        fpath,
        name=slug,
        title=req.title.strip(),
        enabled=req.enabled,
        priority=req.priority,
        content=req.content,
    )
    return await list_blocks(request)


@app.patch("/api/blocks/{name}/toggle")
async def toggle_block(name: str, req: BlockToggleReq, request: Request):
    mgr = _load_block_manager(request)
    target = next((b for b in mgr.list_blocks() if b.name == name), None)
    if not target or not target.path:
        raise HTTPException(status_code=404, detail=f"未找到积木块: {name}")
    _write_block_markdown(
        target.path,
        name=target.name,
        title=target.title,
        enabled=req.enabled,
        priority=target.priority,
        content=target.content,
    )
    return await list_blocks(request)


@app.post("/api/blocks/reorder")
async def reorder_blocks(req: BlockReorderReq, request: Request):
    """按给定名称列表重排设定积木块顺序，并按 10, 20, 30... 持久化写回各块 priority。"""
    mgr = _load_block_manager(request)
    existing = mgr.list_blocks()
    by_name = {b.name: b for b in existing}
    ordered: list[Any] = []
    seen: set[str] = set()
    for raw_name in req.order:
        name = str(raw_name).strip()
        if name in by_name and name not in seen:
            ordered.append(by_name[name])
            seen.add(name)
    for b in existing:
        if b.name not in seen:
            ordered.append(b)
            seen.add(b.name)

    for idx, blk in enumerate(ordered, start=1):
        if blk.path:
            _write_block_markdown(
                blk.path,
                name=blk.name,
                title=blk.title,
                enabled=blk.enabled,
                priority=idx * 10,
                content=blk.content,
            )
    return await list_blocks(request)


@app.delete("/api/blocks/{name}")
async def delete_block(name: str, request: Request):
    mgr = _load_block_manager(request)
    target = next((b for b in mgr.list_blocks() if b.name == name), None)
    if not target or not target.path:
        raise HTTPException(status_code=404, detail=f"未找到积木块: {name}")
    target.path.unlink(missing_ok=True)
    return await list_blocks(request)


def _json_to_readable_markdown(obj: Any, level: int = 2) -> str:
    """将旧版 global_prompts/*.json 转为清爽易读的 Markdown 设定块。"""
    if isinstance(obj, dict):
        parts: list[str] = []
        heading = "#" * min(level, 4)
        for k, v in obj.items():
            if isinstance(v, (dict, list)):
                parts.append(f"{heading} {k}\n{_json_to_readable_markdown(v, level + 1)}")
            else:
                parts.append(f"- **{k}**：{v}")
        return "\n\n".join(parts)
    if isinstance(obj, list):
        return "\n".join(
            f"- {item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)}"
            for item in obj
        )
    return str(obj)


@app.post("/api/blocks/import")
async def import_blocks(req: BlockImportReq, request: Request):
    """批量导入本地 .md / .txt / .json 文件为设定积木块（默认不启用，方便按需勾选）。"""
    blocks_dir, _, _ = _get_tenant_dirs(request)
    imported: list[str] = []
    for item in req.files:
        raw_name = os.path.basename(item.filename)
        stem = Path(raw_name).stem or "imported"
        ext = Path(raw_name).suffix.lower()
        body = (item.content or "").strip()
        if not body:
            continue

        if ext == ".json":
            try:
                parsed = json.loads(body)
            except json.JSONDecodeError:
                parsed = None

            if isinstance(parsed, dict) and req.split_json_keys:
                for sub_k, sub_v in parsed.items():
                    title = f"{stem} · {sub_k}"
                    slug = _sanitize_slug(f"imp_{stem}_{sub_k}")
                    fpath = _safe_child_path(blocks_dir, f"{slug}.md")
                    md = _json_to_readable_markdown(sub_v, level=3)
                    _write_block_markdown(
                        fpath, name=slug, title=title, enabled=req.enabled_by_default, priority=200, content=md
                    )
                    imported.append(title)
                continue
            elif parsed is not None:
                body = _json_to_readable_markdown(parsed, level=2)

        slug = _sanitize_slug(f"imp_{stem}")
        fpath = _safe_child_path(blocks_dir, f"{slug}.md")
        _write_block_markdown(
            fpath, name=slug, title=stem, enabled=req.enabled_by_default, priority=200, content=body
        )
        imported.append(stem)

    res = await list_blocks(request)
    res["imported_count"] = len(imported)
    res["imported_titles"] = imported
    return res


# =======================
# 上下文长尾词库 & 随机种子抽签 API
# =======================

@app.get("/api/keyword-banks")
async def get_keyword_banks(request: Request):
    bm = _load_bank_manager(request)
    return {
        "plan": bm.load_bank("plan"),
        "write": bm.load_bank("write"),
        "presets": FOCUS_PRESETS,
    }


@app.post("/api/keyword-banks/generate")
async def generate_keyword_bank(req: KeywordBankGenReq, request: Request):
    mgr = _load_block_manager(request)
    bm = _load_bank_manager(request)
    llm = STATE.make_client_for_request(
        request,
        req.model,
        for_bank=True,
        reasoning_effort=req.reasoning_effort,
        thinking_budget=0,
    )
    try:
        bank = await asyncio.to_thread(
            bm.generate_bank,
            llm,
            stage=req.stage,
            context_prompt=mgr.render_prompt(),
            user_prompt=req.user_prompt,
            plan=req.plan,
            focus_preset=req.focus_preset,
            custom_instruction=req.custom_instruction,
            target_count=req.target_count,
        )
    except Exception as e:
        STATE.record_client_metrics(llm)
        raise HTTPException(status_code=500, detail=f"长尾词库生成失败: {e}")

    metrics = STATE.record_client_metrics(llm)
    return {
        "bank": bank,
        "metrics": metrics,
        "session_metrics": _get_session_metrics_for_request(request),
    }


@app.post("/api/keyword-banks/save")
async def save_keyword_bank(req: KeywordBankSaveReq, request: Request):
    bm = _load_bank_manager(request)
    bank = bm.save_bank(
        req.stage,
        items=req.items,
        focus_preset=req.focus_preset,
        custom_instruction=req.custom_instruction,
    )
    return {"bank": bank}


@app.post("/api/keyword-banks/draw")
async def draw_keyword_bank(req: KeywordBankDrawReq, request: Request):
    bm = _load_bank_manager(request)
    bank = bm.load_bank(req.stage)
    items = bank.get("items") or []
    seed, picked = draw_from_keywords(
        items,
        seed=req.seed,
        count=req.count,
        skip_head=req.skip_head,
    )
    return {
        "stage": req.stage,
        "seed": seed,
        "picked": picked,
        "pool_count": len(items),
    }


# =======================
# 细纲规划 & 流式写作 API
# =======================

@app.post("/api/plan/stream")
async def create_plan_stream(req: PlanReq, request: Request):
    """SSE 流式细纲规划：实时推送造词库 / 思考中（含字数，闭源无数据时不伪造）/ 撰写细纲中 / 精确 Token 统计。"""
    mgr = _load_block_manager(request)
    context_prompt = mgr.render_prompt()
    bm = _load_bank_manager(request)
    # 提前校验额度与构造客户端，避免进入 SSE 后才报 402
    bank_llm_pre = (
        STATE.make_client_for_request(
            request,
            req.bank_model,
            for_bank=True,
            reasoning_effort=req.bank_reasoning_effort,
            thinking_budget=0,
        )
        if (req.plan_seed_enabled and req.plan_seed_mode == "realtime" and not req.seed_keywords)
        else None
    )
    llm = STATE.make_client_for_request(
        request,
        req.model,
        for_tool=True,
        reasoning_effort=req.reasoning_effort,
        thinking_budget=req.thinking_budget,
    )

    async def event_generator():
        t0 = time.perf_counter()
        used_seed: int | None = req.seed_number
        used_keywords: list[str] = list(req.seed_keywords)
        generated_bank: dict[str, Any] | None = None

        try:
            # 阶段 1：细纲长尾词库（若启用）
            if req.plan_seed_enabled:
                if req.plan_seed_mode == "realtime" and not used_keywords and bank_llm_pre is not None:
                    yield _sse_event(
                        "stage",
                        {"phase": "bank_generating", "model": bank_llm_pre.model},
                    )
                    bank_task = asyncio.create_task(
                        asyncio.to_thread(
                            bm.generate_bank,
                            bank_llm_pre,
                            stage="plan",
                            context_prompt=context_prompt,
                            user_prompt=req.user_prompt,
                            focus_preset=req.plan_focus_preset,
                            custom_instruction=req.plan_custom_instruction,
                            target_count=req.plan_target_count,
                        )
                    )
                    while not bank_task.done():
                        done_set, _ = await asyncio.wait({bank_task}, timeout=6.0)
                        if not done_set:
                            if await request.is_disconnected():
                                return
                            yield _SSE_HEARTBEAT
                    generated_bank = bank_task.result()
                    STATE.record_client_metrics(bank_llm_pre)
                    used_seed, used_keywords = draw_from_keywords(
                        generated_bank.get("items") or [],
                        seed=req.seed_number,
                        count=req.plan_draw_count,
                        skip_head=req.plan_skip_head,
                    )
                    yield _sse_event(
                        "bank_done",
                        {
                            "used_seed": used_seed,
                            "used_keywords": used_keywords,
                            "bank_count": len(generated_bank.get("items") or []),
                        },
                    )
                elif not used_keywords:
                    existing = bm.load_bank("plan")
                    if existing.get("items"):
                        used_seed, used_keywords = draw_from_keywords(
                            existing["items"],
                            seed=req.seed_number,
                            count=req.plan_draw_count,
                            skip_head=req.plan_skip_head,
                        )

            if await request.is_disconnected():
                return

            # 阶段 2：流式细纲规划（Tool Calling + stream=True）
            planner = OutlinePlanner(llm)
            messages = planner.build_messages(
                req.user_prompt,
                context_prompt=context_prompt,
                segment_count=req.segment_count,
                total_words=req.total_words,
                seed_keywords=used_keywords,
                seed_number=used_seed,
            )

            parsed_plan: OutlinePlan | None = None
            raw_args_str = ""
            if not llm.stream_enabled:
                # 非流式模式：直接调用 OutlinePlanner.plan 整包返回（仍每 6s 发送 SSE 心跳保活）
                yield _sse_event("stage", {"phase": "planning_nonstream", "model": llm.model})
                plan_task = asyncio.create_task(
                    asyncio.to_thread(
                        planner.plan,
                        req.user_prompt,
                        context_prompt=context_prompt,
                        segment_count=req.segment_count,
                        total_words=req.total_words,
                        seed_keywords=used_keywords,
                        seed_number=used_seed,
                    )
                )
                while not plan_task.done():
                    done_set, _ = await asyncio.wait({plan_task}, timeout=6.0)
                    if not done_set:
                        if await request.is_disconnected():
                            return
                        yield _SSE_HEARTBEAT
                parsed_plan = plan_task.result()
                last_rec = llm.records[-1] if llm.records else None
                usage_exact = bool(last_rec and not last_rec.usage_estimated)
                prompt_tok = last_rec.prompt_tokens if usage_exact and last_rec else None
                comp_tok = last_rec.completion_tokens if usage_exact and last_rec else None
                cached_tok = last_rec.cached_tokens if usage_exact and last_rec else None
            else:
                yield _sse_event("stage", {"phase": "planning", "model": llm.model})

                est_prompt = estimate_tokens(json.dumps(messages, ensure_ascii=False))
                plan_t0 = time.perf_counter()
                req_kwargs: dict[str, Any] = {
                    "model": llm.model,
                    "messages": messages,
                    "tools": [SUBMIT_OUTLINE_TOOL],
                    "tool_choice": {"type": "function", "function": {"name": "submit_outline_plan"}},
                    "temperature": 0.3,
                    "max_tokens": 4096,
                    "stream": True,
                    "stream_options": {"include_usage": True},
                }
                llm.apply_thinking_params(req_kwargs)

                thinking_chars = 0
                last_think_emit = 0.0
                last_write_emit = 0.0
                content_chunks: list[str] = []
                tool_args_by_idx: dict[int, list[str]] = {}
                tool_name_by_idx: dict[int, str] = {}
                usage = None
                stream_failed = False

                try:
                    open_task = asyncio.create_task(asyncio.to_thread(llm.create_stream_with_fallback, req_kwargs))
                    while not open_task.done():
                        done_set, _ = await asyncio.wait({open_task}, timeout=6.0)
                        if not done_set:
                            if await request.is_disconnected():
                                return
                            yield _SSE_HEARTBEAT
                    stream = open_task.result()
                    async for ev in _iter_sync_stream_async(stream, heartbeat_sec=6.0):
                        if await request.is_disconnected():
                            return
                        if ev is _STREAM_HEARTBEAT_SENTINEL:
                            yield _SSE_HEARTBEAT
                            continue
                        if getattr(ev, "usage", None) is not None:
                            usage = ev.usage
                        choices = getattr(ev, "choices", None)
                        if not choices:
                            continue
                        delta = getattr(choices[0], "delta", None)
                        if delta is None:
                            continue

                        reasoning_delta = getattr(delta, "reasoning_content", None)
                        if reasoning_delta:
                            thinking_chars += len(reasoning_delta)
                            now = time.perf_counter()
                            if last_think_emit == 0.0 or (now - last_think_emit) >= 0.35:
                                last_think_emit = now
                                yield _sse_event(
                                    "thinking",
                                    {"thinking_chars": thinking_chars},
                                )

                        tcs = getattr(delta, "tool_calls", None) or []
                        wrote_any = False
                        for tc in tcs:
                            idx = getattr(tc, "index", 0) or 0
                            fn = getattr(tc, "function", None)
                            if fn is not None:
                                fn_name = getattr(fn, "name", None)
                                if fn_name:
                                    tool_name_by_idx[idx] = fn_name
                                fn_args = getattr(fn, "arguments", None)
                                if fn_args:
                                    tool_args_by_idx.setdefault(idx, []).append(fn_args)
                                    wrote_any = True

                        text_delta = getattr(delta, "content", None)
                        if text_delta:
                            content_chunks.append(text_delta)
                            wrote_any = True

                        if wrote_any:
                            now = time.perf_counter()
                            if last_write_emit == 0.0 or (now - last_write_emit) >= 0.25:
                                last_write_emit = now
                                joined_args = "".join(tool_args_by_idx.get(0, [])) or "".join(content_chunks)
                                segs_seen = len(re.findall(r'"title"\s*:', joined_args))
                                yield _sse_event(
                                    "writing",
                                    {
                                        "output_chars": len(joined_args),
                                        "segments_seen": segs_seen,
                                    },
                                )
                except Exception:
                    stream_failed = True

                # 解析流式收集到的工具参数
                if not stream_failed:
                    target_idx = 0
                    for idx, nm in tool_name_by_idx.items():
                        if nm == "submit_outline_plan":
                            target_idx = idx
                            break
                    raw_args_str = "".join(tool_args_by_idx.get(target_idx, [])).strip()
                    if not raw_args_str and tool_args_by_idx:
                        first_k = sorted(tool_args_by_idx.keys())[0]
                        raw_args_str = "".join(tool_args_by_idx[first_k]).strip()
                    if raw_args_str:
                        try:
                            parsed_args = json.loads(raw_args_str)
                            if isinstance(parsed_args, dict):
                                parsed_plan = planner.parse_plan_arguments(parsed_args)
                        except Exception:
                            parsed_plan = None
                    if parsed_plan is None and content_chunks:
                        raw_txt = "".join(content_chunks).strip()
                        m = re.search(r"\{[\s\S]*\}", raw_txt)
                        if m:
                            try:
                                parsed_args = json.loads(m.group(0))
                                if isinstance(parsed_args, dict) and parsed_args.get("segments"):
                                    parsed_plan = planner.parse_plan_arguments(parsed_args)
                            except Exception:
                                parsed_plan = None

                if parsed_plan is not None:
                    rec = llm._record_call(
                        stage="planning",
                        mode="stream_tool_call",
                        elapsed_sec=time.perf_counter() - plan_t0,
                        est_prompt=est_prompt,
                        est_completion=estimate_tokens(raw_args_str or "".join(content_chunks)),
                        usage=usage,
                        tool_calls_count=1,
                    )
                    usage_exact = not rec.usage_estimated
                    prompt_tok = rec.prompt_tokens if usage_exact else None
                    comp_tok = rec.completion_tokens if usage_exact else None
                    cached_tok = rec.cached_tokens if usage_exact else None
                else:
                    # 兜底：若该中转/模型流式 tool_calls 不完整，透明回退到非流式 OutlinePlanner.plan
                    yield _sse_event("stage", {"phase": "planning_retry", "model": llm.model})
                    parsed_plan = await asyncio.to_thread(
                        planner.plan,
                        req.user_prompt,
                        context_prompt=context_prompt,
                        segment_count=req.segment_count,
                        total_words=req.total_words,
                        seed_keywords=used_keywords,
                        seed_number=used_seed,
                    )
                    last_rec = llm.records[-1] if llm.records else None
                    usage_exact = bool(last_rec and not last_rec.usage_estimated)
                    prompt_tok = last_rec.prompt_tokens if usage_exact and last_rec else None
                    comp_tok = last_rec.completion_tokens if usage_exact and last_rec else None
                    cached_tok = last_rec.cached_tokens if usage_exact and last_rec else None

            metrics = STATE.record_client_metrics(llm)
            yield _sse_event(
                "done",
                {
                    "plan": parsed_plan.model_dump(),
                    "bank": generated_bank,
                    "used_seed": used_seed,
                    "used_keywords": used_keywords,
                    "elapsed_sec": round(time.perf_counter() - t0, 2),
                    "usage_exact": usage_exact,
                    "prompt_tokens": prompt_tok,
                    "completion_tokens": comp_tok,
                    "cached_tokens": cached_tok,
                    "metrics": metrics,
                    "session_metrics": _get_session_metrics_for_request(request),
                },
            )
        except Exception as e:
            STATE.record_client_metrics(llm)
            yield _sse_event("error", {"message": f"细纲规划失败: {e}"})

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


@app.post("/api/plan")
async def create_plan(req: PlanReq, request: Request):
    mgr = _load_block_manager(request)
    context_prompt = mgr.render_prompt()
    used_seed: int | None = req.seed_number
    used_keywords: list[str] = list(req.seed_keywords)
    generated_bank: dict[str, Any] | None = None

    # 若开启细纲抽签且为实时模式（或静态模式但未传预抽词），先以同等上下文造词库 → 随机采样
    if req.plan_seed_enabled:
        bm = _load_bank_manager(request)
        if req.plan_seed_mode == "realtime" and not used_keywords:
            bank_llm = STATE.make_client_for_request(
                request,
                req.bank_model,
                for_bank=True,
                reasoning_effort=req.bank_reasoning_effort,
                thinking_budget=0,
            )
            try:
                generated_bank = await asyncio.to_thread(
                    bm.generate_bank,
                    bank_llm,
                    stage="plan",
                    context_prompt=context_prompt,
                    user_prompt=req.user_prompt,
                    focus_preset=req.plan_focus_preset,
                    custom_instruction=req.plan_custom_instruction,
                    target_count=req.plan_target_count,
                )
                STATE.record_client_metrics(bank_llm)
                used_seed, used_keywords = draw_from_keywords(
                    generated_bank.get("items") or [],
                    seed=req.seed_number,
                    count=req.plan_draw_count,
                    skip_head=req.plan_skip_head,
                )
            except Exception as e:
                STATE.record_client_metrics(bank_llm)
                raise HTTPException(status_code=500, detail=f"细纲实时词库生成失败: {e}")
        elif not used_keywords:
            existing = bm.load_bank("plan")
            if existing.get("items"):
                used_seed, used_keywords = draw_from_keywords(
                    existing["items"],
                    seed=req.seed_number,
                    count=req.plan_draw_count,
                    skip_head=req.plan_skip_head,
                )

    llm = STATE.make_client_for_request(
        request,
        req.model,
        for_tool=True,
        reasoning_effort=req.reasoning_effort,
        thinking_budget=req.thinking_budget,
    )
    planner = OutlinePlanner(llm)
    try:
        plan = await asyncio.to_thread(
            planner.plan,
            req.user_prompt,
            context_prompt=context_prompt,
            segment_count=req.segment_count,
            total_words=req.total_words,
            seed_keywords=used_keywords,
            seed_number=used_seed,
        )
    except Exception as e:
        STATE.record_client_metrics(llm)
        raise HTTPException(status_code=500, detail=f"细纲规划失败: {e}")

    metrics = STATE.record_client_metrics(llm)
    return {
        "plan": plan.model_dump(),
        "used_seed": used_seed,
        "used_keywords": used_keywords,
        "bank": generated_bank,
        "metrics": metrics,
        "session_metrics": _get_session_metrics_for_request(request),
    }


_SSE_HEARTBEAT = ": ping\n\n"
_STREAM_HEARTBEAT_SENTINEL = object()


def _sse_event(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def _iter_sync_stream_async(sync_stream: Any, *, heartbeat_sec: float = 6.0):
    """在独立后台线程消费同步 OpenAI 流并推入 asyncio.Queue，每 heartbeat_sec 秒产出保活心跳防手机/代理断连。"""
    import threading

    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
    stop_flag = threading.Event()

    def _pump() -> None:
        try:
            for item in sync_stream:
                if stop_flag.is_set():
                    break
                loop.call_soon_threadsafe(queue.put_nowait, ("item", item))
        except Exception as exc:
            loop.call_soon_threadsafe(queue.put_nowait, ("error", exc))
        finally:
            try:
                close_fn = getattr(sync_stream, "close", None)
                if callable(close_fn):
                    close_fn()
            except Exception:
                pass
            loop.call_soon_threadsafe(queue.put_nowait, ("done", None))

    t = threading.Thread(target=_pump, daemon=True)
    t.start()
    try:
        while True:
            try:
                kind, payload = await asyncio.wait_for(queue.get(), timeout=heartbeat_sec)
            except asyncio.TimeoutError:
                yield _STREAM_HEARTBEAT_SENTINEL
                continue
            if kind == "item":
                yield payload
            elif kind == "error":
                raise payload
            else:
                break
    finally:
        stop_flag.set()


@app.post("/api/write/stream")
async def write_stream(req: WriteStreamReq, request: Request):
    mgr = _load_block_manager(request)
    context_prompt = mgr.render_prompt()
    tenant_id = getattr(request.state, "tenant_id", DEFAULT_TENANT_ID)
    is_admin = bool(getattr(request.state, "is_admin", tenant_id == DEFAULT_TENANT_ID))
    if is_admin or not tenant_id or tenant_id == DEFAULT_TENANT_ID:
        eff_tail_chars = STATE.tail_context_chars
        eff_temp = req.writer_temperature if req.writer_temperature is not None else STATE.writer_temperature
    else:
        tcfg = _load_tenant_api_config(tenant_id)
        eff_tail_chars = tcfg["tail_context_chars"]
        eff_temp = req.writer_temperature if req.writer_temperature is not None else tcfg["writer_temperature"]
    llm = STATE.make_client_for_request(
        request,
        req.model,
        for_tool=False,
        reasoning_effort=req.reasoning_effort,
        thinking_budget=req.thinking_budget,
    )
    linter_cfg = LinterConfig(custom_banned_words=[w.strip() for w in req.custom_banned_words if w.strip()])
    pipe = NovelPipeline(
        llm,
        mgr,
        PipelineConfig(
            tail_context_chars=eff_tail_chars,
            writer_temperature=eff_temp,
            linter_config=linter_cfg,
        ),
    )

    plan = req.plan
    if req.segment_index is not None:
        target_segments = [s for s in plan.segments if s.index == req.segment_index]
        if not target_segments:
            raise HTTPException(status_code=404, detail=f"未找到细纲段 #{req.segment_index}")
    elif req.start_from_segment is not None:
        target_segments = [s for s in plan.segments if s.index >= req.start_from_segment]
        if not target_segments:
            raise HTTPException(status_code=404, detail=f"未找到起始细纲段 #{req.start_from_segment}")
    else:
        target_segments = list(plan.segments)

    async def event_generator():
        t0 = time.perf_counter()
        prev_written_parts: list[str] = []
        prior_turns: list[dict[str, str]] = []

        # 单段重写时，按前序段重建与连写一致的多轮 user/assistant 对话前缀，最大限度命中 KV Cache
        if req.prior_segments:
            seg_by_idx = {s.index: s for s in plan.segments}
            sorted_priors = sorted(req.prior_segments, key=lambda x: int(x.get("index", 0)))
            for p_item in sorted_priors:
                p_idx = int(p_item.get("index", 0))
                p_txt = str(p_item.get("text", "")).strip()
                if not p_txt:
                    continue
                prev_written_parts.append(p_txt)
                p_seg = seg_by_idx.get(p_idx)
                if p_seg is not None:
                    prior_turns.append(
                        {
                            "role": "user",
                            "content": pipe.build_segment_turn_prompt(
                                plan=plan,
                                segment=p_seg,
                                is_continuation=bool(prior_turns),
                            ),
                        }
                    )
                    prior_turns.append({"role": "assistant", "content": p_txt})
        elif (req.prev_tail_override or "").strip():
            raw_prev = req.prev_tail_override.strip()
            prev_written_parts.append(raw_prev)
            prior_turns = [
                {"role": "user", "content": "请输出本章前面段落的完整正文："},
                {"role": "assistant", "content": raw_prev},
            ]

        all_segments_out: list[dict[str, Any]] = []
        bm = _load_bank_manager(request)
        static_bank_items = (bm.load_bank("write").get("items") or []) if (req.write_seed_enabled and req.write_seed_mode == "static") else []
        base_seed = req.seed_number
        latest_realtime_bank: dict[str, Any] | None = None

        try:
            for pos, seg in enumerate(target_segments):
                if await request.is_disconnected():
                    break

                current_prev_text = "\n\n".join(prev_written_parts)
                seg_seed_num: int | None = None
                seg_seed_kws: list[str] = []
                seg_bank_count = 0

                if req.write_seed_enabled:
                    if req.write_seed_mode == "realtime":
                        # 真实流水线：每段开写前，先用同等最新上下文（含前几段刚写完的正文！）造专属词库 → 再由随机采样器抽签
                        bank_llm = STATE.make_client_for_request(
                            request,
                            req.bank_model,
                            for_bank=True,
                            reasoning_effort=req.bank_reasoning_effort,
                            thinking_budget=0,
                        )
                        yield _sse_event(
                            "bank_generating",
                            {
                                "segment_index": seg.index,
                                "segment_title": seg.title,
                                "model": bank_llm.model,
                                "has_prev_text": bool(current_prev_text),
                            },
                        )
                        try:
                            bank_task = asyncio.create_task(
                                asyncio.to_thread(
                                    bm.generate_bank,
                                    bank_llm,
                                    stage="write",
                                    context_prompt=context_prompt,
                                    user_prompt=req.user_prompt,
                                    plan=plan,
                                    segment=seg,
                                    prev_text=current_prev_text,
                                    tail_context_chars=eff_tail_chars,
                                    focus_preset=req.write_focus_preset,
                                    custom_instruction=req.write_custom_instruction,
                                    target_count=req.write_target_count,
                                )
                            )
                            while not bank_task.done():
                                done_set, _ = await asyncio.wait({bank_task}, timeout=6.0)
                                if not done_set:
                                    if await request.is_disconnected():
                                        break
                                    yield _SSE_HEARTBEAT
                            if await request.is_disconnected() and not bank_task.done():
                                break
                            latest_realtime_bank = bank_task.result()
                        finally:
                            STATE.record_client_metrics(bank_llm)
                        bank_items = latest_realtime_bank.get("items") or []
                        seg_bank_count = len(bank_items)
                        derived = (base_seed + seg.index - 1) if base_seed is not None else None
                        seg_seed_num, seg_seed_kws = draw_from_keywords(
                            bank_items,
                            seed=derived,
                            count=req.write_draw_count,
                            skip_head=req.write_skip_head,
                        )
                    else:
                        # 静态复用模式：0 额外耗时直接从预生成词库抽签
                        seg_bank_count = len(static_bank_items)
                        if pos == 0 and req.seed_keywords:
                            seg_seed_num = base_seed
                            seg_seed_kws = list(req.seed_keywords)
                        elif static_bank_items:
                            derived = (base_seed + seg.index - 1) if base_seed is not None else None
                            seg_seed_num, seg_seed_kws = draw_from_keywords(
                                static_bank_items,
                                seed=derived,
                                count=req.write_draw_count,
                                skip_head=req.write_skip_head,
                            )

                yield _sse_event(
                    "stage",
                    {
                        "stage": f"writing_segment_{seg.index}",
                        "segment_index": seg.index,
                        "segment_title": seg.title,
                        "total_segments": len(target_segments),
                        "seed_number": seg_seed_num,
                        "seed_keywords": seg_seed_kws,
                        "bank_count": seg_bank_count,
                        "bank_mode": req.write_seed_mode if req.write_seed_enabled else "off",
                    },
                )

                messages = pipe.build_writer_messages_multiturn(
                    context_prompt=context_prompt,
                    plan=plan,
                    segment=seg,
                    prior_turns=prior_turns,
                    seed_keywords=seg_seed_kws,
                    seed_number=seg_seed_num,
                )

                # 使用同步 OpenAI 流式迭代器逐块推送，同时响应前端断开中止
                est_prompt = estimate_tokens(json.dumps(messages, ensure_ascii=False))
                seg_t0 = time.perf_counter()
                req_kwargs: dict[str, Any] = {
                    "model": llm.model,
                    "messages": messages,
                    "temperature": pipe.config.writer_temperature,
                    "max_tokens": pipe.config.writer_max_tokens,
                    "stream": True,
                    "stream_options": {"include_usage": True},
                }
                llm.apply_thinking_params(req_kwargs)
                open_task = asyncio.create_task(asyncio.to_thread(llm.create_stream_with_fallback, req_kwargs))
                while not open_task.done():
                    done_set, _ = await asyncio.wait({open_task}, timeout=6.0)
                    if not done_set:
                        if await request.is_disconnected():
                            break
                        yield _SSE_HEARTBEAT
                if await request.is_disconnected() and not open_task.done():
                    break
                stream = open_task.result()

                chunks: list[str] = []
                thinking_chars = 0
                last_think_emit = 0.0
                usage = None
                aborted = False
                async for ev in _iter_sync_stream_async(stream, heartbeat_sec=6.0):
                    if await request.is_disconnected():
                        aborted = True
                        break
                    if ev is _STREAM_HEARTBEAT_SENTINEL:
                        yield _SSE_HEARTBEAT
                        continue
                    if getattr(ev, "usage", None) is not None:
                        usage = ev.usage
                    choices = getattr(ev, "choices", None)
                    if not choices:
                        continue
                    delta = getattr(choices[0], "delta", None)
                    reasoning_delta = getattr(delta, "reasoning_content", None) if delta is not None else None
                    if reasoning_delta and not chunks:
                        thinking_chars += len(reasoning_delta)
                        now = time.perf_counter()
                        if last_think_emit == 0.0 or (now - last_think_emit) >= 0.4:
                            last_think_emit = now
                            yield _sse_event(
                                "thinking",
                                {
                                    "segment_index": seg.index,
                                    "segment_title": seg.title,
                                    "thinking_chars": thinking_chars,
                                },
                            )
                    content = getattr(delta, "content", None) if delta is not None else None
                    if content:
                        chunks.append(content)
                        yield _sse_event("chunk", {"segment_index": seg.index, "content": content})

                raw_seg = "".join(chunks)
                cleaned_seg = "\n\n".join(split_paragraphs(raw_seg))
                rec = llm._record_call(
                    stage="writing",
                    mode="stream_text",
                    elapsed_sec=time.perf_counter() - seg_t0,
                    est_prompt=est_prompt,
                    est_completion=estimate_tokens(raw_seg),
                    usage=usage,
                )

                seg_info = {
                    "index": seg.index,
                    "title": seg.title,
                    "actual_chars": count_prose_chars(cleaned_seg),
                    "text": cleaned_seg,
                    "seed_number": seg_seed_num,
                    "seed_keywords": seg_seed_kws,
                    "prompt_tokens": rec.prompt_tokens,
                    "cached_tokens": rec.cached_tokens,
                }
                all_segments_out.append(seg_info)
                if cleaned_seg:
                    prev_written_parts.append(cleaned_seg)
                    prior_turns.append({"role": "user", "content": messages[-1]["content"]})
                    prior_turns.append({"role": "assistant", "content": cleaned_seg})
                yield _sse_event("segment_done", seg_info)

                if aborted:
                    break

            full_text = "\n\n".join(s["text"] for s in all_segments_out if s["text"])
            lint_report = ProseLinter(linter_cfg).lint(full_text)
            metrics = STATE.record_client_metrics(llm)

            yield _sse_event(
                "done",
                {
                    "text": full_text,
                    "segments": all_segments_out,
                    "char_count": count_prose_chars(full_text),
                    "elapsed_sec": round(time.perf_counter() - t0, 2),
                    "lint_report": lint_report.to_dict(),
                    "latest_bank": latest_realtime_bank,
                    "metrics": metrics,
                    "session_metrics": _get_session_metrics_for_request(request),
                },
            )
        except Exception as e:
            STATE.record_client_metrics(llm)
            yield _sse_event("error", {"message": str(e)})

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


# =======================
# 后台托管写作任务（手机锁屏/切后台/断网完全不中断，自动落盘 + 随时重连查看）
# =======================

_WRITE_JOBS: dict[str, dict[str, Any]] = {}
_WRITE_JOBS_LOCK = threading.Lock()


def _prune_old_write_jobs() -> None:
    """保留最近 20 条已完成任务，防止长时间运行内存无限增长。"""
    if len(_WRITE_JOBS) <= 24:
        return
    finished = [
        (j["updated_ts"], jid)
        for jid, j in _WRITE_JOBS.items()
        if j.get("status") != "running"
    ]
    finished.sort()
    for _, jid in finished[:-16]:
        _WRITE_JOBS.pop(jid, None)


def _persist_job_chapter(job: dict[str, Any]) -> None:
    """将后台托管任务当前已写出的段落直接落盘到租户章节目录。"""
    try:
        chapters_dir: Path = job["chapters_dir"]
        chapters_dir.mkdir(parents=True, exist_ok=True)
        cid = job["chapter_id"]
        fpath = _safe_child_path(chapters_dir, f"{cid}.json")
        full_text = job.get("full_text") or ""
        plan_dict = job.get("plan")
        title = (job.get("title") or (plan_dict or {}).get("chapter_title") or "未命名章节").strip() or "未命名章节"
        payload = {
            "chapter_id": cid,
            "title": title,
            "user_prompt": job.get("user_prompt") or "",
            "plan": plan_dict,
            "text": full_text,
            "banned_words": job.get("banned_words") or [],
            "char_count": count_prose_chars(full_text),
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        fpath.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def _serialize_write_job(job: dict[str, Any], request: Request | None = None) -> dict[str, Any]:
    with _WRITE_JOBS_LOCK:
        snap = {
            "job_id": job["job_id"],
            "chapter_id": job["chapter_id"],
            "title": job["title"],
            "status": job["status"],
            "status_text": job["status_text"],
            "current_segment_index": job["current_segment_index"],
            "current_segment_title": job["current_segment_title"],
            "failed_segment_index": job.get("failed_segment_index"),
            "completed_segments": list(job.get("completed_segments") or []),
            "total_segments": job["total_segments"],
            "full_text": job["full_text"],
            "char_count": count_prose_chars(job["full_text"]),
            "segment_texts": dict(job["segment_texts"]),
            "segment_seeds": dict(job["segment_seeds"]),
            "segment_surgery": dict(job.get("segment_surgery") or {}),
            "active_banner": dict(job["active_banner"]) if job.get("active_banner") else None,
            "plan": job["plan"],
            "elapsed_sec": round(
                (job["finished_ts"] or time.perf_counter()) - job["started_ts"], 2
            ),
            "lint_report": job.get("lint_report"),
            "latest_bank": job.get("latest_bank"),
            "metrics": job.get("metrics"),
            "error": job.get("error"),
        }
    if request is not None:
        snap["session_metrics"] = _get_session_metrics_for_request(request)
    return snap


def _run_write_job_worker(
    job: dict[str, Any],
    *,
    req: WriteJobStartReq,
    llm: LLMClient,
    pipe: NovelPipeline,
    bm: KeywordBankManager,
    context_prompt: str,
    eff_tail_chars: int,
    bank_llm_factory: Any,
    linter_cfg: LinterConfig,
    surgery_llm_factory: Any = None,
    enabled_blocks: list[Any] | None = None,
) -> None:
    """在独立后台线程运行完整逐段写作，不依赖任何前端连接；仅响应显式 cancel_event。"""
    plan = req.plan
    if req.segment_index is not None:
        target_segments = [s for s in plan.segments if s.index == req.segment_index]
    elif req.start_from_segment is not None:
        target_segments = [s for s in plan.segments if s.index >= req.start_from_segment]
    else:
        target_segments = list(plan.segments)

    cancel_ev: threading.Event = job["cancel_event"]

    def _rebuild_full_text(seg_map: dict[int, str]) -> str:
        ordered = [
            (seg_map.get(s.index) or "").strip()
            for s in plan.segments
        ]
        return "\n\n".join(x for x in ordered if x)

    prev_written_parts: list[str] = []
    prior_turns: list[dict[str, str]] = []

    if req.prior_segments:
        seg_by_idx = {s.index: s for s in plan.segments}
        sorted_priors = sorted(req.prior_segments, key=lambda x: int(x.get("index", 0)))
        for p_item in sorted_priors:
            p_idx = int(p_item.get("index", 0))
            p_txt = str(p_item.get("text", "")).strip()
            if not p_txt:
                continue
            prev_written_parts.append(p_txt)
            p_seg = seg_by_idx.get(p_idx)
            if p_seg is not None:
                prior_turns.append(
                    {
                        "role": "user",
                        "content": pipe.build_segment_turn_prompt(
                            plan=plan,
                            segment=p_seg,
                            is_continuation=bool(prior_turns),
                        ),
                    }
                )
                prior_turns.append({"role": "assistant", "content": p_txt})
    elif (req.prev_tail_override or "").strip():
        raw_prev = req.prev_tail_override.strip()
        prev_written_parts.append(raw_prev)
        prior_turns = [
            {"role": "user", "content": "请输出本章前面段落的完整正文："},
            {"role": "assistant", "content": raw_prev},
        ]

    static_bank_items = (
        (bm.load_bank("write").get("items") or [])
        if (req.write_seed_enabled and req.write_seed_mode == "static")
        else []
    )
    base_seed = req.seed_number
    latest_realtime_bank: dict[str, Any] | None = None

    try:
        for pos, seg in enumerate(target_segments):
            if cancel_ev.is_set():
                break

            current_prev_text = "\n\n".join(prev_written_parts)
            seg_seed_num: int | None = None
            seg_seed_kws: list[str] = []
            seg_bank_count = 0

            with _WRITE_JOBS_LOCK:
                if cancel_ev.is_set():
                    break
                job["current_segment_index"] = seg.index
                job["current_segment_title"] = seg.title
                job["updated_ts"] = time.perf_counter()

            if req.write_seed_enabled:
                if req.write_seed_mode == "realtime":
                    bank_llm = bank_llm_factory()
                    with _WRITE_JOBS_LOCK:
                        if cancel_ev.is_set():
                            break
                        job["status_text"] = (
                            f"第 {seg.index} 段 · "
                            + ("结合前文现造词库..." if current_prev_text else "现造本段词库...")
                        )
                        job["active_banner"] = {
                            "type": "generating",
                            "segment_index": seg.index,
                            "segment_title": seg.title,
                            "model": bank_llm.model,
                            "has_prev_text": bool(current_prev_text),
                        }
                        job["updated_ts"] = time.perf_counter()
                    try:
                        latest_realtime_bank = bm.generate_bank(
                            bank_llm,
                            stage="write",
                            context_prompt=context_prompt,
                            user_prompt=req.user_prompt,
                            plan=plan,
                            segment=seg,
                            prev_text=current_prev_text,
                            tail_context_chars=eff_tail_chars,
                            focus_preset=req.write_focus_preset,
                            custom_instruction=req.write_custom_instruction,
                            target_count=req.write_target_count,
                        )
                    finally:
                        STATE.record_client_metrics(bank_llm)
                    if cancel_ev.is_set():
                        break
                    bank_items = latest_realtime_bank.get("items") or []
                    seg_bank_count = len(bank_items)
                    derived = (base_seed + seg.index - 1) if base_seed is not None else None
                    seg_seed_num, seg_seed_kws = draw_from_keywords(
                        bank_items,
                        seed=derived,
                        count=req.write_draw_count,
                        skip_head=req.write_skip_head,
                    )
                else:
                    seg_bank_count = len(static_bank_items)
                    if pos == 0 and req.seed_keywords:
                        seg_seed_num = base_seed
                        seg_seed_kws = list(req.seed_keywords)
                    elif static_bank_items:
                        derived = (base_seed + seg.index - 1) if base_seed is not None else None
                        seg_seed_num, seg_seed_kws = draw_from_keywords(
                            static_bank_items,
                            seed=derived,
                            count=req.write_draw_count,
                            skip_head=req.write_skip_head,
                        )

            if cancel_ev.is_set():
                break

            with _WRITE_JOBS_LOCK:
                if cancel_ev.is_set():
                    break
                job["status_text"] = f"第 {seg.index} 段 · {seg.title}"
                if seg_seed_kws:
                    job["segment_seeds"][seg.index] = {
                        "seed": seg_seed_num,
                        "keywords": seg_seed_kws,
                    }
                    job["active_banner"] = {
                        "type": "drawn",
                        "segment_index": seg.index,
                        "seed_number": seg_seed_num,
                        "seed_keywords": seg_seed_kws,
                        "bank_count": seg_bank_count,
                        "bank_mode": req.write_seed_mode,
                    }
                job["updated_ts"] = time.perf_counter()

            messages = pipe.build_writer_messages_multiturn(
                context_prompt=context_prompt,
                plan=plan,
                segment=seg,
                prior_turns=prior_turns,
                seed_keywords=seg_seed_kws,
                seed_number=seg_seed_num,
            )

            est_prompt = estimate_tokens(json.dumps(messages, ensure_ascii=False))
            seg_t0 = time.perf_counter()
            chunks: list[str] = []
            usage = None

            if not llm.stream_enabled:
                # 非流式整包返回模式：适合流式容易断流或不稳的中转模型
                with _WRITE_JOBS_LOCK:
                    if not cancel_ev.is_set():
                        job["status_text"] = f"第 {seg.index} 段 · 非流式等待整段返回中..."
                        job["updated_ts"] = time.perf_counter()
                req_kwargs_ns: dict[str, Any] = {
                    "model": llm.model,
                    "messages": messages,
                    "temperature": pipe.config.writer_temperature,
                    "max_tokens": pipe.config.writer_max_tokens,
                }
                llm.apply_thinking_params(req_kwargs_ns)
                resp_ns = llm.create_completion_with_fallback(req_kwargs_ns)
                usage = getattr(resp_ns, "usage", None)
                msg_ns = resp_ns.choices[0].message if getattr(resp_ns, "choices", None) else None
                raw_content_ns = (getattr(msg_ns, "content", None) or "") if msg_ns is not None else ""
                if raw_content_ns:
                    chunks.append(raw_content_ns)
            else:
                req_kwargs: dict[str, Any] = {
                    "model": llm.model,
                    "messages": messages,
                    "temperature": pipe.config.writer_temperature,
                    "max_tokens": pipe.config.writer_max_tokens,
                    "stream": True,
                    "stream_options": {"include_usage": True},
                }
                llm.apply_thinking_params(req_kwargs)
                stream = llm.create_stream_with_fallback(req_kwargs)

                # 注册活跃流句柄，点击「停止生成」时可毫秒级强制关闭底层 HTTP 流，立即解除阻塞
                aborted_before_read = False
                with _WRITE_JOBS_LOCK:
                    if cancel_ev.is_set():
                        aborted_before_read = True
                    else:
                        job["active_stream"] = stream
                if aborted_before_read:
                    try:
                        close_fn = getattr(stream, "close", None)
                        if callable(close_fn):
                            close_fn()
                    except Exception:
                        pass
                    break

                thinking_chars = 0
                last_flush = 0.0
                try:
                    for ev in stream:
                        if cancel_ev.is_set():
                            break
                        if getattr(ev, "usage", None) is not None:
                            usage = ev.usage
                        choices = getattr(ev, "choices", None)
                        if not choices:
                            continue
                        delta = getattr(choices[0], "delta", None)
                        if delta is None:
                            continue
                        reasoning_delta = getattr(delta, "reasoning_content", None)
                        if reasoning_delta and not chunks:
                            thinking_chars += len(reasoning_delta)
                            now = time.perf_counter()
                            if now - last_flush >= 0.35:
                                last_flush = now
                                with _WRITE_JOBS_LOCK:
                                    if not cancel_ev.is_set():
                                        job["status_text"] = f"第 {seg.index} 段 · 思考中 ({thinking_chars}字)..."
                                        job["updated_ts"] = now
                        content = getattr(delta, "content", None)
                        if content:
                            chunks.append(content)
                            now = time.perf_counter()
                            if now - last_flush >= 0.25 or len(chunks) == 1:
                                last_flush = now
                                live_seg = "".join(chunks)
                                with _WRITE_JOBS_LOCK:
                                    if not cancel_ev.is_set():
                                        job["status_text"] = f"第 {seg.index} 段 · 后台写作中 ({count_prose_chars(live_seg)}字)..."
                                        job["segment_texts"][seg.index] = live_seg
                                        job["full_text"] = _rebuild_full_text(job["segment_texts"])
                                        job["updated_ts"] = now
                except Exception:
                    # 若是用户点击停止生成主动关闭了底层流，吞掉 StreamClosed 异常并优雅退出
                    if not cancel_ev.is_set():
                        raise
                finally:
                    with _WRITE_JOBS_LOCK:
                        if job.get("active_stream") is stream:
                            job["active_stream"] = None
                    try:
                        close_fn = getattr(stream, "close", None)
                        if callable(close_fn):
                            close_fn()
                    except Exception:
                        pass

            raw_seg = "".join(chunks)
            cleaned_seg = "\n\n".join(split_paragraphs(raw_seg))
            llm._record_call(
                stage="writing",
                mode="stream_text",
                elapsed_sec=time.perf_counter() - seg_t0,
                est_prompt=est_prompt,
                est_completion=estimate_tokens(raw_seg),
                usage=usage,
            )

            if cancel_ev.is_set():
                # 手动停止时保留已流出的片段供阅读，但不把半截段落记入 completed_segments，方便从本段重续
                if cleaned_seg:
                    with _WRITE_JOBS_LOCK:
                        job["segment_texts"][seg.index] = cleaned_seg
                        job["full_text"] = _rebuild_full_text(job["segment_texts"])
                        job["updated_ts"] = time.perf_counter()
                break

            if not cleaned_seg:
                raise RuntimeError(
                    f"第 {seg.index} 段《{seg.title}》模型未返回有效正文（空响应或被上游中断），已安全停止"
                )

            # 段间自动微创手术：只清洗刚写完的本段（不动更早段落），既斩断 AI 腔传染，又 100% 保住前文 KV 缓存！
            seg_linter = ProseLinter(linter_cfg)
            raw_seg_lint = seg_linter.lint(cleaned_seg)
            inter_mode = (req.inter_segment_surgery or "off").strip().lower()
            seg_surg_info: dict[str, Any] = {
                "mode": inter_mode,
                "raw_issues": raw_seg_lint.total_count,
                "after_issues": raw_seg_lint.total_count,
                "edits": 0,
                "semantic_edits": 0,
                "elapsed_sec": 0.0,
            }

            if inter_mode in ("fast", "deep") and surgery_llm_factory is not None and not cancel_ev.is_set():
                if inter_mode == "fast" and raw_seg_lint.total_count == 0:
                    seg_surg_info["skipped_clean"] = True
                else:
                    s_t0 = time.perf_counter()
                    with _WRITE_JOBS_LOCK:
                        if not cancel_ev.is_set():
                            job["segment_texts"][seg.index] = cleaned_seg
                            job["full_text"] = _rebuild_full_text(job["segment_texts"])
                            job["status_text"] = (
                                f"第 {seg.index} 段 · 段间极速洗稿中（{raw_seg_lint.total_count} 项静态问题）..."
                                if inter_mode == "fast"
                                else f"第 {seg.index} 段 · 段间深度 Code Harness 精修中..."
                            )
                            job["updated_ts"] = s_t0
                    s_llm = surgery_llm_factory()
                    try:
                        if inter_mode == "fast":
                            sr = ProseHarness(s_llm, seg_linter, max_rounds=1).run(
                                cleaned_seg, initial_report=raw_seg_lint
                            )
                            applied_cnt = sum(
                                1
                                for r in sr.rounds
                                for o in r.operations
                                if o.applied and o.tool in ("replace_text", "split_paragraph")
                            )
                            if not sr.rolled_back_any and sr.final_text.strip():
                                cleaned_seg = sr.final_text
                                seg_surg_info["after_issues"] = sr.after_report.total_count
                                seg_surg_info["edits"] = applied_cnt
                            else:
                                seg_surg_info["rolled_back"] = True
                        else:
                            # 深度段间 Code Harness：严格只改刚写完的本段，同时把本段细纲+已启用积木+前文末尾只读参考给它
                            seg_plan_dict = {
                                "chapter_title": plan.chapter_title,
                                "total_target_words": seg.target_words,
                                "segments": [seg.model_dump()],
                            }
                            prev_ref = ""
                            if current_prev_text.strip():
                                prev_tail = current_prev_text.strip()[-1200:]
                                prev_ref = (
                                    f"\n\n【前文已定稿末尾参考（只读，请核对本段衣着/道具/状态不重复描且不矛盾）】：\n{prev_tail}"
                                )
                            ch_runner = ProseCodeHarness(s_llm, seg_linter, max_steps=6)
                            sr = ch_runner.run(
                                cleaned_seg,
                                blocks=enabled_blocks or [],
                                plan=seg_plan_dict,
                                user_prompt=(req.user_prompt or "") + prev_ref,
                                chapter_title=f"{plan.chapter_title} · 第{seg.index}段",
                                custom_banned_words=req.custom_banned_words,
                                cancel_event=cancel_ev,
                            )
                            if not sr.rolled_back_any and sr.final_text.strip():
                                cleaned_seg = sr.final_text
                                seg_surg_info["after_issues"] = sr.after_report.total_count
                                seg_surg_info["edits"] = sr.lint_edits_count + sr.semantic_edits_count
                                seg_surg_info["semantic_edits"] = sr.semantic_edits_count
                                seg_surg_info["steps"] = sr.steps_executed
                            else:
                                seg_surg_info["rolled_back"] = True
                    except Exception as s_exc:
                        seg_surg_info["error"] = str(s_exc)[:180]
                    finally:
                        STATE.record_client_metrics(s_llm)
                        seg_surg_info["elapsed_sec"] = round(time.perf_counter() - s_t0, 2)

            if cancel_ev.is_set():
                if cleaned_seg:
                    with _WRITE_JOBS_LOCK:
                        job["segment_texts"][seg.index] = cleaned_seg
                        job["full_text"] = _rebuild_full_text(job["segment_texts"])
                        job["updated_ts"] = time.perf_counter()
                break

            prev_written_parts.append(cleaned_seg)
            prior_turns.append({"role": "user", "content": messages[-1]["content"]})
            prior_turns.append({"role": "assistant", "content": cleaned_seg})
            with _WRITE_JOBS_LOCK:
                job["segment_texts"][seg.index] = cleaned_seg
                job["segment_surgery"][seg.index] = seg_surg_info
                if seg.index not in job["completed_segments"]:
                    job["completed_segments"].append(seg.index)
                job["full_text"] = _rebuild_full_text(job["segment_texts"])
                job["updated_ts"] = time.perf_counter()
            # 每完成一段立即落盘，手机随时回来都能看到完整进度
            _persist_job_chapter(job)

        metrics = STATE.record_client_metrics(llm)
        final_text = job["full_text"]
        lint_report = ProseLinter(linter_cfg).lint(final_text).to_dict() if final_text.strip() else None
        with _WRITE_JOBS_LOCK:
            job["active_stream"] = None
            job["lint_report"] = lint_report
            job["latest_bank"] = latest_realtime_bank
            job["metrics"] = metrics
            if cancel_ev.is_set():
                stop_seg = job.get("failed_segment_index") or job.get("current_segment_index") or 1
                job["status"] = "cancelled"
                job["failed_segment_index"] = stop_seg
                job["status_text"] = f"已手动停止（停在第 {stop_seg} 段）"
                if job.get("finished_ts") is None:
                    job["finished_ts"] = time.perf_counter()
                job["updated_ts"] = time.perf_counter()
            else:
                job["status"] = "done"
                job["failed_segment_index"] = None
                job["status_text"] = "成稿完成"
                job["finished_ts"] = time.perf_counter()
                job["updated_ts"] = job["finished_ts"]
        if final_text.strip():
            _persist_job_chapter(job)
    except Exception as exc:
        metrics = STATE.record_client_metrics(llm)
        with _WRITE_JOBS_LOCK:
            job["active_stream"] = None
            job["metrics"] = metrics
            if cancel_ev.is_set():
                # 取消引发的中断绝不覆盖成 error，保持 cancelled 状态
                stop_seg = job.get("failed_segment_index") or job.get("current_segment_index") or 1
                job["status"] = "cancelled"
                job["failed_segment_index"] = stop_seg
                job["status_text"] = f"已手动停止（停在第 {stop_seg} 段）"
                if job.get("finished_ts") is None:
                    job["finished_ts"] = time.perf_counter()
                job["updated_ts"] = time.perf_counter()
            else:
                job["error"] = str(exc)
                job["status"] = "error"
                job["failed_segment_index"] = job.get("current_segment_index")
                job["status_text"] = f"第 {job.get('current_segment_index')} 段生成中断"
                job["finished_ts"] = time.perf_counter()
                job["updated_ts"] = job["finished_ts"]
        if job.get("full_text", "").strip():
            _persist_job_chapter(job)


@app.post("/api/write/jobs")
async def start_write_job(req: WriteJobStartReq, request: Request):
    """启动电脑后台托管的逐段写作任务：手机锁屏、切微信或断网均不中断，每段自动落盘。"""
    mgr = _load_block_manager(request)
    _, chapters_dir, _ = _get_tenant_dirs(request)
    bm = _load_bank_manager(request)
    context_prompt = mgr.render_prompt()
    tenant_id = getattr(request.state, "tenant_id", DEFAULT_TENANT_ID)
    is_admin = bool(getattr(request.state, "is_admin", tenant_id == DEFAULT_TENANT_ID))

    if is_admin or not tenant_id or tenant_id == DEFAULT_TENANT_ID:
        eff_tail_chars = STATE.tail_context_chars
        eff_temp = req.writer_temperature if req.writer_temperature is not None else STATE.writer_temperature
    else:
        tcfg = _load_tenant_api_config(tenant_id)
        eff_tail_chars = tcfg["tail_context_chars"]
        eff_temp = req.writer_temperature if req.writer_temperature is not None else tcfg["writer_temperature"]

    # 提前校验额度与构造写作客户端（缺 Key 或额度用尽立刻返回 400/402）
    llm = STATE.make_client_for_request(
        request,
        req.model,
        for_tool=False,
        reasoning_effort=req.reasoning_effort,
        thinking_budget=req.thinking_budget,
    )
    if req.write_seed_enabled and req.write_seed_mode == "realtime":
        # 提前校验词库模型额度/Key
        STATE.make_client_for_request(
            request,
            req.bank_model,
            for_bank=True,
            reasoning_effort=req.bank_reasoning_effort,
            thinking_budget=0,
        )

    plan = req.plan
    if req.segment_index is not None:
        target_segments = [s for s in plan.segments if s.index == req.segment_index]
        if not target_segments:
            raise HTTPException(status_code=404, detail=f"未找到细纲段 #{req.segment_index}")
    elif req.start_from_segment is not None:
        target_segments = [s for s in plan.segments if s.index >= req.start_from_segment]
        if not target_segments:
            raise HTTPException(status_code=404, detail=f"未找到起始细纲段 #{req.start_from_segment}")
    else:
        target_segments = list(plan.segments)

    linter_cfg = LinterConfig(custom_banned_words=[w.strip() for w in req.custom_banned_words if w.strip()])
    pipe = NovelPipeline(
        llm,
        mgr,
        PipelineConfig(
            tail_context_chars=eff_tail_chars,
            writer_temperature=eff_temp,
            linter_config=linter_cfg,
        ),
    )

    cid = _sanitize_slug(
        req.chapter_id or f"ch_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:4]}"
    )
    job_id = f"wj_{uuid.uuid4().hex[:10]}"
    title = (req.title or plan.chapter_title or "未命名章节").strip() or "未命名章节"

    # 单段重写或断点续写时，保留前面/未重写段落的已有正文
    init_seg_texts: dict[int, str] = {}
    if req.existing_segment_texts:
        for k, v in req.existing_segment_texts.items():
            try:
                ik = int(k)
            except Exception:
                continue
            txt_v = str(v or "").strip()
            if not txt_v:
                continue
            if req.segment_index is not None and ik != req.segment_index:
                init_seg_texts[ik] = txt_v
            elif req.start_from_segment is not None and ik < req.start_from_segment:
                init_seg_texts[ik] = txt_v

    now = time.perf_counter()
    job: dict[str, Any] = {
        "job_id": job_id,
        "tenant_id": tenant_id,
        "chapter_id": cid,
        "chapters_dir": chapters_dir,
        "title": title,
        "user_prompt": req.user_prompt,
        "banned_words": list(req.custom_banned_words),
        "plan": plan.model_dump(),
        "status": "running",
        "status_text": (
            f"重写第 {req.segment_index} 段..."
            if req.segment_index is not None
            else f"从第 {req.start_from_segment} 段续写..."
            if req.start_from_segment is not None
            else "后台写作已启动..."
        ),
        "current_segment_index": target_segments[0].index,
        "current_segment_title": target_segments[0].title,
        "failed_segment_index": None,
        "completed_segments": sorted(init_seg_texts.keys()),
        "total_segments": len(target_segments),
        "segment_texts": init_seg_texts,
        "segment_seeds": {},
        "segment_surgery": {},
        "active_banner": None,
        "full_text": "\n\n".join(
            (init_seg_texts.get(s.index) or "").strip()
            for s in plan.segments
            if (init_seg_texts.get(s.index) or "").strip()
        ),
        "lint_report": None,
        "latest_bank": None,
        "metrics": None,
        "error": None,
        "started_ts": now,
        "updated_ts": now,
        "finished_ts": None,
        "cancel_event": threading.Event(),
        "active_stream": None,
    }

    # 预先捕获词库客户端工厂（独立于 request 生命周期）
    def _make_bank_llm() -> LLMClient:
        if is_admin or not tenant_id or tenant_id == DEFAULT_TENANT_ID:
            return STATE.make_client(
                req.bank_model,
                for_bank=True,
                reasoning_effort=req.bank_reasoning_effort,
                thinking_budget=0,
            )
        # 子号重新构造隔离客户端（不依赖已结束的 Request 对象）
        class _DummyState:
            pass

        class _DummyReq:
            state = _DummyState()

        _DummyReq.state.tenant_id = tenant_id
        _DummyReq.state.is_admin = False
        return STATE.make_client_for_request(
            _DummyReq(),  # type: ignore[arg-type]
            req.bank_model,
            for_bank=True,
            reasoning_effort=req.bank_reasoning_effort,
            thinking_budget=0,
        )

    def _make_surgery_llm() -> LLMClient:
        if is_admin or not tenant_id or tenant_id == DEFAULT_TENANT_ID:
            return STATE.make_client(
                req.surgery_model,
                for_surgery=True,
                reasoning_effort=req.surgery_reasoning_effort,
                thinking_budget=req.thinking_budget,
            )

        class _DummyStateS:
            pass

        class _DummyReqS:
            state = _DummyStateS()

        _DummyReqS.state.tenant_id = tenant_id
        _DummyReqS.state.is_admin = False
        return STATE.make_client_for_request(
            _DummyReqS(),  # type: ignore[arg-type]
            req.surgery_model,
            for_surgery=True,
            reasoning_effort=req.surgery_reasoning_effort,
            thinking_budget=req.thinking_budget,
        )

    enabled_blocks = mgr.get_enabled_blocks()

    with _WRITE_JOBS_LOCK:
        _WRITE_JOBS[job_id] = job
        _prune_old_write_jobs()

    worker = threading.Thread(
        target=_run_write_job_worker,
        kwargs={
            "job": job,
            "req": req,
            "llm": llm,
            "pipe": pipe,
            "bm": bm,
            "context_prompt": context_prompt,
            "eff_tail_chars": eff_tail_chars,
            "bank_llm_factory": _make_bank_llm,
            "linter_cfg": linter_cfg,
            "surgery_llm_factory": _make_surgery_llm,
            "enabled_blocks": enabled_blocks,
        },
        daemon=True,
    )
    worker.start()

    return {
        "job_id": job_id,
        "chapter_id": cid,
        "job": _serialize_write_job(job, request),
    }


@app.get("/api/write/jobs/active")
async def get_active_write_job(request: Request):
    """查询当前租户正在后台运行的写作任务（手机锁屏切回或换设备时自动无感接管）。"""
    tenant_id = getattr(request.state, "tenant_id", DEFAULT_TENANT_ID)
    running_candidates: list[dict[str, Any]] = []
    with _WRITE_JOBS_LOCK:
        for job in _WRITE_JOBS.values():
            if job.get("tenant_id") == tenant_id and job.get("status") == "running":
                running_candidates.append(job)
    if not running_candidates:
        return {"active": False, "job": None}
    running_candidates.sort(key=lambda j: j["started_ts"], reverse=True)
    return {"active": True, "job": _serialize_write_job(running_candidates[0], request)}


@app.get("/api/write/jobs/{job_id}")
async def get_write_job_status(job_id: str, request: Request):
    tenant_id = getattr(request.state, "tenant_id", DEFAULT_TENANT_ID)
    with _WRITE_JOBS_LOCK:
        job = _WRITE_JOBS.get(job_id)
    if not job or job.get("tenant_id") != tenant_id:
        raise HTTPException(status_code=404, detail="写作任务不存在")
    return {"job": _serialize_write_job(job, request)}


@app.post("/api/write/jobs/{job_id}/cancel")
async def cancel_write_job(job_id: str, request: Request):
    tenant_id = getattr(request.state, "tenant_id", DEFAULT_TENANT_ID)
    active_stream = None
    should_persist = False
    with _WRITE_JOBS_LOCK:
        job = _WRITE_JOBS.get(job_id)
        if not job or job.get("tenant_id") != tenant_id:
            raise HTTPException(status_code=404, detail="写作任务不存在")
        job["cancel_event"].set()
        active_stream = job.get("active_stream")
        job["active_stream"] = None
        if job["status"] == "running":
            stop_seg = job.get("current_segment_index") or 1
            now = time.perf_counter()
            job["status"] = "cancelled"
            job["failed_segment_index"] = stop_seg
            job["status_text"] = f"已手动停止（停在第 {stop_seg} 段）"
            job["finished_ts"] = now
            job["updated_ts"] = now
            should_persist = bool((job.get("full_text") or "").strip())

    # 在锁外立刻关闭活跃 HTTP 流，让阻塞在 for ev in stream 的后台线程瞬间唤醒退出
    if active_stream is not None:
        try:
            close_fn = getattr(active_stream, "close", None)
            if callable(close_fn):
                close_fn()
        except Exception:
            pass

    if should_persist:
        try:
            _persist_job_chapter(job)
        except Exception:
            pass

    return {
        "ok": True,
        "job_id": job_id,
        "job": _serialize_write_job(job, request),
    }


# =======================
# Prose-as-Code Harness API (0 成本 Linter + 微创手术 + 单次读者吐槽)
# =======================

@app.post("/api/lint")
async def lint_prose(req: LintReq):
    cfg = LinterConfig(
        custom_banned_words=[w.strip() for w in req.custom_banned_words if w.strip()],
        max_paragraph_chars=req.max_paragraph_chars,
        ignore_repeat_terms=req.ignore_repeat_terms,
        character_typos=req.character_typos,
    )
    linter = ProseLinter(cfg)
    report = linter.lint(req.text)
    paragraphs = split_paragraphs(req.text)
    return {
        "report": report.to_dict(),
        "paragraphs": paragraphs,
    }


@app.post("/api/surgery")
async def run_surgery(req: SurgeryReq, request: Request):
    llm = STATE.make_client_for_request(
        request,
        req.model,
        for_surgery=True,
        reasoning_effort=req.reasoning_effort,
        thinking_budget=req.thinking_budget,
    )
    cfg = LinterConfig(
        custom_banned_words=[w.strip() for w in req.custom_banned_words if w.strip()],
        max_paragraph_chars=req.max_paragraph_chars,
    )
    linter = ProseLinter(cfg)
    annotations = [HumanAnnotation(para_index=a.para_index, comment=a.comment) for a in req.annotations]

    try:
        if req.mode == "fast":
            harness = ProseHarness(llm, linter, max_rounds=req.max_rounds)
            res = await asyncio.to_thread(harness.run, req.text, annotations=annotations)
        else:
            mgr = _load_block_manager(request)
            enabled_blocks = mgr.get_enabled_blocks()
            code_harness = ProseCodeHarness(llm, linter, max_steps=req.max_steps)
            res = await asyncio.to_thread(
                code_harness.run,
                req.text,
                blocks=enabled_blocks,
                plan=req.plan,
                user_prompt=req.user_prompt,
                chapter_title=req.chapter_title,
                custom_banned_words=req.custom_banned_words,
                annotations=annotations,
            )
    except Exception as e:
        STATE.record_client_metrics(llm)
        raise HTTPException(status_code=500, detail=f"微创手术执行失败: {e}")

    metrics = STATE.record_client_metrics(llm)
    return {
        "original_text": res.original_text,
        "final_text": res.final_text,
        "surgery": res.to_dict(),
        "metrics": metrics,
        "session_metrics": _get_session_metrics_for_request(request),
    }


@app.post("/api/surgery/stream")
async def run_surgery_stream(req: SurgeryReq, request: Request):
    """SSE 流式 Prose-as-Code Agentic Harness：实时展示 Agent 读档、自主检索、单段验收与 CI 门禁全过程。"""
    llm = STATE.make_client_for_request(
        request,
        req.model,
        for_surgery=True,
        reasoning_effort=req.reasoning_effort,
        thinking_budget=req.thinking_budget,
    )
    cfg = LinterConfig(
        custom_banned_words=[w.strip() for w in req.custom_banned_words if w.strip()],
        max_paragraph_chars=req.max_paragraph_chars,
    )
    linter = ProseLinter(cfg)
    annotations = [HumanAnnotation(para_index=a.para_index, comment=a.comment) for a in req.annotations]
    mgr = _load_block_manager(request)
    enabled_blocks = mgr.get_enabled_blocks()

    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    cancel_ev = threading.Event()

    def _push(payload: dict[str, Any]) -> None:
        loop.call_soon_threadsafe(queue.put_nowait, payload)

    def _worker() -> None:
        try:
            code_harness = ProseCodeHarness(llm, linter, max_steps=req.max_steps)
            res = code_harness.run(
                req.text,
                blocks=enabled_blocks,
                plan=req.plan,
                user_prompt=req.user_prompt,
                chapter_title=req.chapter_title,
                custom_banned_words=req.custom_banned_words,
                annotations=annotations,
                on_event=lambda ev: _push({"type": "trace", "event": ev}),
                cancel_event=cancel_ev,
            )
            metrics = STATE.record_client_metrics(llm)
            _push(
                {
                    "type": "done",
                    "original_text": res.original_text,
                    "final_text": res.final_text,
                    "surgery": res.to_dict(),
                    "metrics": metrics,
                    "session_metrics": _get_session_metrics_for_request(request),
                }
            )
        except Exception as exc:
            STATE.record_client_metrics(llm)
            _push({"type": "error", "message": f"微创手术执行失败: {exc}"})

    worker_thread = threading.Thread(target=_worker, daemon=True)
    worker_thread.start()

    async def event_gen():
        try:
            yield f"data: {json.dumps({'type': 'start', 'model': llm.model, 'blocks_count': len(enabled_blocks), 'max_steps': req.max_steps}, ensure_ascii=False)}\n\n"
            while True:
                if await request.is_disconnected():
                    cancel_ev.set()
                    break
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=6.0)
                except asyncio.TimeoutError:
                    yield f"data: {json.dumps({'type': 'heartbeat'}, ensure_ascii=False)}\n\n"
                    continue
                yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
                if item.get("type") in ("done", "error"):
                    break
        finally:
            cancel_ev.set()

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# =======================
# 后台托管 Code Harness 手术任务队列（支持手机锁屏/切后台/刷新无感接管）
# =======================

_SURGERY_JOBS: dict[str, dict[str, Any]] = {}
_SURGERY_JOBS_LOCK = threading.Lock()


def _prune_old_surgery_jobs(max_keep: int = 20) -> None:
    if len(_SURGERY_JOBS) <= max_keep:
        return
    finished = [
        (jid, j["updated_ts"])
        for jid, j in _SURGERY_JOBS.items()
        if j.get("status") != "running"
    ]
    finished.sort(key=lambda x: x[1])
    for jid, _ in finished[: max(0, len(_SURGERY_JOBS) - max_keep)]:
        _SURGERY_JOBS.pop(jid, None)


def _persist_surgery_job_chapter(job: dict[str, Any], final_text: str) -> None:
    """后台手术完成且有有效改动时自动落盘到对应章节，避免手机关掉网页丢失手术成果。"""
    cid = job.get("chapter_id")
    if not cid or not final_text.strip():
        return
    try:
        chapters_dir: Path = job["chapters_dir"]
        chapters_dir.mkdir(parents=True, exist_ok=True)
        fpath = _safe_child_path(chapters_dir, f"{cid}.json")
        existing: dict[str, Any] = {}
        if fpath.exists():
            try:
                existing = json.loads(fpath.read_text(encoding="utf-8"))
            except Exception:
                existing = {}
        title = (
            job.get("title")
            or existing.get("title")
            or (job.get("plan") or {}).get("chapter_title")
            or "未命名章节"
        ).strip() or "未命名章节"
        payload = {
            "chapter_id": cid,
            "title": title,
            "user_prompt": job.get("user_prompt") or existing.get("user_prompt") or "",
            "plan": job.get("plan") if job.get("plan") is not None else existing.get("plan"),
            "text": final_text,
            "banned_words": job.get("banned_words") or existing.get("banned_words") or [],
            "char_count": count_prose_chars(final_text),
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        fpath.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def _serialize_surgery_job(job: dict[str, Any], request: Request | None = None) -> dict[str, Any]:
    with _SURGERY_JOBS_LOCK:
        snap: dict[str, Any] = {
            "job_id": job["job_id"],
            "chapter_id": job.get("chapter_id"),
            "title": job.get("title") or "",
            "model": job.get("model") or "",
            "blocks_count": job.get("blocks_count", 0),
            "max_steps": job.get("max_steps", 0),
            "turn_count": job.get("turn_count", 1),
            "can_followup": job.get("session") is not None,
            "status": job["status"],
            "status_text": job["status_text"],
            "current_step": job.get("current_step", 0),
            "trace": list(job.get("trace") or []),
            "live_progress": dict(job["live_progress"]) if job.get("live_progress") else None,
            "elapsed_sec": round((job["finished_ts"] or time.perf_counter()) - job["started_ts"], 2),
            "error": job.get("error"),
        }
        if job["status"] != "running":
            snap["original_text"] = job.get("original_text")
            snap["final_text"] = job.get("final_text")
            snap["surgery"] = job.get("surgery")
            snap["metrics"] = job.get("metrics")
    if request is not None:
        snap["session_metrics"] = _get_session_metrics_for_request(request)
    return snap


def _run_surgery_turn_worker(
    job: dict[str, Any],
    *,
    llm: LLMClient,
    followup_message: str | None = None,
    current_text: str | None = None,
) -> None:
    cancel_ev: threading.Event = job["cancel_event"]
    session = job["session"]

    def _on_ev(ev: dict[str, Any]) -> None:
        with _SURGERY_JOBS_LOCK:
            if cancel_ev.is_set():
                return
            job["trace"].append(ev)
            if ev.get("kind") in ("agent_report", "tool_call", "done", "gate_reject"):
                job["live_progress"] = None
            if ev.get("step"):
                job["current_step"] = int(ev["step"])
            if ev.get("summary"):
                step_tag = (
                    f"第 {job['current_step']}/{job['max_steps']} 步"
                    if job.get("max_steps", 0) > 0
                    else f"第 {job['current_step']} 步"
                )
                job["status_text"] = f"{step_tag} · {ev['summary'][:80]}"
            job["updated_ts"] = time.perf_counter()

    def _on_live_progress(info: dict[str, Any]) -> None:
        with _SURGERY_JOBS_LOCK:
            if cancel_ev.is_set():
                return
            job["live_progress"] = info
            st = int(info.get("step") or job.get("current_step") or 1)
            phase = info.get("phase", "")
            if phase == "reporting" and info.get("report_text"):
                job["status_text"] = f"第 {st} 步 · Agent 汇报中..."
            elif phase == "tool_calling":
                names = info.get("tool_names") or []
                label = f"{names[-1]} (×{len(names)})" if names else "工具调用"
                job["status_text"] = f"第 {st} 步 · 正在调用 {label}..."
            elif phase == "thinking":
                t_chars = int(info.get("thinking_chars") or 0)
                job["status_text"] = f"第 {st} 步 · 深度思考中 ({t_chars}字)..."
            job["updated_ts"] = time.perf_counter()

    def _on_stream_open(stream: Any) -> None:
        with _SURGERY_JOBS_LOCK:
            if cancel_ev.is_set():
                try:
                    close_fn = getattr(stream, "close", None)
                    if callable(close_fn):
                        close_fn()
                except Exception:
                    pass
                return
            job["active_stream"] = stream

    try:
        res = session.run_turn(
            followup_message=followup_message,
            current_text=current_text,
            llm_client=llm,
            on_event=_on_ev,
            on_live_progress=_on_live_progress,
            on_stream_open=_on_stream_open,
            cancel_event=cancel_ev,
        )
        metrics = STATE.record_client_metrics(llm)
        surgery_dict = res.to_dict()
        changed = (not res.rolled_back_any) and (res.final_text != res.original_text)
        if changed:
            _persist_surgery_job_chapter(job, res.final_text)

        with _SURGERY_JOBS_LOCK:
            job["active_stream"] = None
            job["live_progress"] = None
            job["original_text"] = res.original_text
            job["final_text"] = res.final_text
            job["surgery"] = surgery_dict
            job["metrics"] = metrics
            job["turn_count"] = res.turn_count
            if cancel_ev.is_set():
                job["status"] = "cancelled"
                job["status_text"] = "已手动停止手术"
            else:
                job["status"] = "done"
                job["status_text"] = (
                    f"手术完成（第 {res.turn_count} 轮）：体检 {res.before_report.total_count} → {res.after_report.total_count}"
                )
            if job.get("finished_ts") is None:
                job["finished_ts"] = time.perf_counter()
            job["updated_ts"] = time.perf_counter()
    except Exception as exc:
        metrics = STATE.record_client_metrics(llm)
        with _SURGERY_JOBS_LOCK:
            job["active_stream"] = None
            job["live_progress"] = None
            job["metrics"] = metrics
            if cancel_ev.is_set():
                job["status"] = "cancelled"
                job["status_text"] = "已手动停止手术"
            else:
                job["status"] = "error"
                job["error"] = str(exc)
                job["status_text"] = "微创手术中断"
            if job.get("finished_ts") is None:
                job["finished_ts"] = time.perf_counter()
            job["updated_ts"] = time.perf_counter()


@app.post("/api/surgery/jobs")
async def start_surgery_job(req: SurgeryReq, request: Request):
    """启动电脑后台托管的 Prose-as-Code 手术任务：默认不限步数，手机锁屏/切后台不中断，完成后自动落盘并支持继续对话。"""
    llm = STATE.make_client_for_request(
        request,
        req.model,
        for_surgery=True,
        reasoning_effort=req.reasoning_effort,
        thinking_budget=req.thinking_budget,
    )
    cfg = LinterConfig(
        custom_banned_words=[w.strip() for w in req.custom_banned_words if w.strip()],
        max_paragraph_chars=req.max_paragraph_chars,
    )
    linter = ProseLinter(cfg)
    annotations = [HumanAnnotation(para_index=a.para_index, comment=a.comment) for a in req.annotations]
    mgr = _load_block_manager(request)
    enabled_blocks = mgr.get_enabled_blocks()
    _, chapters_dir, _ = _get_tenant_dirs(request)
    tenant_id = getattr(request.state, "tenant_id", DEFAULT_TENANT_ID)

    code_harness = ProseCodeHarness(llm, linter, max_steps=req.max_steps)
    session = code_harness.create_session(
        req.text,
        blocks=enabled_blocks,
        plan=req.plan,
        user_prompt=req.user_prompt,
        chapter_title=req.chapter_title,
        custom_banned_words=req.custom_banned_words,
        annotations=annotations,
    )

    job_id = f"sj_{uuid.uuid4().hex[:10]}"
    cid = _sanitize_slug(req.chapter_id) if req.chapter_id else None
    now = time.perf_counter()
    job: dict[str, Any] = {
        "job_id": job_id,
        "tenant_id": tenant_id,
        "chapter_id": cid,
        "chapters_dir": chapters_dir,
        "title": (req.chapter_title or "").strip(),
        "user_prompt": req.user_prompt,
        "banned_words": list(req.custom_banned_words),
        "plan": req.plan,
        "model": llm.model,
        "blocks_count": len(enabled_blocks),
        "max_steps": req.max_steps,
        "turn_count": 1,
        "session": session,
        "status": "running",
        "status_text": f"已挂载 {len(enabled_blocks)} 个积木块，启动后台手术...",
        "current_step": 0,
        "trace": [],
        "live_progress": None,
        "active_stream": None,
        "original_text": req.text,
        "final_text": req.text,
        "surgery": None,
        "metrics": None,
        "error": None,
        "started_ts": now,
        "updated_ts": now,
        "finished_ts": None,
        "cancel_event": threading.Event(),
    }

    with _SURGERY_JOBS_LOCK:
        _SURGERY_JOBS[job_id] = job
        _prune_old_surgery_jobs()

    worker = threading.Thread(
        target=_run_surgery_turn_worker,
        kwargs={
            "job": job,
            "llm": llm,
            "followup_message": None,
            "current_text": None,
        },
        daemon=True,
    )
    worker.start()

    return {
        "job_id": job_id,
        "job": _serialize_surgery_job(job, request),
    }


@app.post("/api/surgery/jobs/{job_id}/followup")
async def followup_surgery_job(job_id: str, req: SurgeryFollowupReq, request: Request):
    """在同一次手术会话上继续向 Agent 提修改要求（保留完整工作区记忆与 Prompt Cache，后台异步执行）。"""
    tenant_id = getattr(request.state, "tenant_id", DEFAULT_TENANT_ID)
    with _SURGERY_JOBS_LOCK:
        job = _SURGERY_JOBS.get(job_id)
        if not job or job.get("tenant_id") != tenant_id:
            raise HTTPException(status_code=404, detail="手术会话不存在或已过期，请重新发起微创手术")
        if job.get("status") == "running":
            raise HTTPException(status_code=409, detail="当前手术正在后台执行中，请稍候或先停止后再继续对话")
        if job.get("session") is None:
            raise HTTPException(status_code=400, detail="该手术任务不支持继续对话，请重新发起手术")

    llm = STATE.make_client_for_request(
        request,
        req.model or job.get("model"),
        for_surgery=True,
        reasoning_effort=req.reasoning_effort,
        thinking_budget=req.thinking_budget,
    )

    now = time.perf_counter()
    with _SURGERY_JOBS_LOCK:
        if job.get("status") == "running":
            raise HTTPException(status_code=409, detail="当前手术正在后台执行中")
        job["model"] = llm.model
        job["status"] = "running"
        job["error"] = None
        job["status_text"] = f"继续对话 · {req.message.strip()[:48]}"
        job["started_ts"] = now
        job["updated_ts"] = now
        job["finished_ts"] = None
        job["cancel_event"] = threading.Event()

    worker = threading.Thread(
        target=_run_surgery_turn_worker,
        kwargs={
            "job": job,
            "llm": llm,
            "followup_message": req.message.strip(),
            "current_text": req.current_text,
        },
        daemon=True,
    )
    worker.start()

    return {
        "job_id": job_id,
        "job": _serialize_surgery_job(job, request),
    }


@app.get("/api/surgery/jobs/active")
async def get_active_surgery_job(request: Request):
    """查询当前租户正在后台运行的手术任务（手机锁屏切回或换设备时自动无感接管）。"""
    tenant_id = getattr(request.state, "tenant_id", DEFAULT_TENANT_ID)
    running_candidates: list[dict[str, Any]] = []
    with _SURGERY_JOBS_LOCK:
        for job in _SURGERY_JOBS.values():
            if job.get("tenant_id") == tenant_id and job.get("status") == "running":
                running_candidates.append(job)
    if not running_candidates:
        return {"active": False, "job": None}
    running_candidates.sort(key=lambda j: j["started_ts"], reverse=True)
    return {"active": True, "job": _serialize_surgery_job(running_candidates[0], request)}


@app.get("/api/surgery/jobs/{job_id}")
async def get_surgery_job_status(job_id: str, request: Request):
    tenant_id = getattr(request.state, "tenant_id", DEFAULT_TENANT_ID)
    with _SURGERY_JOBS_LOCK:
        job = _SURGERY_JOBS.get(job_id)
    if not job or job.get("tenant_id") != tenant_id:
        raise HTTPException(status_code=404, detail="手术任务不存在")
    return {"job": _serialize_surgery_job(job, request)}


@app.post("/api/surgery/jobs/{job_id}/cancel")
async def cancel_surgery_job(job_id: str, request: Request):
    tenant_id = getattr(request.state, "tenant_id", DEFAULT_TENANT_ID)
    active_stream = None
    with _SURGERY_JOBS_LOCK:
        job = _SURGERY_JOBS.get(job_id)
        if not job or job.get("tenant_id") != tenant_id:
            raise HTTPException(status_code=404, detail="手术任务不存在")
        job["cancel_event"].set()
        active_stream = job.get("active_stream")
        job["active_stream"] = None
        job["live_progress"] = None
        if job["status"] == "running":
            now = time.perf_counter()
            job["status"] = "cancelled"
            job["status_text"] = "已手动停止手术"
            job["finished_ts"] = now
            job["updated_ts"] = now
    if active_stream is not None:
        try:
            close_fn = getattr(active_stream, "close", None)
            if callable(close_fn):
                close_fn()
        except Exception:
            pass
    return {
        "ok": True,
        "job_id": job_id,
        "job": _serialize_surgery_job(job, request),
    }


@app.post("/api/diagnose")
async def diagnose_prose(req: DiagnoseReq, request: Request):
    """按需单次读者/编辑吐槽诊断（不进自动循环，只给人类参考）。"""
    llm = STATE.make_client_for_request(
        request,
        req.model,
        for_surgery=True,
        reasoning_effort=req.reasoning_effort,
        thinking_budget=req.thinking_budget,
    )
    tool_schema = {
        "type": "function",
        "function": {
            "name": "submit_reader_diagnosis",
            "description": "提交单次读者/编辑综合阅读诊断报告。每一项数组至少给出 1~3 条具体、结合原文的真实点评。",
            "parameters": {
                "type": "object",
                "properties": {
                    "score": {"type": "integer", "minimum": 1, "maximum": 10, "description": "综合打分 1-10"},
                    "verdict": {"type": "string", "description": "2~3句直白口语化的读者总评"},
                    "highlights": {"type": "array", "items": {"type": "string"}, "description": "写得出彩的具体片段或亮点"},
                    "drag_points": {"type": "array", "items": {"type": "string"}, "description": "拖沓、别扭、逻辑卡顿或不够爽的地方"},
                    "ai_flavor_warnings": {"type": "array", "items": {"type": "string"}, "description": "读起来像 AI 模板或说教的句式"},
                    "actionable_tips": {"type": "array", "items": {"type": "string"}, "description": "最值钱的 2~3 条可执行修改建议"},
                },
                "required": ["score", "verdict", "highlights", "drag_points", "ai_flavor_warnings", "actionable_tips"],
            },
        },
    }
    messages = [
        {
            "role": "system",
            "content": (
                f"你是一位挑剔直白的「{req.platform_style}」老读者兼毒舌责编。"
                "你只读当前正文，不端水不说教，必须结合正文具体句子指出：亮点、拖沓/别扭点、AI味提醒和 2~3 条可执行修改建议。"
                "请直接调用 `submit_reader_diagnosis` 工具输出完整字段，不要留空数组。"
            ),
        },
        {"role": "user", "content": f"请阅读并诊断以下章节正文：\n\n{req.text[:12000]}"},
    ]
    try:
        # 给足 max_tokens=4096，防止带隐性思考的模型在调用工具前被截断
        resp = await asyncio.to_thread(
            llm.call_with_tools,
            messages,
            tools=[tool_schema],
            stage="diagnose",
            tool_choice={"type": "function", "function": {"name": "submit_reader_diagnosis"}},
            temperature=0.5,
            max_tokens=4096,
        )
    except Exception as e:
        STATE.record_client_metrics(llm)
        raise HTTPException(status_code=500, detail=f"读者诊断失败: {e}")

    call = next((tc for tc in resp.tool_calls if tc.name == "submit_reader_diagnosis"), None)
    diagnosis: dict[str, Any] | None = None
    parse_failed = False
    raw_fallback = resp.content.strip()

    if call and not call.parse_error and isinstance(call.arguments, dict):
        args = call.arguments
        has_substance = bool(
            args.get("highlights")
            or args.get("drag_points")
            or args.get("ai_flavor_warnings")
            or args.get("actionable_tips")
            or (isinstance(args.get("verdict"), str) and len(args["verdict"].strip()) > 10)
        )
        if has_substance:
            diagnosis = {
                "score": args.get("score", 7),
                "verdict": args.get("verdict", ""),
                "highlights": list(args.get("highlights") or []),
                "drag_points": list(args.get("drag_points") or []),
                "ai_flavor_warnings": list(args.get("ai_flavor_warnings") or []),
                "actionable_tips": list(args.get("actionable_tips") or []),
            }

    # 若第一次 tool_call 失败或返回空结构，自动兜底尝试一次纯 JSON 生成
    if diagnosis is None:
        try:
            fallback_text = await asyncio.to_thread(
                llm.stream_text,
                [
                    {
                        "role": "system",
                        "content": (
                            f"你是挑剔直白的「{req.platform_style}」老读者兼毒舌责编。"
                            "请严格只输出一个 JSON 对象，包含字段：score(1-10整数), verdict(字符串), "
                            "highlights(字符串数组), drag_points(字符串数组), ai_flavor_warnings(字符串数组), actionable_tips(字符串数组)。"
                        ),
                    },
                    {"role": "user", "content": f"请诊断以下正文：\n\n{req.text[:10000]}"},
                ],
                stage="diagnose",
                temperature=0.4,
                max_tokens=2048,
            )
            raw_fallback = fallback_text.strip()
            m = re.search(r"\{[\s\S]*\}", raw_fallback)
            if m:
                parsed = json.loads(m.group(0))
                if isinstance(parsed, dict) and (parsed.get("verdict") or parsed.get("highlights") or parsed.get("actionable_tips")):
                    diagnosis = {
                        "score": parsed.get("score", "?"),
                        "verdict": parsed.get("verdict", ""),
                        "highlights": list(parsed.get("highlights") or []),
                        "drag_points": list(parsed.get("drag_points") or []),
                        "ai_flavor_warnings": list(parsed.get("ai_flavor_warnings") or []),
                        "actionable_tips": list(parsed.get("actionable_tips") or []),
                    }
        except Exception:
            pass

    if diagnosis is None:
        parse_failed = True
        diagnosis = {
            "score": None,
            "verdict": "",
            "highlights": [],
            "drag_points": [],
            "ai_flavor_warnings": [],
            "actionable_tips": [],
        }

    metrics = STATE.record_client_metrics(llm)
    return {
        "diagnosis": diagnosis,
        "parse_failed": parse_failed,
        "raw_fallback": raw_fallback[:2000] if parse_failed else "",
        "metrics": metrics,
        "session_metrics": _get_session_metrics_for_request(request),
    }


# =======================
# 章节存档 & 导出 API
# =======================

@app.get("/api/chapters")
async def list_chapters(request: Request):
    _, chapters_dir, _ = _get_tenant_dirs(request)
    dir_prefix = str(chapters_dir.resolve()) + os.sep
    items = []
    live_keys: set[str] = set()
    files = sorted(chapters_dir.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True)
    for p in files:
        try:
            st = p.stat()
            k = str(p)
            live_keys.add(k)
            cached = _CHAPTER_META_CACHE.get(k)
            if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
                items.append(cached[2])
                continue
            d = json.loads(p.read_text(encoding="utf-8"))
            txt = d.get("text", "")
            meta = {
                "chapter_id": d.get("chapter_id", p.stem),
                "title": d.get("title", p.stem),
                "char_count": d.get("char_count") if isinstance(d.get("char_count"), int) else count_prose_chars(txt),
                "excerpt": txt.replace("\n", " ")[:90],
                "updated_at": d.get("updated_at", ""),
            }
            _CHAPTER_META_CACHE[k] = (st.st_mtime_ns, st.st_size, meta)
            items.append(meta)
        except Exception:
            continue
    for stale in list(_CHAPTER_META_CACHE.keys()):
        if stale.startswith(dir_prefix) and stale not in live_keys:
            _CHAPTER_META_CACHE.pop(stale, None)
    return {"chapters": items}


@app.post("/api/chapters")
async def save_chapter(req: ChapterSaveReq, request: Request):
    _, chapters_dir, _ = _get_tenant_dirs(request)
    cid = _sanitize_slug(req.chapter_id or f"ch_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:4]}")
    fpath = _safe_child_path(chapters_dir, f"{cid}.json")
    payload = {
        "chapter_id": cid,
        "title": req.title.strip() or "未命名章节",
        "user_prompt": req.user_prompt,
        "plan": req.plan,
        "text": req.text,
        "banned_words": req.banned_words,
        "char_count": count_prose_chars(req.text),
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    fpath.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"saved": payload, "chapters": (await list_chapters(request))["chapters"]}


@app.get("/api/chapters/{chapter_id}")
async def get_chapter(chapter_id: str, request: Request):
    _, chapters_dir, _ = _get_tenant_dirs(request)
    fpath = _safe_child_path(chapters_dir, f"{_sanitize_slug(chapter_id)}.json")
    if not fpath.exists():
        raise HTTPException(status_code=404, detail="章节不存在")
    return json.loads(fpath.read_text(encoding="utf-8"))


@app.delete("/api/chapters/{chapter_id}")
async def delete_chapter(chapter_id: str, request: Request):
    _, chapters_dir, _ = _get_tenant_dirs(request)
    fpath = _safe_child_path(chapters_dir, f"{_sanitize_slug(chapter_id)}.json")
    fpath.unlink(missing_ok=True)
    return await list_chapters(request)


@app.get("/api/chapters/{chapter_id}/export")
async def export_chapter(chapter_id: str, request: Request, fmt: str = "txt"):
    data = await get_chapter(chapter_id, request)
    title = data.get("title", chapter_id)
    text = data.get("text", "")
    if fmt == "md":
        body = f"# {title}\n\n{text}\n"
        return PlainTextResponse(body, media_type="text/markdown; charset=utf-8")
    if fmt == "json":
        return data
    return PlainTextResponse(f"{title}\n\n{text}\n", media_type="text/plain; charset=utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="NovelWriter V1 Studio Web & LAN Server")
    parser.add_argument("--host", default="0.0.0.0", help="绑定主机（默认 0.0.0.0 局域网可访问）")
    parser.add_argument("--port", type=int, default=10086, help="监听端口（默认 10086）")
    args = parser.parse_args()

    STATE.port = args.port
    lan_ips = get_lan_ips()
    print("=" * 56)
    print("  NovelWriter V1 Studio 启动中...")
    print(f"  本机访问: http://127.0.0.1:{args.port}")
    for ip in lan_ips:
        print(f"  局域网访问: http://{ip}:{args.port}")
    print(f"  默认写作模型: {STATE.writer_model} | 工具模型: {STATE.tool_model}")
    if _get_access_password():
        print("  访问口令保护: 已启用 (NOVELWRITER_ACCESS_PASSWORD)")
    else:
        print("  访问口令保护: 未启用（建议公网/Funnel 前设置 NOVELWRITER_ACCESS_PASSWORD）")
    if _get_admin_password():
        print("  主号二级密码: 已启用 (NOVELWRITER_ADMIN_PASSWORD)")
    else:
        print("  主号二级密码: 未启用（可选设置 NOVELWRITER_ADMIN_PASSWORD）")
    print("=" * 56, flush=True)

    # 后台预热默认 OpenAI 客户端与 TLS 上下文，消除首次请求的 4 秒初始化卡顿
    if STATE.api_key:
        def _warm_client() -> None:
            try:
                STATE.make_client()
            except Exception:
                pass

        threading.Thread(target=_warm_client, daemon=True).start()

    import uvicorn
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
