"""NovelWriter V1 Reborn 端到端轻量流水线。

串联流程：
积木块 (ContextBlockManager)
  → Planner (原生 Tool Calling 拆细纲，可选注入细纲阶段随机长尾词)
  → 逐段纯文本流式写作（积木块 + 整章分镜目录 + 本章完整已写前文 + 本段细纲 + 可选正文长尾种子词）
  → ProseHarness (0 成本静态 Lint + 局部微创手术 + Unified Diff + 自动回滚)
  → 保存结果与量化报告
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from core.context_blocks import ContextBlockManager
from core.llm_client import LLMClient
from core.planner import OutlinePlan, OutlinePlanner, OutlineSegment
from core.prose_harness import HumanAnnotation, ProseHarness, SurgeryResult
from core.prose_linter import LinterConfig, ProseLinter, count_prose_chars, split_paragraphs


@dataclass
class PipelineConfig:
    segment_count: int | None = None
    total_target_words: int | None = None
    tail_context_chars: int = 0  # 0 = 带入本章全部已写前文；>0 = 仅带入最近 N 字
    planner_temperature: float = 0.3
    writer_temperature: float = 0.78
    writer_max_tokens: int = 8192
    surgery_temperature: float = 0.2
    max_surgery_rounds: int = 2
    linter_config: LinterConfig = field(default_factory=LinterConfig)
    annotations: list[HumanAnnotation | dict[str, Any]] = field(default_factory=list)


@dataclass
class SegmentDraft:
    index: int
    title: str
    target_words: int
    actual_chars: int
    text: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PipelineResult:
    chapter_title: str
    total_elapsed_sec: float
    blocks_summary: dict[str, Any]
    plan: OutlinePlan
    segment_drafts: list[SegmentDraft]
    draft_text: str
    final_text: str
    draft_char_count: int
    final_char_count: int
    surgery: SurgeryResult
    llm_metrics: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "chapter_title": self.chapter_title,
            "total_elapsed_sec": self.total_elapsed_sec,
            "draft_char_count": self.draft_char_count,
            "final_char_count": self.final_char_count,
            "blocks_summary": self.blocks_summary,
            "plan": self.plan.model_dump(),
            "segment_drafts": [s.to_dict() for s in self.segment_drafts],
            "surgery": self.surgery.to_dict(),
            "llm_metrics": self.llm_metrics,
            "draft_text": self.draft_text,
            "final_text": self.final_text,
        }

    def save(self, json_path: str | Path, txt_path: str | Path) -> None:
        jp = Path(json_path)
        tp = Path(txt_path)
        jp.parent.mkdir(parents=True, exist_ok=True)
        tp.parent.mkdir(parents=True, exist_ok=True)
        jp.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        tp.write_text(self.final_text, encoding="utf-8")


class NovelPipeline:
    """轻量透明、可观测的端到端小说创作与精修流水线。"""

    def __init__(
        self,
        llm_client: LLMClient,
        block_manager: ContextBlockManager | None = None,
        config: PipelineConfig | None = None,
    ) -> None:
        self.llm = llm_client
        self.blocks = block_manager or ContextBlockManager()
        self.config = config or PipelineConfig()
        self.planner = OutlinePlanner(self.llm)
        self.linter = ProseLinter(self.config.linter_config)
        self.harness = ProseHarness(
            self.llm,
            self.linter,
            max_rounds=self.config.max_surgery_rounds,
        )

    @staticmethod
    def slice_prev_context(full_prev_text: str, limit_chars: int) -> tuple[str, bool]:
        """按上限截取本章已写前文；limit_chars <= 0 表示带入本章全部前文。"""
        cleaned = (full_prev_text or "").strip()
        if not cleaned:
            return "", False
        if limit_chars <= 0 or len(cleaned) <= limit_chars:
            return cleaned, False
        return cleaned[-limit_chars:].lstrip(), True

    def build_writer_system_prompt(self, *, context_prompt: str, plan: OutlinePlan) -> str:
        """构建全章逐字节固定的不可变 system 前缀（最大化 KV Prompt Caching 命中率）。"""
        banned_labels = [label for label, _ in self.config.linter_config.banned_patterns]
        banned_labels.extend(w for w in self.config.linter_config.custom_banned_words if w.strip())
        banned_str = "、".join(f"「{b}」" for b in dict.fromkeys(banned_labels))

        parts: list[str] = [
            (
                "你是一位文笔自然、画面感强的职业中文小说作者。\n"
                "写作基础规范：\n"
                "1. 只输出纯中文小说正文，严禁出现任何 Markdown 标记（#、**、- 列表、代码块）或 HTML 标签（<p>、<br> 等）。\n"
                "2. 严禁输出章节名、小标题、创作说明、段落总结、升华议论或说教。\n"
                "3. 自然分段：每个自然段适中易读，避免超过 300 字的砖头段；对话独立成段或自然衔接动作。\n"
                "4. 中文引号「」或“”必须成对闭合。\n"
                f"5. 严格避免以下禁词与 AI 烂梗：{banned_str}。\n"
                "6. 【核心对话自然度】人物台词必须严格贴合其身份、性格与当下场景：日常/温和/服务业角色说话要有正常的主谓宾、语气词（如“吧、呢、啊、先、这边请”）和生活缓冲感，"
                "严禁写成断断续续、省去主语和语气词的“高冷电报体”或“霸总命令句”（例如把正常的“来，往里间走吧，先坐椅子上把鞋脱了”写成“进去，里间。坐椅子，脱鞋。”）。\n"
                "7. 风格与情绪基调完全以「设定积木块」和「本段细纲」为准，不要擅自套用冷峻、毒舌、文青抒情或压迫感腔调。\n"
                "8. 【严格连续性】写非首段时，必须无缝承接上一轮刚写完的 assistant 正文中已出场的人物衣着、道具位置、环境光线、开关门与伤口状态，绝不擅自改动或遗忘。"
            )
        ]

        if context_prompt.strip():
            parts.append(f"## 设定积木块（全章固定）\n{context_prompt.strip()}")

        # 静态整章分镜目录：去掉动态 [已写]/[当前正在写] 标签，保证各段前缀逐字节 100% 相同！
        if len(plan.segments) > 1:
            dir_lines: list[str] = []
            for s in plan.segments:
                brief_plot = s.plot.replace("\n", " ").strip()
                if len(brief_plot) > 90:
                    brief_plot = brief_plot[:90] + "…"
                dir_lines.append(f"- 第 {s.index} 段《{s.title}》：{brief_plot}")
            parts.append(
                f"## 整章分镜目录（《{plan.chapter_title}》，共 {len(plan.segments)} 段；按顺序逐轮写作，切勿提前偷跑后续段剧情）\n"
                + "\n".join(dir_lines)
            )

        return "\n\n".join(parts)

    def build_segment_turn_prompt(
        self,
        *,
        plan: OutlinePlan,
        segment: OutlineSegment,
        seed_keywords: list[str] | None = None,
        seed_number: int | None = None,
        is_continuation: bool = False,
    ) -> str:
        """构建当前段的单轮 user 写作指令（追加到多轮历史末尾，不破坏前文缓存）。"""
        details_lines = "\n".join(f"- {d}" for d in segment.key_details) if segment.key_details else "- 自然展开场景细节"
        chars_str = "、".join(segment.characters) if segment.characters else "按设定出场"

        parts: list[str] = [
            (
                f"## 本段细纲（第 {segment.index}/{len(plan.segments)} 段：{segment.title}）\n"
                f"- 本段目标字数：约 {segment.target_words} 字（请扎实写满场景细节与人物互动，不要缩水）\n"
                f"- 出场人物：{chars_str}\n"
                f"- 剧情推进：{segment.plot}\n"
                f"- 必须落地的细节：\n{details_lines}"
            )
        ]

        clean_seeds = [k.strip() for k in (seed_keywords or []) if k and k.strip()]
        if clean_seeds:
            seed_label = f"（Seed #{seed_number}）" if seed_number is not None else ""
            kw_str = "、".join(f"「{k}」" for k in clean_seeds)
            parts.append(
                f"## 本段随机灵感关键词{seed_label}\n"
                f"抽中参考词：{kw_str}\n"
                "使用铁律：\n"
                "- 剧情推进、动作顺序与人物状态严格以本段细纲为准，绝不为了塞词篡改剧情或拖慢节奏；\n"
                "- 以上参考词仅用于替换平庸套话、放大画面与感官颗粒度，顺手自然化用其中 1~3 个即可，不合当下具体动作的可直接跳过；\n"
                "- 严禁使用 **加粗**、引号或任何特殊符号刻意高亮这些关键词。"
            )

        if is_continuation:
            parts.append(
                "请无缝承接你上一轮刚写完的正文继续往下写，严格保持前文衣着、道具、位置与人物状态一致，不要重复前文，直接输出本段纯中文小说正文："
            )
        else:
            parts.append("这是本章开篇第一段，请直接切入现场画面输出本段纯中文小说正文（不要任何开场白或标题）：")

        return "\n\n".join(parts)

    def build_writer_messages_multiturn(
        self,
        *,
        context_prompt: str,
        plan: OutlinePlan,
        segment: OutlineSegment,
        prior_turns: list[dict[str, str]] | None = None,
        seed_keywords: list[str] | None = None,
        seed_number: int | None = None,
    ) -> list[dict[str, Any]]:
        """缓存友好的 Append-Only 多轮消息构造：静态 system + 逐轮纯追加 user/assistant 历史。"""
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": self.build_writer_system_prompt(context_prompt=context_prompt, plan=plan)}
        ]

        turns = list(prior_turns or [])
        if turns and self.config.tail_context_chars > 0:
            # 仅当用户显式设置前文字数上限且超限时，裁剪前文以防超长万字章撑爆上下文
            assistant_text = "\n\n".join(t["content"] for t in turns if t.get("role") == "assistant")
            if len(assistant_text) > self.config.tail_context_chars:
                sliced, _ = self.slice_prev_context(assistant_text, self.config.tail_context_chars)
                turns = [
                    {
                        "role": "user",
                        "content": f"以下是本章前面段落已写出的最近 {self.config.tail_context_chars} 字正文，请记住其中的人物与道具状态。",
                    },
                    {"role": "assistant", "content": sliced},
                ]

        messages.extend(turns)
        turn_prompt = self.build_segment_turn_prompt(
            plan=plan,
            segment=segment,
            seed_keywords=seed_keywords,
            seed_number=seed_number,
            is_continuation=bool(turns),
        )
        messages.append({"role": "user", "content": turn_prompt})
        return messages

    def _build_writer_messages(
        self,
        *,
        context_prompt: str,
        plan: OutlinePlan,
        segment: OutlineSegment,
        prev_tail: str,
        seed_keywords: list[str] | None = None,
        seed_number: int | None = None,
    ) -> list[dict[str, Any]]:
        """兼容单段直接传 prev_tail 的调用入口，底层统一使用静态 system 前缀 + assistant 续写轮次。"""
        prev_context, was_truncated = self.slice_prev_context(prev_tail, self.config.tail_context_chars)
        prior_turns: list[dict[str, str]] = []
        if prev_context:
            hdr = (
                f"请确认你已写完本章前文（最近 {self.config.tail_context_chars} 字）："
                if was_truncated
                else "请输出本章前面段落的完整正文："
            )
            prior_turns = [
                {"role": "user", "content": hdr},
                {"role": "assistant", "content": prev_context},
            ]
        return self.build_writer_messages_multiturn(
            context_prompt=context_prompt,
            plan=plan,
            segment=segment,
            prior_turns=prior_turns,
            seed_keywords=seed_keywords,
            seed_number=seed_number,
        )

    def run(
        self,
        user_prompt: str,
        *,
        on_stage: Callable[[str], None] | None = None,
        on_stream_chunk: Callable[[int, str], None] | None = None,
    ) -> PipelineResult:
        t0 = time.perf_counter()

        context_prompt = self.blocks.render_prompt()
        blocks_summary = self.blocks.get_summary()

        # 1. Planner (原生 Tool Calling)
        if on_stage:
            on_stage("planning")
        plan = self.planner.plan(
            user_prompt,
            context_prompt=context_prompt,
            segment_count=self.config.segment_count,
            total_words=self.config.total_target_words,
            temperature=self.config.planner_temperature,
        )

        # 2. 逐段纯文本流式写作（静态不变 system 前缀 + Append-Only 多轮纯追加历史，最大化缓存命中）
        segment_drafts: list[SegmentDraft] = []
        prior_turns: list[dict[str, str]] = []
        for seg in plan.segments:
            if on_stage:
                on_stage(f"writing_segment_{seg.index}")
            messages = self.build_writer_messages_multiturn(
                context_prompt=context_prompt,
                plan=plan,
                segment=seg,
                prior_turns=prior_turns,
            )
            seg_text = self.llm.stream_text(
                messages,
                stage="writing",
                temperature=self.config.writer_temperature,
                max_tokens=self.config.writer_max_tokens,
                on_chunk=(lambda chunk, i=seg.index: on_stream_chunk(i, chunk)) if on_stream_chunk else None,
            )
            cleaned_seg = "\n\n".join(split_paragraphs(seg_text))
            segment_drafts.append(
                SegmentDraft(
                    index=seg.index,
                    title=seg.title,
                    target_words=seg.target_words,
                    actual_chars=count_prose_chars(cleaned_seg),
                    text=cleaned_seg,
                )
            )
            if cleaned_seg:
                prior_turns.append({"role": "user", "content": messages[-1]["content"]})
                prior_turns.append({"role": "assistant", "content": cleaned_seg})

        draft_text = "\n\n".join(s.text for s in segment_drafts if s.text)

        # 3. ProseHarness (0 成本静态 Lint + 局部微创手术 + Diff + 自动回滚)
        if on_stage:
            on_stage("surgery")
        surgery = self.harness.run(
            draft_text,
            annotations=self.config.annotations,
            temperature=self.config.surgery_temperature,
        )

        total_elapsed = round(time.perf_counter() - t0, 3)
        return PipelineResult(
            chapter_title=plan.chapter_title,
            total_elapsed_sec=total_elapsed,
            blocks_summary=blocks_summary,
            plan=plan,
            segment_drafts=segment_drafts,
            draft_text=draft_text,
            final_text=surgery.final_text,
            draft_char_count=count_prose_chars(draft_text),
            final_char_count=count_prose_chars(surgery.final_text),
            surgery=surgery,
            llm_metrics=self.llm.get_metrics_summary(),
        )
