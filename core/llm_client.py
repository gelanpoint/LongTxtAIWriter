"""轻量透明的 OpenAI 兼容 LLM 客户端。

特性：
- 仅从环境变量 / .env 读取密钥与模型配置，绝不硬编码任何 API Key；
- 支持纯文本流式输出 (`stream_text`) 与原生 Function Calling (`call_with_tools`)；
- 精确记录每次调用的耗时、调用次数、prompt_tokens / completion_tokens（若流式未返回 usage 则记录估算值）。
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from dotenv import load_dotenv
from openai import APIConnectionError, APITimeoutError, BadRequestError, InternalServerError, OpenAI, RateLimitError
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

_ENCODING_CACHE: Any = None
_ENCODING_LOADED = False
_OPENAI_CLIENT_POOL: dict[tuple[str, str, float], OpenAI] = {}
_OPENAI_CLIENT_POOL_LOCK: Any = None


def _get_cached_openai_client(api_key: str, base_url: str | None, timeout: float) -> OpenAI:
    """按 (base_url, api_key, timeout) 复用 OpenAI/httpx 客户端，避免 Windows 每次新建阻塞 4 秒并复用 TLS Keep-Alive。"""
    global _OPENAI_CLIENT_POOL_LOCK
    if _OPENAI_CLIENT_POOL_LOCK is None:
        import threading

        _OPENAI_CLIENT_POOL_LOCK = threading.Lock()
    key = (base_url or "", api_key, float(timeout))
    with _OPENAI_CLIENT_POOL_LOCK:
        cached = _OPENAI_CLIENT_POOL.get(key)
        if cached is not None:
            return cached
    # 在锁外创建，避免阻塞其他租户
    created = OpenAI(api_key=api_key, base_url=base_url, timeout=timeout)
    with _OPENAI_CLIENT_POOL_LOCK:
        if len(_OPENAI_CLIENT_POOL) >= 32:
            oldest_key = next(iter(_OPENAI_CLIENT_POOL))
            _OPENAI_CLIENT_POOL.pop(oldest_key, None)
        _OPENAI_CLIENT_POOL[key] = created
        return created


def _get_tiktoken_encoding() -> Any:
    global _ENCODING_CACHE, _ENCODING_LOADED
    if not _ENCODING_LOADED:
        _ENCODING_LOADED = True
        try:
            import tiktoken

            _ENCODING_CACHE = tiktoken.get_encoding("cl100k_base")
        except Exception:
            _ENCODING_CACHE = None
    return _ENCODING_CACHE


def estimate_tokens(text: str) -> int:
    """估算文本 Token 数（优先 tiktoken cl100k_base，离线或异常时退化为中英混合启发式估算）。"""
    if not text:
        return 0
    enc = _get_tiktoken_encoding()
    if enc is not None:
        try:
            return len(enc.encode(text))
        except Exception:
            pass
    cjk_count = len(re.findall(r"[\u4e00-\u9fff]", text))
    other_count = len(text) - cjk_count
    return max(1, int(cjk_count * 0.8 + other_count * 0.35 + 0.5))


def estimate_messages_tokens(messages: list[dict[str, Any]]) -> int:
    """估算 Chat Completions 消息列表的输入 Token 数。"""
    total = 3
    for msg in messages:
        total += 4
        content = msg.get("content")
        if isinstance(content, str):
            total += estimate_tokens(content)
        elif content is not None:
            total += estimate_tokens(json.dumps(content, ensure_ascii=False))
        if msg.get("tool_calls"):
            total += estimate_tokens(json.dumps(msg["tool_calls"], ensure_ascii=False))
    return total


@dataclass
class LLMCallRecord:
    stage: str
    mode: str
    model: str
    elapsed_sec: float
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    usage_estimated: bool
    estimated_prompt_tokens: int
    estimated_completion_tokens: int
    cached_tokens: int = 0
    cost_usd: float = 0.0
    tool_calls_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def extract_cached_tokens(usage: Any) -> int:
    """从 OpenAI / DeepSeek / Kimi / Anthropic 兼容 usage 对象中提取真实缓存命中 Token 数。"""
    if usage is None:
        return 0
    details = getattr(usage, "prompt_tokens_details", None)
    if details is not None:
        val = getattr(details, "cached_tokens", None) if not isinstance(details, dict) else details.get("cached_tokens")
        if isinstance(val, int) and val > 0:
            return val
    for attr in ("prompt_cache_hit_tokens", "cache_read_input_tokens", "cached_tokens"):
        val = getattr(usage, attr, None) if not isinstance(usage, dict) else usage.get(attr)
        if isinstance(val, int) and val > 0:
            return val
    return 0


def extract_usage_cost_usd(usage: Any) -> float:
    """若上游网关在 usage 中附带精确费用字段（cost / buyer_cost_micro），直接读取。"""
    if usage is None:
        return 0.0
    cost = getattr(usage, "cost", None) if not isinstance(usage, dict) else usage.get("cost")
    if isinstance(cost, (int, float)) and cost > 0:
        return float(cost)
    micro = getattr(usage, "buyer_cost_micro", None) if not isinstance(usage, dict) else usage.get("buyer_cost_micro")
    if isinstance(micro, (int, float)) and micro > 0:
        return float(micro) / 1_000_000.0
    return 0.0


@dataclass
class ToolCallItem:
    id: str
    name: str
    arguments: dict[str, Any]
    raw_arguments: str
    parse_error: str | None = None


@dataclass
class ToolCallResponse:
    content: str
    tool_calls: list[ToolCallItem] = field(default_factory=list)
    record: LLMCallRecord | None = None
    reasoning_content: str = ""


def _parse_json_arguments(raw: str) -> tuple[dict[str, Any], str | None]:
    """容错解析模型返回的 JSON 工具参数。"""
    if not raw or not raw.strip():
        return {}, None
    cleaned = raw.strip()
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed, None
        return {"value": parsed}, None
    except json.JSONDecodeError as first_err:
        # 去除偶发 markdown 代码块包裹
        m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, flags=re.S)
        if m:
            try:
                parsed = json.loads(m.group(1))
                if isinstance(parsed, dict):
                    return parsed, None
            except json.JSONDecodeError:
                pass
        return {}, f"JSON解析失败: {first_err}"


VALID_REASONING_EFFORTS = {"auto", "none", "minimal", "low", "medium", "high"}


def normalize_reasoning_effort(value: str | None) -> str:
    if not value:
        return "auto"
    cleaned = str(value).strip().lower()
    return cleaned if cleaned in VALID_REASONING_EFFORTS else "auto"


class LLMClient:
    """基于 openai.OpenAI 的极简客户端，自带分阶段用量、耗时与思考参数控制。"""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        env_path: str | Path | None = None,
        timeout: float = 120.0,
        client: OpenAI | None = None,
        reasoning_effort: str | None = None,
        thinking_budget: int | None = None,
        stream_enabled: bool = True,
    ) -> None:
        default_env = Path(__file__).resolve().parent.parent / ".env"
        target_env = Path(env_path) if env_path else default_env
        if target_env.exists():
            load_dotenv(target_env, override=False)
        else:
            load_dotenv(override=False)

        self.api_key = api_key or os.getenv("OPENAI_API_KEY") or os.getenv("DEEPSEEK_API_KEY")
        self.base_url = base_url or os.getenv("OPENAI_BASE_URL") or os.getenv("DEEPSEEK_BASE_URL")
        self.model = model or os.getenv("OPENAI_MODEL") or os.getenv("DEEPSEEK_MODEL") or "deepseek-v4.1-flash"
        self.timeout = timeout
        self.reasoning_effort = normalize_reasoning_effort(
            reasoning_effort if reasoning_effort is not None else os.getenv("OPENAI_REASONING_EFFORT", "auto")
        )
        raw_budget = thinking_budget if thinking_budget is not None else int(os.getenv("OPENAI_THINKING_BUDGET", "0") or 0)
        self.thinking_budget = max(0, min(int(raw_budget), 32768))
        self.stream_enabled = bool(stream_enabled)
        self.records: list[LLMCallRecord] = []
        self._records_lock = threading.Lock()

        if client is not None:
            self._client = client
        else:
            if not self.api_key:
                raise ValueError("未找到 API Key，请在 .env 中配置 OPENAI_API_KEY 或 DEEPSEEK_API_KEY。")
            self._client = _get_cached_openai_client(
                self.api_key,
                self.base_url,
                self.timeout,
            )

    def _record_call(
        self,
        *,
        stage: str,
        mode: str,
        elapsed_sec: float,
        est_prompt: int,
        est_completion: int,
        usage: Any,
        tool_calls_count: int = 0,
    ) -> LLMCallRecord:
        prompt_tokens = getattr(usage, "prompt_tokens", None) if usage is not None else None
        completion_tokens = getattr(usage, "completion_tokens", None) if usage is not None else None
        total_tokens = getattr(usage, "total_tokens", None) if usage is not None else None

        if isinstance(prompt_tokens, int) and isinstance(completion_tokens, int) and (
            prompt_tokens > 0 or completion_tokens > 0
        ):
            usage_estimated = False
            final_prompt = prompt_tokens
            final_completion = completion_tokens
            final_total = total_tokens if isinstance(total_tokens, int) and total_tokens > 0 else (
                final_prompt + final_completion
            )
        else:
            usage_estimated = True
            final_prompt = est_prompt
            final_completion = est_completion
            final_total = est_prompt + est_completion

        cached_tokens = extract_cached_tokens(usage)
        cost_usd = extract_usage_cost_usd(usage)

        rec = LLMCallRecord(
            stage=stage,
            mode=mode,
            model=self.model,
            elapsed_sec=round(elapsed_sec, 3),
            prompt_tokens=final_prompt,
            completion_tokens=final_completion,
            total_tokens=final_total,
            usage_estimated=usage_estimated,
            estimated_prompt_tokens=est_prompt,
            estimated_completion_tokens=est_completion,
            cached_tokens=cached_tokens,
            cost_usd=round(cost_usd, 6),
            tool_calls_count=tool_calls_count,
        )
        with self._records_lock:
            self.records.append(rec)
        return rec

    @retry(
        reraise=True,
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=8),
        retry=retry_if_exception_type((APIConnectionError, APITimeoutError, RateLimitError, InternalServerError)),
    )
    def _create_stream(self, kwargs: dict[str, Any]):
        return self._client.chat.completions.create(**kwargs)

    @retry(
        reraise=True,
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=8),
        retry=retry_if_exception_type((APIConnectionError, APITimeoutError, RateLimitError, InternalServerError)),
    )
    def _create_completion(self, kwargs: dict[str, Any]):
        return self._client.chat.completions.create(**kwargs)

    def apply_thinking_params(self, req_kwargs: dict[str, Any]) -> dict[str, Any]:
        """按当前客户端配置注入思考强度与预算参数（auto 时不注入，零侵入）。"""
        effort = normalize_reasoning_effort(self.reasoning_effort)
        if effort != "auto":
            req_kwargs["reasoning_effort"] = effort
        if self.thinking_budget > 0 and effort != "none":
            extra = dict(req_kwargs.get("extra_body") or {})
            extra["thinking"] = {"type": "enabled", "budget_tokens": int(self.thinking_budget)}
            req_kwargs["extra_body"] = extra
        return req_kwargs

    def create_stream_with_fallback(self, req_kwargs: dict[str, Any]):
        """流式创建调用，若上游网关不支持思考预算/思考强度/stream_options 则按级优雅降级重试。"""
        kwargs = dict(req_kwargs)
        drop_order = ["extra_body", "reasoning_effort", "stream_options"]
        while True:
            try:
                return self._create_stream(kwargs)
            except BadRequestError:
                dropped = False
                for key in drop_order:
                    if key in kwargs:
                        kwargs.pop(key, None)
                        dropped = True
                        break
                if not dropped:
                    raise

    def create_completion_with_fallback(self, req_kwargs: dict[str, Any]):
        """非流式调用（含 Tool Calling），若上游不支持思考参数或定向 tool_choice 则优雅降级。"""
        kwargs = dict(req_kwargs)
        drop_order = ["extra_body", "reasoning_effort"]
        while True:
            try:
                return self._create_completion(kwargs)
            except BadRequestError:
                dropped = False
                for key in drop_order:
                    if key in kwargs:
                        kwargs.pop(key, None)
                        dropped = True
                        break
                if not dropped and "tool_choice" in kwargs and kwargs["tool_choice"] != "auto":
                    kwargs["tool_choice"] = "auto"
                    dropped = True
                if not dropped:
                    raise

    def stream_text(
        self,
        messages: list[dict[str, Any]],
        *,
        stage: str = "writing",
        temperature: float = 0.75,
        max_tokens: int = 4096,
        on_chunk: Callable[[str], None] | None = None,
    ) -> str:
        """纯文本生成（按 stream_enabled 自动切换流式或非流式整包返回），自动记录精确耗时与 Token。"""
        est_prompt = estimate_messages_tokens(messages)
        start = time.perf_counter()

        if not self.stream_enabled:
            req_kwargs: dict[str, Any] = {
                "model": self.model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
            self.apply_thinking_params(req_kwargs)
            resp = self.create_completion_with_fallback(req_kwargs)
            msg = resp.choices[0].message if getattr(resp, "choices", None) else None
            full_text = (getattr(msg, "content", None) or "") if msg is not None else ""
            if full_text and on_chunk is not None:
                on_chunk(full_text)
            elapsed = time.perf_counter() - start
            est_completion = estimate_tokens(full_text)
            self._record_call(
                stage=stage,
                mode="nonstream_text",
                elapsed_sec=elapsed,
                est_prompt=est_prompt,
                est_completion=est_completion,
                usage=getattr(resp, "usage", None),
                tool_calls_count=0,
            )
            return full_text

        req_kwargs = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        self.apply_thinking_params(req_kwargs)
        stream = self.create_stream_with_fallback(req_kwargs)

        chunks: list[str] = []
        usage = None
        for event in stream:
            if getattr(event, "usage", None) is not None:
                usage = event.usage
            choices = getattr(event, "choices", None)
            if not choices:
                continue
            delta = getattr(choices[0], "delta", None)
            content = getattr(delta, "content", None) if delta is not None else None
            if content:
                chunks.append(content)
                if on_chunk is not None:
                    on_chunk(content)

        full_text = "".join(chunks)
        elapsed = time.perf_counter() - start
        est_completion = estimate_tokens(full_text)
        self._record_call(
            stage=stage,
            mode="stream_text",
            elapsed_sec=elapsed,
            est_prompt=est_prompt,
            est_completion=est_completion,
            usage=usage,
            tool_calls_count=0,
        )
        return full_text

    def call_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        stage: str = "tool",
        tool_choice: Any = "auto",
        temperature: float = 0.25,
        max_tokens: int = 4096,
    ) -> ToolCallResponse:
        """原生 Function Calling / Tool Calling 调用。"""
        est_prompt = estimate_messages_tokens(messages) + estimate_tokens(
            json.dumps(tools, ensure_ascii=False)
        )
        start = time.perf_counter()

        req_kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "tools": tools,
            "tool_choice": tool_choice,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        self.apply_thinking_params(req_kwargs)
        resp = self.create_completion_with_fallback(req_kwargs)

        elapsed = time.perf_counter() - start
        message = resp.choices[0].message
        content = getattr(message, "content", None) or ""
        reasoning_content = getattr(message, "reasoning_content", None) or ""
        raw_tool_calls = getattr(message, "tool_calls", None) or []

        parsed_calls: list[ToolCallItem] = []
        raw_completion_parts = [content]
        for idx, tc in enumerate(raw_tool_calls):
            fn = getattr(tc, "function", None)
            name = getattr(fn, "name", "") if fn is not None else ""
            raw_args = getattr(fn, "arguments", "") if fn is not None else ""
            raw_completion_parts.append(f"{name}:{raw_args}")
            args_dict, parse_err = _parse_json_arguments(raw_args)
            parsed_calls.append(
                ToolCallItem(
                    id=getattr(tc, "id", f"call_{idx}"),
                    name=name,
                    arguments=args_dict,
                    raw_arguments=raw_args,
                    parse_error=parse_err,
                )
            )

        est_completion = estimate_tokens("\n".join(raw_completion_parts))
        rec = self._record_call(
            stage=stage,
            mode="tool_call",
            elapsed_sec=elapsed,
            est_prompt=est_prompt,
            est_completion=est_completion,
            usage=getattr(resp, "usage", None),
            tool_calls_count=len(parsed_calls),
        )
        return ToolCallResponse(
            content=content,
            tool_calls=parsed_calls,
            record=rec,
            reasoning_content=reasoning_content,
        )

    def call_with_tools_stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        stage: str = "tool",
        tool_choice: Any = "auto",
        temperature: float = 0.25,
        max_tokens: int = 4096,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
        cancel_event: threading.Event | None = None,
        on_stream_open: Callable[[Any], None] | None = None,
    ) -> ToolCallResponse:
        """流式原生 Function Calling（当 stream_enabled=False 时自动切换为非流式整包返回）。"""
        if not self.stream_enabled:
            if on_progress is not None:
                try:
                    on_progress({"phase": "thinking", "thinking_chars": 0, "report_text": "", "tool_names": []})
                except Exception:
                    pass
            return self.call_with_tools(
                messages,
                tools=tools,
                stage=stage,
                tool_choice=tool_choice,
                temperature=temperature,
                max_tokens=max_tokens,
            )

        est_prompt = estimate_messages_tokens(messages) + estimate_tokens(
            json.dumps(tools, ensure_ascii=False)
        )
        start = time.perf_counter()

        req_kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "tools": tools,
            "tool_choice": tool_choice,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        self.apply_thinking_params(req_kwargs)
        stream = self.create_stream_with_fallback(req_kwargs)
        if on_stream_open is not None:
            try:
                on_stream_open(stream)
            except Exception:
                pass

        content_chunks: list[str] = []
        reasoning_chunks: list[str] = []
        tc_acc: dict[int, dict[str, str]] = {}
        usage = None
        last_notify = 0.0
        last_phase = ""

        def _notify(phase: str, force: bool = False) -> None:
            nonlocal last_notify, last_phase
            if on_progress is None:
                return
            now = time.perf_counter()
            if not force and phase == last_phase and (now - last_notify) < 0.30:
                return
            last_notify = now
            last_phase = phase
            try:
                on_progress(
                    {
                        "phase": phase,
                        "thinking_chars": sum(len(x) for x in reasoning_chunks),
                        "report_text": "".join(content_chunks).strip(),
                        "tool_names": [
                            tc_acc[k]["name"]
                            for k in sorted(tc_acc.keys())
                            if tc_acc[k].get("name")
                        ],
                    }
                )
            except Exception:
                pass

        try:
            for ev in stream:
                if cancel_event is not None and cancel_event.is_set():
                    break
                if getattr(ev, "usage", None) is not None:
                    usage = ev.usage
                choices = getattr(ev, "choices", None)
                if not choices:
                    continue
                delta = getattr(choices[0], "delta", None)
                if delta is None:
                    continue

                r_delta = getattr(delta, "reasoning_content", None)
                if r_delta:
                    reasoning_chunks.append(r_delta)
                    _notify("thinking")

                c_delta = getattr(delta, "content", None)
                if c_delta:
                    content_chunks.append(c_delta)
                    _notify("reporting", force=(len(content_chunks) == 1))

                tc_deltas = getattr(delta, "tool_calls", None)
                if tc_deltas:
                    new_tool_seen = False
                    for item in tc_deltas:
                        idx = getattr(item, "index", None)
                        if idx is None:
                            idx = len(tc_acc)
                        slot = tc_acc.get(idx)
                        if slot is None:
                            slot = {"id": "", "name": "", "arguments": ""}
                            tc_acc[idx] = slot
                            new_tool_seen = True
                        tc_id = getattr(item, "id", None)
                        if tc_id:
                            slot["id"] = tc_id
                        fn = getattr(item, "function", None)
                        if fn is not None:
                            fn_name = getattr(fn, "name", None)
                            if fn_name:
                                slot["name"] += fn_name
                            fn_args = getattr(fn, "arguments", None)
                            if fn_args:
                                slot["arguments"] += fn_args
                    _notify("tool_calling", force=new_tool_seen)
        except Exception:
            if cancel_event is None or not cancel_event.is_set():
                raise
        finally:
            try:
                close_fn = getattr(stream, "close", None)
                if callable(close_fn):
                    close_fn()
            except Exception:
                pass

        elapsed = time.perf_counter() - start
        content = "".join(content_chunks)
        reasoning_content = "".join(reasoning_chunks)

        parsed_calls: list[ToolCallItem] = []
        raw_completion_parts = [content]
        for idx in sorted(tc_acc.keys()):
            slot = tc_acc[idx]
            name = slot["name"].strip()
            raw_args = slot["arguments"]
            raw_completion_parts.append(f"{name}:{raw_args}")
            args_dict, parse_err = _parse_json_arguments(raw_args)
            parsed_calls.append(
                ToolCallItem(
                    id=slot["id"] or f"call_{idx}",
                    name=name,
                    arguments=args_dict,
                    raw_arguments=raw_args,
                    parse_error=parse_err,
                )
            )

        est_completion = estimate_tokens("\n".join(raw_completion_parts))
        rec = self._record_call(
            stage=stage,
            mode="tool_call",
            elapsed_sec=elapsed,
            est_prompt=est_prompt,
            est_completion=est_completion,
            usage=usage,
            tool_calls_count=len(parsed_calls),
        )
        return ToolCallResponse(
            content=content,
            tool_calls=parsed_calls,
            record=rec,
            reasoning_content=reasoning_content,
        )

    def get_metrics_summary(self) -> dict[str, Any]:
        """按阶段汇总 LLM 调用次数、耗时、Token 消耗与精确缓存命中。"""
        by_stage: dict[str, dict[str, Any]] = {}
        for rec in self.records:
            bucket = by_stage.setdefault(
                rec.stage,
                {
                    "calls": 0,
                    "elapsed_sec": 0.0,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "cached_tokens": 0,
                    "cost_usd": 0.0,
                    "estimated_calls": 0,
                    "tool_calls_count": 0,
                },
            )
            bucket["calls"] += 1
            bucket["elapsed_sec"] = round(bucket["elapsed_sec"] + rec.elapsed_sec, 3)
            bucket["prompt_tokens"] += rec.prompt_tokens
            bucket["completion_tokens"] += rec.completion_tokens
            bucket["total_tokens"] += rec.total_tokens
            bucket["cached_tokens"] += rec.cached_tokens
            bucket["cost_usd"] = round(bucket["cost_usd"] + rec.cost_usd, 6)
            bucket["estimated_calls"] += 1 if rec.usage_estimated else 0
            bucket["tool_calls_count"] += rec.tool_calls_count

        tot_prompt = sum(r.prompt_tokens for r in self.records)
        tot_cached = sum(r.cached_tokens for r in self.records)
        return {
            "model": self.model,
            "total_calls": len(self.records),
            "total_elapsed_sec": round(sum(r.elapsed_sec for r in self.records), 3),
            "total_prompt_tokens": tot_prompt,
            "total_completion_tokens": sum(r.completion_tokens for r in self.records),
            "total_tokens": sum(r.total_tokens for r in self.records),
            "total_cached_tokens": tot_cached,
            "cache_hit_rate_pct": round(tot_cached / max(tot_prompt, 1) * 100, 1) if tot_prompt > 0 else 0.0,
            "total_cost_usd": round(sum(r.cost_usd for r in self.records), 6),
            "estimated_calls": sum(1 for r in self.records if r.usage_estimated),
            "by_stage": by_stage,
            "records": [r.to_dict() for r in self.records],
        }
