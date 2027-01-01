"""上下文感知的双阶段长尾关键词库 & 随机种子抽签引擎 (KeywordBankManager)。

核心机制：
1. 生成词库时喂入与正式规划/写作同等地位的完整上下文（启用积木块 + 本章构思 + 可选细纲 + 用户自由定制的额外生成提示词）；
2. 分两个阶段各司其职：
   - plan 阶段：生成贴合当前世界观的剧情微变数、人物反差习惯、潜台词试探、环境异常与钩子切口；
   - write 阶段：生成贴合当前场景的描写微距细节（支持场景生活 / 热血冲击 / 感官张力 / 完全自定义，不强加文青或克制束缚）；
3. 一次生成持久化存盘，后续写作/重写全由 Python 按随机种子 0 成本抽签（默认跳过头部高频俗词）。
"""

from __future__ import annotations

import json
import random
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from core.llm_client import LLMClient
from core.planner import OutlinePlan, OutlineSegment

VALID_STAGES = {"plan", "write"}

FOCUS_PRESETS: dict[str, dict[str, dict[str, str]]] = {
    "plan": {
        "plot_variables": {
            "label": "剧情变数与钩子",
            "instruction": (
                "请基于上述世界观、人物设定与本章构思，列出互不重复的【剧情微变数 / 人物反差小习惯 / 潜台词试探 / 环境异常细节 / 章尾悬念钩子】。"
                "要求 100% 贴合当前时代与角色，越往后越冷门巧妙、能打破套路拆法。"
            ),
        },
        "custom": {
            "label": "纯自定义提示",
            "instruction": "请严格按用户的额外提示词方向，结合上述设定与构思生成互不重复的细纲灵感关键词。",
        },
    },
    "write": {
        "scene_life": {
            "label": "场景与生活颗粒",
            "instruction": (
                "请基于上述设定与场景，列出互不重复的【具体细小物件 / 环境声响 / 气味与空气湿度 / 光影质感 / 角色下意识小动作】关键词。"
                "严禁抽象情绪词，越往后越冷门、越有真实生活颗粒感。"
            ),
        },
        "action_impact": {
            "label": "热血物理冲击",
            "instruction": (
                "请基于上述战斗/冲突场景，列出互不重复的【物理冲击反馈 / 兵器材料受力 / 生理极限痛感与呼吸 / 力学与听觉反差】微距描写关键词。"
                "严禁“瞳孔骤缩、青筋暴起、气势如虹、地动山摇”等空洞套话，越往后越硬核、肉痛、有实体画面感。"
            ),
        },
        "sensory_tension": {
            "label": "感官与直白张力",
            "instruction": (
                "请基于上述人物互动场景，列出互不重复的【具体动作力道与停顿 / 即时生理反应与皮肤温差 / 呼吸声线失控变化 / 衣物接触与阻力 / 口是心非或主导权拉扯细节】关键词。"
                "严禁“眸色一暗、喉结滚动、声音沙哑、潮水退去、壁灯光影、余韵”等油腻或文青抒情套话，减少无关环境废话，聚焦直接贴近角色身体的具体感官与行为反馈。"
            ),
        },
        "custom": {
            "label": "纯自定义提示",
            "instruction": "请严格按用户的额外提示词方向，结合上述设定与细纲生成互不重复的正文描写细节关键词。",
        },
    },
}


def parse_keyword_lines(raw_text: str) -> list[str]:
    """容错解析模型输出的编号/列表关键词，清洗 Markdown 标记并保序去重。"""
    if not raw_text or not raw_text.strip():
        return []
    items: list[str] = []
    seen: set[str] = set()
    for line in raw_text.splitlines():
        s = line.strip()
        if not s:
            continue
        # 跳过可能的标题行
        if s.startswith("#") or (s.startswith("【") and s.endswith("】")):
            continue
        s = re.sub(r"^\s*\d+[\.\、\)\]\s]+", "", s)
        s = re.sub(r"^\s*[-*•·]+\s*", "", s)
        s = s.replace("**", "").strip().strip("「」『』“”")
        if not s or len(s) < 2 or len(s) > 48:
            continue
        if s not in seen:
            seen.add(s)
            items.append(s)
    return items


def draw_from_keywords(
    items: list[str],
    *,
    seed: int | None = None,
    count: int = 3,
    skip_head: int = 25,
) -> tuple[int, list[str]]:
    """使用确定性随机种子从长尾区抽签（0 LLM 成本）。"""
    chosen_seed = int(seed) if seed is not None else random.randint(100000, 999999)
    clean_items = [str(x).strip() for x in items if str(x).strip()]
    if not clean_items:
        return chosen_seed, []

    k = max(1, min(int(count), len(clean_items)))
    # 保证跳过头部俗词后池子至少还够抽 k 个
    effective_skip = max(0, min(int(skip_head), max(0, len(clean_items) - k)))
    pool = clean_items[effective_skip:]
    picked = random.Random(chosen_seed).sample(pool, min(k, len(pool)))
    return chosen_seed, picked


class KeywordBankManager:
    """管理 plan / write 双阶段上下文长尾词库的生成、持久化与抽签。"""

    def __init__(self, banks_dir: Path) -> None:
        self.banks_dir = Path(banks_dir)
        self.banks_dir.mkdir(parents=True, exist_ok=True)

    def _bank_path(self, stage: str) -> Path:
        st = stage if stage in VALID_STAGES else "write"
        return self.banks_dir / f"{st}_bank.json"

    def load_bank(self, stage: str) -> dict[str, Any]:
        st = stage if stage in VALID_STAGES else "write"
        path = self._bank_path(st)
        default_preset = "plot_variables" if st == "plan" else "scene_life"
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    data.setdefault("stage", st)
                    data.setdefault("focus_preset", default_preset)
                    data.setdefault("custom_instruction", "")
                    data.setdefault("items", [])
                    data.setdefault("model", "")
                    data.setdefault("updated_at", "")
                    return data
            except Exception:
                pass
        return {
            "stage": st,
            "focus_preset": default_preset,
            "custom_instruction": "",
            "items": [],
            "model": "",
            "updated_at": "",
        }

    def save_bank(
        self,
        stage: str,
        *,
        items: list[str],
        focus_preset: str = "",
        custom_instruction: str = "",
        model: str = "",
    ) -> dict[str, Any]:
        st = stage if stage in VALID_STAGES else "write"
        deduped: list[str] = []
        seen: set[str] = set()
        for x in items:
            s = str(x).strip()
            if s and s not in seen:
                seen.add(s)
                deduped.append(s)
        existing = self.load_bank(st)
        payload = {
            "stage": st,
            "focus_preset": focus_preset or existing.get("focus_preset") or ("plot_variables" if st == "plan" else "scene_life"),
            "custom_instruction": custom_instruction if custom_instruction is not None else existing.get("custom_instruction", ""),
            "items": deduped,
            "count": len(deduped),
            "model": model or existing.get("model", ""),
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        self._bank_path(st).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return payload

    def build_generation_messages(
        self,
        *,
        stage: str,
        context_prompt: str = "",
        user_prompt: str = "",
        plan: OutlinePlan | None = None,
        segment: OutlineSegment | None = None,
        prev_text: str = "",
        tail_context_chars: int = 0,
        focus_preset: str = "",
        custom_instruction: str = "",
        target_count: int = 120,
    ) -> list[dict[str, str]]:
        st = stage if stage in VALID_STAGES else "write"
        presets = FOCUS_PRESETS[st]
        preset_key = focus_preset if focus_preset in presets else next(iter(presets))
        preset_inst = presets[preset_key]["instruction"]

        context_parts: list[str] = []
        if context_prompt.strip():
            context_parts.append(f"## 设定积木块\n{context_prompt.strip()}")
        if user_prompt.strip():
            context_parts.append(f"## 本章剧情构思\n{user_prompt.strip()}")
        if plan is not None and plan.segments:
            seg_lines = []
            for s in plan.segments:
                mark = ""
                if segment is not None:
                    if s.index < segment.index:
                        mark = " [已写]"
                    elif s.index == segment.index:
                        mark = " [本轮即将写作]"
                    else:
                        mark = " [后续未写]"
                seg_lines.append(
                    f"- 第 {s.index} 段{mark}《{s.title}》：{s.plot}"
                    + (f"（细节：{'；'.join(s.key_details[:4])}）" if s.key_details else "")
                )
            context_parts.append(f"## 当前章节细纲（《{plan.chapter_title}》）\n" + "\n".join(seg_lines))

        if segment is not None:
            det = "\n".join(f"- {d}" for d in segment.key_details) if segment.key_details else "- 无额外指定"
            context_parts.append(
                f"## 本轮聚焦段落（第 {segment.index} 段：{segment.title}）\n"
                f"- 出场人物：{'、'.join(segment.characters) if segment.characters else '按设定'}\n"
                f"- 剧情推进：{segment.plot}\n"
                f"- 细节要点：\n{det}"
            )

        cleaned_prev = (prev_text or "").strip()
        if cleaned_prev:
            if tail_context_chars > 0 and len(cleaned_prev) > tail_context_chars:
                shown_prev = cleaned_prev[-tail_context_chars:].lstrip()
                prev_hdr = f"## 本章已写前文（最近 {tail_context_chars} 字，请严格承接其中衣着、道具、环境与情绪状态）"
            else:
                shown_prev = cleaned_prev
                prev_hdr = "## 本章已写前文（完整前文，请严格承接其中已写出的衣着、道具、场景与当下情绪状态）"
            context_parts.append(f"{prev_hdr}\n{shown_prev}")

        if not context_parts:
            context_parts.append("## 当前题材\n通用中文现代/幻想小说创作场景")

        extra_block = ""
        if custom_instruction.strip():
            extra_block = f"\n【用户额外生成提示词（最高优先级，请严格遵循）】：\n{custom_instruction.strip()}\n"

        n = max(30, min(int(target_count), 200))
        focus_target_note = (
            f"请紧扣「第 {segment.index} 段：{segment.title}」及上文刚写出的真实状态来挖掘细节，确保每一个词条都能直接无缝接在已写前文之后。"
            if segment is not None
            else ""
        )
        prompt_text = (
            "\n\n".join(context_parts)
            + "\n\n---\n"
            + f"任务：请一口气生成 {n} 条互不重复的灵感关键词/微距细节短语。{focus_target_note}\n"
            + f"基础方向：{preset_inst}\n"
            + extra_block
            + "严格输出规范：\n"
            + f"1. 数量尽量达到 {n} 条，每条 4~26 字，严禁同义排列组合凑数（例如反复用同一句式只换身体部位或灯光位置）；\n"
            + "2. 前 25 条可为贴合题材的常规细节，从第 26 条往后必须不断下潜到冷门、锋利、出人意料的长尾细节；\n"
            + "3. 严格按 `1. 关键词内容` 格式每行一条纯文本输出，不要分类标题、不要加粗、不要任何开头或结尾说明。"
        )
        return [
            {
                "role": "system",
                "content": "你是擅长挖掘长尾细节与反套路切口的小说素材策划师。请直接按编号逐行输出高质量、不重复的具体细节词条。",
            },
            {"role": "user", "content": prompt_text},
        ]

    def generate_bank(
        self,
        llm: LLMClient,
        *,
        stage: str,
        context_prompt: str = "",
        user_prompt: str = "",
        plan: OutlinePlan | None = None,
        segment: OutlineSegment | None = None,
        prev_text: str = "",
        tail_context_chars: int = 0,
        focus_preset: str = "",
        custom_instruction: str = "",
        target_count: int = 120,
    ) -> dict[str, Any]:
        """调用指定模型生成上下文感知长尾词库；自动给足 max_tokens 并防思考截断。"""
        st = stage if stage in VALID_STAGES else "write"
        messages = self.build_generation_messages(
            stage=st,
            context_prompt=context_prompt,
            user_prompt=user_prompt,
            plan=plan,
            segment=segment,
            prev_text=prev_text,
            tail_context_chars=tail_context_chars,
            focus_preset=focus_preset,
            custom_instruction=custom_instruction,
            target_count=target_count,
        )

        # 给足 max_tokens=12000，防止强思考模型在思考阶段耗尽额度导致正文为空
        raw_text = llm.stream_text(
            messages,
            stage=f"keyword_bank_{st}",
            temperature=0.88,
            max_tokens=12000,
        )
        items = parse_keyword_lines(raw_text)

        # 兜底：若强思考模型依然吐空正文，强制关思考重试 1 次
        if len(items) < 5:
            orig_effort = llm.reasoning_effort
            orig_budget = llm.thinking_budget
            try:
                llm.reasoning_effort = "none"
                llm.thinking_budget = 0
                raw_text = llm.stream_text(
                    messages,
                    stage=f"keyword_bank_{st}",
                    temperature=0.88,
                    max_tokens=8192,
                )
                retry_items = parse_keyword_lines(raw_text)
                if len(retry_items) > len(items):
                    items = retry_items
            finally:
                llm.reasoning_effort = orig_effort
                llm.thinking_budget = orig_budget

        if not items:
            raise RuntimeError("模型未返回有效词条，请尝试切换造词库模型或将词库思考强度设为「轻度/关闭」。")

        return self.save_bank(
            st,
            items=items,
            focus_preset=focus_preset,
            custom_instruction=custom_instruction,
            model=llm.model,
        )
