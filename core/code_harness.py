"""Prose-as-Code 完全体 Agentic Harness (ProseCodeHarness)。

把小说审校与精修彻底工程化为标准 Coding Agent Harness：
1. 虚拟文件工作区 (ProseWorkspace)：
   - `manuscript.md`  : 可读写正文主文件（稳定段号 P0..Pn，支持拆段不串号、单段撤回与 Diff）
   - `blocks/*.md`    : 只读设定积木块（角色卡、世界观、文风范例、防 AI 规则、自然对话规则等）
   - `outline.md`     : 只读本章结构化细纲（分镜目标、出场角色、关键细节）
   - `user_prompt.md` : 只读用户创作指令与自定义禁词表
   - `annotations.md` : 只读人工精读批注工单
   - `lint_report.md` : 实时动态刷新的确定性静态体检报告
2. 完整的多轮有状态 Agent Loop：
   - 探索工具：`list_files` / `read_file` / `read_paragraphs` / `grep_search` / `run_analysis`
   - 事务型编辑工具：`edit_manuscript` / `split_paragraph` / `revert_paragraph` / `view_diff`
     每次下刀立即返回精准匹配反馈与本段实时 Lint 复检，若改坏（引入新禁词/引号不闭合/报错反增/字数坍缩）当场拒收并把报错弹回给模型自我修正！
   - CI 门禁提交：`submit_surgery`
     硬门禁核验全局字数、error 级 Lint 清零、人工批注全响应、主动读设定与搜索巡检覆盖，未过门禁自动打回继续修！
3. Prompt Caching 友好：
   - 固定 System Prefix + 严格追加式多轮对话，后续步骤自动高命中 KV Cache。
4. 全程可观测：
   - 支持 `on_event` 回调实时推送每一步思考、工具调用、搜索命中、单段验收与门禁结果。
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from core.context_blocks import ContextBlock
from core.llm_client import LLMClient, ToolCallItem
from core.prose_harness import (
    AppliedOperation,
    HumanAnnotation,
    SurgeryResult,
    SurgeryRoundReport,
    _normalize_annotations,
    make_unified_diff,
)
from core.prose_linter import (
    LintIssue,
    LintReport,
    ProseLinter,
    count_prose_chars,
    split_paragraphs,
)

# 常见 AI 腔高频修饰语/微动作/说教总结尾句探针（用于 run_analysis 主动巡检）
_AI_TIC_WORDS: list[str] = [
    "微微", "轻轻", "缓缓", "淡淡", "不由得", "不禁", "一丝", "一抹", "仿佛", "似乎",
    "眼底", "眸光", "嘴角", "指尖", "深吸一口气", "空气仿佛", "瞬间", "下意识",
    "某种", "难以言喻", "若有所思", "意味深长", "不动声色", "微微一顿", "轻笑一声",
]

_PREACHY_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("不仅……更……总结腔", re.compile(r"不仅[^。！？\n]{1,22}更")),
    ("那一刻她/他明白", re.compile(r"(?:那一刻|这一刻|突然之间)[，,][^。！？\n]{0,12}(?:明白|意识到|懂得)")),
    ("仿佛在诉说/宣告", re.compile(r"(?:仿佛|好像|似乎)在(?:诉说|宣告|提醒|见证)")),
    ("命运/时代宏大总结", re.compile(r"(?:命运的齿轮|某种难以言喻|悄然改变|埋下了伏笔)")),
]

_QUOTE_EXTRACT_RE = re.compile(r"“([^”\n]{1,180})”|「([^」\n]{1,180})」")
_STACCATO_DIALOGUE_RE = re.compile(
    r"^(?:[\u4e00-\u9fff]{1,6}[，,。！!？?]\s*){3,}[\u4e00-\u9fff]{0,6}[。！!？?]?$"
)


CODE_HARNESS_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": "列出当前小说审校工作区中的全部文件（正文、设定积木 blocks/*.md、细纲 outline.md、用户输入 user_prompt.md、批注 annotations.md、实时体检 lint_report.md）。",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "按行读取工作区中任意文件内容（如 blocks/02_characters.md、outline.md、user_prompt.md、lint_report.md、annotations.md、manuscript.md）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "工作区相对路径，如 'user_prompt.md'、'outline.md'、'lint_report.md'、'blocks/04_anti_ai_rules.md'、'manuscript.md'",
                    },
                    "start_line": {
                        "type": "integer",
                        "description": "起始行号（1-based，默认 1）",
                        "default": 1,
                    },
                    "end_line": {
                        "type": "integer",
                        "description": "结束行号（1-based，包含，默认 120）",
                        "default": 120,
                    },
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_paragraphs",
            "description": "按稳定段号 P{idx} 精准跳转读取正文 manuscript.md 中多个指定段落及其邻近上下文（每次最多 15 个段号，适合长章精准定位）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "para_indices": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "description": "需要查看的段落编号列表（如 [1, 21, 27, 35]）",
                    },
                    "context_radius": {
                        "type": "integer",
                        "description": "每个目标段前后附带的邻近段落数（0~2，默认 1）",
                        "default": 1,
                    },
                },
                "required": ["para_indices"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "grep_search",
            "description": "使用正则或关键词主动全文检索工作区文件（默认检索 manuscript.md，也可搜 'blocks'、'outline.md' 或 'all'），返回命中段号 [P{idx}] 与片段，用于自主排查脚本漏网的 AI 口头禅、重复动作、霸总短句、称呼错误或人设矛盾。",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {
                        "type": "string",
                        "description": "正则表达式或关键词（如 '微微|轻轻|缓缓'、'不是.{1,15}而是'、'——'）",
                    },
                    "path": {
                        "type": "string",
                        "description": "检索目标：'manuscript.md'（默认）、'blocks'、具体文件路径或 'all'",
                        "default": "manuscript.md",
                    },
                    "is_regex": {
                        "type": "boolean",
                        "description": "是否按正则匹配（默认 true）",
                        "default": True,
                    },
                    "max_matches": {
                        "type": "integer",
                        "description": "最多返回命中条数（1~60，默认 35）",
                        "default": 35,
                    },
                },
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_analysis",
            "description": "运行确定性正文分析脚本：'lint'（最新全量静态体检）、'repetition'（全章高频词/AI口癖密度统计）、'dialogue'（抽取对白并定位霸总截断短句）、'rhythm'（节奏/砖头段/破折号/说教尾句密度）、'custom_regex'（自定义正则统计）、'stats'（字数与改动统计）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "check": {
                        "type": "string",
                        "enum": ["lint", "repetition", "dialogue", "rhythm", "custom_regex", "stats"],
                        "description": "分析脚本类型",
                    },
                    "custom_pattern": {
                        "type": "string",
                        "description": "仅当 check='custom_regex' 时必填：自定义的 Python 正则表达式",
                    },
                },
                "required": ["check"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_manuscript",
            "description": "对指定段号 P{para_index} 执行事务型微创替换。工具会当场校验精确匹配、字数保护并重跑本段 Lint；若引入新报错将自动拒收并反馈原因，方便立刻重写。同一轮可并行调用多个 edit_manuscript。",
            "parameters": {
                "type": "object",
                "properties": {
                    "para_index": {
                        "type": "integer",
                        "description": "目标段落稳定编号（如 21 表示 [P21]）",
                    },
                    "old_text": {
                        "type": "string",
                        "description": "该段当前正文中的精确子串（需完整唯一，不含 [P21] 标签）",
                    },
                    "new_text": {
                        "type": "string",
                        "description": "替换后的纯中文小说正文片段（严禁 Markdown/HTML 标记，严禁机械删词敷衍）",
                    },
                    "reason": {
                        "type": "string",
                        "description": "简洁说明本次修改解决的问题（如：修复隐性否定转折 / 改写霸总截断腔 / 消解高频复读词）",
                    },
                    "category": {
                        "type": "string",
                        "enum": ["lint", "semantic", "annotation", "followup"],
                        "description": "问题来源：lint（静态体检报错）、semantic（自主搜寻发现的语义/文风/人设问题）、annotation（人工批注）、followup（用户在继续对话中提出的新要求）",
                        "default": "lint",
                    },
                },
                "required": ["para_index", "old_text", "new_text", "reason"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "split_paragraph",
            "description": "将指定段号 P{para_index} 的过长砖头段拆分为两个自然段（保持其余段号不变，忠实保留原有剧情与字数）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "para_index": {
                        "type": "integer",
                        "description": "目标段落稳定编号",
                    },
                    "first_part": {
                        "type": "string",
                        "description": "拆分后的第一段完整正文",
                    },
                    "second_part": {
                        "type": "string",
                        "description": "拆分后的第二段完整正文",
                    },
                    "reason": {
                        "type": "string",
                        "description": "拆分位置与原因",
                    },
                },
                "required": ["para_index", "first_part", "second_part", "reason"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "revert_paragraph",
            "description": "撤销对指定段号 P{para_index} 的所有修改，恢复为手术前原稿。",
            "parameters": {
                "type": "object",
                "properties": {
                    "para_index": {
                        "type": "integer",
                        "description": "要回滚的段落稳定编号",
                    },
                },
                "required": ["para_index"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "view_diff",
            "description": "查看当前已修改段落的 Unified Diff 与改动统计（可指定单段或查看全章摘要）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "para_index": {
                        "type": "integer",
                        "description": "可选：只查看某一段的 Diff；省略则返回全章 Diff 摘要",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "submit_surgery",
            "description": "提交最终微创手术验收（带硬门禁校验：将核查 error 级报错是否清零、人工批注是否全部处理、是否已完成主动设定核对与语义搜寻、字数是否稳定；未通过门禁将被打回并给出剩余待修清单）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "summary": {
                        "type": "string",
                        "description": "简明总结本次完成的静态修复与自主语义巡检修复",
                    },
                    "waived_issues": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "可选：如确有极少数 warning 级告警属于刻意修辞而保留，在此逐条说明段号与理由（如 'P42: 角色口吃打断破折号刻意保留'）",
                    },
                },
                "required": ["summary"],
            },
        },
    },
]


@dataclass
class AgentTraceEvent:
    step: int
    kind: str  # "step_start" | "thought" | "tool_call" | "tool_result" | "gate_reject" | "done"
    tool: str = ""
    summary: str = ""
    detail: str = ""
    ok: bool = True
    elapsed_sec: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _render_outline_markdown(plan: dict[str, Any] | None) -> str:
    if not plan or not isinstance(plan, dict):
        return "# 本章细纲\n\n（当前未提供结构化细纲）\n"
    title = str(plan.get("chapter_title") or "未命名章节").strip()
    total_words = plan.get("total_target_words") or 0
    lines = [f"# 本章细纲：{title}", f"- 目标总字数：{total_words} 字", ""]
    for seg in plan.get("segments") or []:
        if not isinstance(seg, dict):
            continue
        idx = seg.get("index", "?")
        stitle = seg.get("title", "")
        words = seg.get("target_words", "")
        chars = "、".join(str(c) for c in (seg.get("characters") or []))
        plot = str(seg.get("plot") or "").strip()
        details = seg.get("key_details") or []
        lines.append(f"## 第 {idx} 段：{stitle}（目标 {words} 字）")
        if chars:
            lines.append(f"- 出场角色：{chars}")
        if plot:
            lines.append(f"- 剧情推进：{plot}")
        if details:
            lines.append("- 关键细节：")
            for d in details:
                lines.append(f"  - {d}")
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def _render_user_prompt_markdown(
    *,
    chapter_title: str,
    user_prompt: str,
    custom_banned_words: list[str],
) -> str:
    lines = ["# 用户创作指令与审校红线", ""]
    if chapter_title:
        lines.append(f"- 章节标题：{chapter_title}")
    if custom_banned_words:
        lines.append(f"- 自定义禁词：{', '.join(custom_banned_words)}")
    lines.append("")
    lines.append("## 用户原始创作需求")
    lines.append(user_prompt.strip() if user_prompt.strip() else "（用户未填写额外需求提示词）")
    return "\n".join(lines).strip() + "\n"


def _render_annotations_markdown(annotations: list[HumanAnnotation]) -> str:
    if not annotations:
        return "# 人类精读批注\n\n（当前无人工批注）\n"
    lines = [f"# 人类精读批注（共 {len(annotations)} 条，必须全部回应处理）", ""]
    for idx, ann in enumerate(annotations, start=1):
        lines.append(f"{idx}. [P{ann.para_index}] {ann.comment}")
    return "\n".join(lines).strip() + "\n"


def _parse_para_index(raw: Any) -> int:
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw
    s = str(raw or "").strip()
    if s.startswith(("P", "p")):
        s = s[1:].strip()
    try:
        return int(s)
    except Exception:
        return -1


class ProseWorkspace:
    """将小说正文、积木块、细纲、用户输入、人工批注与实时体检报告挂载为可交互虚拟文件系统。"""

    def __init__(
        self,
        text: str,
        linter: ProseLinter,
        *,
        blocks: list[ContextBlock] | None = None,
        plan: dict[str, Any] | None = None,
        user_prompt: str = "",
        chapter_title: str = "",
        custom_banned_words: list[str] | None = None,
        annotations: list[HumanAnnotation] | None = None,
    ) -> None:
        self.linter = linter
        self.original_paragraphs: list[str] = split_paragraphs(text)
        self.original_text: str = "\n\n".join(self.original_paragraphs)
        # 稳定段号槽位：key 始终为初始段号 0..N-1，即使某段被 split 也不会导致后续段号漂移
        self.slots: dict[int, list[str]] = {
            i: [p] for i, p in enumerate(self.original_paragraphs)
        }
        self.annotations: list[HumanAnnotation] = list(annotations or [])
        self.touched_paragraphs: set[int] = set()
        self.edit_history: list[AppliedOperation] = []

        # 只读上下文文件表
        self.static_files: dict[str, str] = {}
        self.static_files["user_prompt.md"] = _render_user_prompt_markdown(
            chapter_title=chapter_title,
            user_prompt=user_prompt,
            custom_banned_words=list(custom_banned_words or []),
        )
        self.static_files["outline.md"] = _render_outline_markdown(plan)
        self.static_files["annotations.md"] = _render_annotations_markdown(self.annotations)

        self.block_paths: list[str] = []
        for blk in sorted((blocks or []), key=lambda b: (b.priority, b.name)):
            if not blk.enabled:
                continue
            fname = blk.path.name if getattr(blk, "path", None) else f"{blk.name}.md"
            vpath = f"blocks/{fname}"
            body = (
                f"# 设定积木：{blk.title} (name={blk.name}, priority={blk.priority})\n\n"
                f"{blk.content.strip()}\n"
            )
            self.static_files[vpath] = body
            self.block_paths.append(vpath)

    def render_manuscript(self) -> str:
        parts: list[str] = []
        for i in range(len(self.original_paragraphs)):
            for seg in self.slots[i]:
                if seg.strip():
                    parts.append(seg.strip())
        return "\n\n".join(parts)

    def lint_with_stable_ids(self) -> tuple[LintReport, list[tuple[int, LintIssue]]]:
        """运行确定性 Linter 并将每条报错映射回稳定段号 P{idx}。"""
        flat_paras: list[str] = []
        flat_to_slot: list[int] = []
        for i in range(len(self.original_paragraphs)):
            for seg in self.slots[i]:
                if seg.strip():
                    flat_paras.append(seg.strip())
                    flat_to_slot.append(i)
        full_text = "\n\n".join(flat_paras)
        report = self.linter.lint(full_text)
        mapped: list[tuple[int, LintIssue]] = []
        for iss in report.issues:
            slot_id = flat_to_slot[iss.para_index] if 0 <= iss.para_index < len(flat_to_slot) else iss.para_index
            mapped.append((slot_id, iss))
        return report, mapped

    def render_lint_report_md(self) -> str:
        report, mapped = self.lint_with_stable_ids()
        if report.total_count == 0:
            return (
                "# 静态确定性体检报告 (lint_report.md)\n\n"
                "当前 0 条静态报错（error=0, warning=0）。\n"
                "注意：静态正则仅覆盖格式/禁词/否定转折/破折号，请务必结合设定积木、细纲与用户输入，主动运行 `run_analysis` 与 `grep_search` 巡检脚本抓不到的语义与文风问题。\n"
            )
        by_rule: Counter[str] = Counter(iss.rule for _, iss in mapped)
        lines = [
            f"# 静态确定性体检报告 (共 {report.total_count} 条：error={report.error_count}, warning={report.warning_count})",
            "规则分布：" + "，".join(f"{r}={c}" for r, c in by_rule.most_common()),
            "",
        ]
        for idx, (slot_id, iss) in enumerate(mapped, start=1):
            lines.append(
                f"{idx}. [P{slot_id}] ({iss.severity}/{iss.rule}) {iss.message} | 片段: {iss.snippet}"
            )
        return "\n".join(lines).strip() + "\n"

    def _render_manuscript_lines(self) -> list[str]:
        lines: list[str] = []
        for i in range(len(self.original_paragraphs)):
            segs = self.slots[i]
            if len(segs) == 1:
                lines.append(f"[P{i}] {segs[0]}")
            else:
                for sub_i, seg in enumerate(segs, start=1):
                    tag = f"[P{i}]" if sub_i == 1 else f"[P{i}.{sub_i}]"
                    lines.append(f"{tag} {seg}")
        return lines

    def list_files(self) -> str:
        report, _ = self.lint_with_stable_ids()
        cur_text = self.render_manuscript()
        cur_chars = count_prose_chars(cur_text)
        orig_chars = count_prose_chars(self.original_text)
        lines = [
            "工作区文件列表：",
            f"- manuscript.md  ({len(self.original_paragraphs)} 段, 当前 {cur_chars} 字 / 原稿 {orig_chars} 字, 已改 {len(self.touched_paragraphs)} 段) [可编辑]",
            f"- lint_report.md (实时动态刷新：当前 {report.total_count} 条报错：error={report.error_count}, warning={report.warning_count}) [只读]",
            f"- annotations.md ({len(self.annotations)} 条人工精读批注) [只读]",
            f"- user_prompt.md ({len(self.static_files['user_prompt.md'])} 字符) [只读]",
            f"- outline.md     ({len(self.static_files['outline.md'])} 字符) [只读]",
        ]
        for bp in self.block_paths:
            lines.append(f"- {bp} ({len(self.static_files[bp])} 字符) [只读设定积木]")
        if not self.block_paths:
            lines.append("- blocks/ (无已启用设定积木)")
        return "\n".join(lines)

    def read_file(self, path: str, start_line: int = 1, end_line: int = 120) -> str:
        norm = path.strip().lstrip("./").replace("\\", "/")
        start = max(1, int(start_line or 1))
        end = max(start, min(start + 199, int(end_line or (start + 119))))

        if norm == "manuscript.md":
            all_lines = self._render_manuscript_lines()
        elif norm == "lint_report.md":
            all_lines = self.render_lint_report_md().splitlines()
        elif norm in self.static_files:
            all_lines = self.static_files[norm].splitlines()
        else:
            # 容错：允许直接写积木文件名
            if f"blocks/{norm}" in self.static_files:
                norm = f"blocks/{norm}"
                all_lines = self.static_files[norm].splitlines()
            else:
                avail = ["manuscript.md", "lint_report.md", "annotations.md", "user_prompt.md", "outline.md"] + self.block_paths
                return f"错误：文件 '{path}' 不存在。可用文件：{', '.join(avail)}"

        total = len(all_lines)
        if total == 0:
            return f"=== {norm}（空文件）==="
        if start > total:
            return f"=== {norm}（共 {total} 行，请求的起始行 {start} 超出范围）==="
        clipped_end = min(end, total)
        body = "\n".join(
            f"{ln:>4d} | {all_lines[ln - 1]}" for ln in range(start, clipped_end + 1)
        )
        more = f"（还有第 {clipped_end + 1}~{total} 行未读）" if clipped_end < total else "（已到文件末尾）"
        return f"=== {norm} [L{start}..L{clipped_end} / 共 {total} 行] {more} ===\n{body}"

    def read_paragraphs(self, para_indices: list[int], context_radius: int = 1) -> str:
        n = len(self.original_paragraphs)
        radius = max(0, min(int(context_radius), 2))
        targets = sorted({int(i) for i in para_indices if isinstance(i, int) and 0 <= int(i) < n})
        if not targets:
            return f"错误：未提供有效段号（有效范围 0..{max(0, n - 1)}）。"
        if len(targets) > 16:
            targets = targets[:16]
            trunc_note = "（单次最多读取 16 个目标段，已截断前 16 个）\n"
        else:
            trunc_note = ""

        _, mapped_issues = self.lint_with_stable_ids()
        issues_by_slot: dict[int, list[LintIssue]] = {}
        for slot_id, iss in mapped_issues:
            issues_by_slot.setdefault(slot_id, []).append(iss)
        anns_by_slot: dict[int, list[HumanAnnotation]] = {}
        for ann in self.annotations:
            anns_by_slot.setdefault(ann.para_index, []).append(ann)

        ranges: list[tuple[int, int]] = []
        for idx in targets:
            lo = max(0, idx - radius)
            hi = min(n - 1, idx + radius)
            if ranges and lo <= ranges[-1][1] + 1:
                ranges[-1] = (ranges[-1][0], max(ranges[-1][1], hi))
            else:
                ranges.append((lo, hi))

        target_set = set(targets)
        blocks: list[str] = []
        for lo, hi in ranges:
            lines = [f"--- 段落区间 P{lo}..P{hi} ---"]
            for p_idx in range(lo, hi + 1):
                mark = " [目标]" if p_idx in target_set else " [上下文]"
                joined_slot = "\n".join(self.slots[p_idx])
                lines.append(f"[P{p_idx}]{mark}\n{joined_slot}")
                for iss in issues_by_slot.get(p_idx, []):
                    lines.append(f"  ! LINT({iss.severity}/{iss.rule}): {iss.message} | 片段: {iss.snippet}")
                for ann in anns_by_slot.get(p_idx, []):
                    lines.append(f"  * 人工批注: {ann.comment}")
            blocks.append("\n".join(lines))
        return trunc_note + "\n\n".join(blocks)

    def grep_search(
        self,
        pattern: str,
        path: str = "manuscript.md",
        is_regex: bool = True,
        max_matches: int = 35,
    ) -> str:
        if not pattern:
            return "错误：pattern 不能为空。"
        limit = max(1, min(int(max_matches or 35), 60))
        try:
            rx = re.compile(pattern if is_regex else re.escape(pattern))
        except re.error as e:
            return f"正则表达式语法错误：{e}。请修正 pattern 后重试。"

        norm = (path or "manuscript.md").strip().lstrip("./").replace("\\", "/")
        hits: list[str] = []
        total_hits = 0

        def _search_manuscript() -> None:
            nonlocal total_hits
            for i in range(len(self.original_paragraphs)):
                txt = "\n".join(self.slots[i])
                for m in rx.finditer(txt):
                    total_hits += 1
                    if len(hits) < limit:
                        lo = max(0, m.start() - 22)
                        hi = min(len(txt), m.end() + 26)
                        snippet = txt[lo:hi].replace("\n", " / ")
                        hits.append(f"[manuscript.md P{i}] 命中 `{m.group(0)}` -> …{snippet}…")

        def _search_static(fpath: str) -> None:
            nonlocal total_hits
            content = self.static_files.get(fpath, "")
            for ln, line in enumerate(content.splitlines(), start=1):
                m = rx.search(line)
                if m:
                    total_hits += 1
                    if len(hits) < limit:
                        hits.append(f"[{fpath}:L{ln}] {line.strip()[:120]}")

        if norm in ("manuscript.md", "manuscript"):
            _search_manuscript()
        elif norm in ("blocks", "blocks/"):
            for bp in self.block_paths:
                _search_static(bp)
        elif norm == "all":
            _search_manuscript()
            for fpath in ["user_prompt.md", "outline.md", "annotations.md"] + self.block_paths:
                _search_static(fpath)
        elif norm in self.static_files:
            _search_static(norm)
        elif f"blocks/{norm}" in self.static_files:
            _search_static(f"blocks/{norm}")
        else:
            return f"错误：检索路径 '{path}' 不存在。"

        if total_hits == 0:
            return f"grep_search(`{pattern}` in {norm})：0 处命中。"
        header = f"grep_search(`{pattern}` in {norm})：共命中 {total_hits} 处" + (
            f"（展示前 {len(hits)} 处）" if total_hits > len(hits) else ""
        )
        return header + "\n" + "\n".join(hits)

    def run_analysis(self, check: str, custom_pattern: str | None = None) -> str:
        if check == "lint":
            return self.render_lint_report_md()

        if check == "stats":
            cur_text = self.render_manuscript()
            cur_chars = count_prose_chars(cur_text)
            orig_chars = count_prose_chars(self.original_text)
            delta = cur_chars - orig_chars
            pct = round(delta / max(orig_chars, 1) * 100, 1)
            report, _ = self.lint_with_stable_ids()
            return (
                f"正文统计：当前 {cur_chars} 字（原稿 {orig_chars} 字，变化 {delta:+d} 字 / {pct:+.1f}%）\n"
                f"已修改段落数：{len(self.touched_paragraphs)}（段号：{sorted(self.touched_paragraphs)[:30]}）\n"
                f"当前剩余 Lint：{report.total_count}（error={report.error_count}, warning={report.warning_count}）"
            )

        if check == "repetition":
            # 1) AI 高频口癖/微动作词全章分布
            tic_stats: list[tuple[str, int, list[int]]] = []
            for w in _AI_TIC_WORDS:
                p_ids: list[int] = []
                cnt = 0
                for i in range(len(self.original_paragraphs)):
                    txt = "\n".join(self.slots[i])
                    c = txt.count(w)
                    if c > 0:
                        cnt += c
                        p_ids.append(i)
                if cnt >= 3:
                    tic_stats.append((w, cnt, p_ids))
            tic_stats.sort(key=lambda x: x[1], reverse=True)

            # 2) 全章高频 2~3 字实词短语 Top 15（过滤停用词）
            gram_counter: Counter[str] = Counter()
            gram_paras: dict[str, list[int]] = {}
            stop = self.linter._stop_grams
            for i in range(len(self.original_paragraphs)):
                txt = "\n".join(self.slots[i])
                seen_in_p: set[str] = set()
                for run in re.findall(r"[\u4e00-\u9fff]{2,}", txt):
                    for n in (3, 2):
                        if len(run) < n:
                            continue
                        for pos in range(len(run) - n + 1):
                            g = run[pos : pos + n]
                            if len(set(g)) == 1 or g in stop:
                                continue
                            gram_counter[g] += 1
                            if g not in seen_in_p:
                                seen_in_p.add(g)
                                gram_paras.setdefault(g, []).append(i)

            lines = ["=== 全章高频 AI 口癖 / 修饰语密度 ==="]
            if tic_stats:
                for w, cnt, pids in tic_stats[:18]:
                    sample_p = ", ".join(f"P{p}" for p in pids[:10]) + ("…" if len(pids) > 10 else "")
                    lines.append(f"- 「{w}」出现 {cnt} 次（分布：{sample_p}）")
            else:
                lines.append("（未发现明显过密的常见 AI 修饰语口癖）")

            lines.append("\n=== 全章高频 2~3 字短语 Top 15（可重点排查无意识复读） ===")
            shown = 0
            for g, cnt in gram_counter.most_common(40):
                if cnt < 5:
                    break
                if any(g == t[0] for t in tic_stats[:18]):
                    continue
                pids = gram_paras.get(g, [])
                sample_p = ", ".join(f"P{p}" for p in pids[:8]) + ("…" if len(pids) > 8 else "")
                lines.append(f"- 「{g}」{cnt} 次（分布：{sample_p}）")
                shown += 1
                if shown >= 15:
                    break
            return "\n".join(lines)

        if check == "dialogue":
            staccato_hits: list[str] = []
            all_dialogues: list[str] = []
            for i in range(len(self.original_paragraphs)):
                txt = "\n".join(self.slots[i])
                for m in _QUOTE_EXTRACT_RE.finditer(txt):
                    q = (m.group(1) or m.group(2) or "").strip()
                    if not q:
                        continue
                    all_dialogues.append(f"[P{i}] 「{q[:70]}」")
                    # 检测霸总式连续极短截断句（如「进去，里间。坐椅子，脱鞋。」）
                    clauses = [c.strip() for c in re.split(r"[，,。！!？?、；;]+", q) if c.strip()]
                    if (
                        len(clauses) >= 3
                        and sum(len(c) for c in clauses) / len(clauses) <= 4.2
                        and max(len(c) for c in clauses) <= 7
                    ) or _STACCATO_DIALOGUE_RE.match(q):
                        staccato_hits.append(f"[P{i}] 疑似截断/命令式冷漠短句：「{q}」")

            lines = [f"=== 全章对白诊断（共抽取 {len(all_dialogues)} 句对白） ==="]
            if staccato_hits:
                lines.append(f"疑似霸总式截断/碎片冷漠对白（{len(staccato_hits)} 处，请结合人设判断是否生硬）：")
                lines.extend(f"- {h}" for h in staccato_hits[:20])
            else:
                lines.append("未检测到明显的高密度 3+ 连短句截断对白。")
            lines.append("\n对白抽样（便于核对人物口吻是否符合设定积木与自然对话规则）：")
            step = max(1, len(all_dialogues) // 18) if all_dialogues else 1
            for item in all_dialogues[::step][:18]:
                lines.append(f"  {item}")
            return "\n".join(lines)

        if check == "rhythm":
            lengths = [count_prose_chars("\n".join(self.slots[i])) for i in range(len(self.original_paragraphs))]
            bricks = [(i, l) for i, l in enumerate(lengths) if l > self.linter.config.max_paragraph_chars]
            full_text = self.render_manuscript()
            dash_cnt = full_text.count("——")
            ellip_cnt = full_text.count("……")
            excl_cnt = full_text.count("！") + full_text.count("!")
            preachy_hits: list[str] = []
            for i in range(len(self.original_paragraphs)):
                txt = "\n".join(self.slots[i])
                for label, rx in _PREACHY_PATTERNS:
                    m = rx.search(txt)
                    if m:
                        preachy_hits.append(f"[P{i}] ({label}) {m.group(0)}")

            # 连续 >= 5 段都是超短碎段（<= 22 字）
            short_runs: list[str] = []
            run_start = None
            for i, l in enumerate(lengths):
                if 0 < l <= 22:
                    if run_start is None:
                        run_start = i
                else:
                    if run_start is not None and i - run_start >= 5:
                        short_runs.append(f"P{run_start}..P{i - 1}（连续 {i - run_start} 个超短碎段）")
                    run_start = None
            if run_start is not None and len(lengths) - run_start >= 5:
                short_runs.append(f"P{run_start}..P{len(lengths) - 1}（连续 {len(lengths) - run_start} 个超短碎段）")

            lines = [
                "=== 段落节奏与标点密度诊断 ===",
                f"- 总段数：{len(lengths)}，平均每段 {round(sum(lengths)/max(len(lengths),1), 1)} 字",
                f"- 标点密度：破折号「——」{dash_cnt} 次 | 省略号「……」{ellip_cnt} 次 | 感叹号 {excl_cnt} 次",
                f"- 砖头段（>{self.linter.config.max_paragraph_chars}字）：{len(bricks)} 段"
                + (f"（{', '.join(f'P{i}({l}字)' for i, l in bricks[:10])}）" if bricks else ""),
                f"- 连续超短碎段簇：{len(short_runs)} 处" + (f"（{'; '.join(short_runs[:6])}）" if short_runs else ""),
            ]
            if preachy_hits:
                lines.append(f"- 疑似 AI 说教/宏大总结句（{len(preachy_hits)} 处）：")
                lines.extend(f"  - {h}" for h in preachy_hits[:15])
            else:
                lines.append("- 未命中明显说教总结模板句。")
            return "\n".join(lines)

        if check == "custom_regex":
            if not custom_pattern:
                return "错误：check='custom_regex' 必须提供 custom_pattern。"
            return self.grep_search(custom_pattern, path="manuscript.md", is_regex=True, max_matches=40)

        return f"未知分析类型：{check}"

    def edit_manuscript(
        self,
        para_index: int,
        old_text: str,
        new_text: str,
        reason: str,
        category: str = "lint",
    ) -> tuple[bool, str, AppliedOperation]:
        n = len(self.original_paragraphs)
        args = {
            "para_index": para_index,
            "old_text": old_text,
            "new_text": new_text,
            "reason": reason,
            "category": category if category in ("lint", "semantic", "annotation", "followup") else "lint",
        }
        if not isinstance(para_index, int) or not (0 <= para_index < n):
            msg = f"段号 P{para_index} 越界（有效范围 0..{max(0, n - 1)}）"
            op = AppliedOperation(tool="replace_text", args=args, applied=False, detail=msg)
            self.edit_history.append(op)
            return False, msg, op

        if not old_text or old_text == new_text:
            msg = "old_text 为空或与 new_text 完全一致，未执行修改"
            op = AppliedOperation(tool="replace_text", args=args, applied=False, detail=msg)
            self.edit_history.append(op)
            return False, msg, op

        segs = self.slots[para_index]
        hit_sub = -1
        for s_i, seg in enumerate(segs):
            if old_text in seg:
                hit_sub = s_i
                break

        if hit_sub == -1:
            # 帮模型诊断是不是邻近段号标偏了
            hint = ""
            for delta in (-1, 1, -2, 2):
                cand = para_index + delta
                if 0 <= cand < n and any(old_text in s for s in self.slots[cand]):
                    hint = f"（提示：该文本实际位于相邻段落 P{cand}！）"
                    break
            cur_para = "\n".join(segs)
            msg = f"未在 P{para_index} 中精确匹配到 old_text{hint}。P{para_index} 当前原文为：\n{cur_para}"
            op = AppliedOperation(tool="replace_text", args=args, applied=False, detail=f"P{para_index} 未匹配 old_text")
            self.edit_history.append(op)
            return False, msg, op

        before_seg = segs[hit_sub]
        after_seg = before_seg.replace(old_text, new_text, 1)

        # 单段防删空保护（除非明确为人工批注或用户继续对话要求的精简）
        b_chars = count_prose_chars(before_seg)
        a_chars = count_prose_chars(after_seg)
        if category not in ("annotation", "followup") and b_chars >= 30 and (b_chars - a_chars) / b_chars > 0.45:
            msg = (
                f"已拒收：P{para_index} 改后字数从 {b_chars} 骤降至 {a_chars}（跌幅超过 45%）。"
                "请用小说笔法重写保留画面与情绪张力，严禁大段删字。"
            )
            op = AppliedOperation(tool="replace_text", args=args, applied=False, detail=msg)
            self.edit_history.append(op)
            return False, msg, op

        # 当场对本段跑 ProseLinter 即时验收！严禁引入任何新类型 error 或导致总报错数上升
        before_lint = self.linter.lint(before_seg)
        after_lint = self.linter.lint(after_seg)
        before_err_by_rule = Counter(i.rule for i in before_lint.issues if i.severity == "error")
        after_err_by_rule = Counter(i.rule for i in after_lint.issues if i.severity == "error")
        introduced_new_error = any(
            cnt > before_err_by_rule.get(rule, 0) for rule, cnt in after_err_by_rule.items()
        )
        if introduced_new_error or after_lint.error_count > before_lint.error_count or after_lint.total_count > before_lint.total_count:
            new_msgs = "; ".join(f"[{i.severity}/{i.rule}] {i.message} ({i.snippet})" for i in after_lint.issues)
            msg = (
                f"已拒收：P{para_index} 替换后引入了新的/更多 Lint 报错（{before_lint.total_count} → {after_lint.total_count}）："
                f"{new_msgs}。请换一种纯中文小说写法重新调用 edit_manuscript。"
            )
            op = AppliedOperation(tool="replace_text", args=args, applied=False, detail=msg)
            self.edit_history.append(op)
            return False, msg, op

        # 验收通过 -> 事务提交
        segs[hit_sub] = after_seg
        self.touched_paragraphs.add(para_index)
        global_report, _ = self.lint_with_stable_ids()
        remain_note = ""
        if after_lint.total_count > 0:
            rem = "; ".join(f"{i.rule}:{i.snippet}" for i in after_lint.issues)
            remain_note = f"；注意本段仍有 {after_lint.total_count} 条残余 Lint({rem})"
        detail = f"P{para_index} 修改生效（字数 {b_chars}→{a_chars}，本段 Lint {before_lint.total_count}→{after_lint.total_count}{remain_note}；全章剩余 Lint {global_report.total_count}）"
        op = AppliedOperation(tool="replace_text", args=args, applied=True, detail=detail)
        self.edit_history.append(op)
        return True, detail, op

    def split_paragraph(
        self,
        para_index: int,
        first_part: str,
        second_part: str,
        reason: str,
    ) -> tuple[bool, str, AppliedOperation]:
        n = len(self.original_paragraphs)
        args = {
            "para_index": para_index,
            "first_part": first_part,
            "second_part": second_part,
            "reason": reason,
            "category": "lint",
        }
        if not isinstance(para_index, int) or not (0 <= para_index < n):
            msg = f"段号 P{para_index} 越界"
            op = AppliedOperation(tool="split_paragraph", args=args, applied=False, detail=msg)
            self.edit_history.append(op)
            return False, msg, op
        if not first_part.strip() or not second_part.strip():
            msg = "first_part 与 second_part 均不能为空"
            op = AppliedOperation(tool="split_paragraph", args=args, applied=False, detail=msg)
            self.edit_history.append(op)
            return False, msg, op

        before_joined = "\n\n".join(self.slots[para_index])
        b_chars = count_prose_chars(before_joined)
        candidate = f"{first_part.strip()}\n\n{second_part.strip()}"
        a_chars = count_prose_chars(candidate)
        if b_chars >= 40 and abs(b_chars - a_chars) / b_chars > 0.25:
            msg = f"已拒收：拆分 P{para_index} 时字数变化过大（{b_chars}→{a_chars}），拆段应忠实保留原文内容。"
            op = AppliedOperation(tool="split_paragraph", args=args, applied=False, detail=msg)
            self.edit_history.append(op)
            return False, msg, op

        before_lint = self.linter.lint(before_joined)
        after_lint = self.linter.lint(candidate)
        if after_lint.error_count > before_lint.error_count:
            msg = f"已拒收：拆分 P{para_index} 引入了新错误级 Lint 报错。"
            op = AppliedOperation(tool="split_paragraph", args=args, applied=False, detail=msg)
            self.edit_history.append(op)
            return False, msg, op

        self.slots[para_index] = split_paragraphs(candidate)
        self.touched_paragraphs.add(para_index)
        detail = f"P{para_index} 已拆分为 {len(self.slots[para_index])} 段（字数 {b_chars}→{a_chars}，本段 Lint {before_lint.total_count}→{after_lint.total_count}）"
        op = AppliedOperation(tool="split_paragraph", args=args, applied=True, detail=detail)
        self.edit_history.append(op)
        return True, detail, op

    def revert_paragraph(self, para_index: int) -> tuple[bool, str]:
        n = len(self.original_paragraphs)
        if not isinstance(para_index, int) or not (0 <= para_index < n):
            return False, f"段号 P{para_index} 越界"
        self.slots[para_index] = [self.original_paragraphs[para_index]]
        self.touched_paragraphs.discard(para_index)
        return True, f"已将 P{para_index} 恢复为手术前原稿。"

    def sync_external_text(self, external_text: str) -> bool:
        """若用户在两次对话之间手动编辑了正文或拒绝了单条改动，将工作区正文同步为编辑器最新内容。"""
        normalized_ext = "\n\n".join(split_paragraphs(external_text))
        if normalized_ext == self.render_manuscript():
            return False
        new_paras = split_paragraphs(normalized_ext)
        self.original_paragraphs = new_paras
        self.slots = {i: [p] for i, p in enumerate(new_paras)}
        # 保留已生效历史，同时以最新槽位作为新一轮基线
        self.touched_paragraphs.clear()
        return True

    def view_diff(self, para_index: int | None = None) -> str:
        if para_index is not None:
            n = len(self.original_paragraphs)
            if not (0 <= para_index < n):
                return f"段号 P{para_index} 越界"
            before = self.original_paragraphs[para_index]
            after = "\n\n".join(self.slots[para_index])
            if before == after:
                return f"P{para_index} 尚未修改。"
            return make_unified_diff(before, after, fromfile=f"P{para_index}_before", tofile=f"P{para_index}_after")

        diff = make_unified_diff(
            self.original_text,
            self.render_manuscript(),
            fromfile="manuscript_before.md",
            tofile="manuscript_after.md",
        )
        if not diff.strip():
            return "当前尚未对正文做出任何修改。"
        if len(diff) > 6000:
            return diff[:6000] + f"\n...（Diff 总长 {len(diff)} 字符，已截断展示前 6000 字符）"
        return diff


@dataclass
class CodeHarnessResult(SurgeryResult):
    """在完全兼容 SurgeryResult 的基础上，附带完整的 Agentic Harness 执行轨迹与主动巡检统计。"""

    trace: list[AgentTraceEvent] = field(default_factory=list)
    steps_executed: int = 0
    stop_reason: str = "submitted"
    semantic_edits_count: int = 0
    lint_edits_count: int = 0
    annotation_edits_count: int = 0
    followup_edits_count: int = 0
    turn_count: int = 1
    files_inspected: list[str] = field(default_factory=list)
    searches_performed: list[str] = field(default_factory=list)
    waived_issues: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        base = super().to_dict()
        base.update(
            {
                "mode": "code_harness",
                "steps_executed": self.steps_executed,
                "stop_reason": self.stop_reason,
                "semantic_edits_count": self.semantic_edits_count,
                "lint_edits_count": self.lint_edits_count,
                "annotation_edits_count": self.annotation_edits_count,
                "followup_edits_count": self.followup_edits_count,
                "turn_count": self.turn_count,
                "files_inspected": self.files_inspected,
                "searches_performed": self.searches_performed,
                "waived_issues": self.waived_issues,
                "trace": [t.to_dict() for t in self.trace],
            }
        )
        return base


class ProseCodeSession:
    """持久化有状态 Prose-as-Code 会话：支持无步数上限执行与无限轮次继续对话（保留完整记忆与 Prompt Cache）。"""

    def __init__(
        self,
        llm_client: LLMClient,
        linter: ProseLinter,
        *,
        text: str,
        blocks: list[ContextBlock] | None = None,
        plan: dict[str, Any] | None = None,
        user_prompt: str = "",
        chapter_title: str = "",
        custom_banned_words: list[str] | None = None,
        annotations: list[HumanAnnotation | dict[str, Any]] | None = None,
        max_steps: int = 0,
        max_word_drop_ratio: float = 0.25,
    ) -> None:
        self.llm = llm_client
        self.linter = linter
        # max_steps <= 0 表示无步数上限；显式传入正整数时则按单轮步数上限控制
        self.max_steps = int(max_steps) if int(max_steps) > 0 else 0
        self.max_word_drop_ratio = max_word_drop_ratio
        self.norm_annotations = _normalize_annotations(annotations)
        self.ws = ProseWorkspace(
            text,
            self.linter,
            blocks=blocks,
            plan=plan,
            user_prompt=user_prompt,
            chapter_title=chapter_title,
            custom_banned_words=custom_banned_words,
            annotations=self.norm_annotations,
        )
        self.initial_report, _ = self.ws.lint_with_stable_ids()
        self.initial_chars = count_prose_chars(self.ws.original_text)

        self.trace: list[AgentTraceEvent] = []
        self.files_inspected: list[str] = []
        self.searches_performed: list[str] = []
        self.waived_issues: list[str] = []
        self.used_investigation_tool: bool = False
        self.investigation_gate_used: bool = False
        self.warning_gate_used: bool = False
        self.steps_executed: int = 0
        self.turn_count: int = 0
        self.messages: list[dict[str, Any]] = [
            {"role": "system", "content": ProseCodeHarness._build_system_prompt()}
        ]
        self.all_committed_ops: list[AppliedOperation] = []

    def run_turn(
        self,
        followup_message: str | None = None,
        *,
        current_text: str | None = None,
        llm_client: LLMClient | None = None,
        temperature: float = 0.25,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        on_live_progress: Callable[[dict[str, Any]], None] | None = None,
        on_stream_open: Callable[[Any], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> CodeHarnessResult:
        if llm_client is not None:
            self.llm = llm_client
        t_start = time.perf_counter()
        self.turn_count += 1
        is_followup = self.turn_count > 1 or bool(followup_message and followup_message.strip())

        def _emit(
            step: int,
            kind: str,
            *,
            tool: str = "",
            summary: str = "",
            detail: str = "",
            ok: bool = True,
        ) -> None:
            ev = AgentTraceEvent(
                step=step,
                kind=kind,
                tool=tool,
                summary=summary,
                detail=detail,
                ok=ok,
                elapsed_sec=round(time.perf_counter() - t_start, 2),
            )
            self.trace.append(ev)
            if on_event is not None:
                try:
                    on_event(ev.to_dict())
                except Exception:
                    pass

        synced_external = False
        if is_followup and current_text is not None and current_text.strip():
            synced_external = self.ws.sync_external_text(current_text)

        turn_start_text = self.ws.render_manuscript()
        turn_start_chars = count_prose_chars(turn_start_text)
        turn_start_report, _ = self.ws.lint_with_stable_ids()
        turn_start_edit_len = len(self.ws.edit_history)
        turn_start_slots_backup = {k: list(v) for k, v in self.ws.slots.items()}
        turn_start_orig_paras_backup = list(self.ws.original_paragraphs)
        turn_start_touched_backup = set(self.ws.touched_paragraphs)

        if not is_followup:
            initial_overview = self.ws.list_files()
            budget_line = (
                f"步数预算：最多 {self.max_steps} 步（每步可并行调用多个工具以提高效率）。\n"
                if self.max_steps > 0
                else "步数预算：无上限（请从容、彻底地完成读档、自主检索与全部精修，每步可并行调用多个工具以提高效率）。\n"
            )
            self.messages.append(
                {
                    "role": "user",
                    "content": (
                        "请启动 Prose-as-Code 深度审校与微创手术。\n\n"
                        f"{initial_overview}\n\n"
                        f"{budget_line}"
                        "请先阅读设定积木/细纲/用户输入/体检报告，主动运行分析与正则检索发现脚本漏网问题，再分批精准微创修复，最后调用 `submit_surgery` 通过门禁验收。"
                    ),
                }
            )
        else:
            msg_clean = (followup_message or "").strip()
            _emit(self.steps_executed, "user_followup", summary=f"用户继续指令：{msg_clean}", detail=msg_clean)
            sync_note = (
                "\n（注意：用户在编辑器中手动调整了正文，工作区 `manuscript.md` 已同步为最新稿件，段号已刷新，请先用 `read_paragraphs` 或 `grep_search` 确认最新文本后再下刀。）"
                if synced_external
                else ""
            )
            self.messages.append(
                {
                    "role": "user",
                    "content": (
                        f"用户针对当前正文提出新一轮继续修改要求：\n{msg_clean}{sync_note}\n\n"
                        "请结合你已阅读的设定积木、细纲与前文改动，精准定位并调用工具完成修改（`category` 可填 `followup`），"
                        "若用户要求全文排查请主动 `grep_search` / `run_analysis`，完成后调用 `submit_surgery` 提交本轮验收。"
                    ),
                }
            )

        submitted = False
        final_summary = ""
        stop_reason = "max_steps" if self.max_steps > 0 else "submitted"
        turn_steps = 0
        no_tool_nudges = 0
        consecutive_empty_errors = 0
        idle_clean_steps = 0

        while True:
            if self.max_steps > 0 and turn_steps >= self.max_steps:
                stop_reason = "max_steps"
                break

            if cancel_event is not None and cancel_event.is_set():
                stop_reason = "cancelled"
                _emit(self.steps_executed, "done", summary="已手动停止手术（保留此前通过单段验收的有效修改）", ok=True)
                break

            turn_steps += 1
            self.steps_executed += 1
            step = self.steps_executed
            step_label = (
                f"第 {step} 步（本轮 {turn_steps}/{self.max_steps}）"
                if self.max_steps > 0
                else f"第 {step} 步"
            )
            _emit(step, "step_start", summary=f"{step_label} · Agent 思考与调度工具中...")

            def _handle_stream_progress(info: dict[str, Any]) -> None:
                if on_live_progress is None:
                    return
                payload = dict(info)
                payload["step"] = step
                payload["elapsed_sec"] = round(time.perf_counter() - t_start, 2)
                try:
                    on_live_progress(payload)
                except Exception:
                    pass

            if hasattr(self.llm, "call_with_tools_stream"):
                resp = self.llm.call_with_tools_stream(
                    self.messages,
                    tools=CODE_HARNESS_TOOLS,
                    stage="surgery",
                    tool_choice="auto",
                    temperature=temperature,
                    max_tokens=6144,
                    on_progress=_handle_stream_progress,
                    cancel_event=cancel_event,
                    on_stream_open=on_stream_open,
                )
            else:
                resp = self.llm.call_with_tools(
                    self.messages,
                    tools=CODE_HARNESS_TOOLS,
                    stage="surgery",
                    tool_choice="auto",
                    temperature=temperature,
                    max_tokens=6144,
                )

            if cancel_event is not None and cancel_event.is_set():
                stop_reason = "cancelled"
                _emit(step, "done", summary="已手动停止手术（保留此前通过单段验收的有效修改）", ok=True)
                break

            if resp.content and resp.content.strip():
                clean_report = resp.content.strip()
                _emit(step, "agent_report", summary=clean_report[:240], detail=clean_report)

            # 模型未调用任何工具时的引导
            if not resp.tool_calls:
                self.messages.append({"role": "assistant", "content": resp.content or ""})
                no_tool_nudges += 1
                if no_tool_nudges >= 2:
                    stop_reason = "no_tool_calls"
                    if resp.content and resp.content.strip():
                        final_summary = resp.content.strip()[:300]
                    break
                self.messages.append(
                    {
                        "role": "user",
                        "content": "请不要只用纯文本回复；若还需查阅、搜索或修改正文请直接调用工具，若已全部修完请调用 `submit_surgery` 提交门禁验收。",
                    }
                )
                continue

            no_tool_nudges = 0
            assistant_msg: dict[str, Any] = {
                "role": "assistant",
                "content": resp.content if resp.content else None,
                "tool_calls": [
                    {
                        "id": tc.id or f"call_{step}_{idx}",
                        "type": "function",
                        "function": {
                            "name": tc.name,
                            "arguments": tc.raw_arguments
                            if tc.raw_arguments
                            else json.dumps(tc.arguments, ensure_ascii=False),
                        },
                    }
                    for idx, tc in enumerate(resp.tool_calls)
                ],
            }
            if resp.reasoning_content:
                assistant_msg["reasoning_content"] = resp.reasoning_content
            self.messages.append(assistant_msg)

            step_any_ok = False
            step_edits_applied = 0
            for idx, tc in enumerate(resp.tool_calls):
                tc_id = tc.id or f"call_{step}_{idx}"
                if tc.parse_error:
                    err_str = f"参数 JSON 解析失败：{tc.parse_error}。请检查 JSON 格式后重新调用。"
                    _emit(step, "tool_result", tool=tc.name, summary="工具参数解析失败", detail=err_str, ok=False)
                    self.messages.append({"role": "tool", "tool_call_id": tc_id, "name": tc.name, "content": err_str})
                    continue

                args = tc.arguments or {}
                tool_output = ""
                tool_ok = True

                if tc.name == "list_files":
                    _emit(step, "tool_call", tool=tc.name, summary="列出工作区文件")
                    tool_output = self.ws.list_files()
                    _emit(step, "tool_result", tool=tc.name, summary="已获取工作区目录", detail=tool_output[:400])

                elif tc.name == "read_file":
                    fpath = str(args.get("path", "")).strip()
                    sl = int(args.get("start_line", 1) or 1)
                    el = int(args.get("end_line", sl + 119) or (sl + 119))
                    _emit(step, "tool_call", tool=tc.name, summary=f"读取 {fpath} (L{sl}..L{el})")
                    tool_output = self.ws.read_file(fpath, sl, el)
                    tool_ok = not tool_output.startswith("错误：")
                    if tool_ok and fpath not in self.files_inspected:
                        self.files_inspected.append(fpath)
                    if tool_ok and (fpath.startswith("blocks") or fpath in ("outline.md", "user_prompt.md")):
                        self.used_investigation_tool = True
                    _emit(
                        step,
                        "tool_result",
                        tool=tc.name,
                        summary=f"已读取 {fpath}（{len(tool_output)} 字符）" if tool_ok else tool_output[:120],
                        ok=tool_ok,
                    )

                elif tc.name == "read_paragraphs":
                    raw_ids = args.get("para_indices") or []
                    p_ids = [i for i in (_parse_para_index(x) for x in raw_ids) if i >= 0]
                    rad = int(args.get("context_radius", 1) or 1)
                    _emit(step, "tool_call", tool=tc.name, summary=f"精读 {len(p_ids)} 个段落 {p_ids[:8]}")
                    tool_output = self.ws.read_paragraphs(p_ids, rad)
                    tool_ok = not tool_output.startswith("错误：")
                    _emit(
                        step,
                        "tool_result",
                        tool=tc.name,
                        summary=f"已加载 {len(p_ids)} 个段落上下文" if tool_ok else tool_output[:120],
                        ok=tool_ok,
                    )

                elif tc.name == "grep_search":
                    pat = str(args.get("pattern", ""))
                    fpath = str(args.get("path", "manuscript.md") or "manuscript.md")
                    is_rx = bool(args.get("is_regex", True))
                    mm = int(args.get("max_matches", 35) or 35)
                    _emit(step, "tool_call", tool=tc.name, summary=f"检索 `{pat}` ({fpath})")
                    tool_output = self.ws.grep_search(pat, fpath, is_rx, mm)
                    tool_ok = not tool_output.startswith(("错误：", "正则表达式"))
                    if tool_ok:
                        self.used_investigation_tool = True
                        self.searches_performed.append(f"grep:{pat} ({fpath})")
                    first_line = tool_output.splitlines()[0] if tool_output else ""
                    _emit(step, "tool_result", tool=tc.name, summary=first_line[:160], detail=tool_output[:400], ok=tool_ok)

                elif tc.name == "run_analysis":
                    chk = str(args.get("check", "lint"))
                    cpat = args.get("custom_pattern")
                    _emit(step, "tool_call", tool=tc.name, summary=f"运行分析脚本: {chk}" + (f" ({cpat})" if cpat else ""))
                    tool_output = self.ws.run_analysis(chk, str(cpat) if cpat else None)
                    if chk in ("repetition", "dialogue", "rhythm", "custom_regex"):
                        self.used_investigation_tool = True
                        self.searches_performed.append(f"analysis:{chk}" + (f":{cpat}" if cpat else ""))
                    first_line = tool_output.splitlines()[0] if tool_output else ""
                    _emit(step, "tool_result", tool=tc.name, summary=first_line[:160], detail=tool_output[:450])

                elif tc.name == "edit_manuscript":
                    p_idx = _parse_para_index(args.get("para_index", -1))
                    old_t = str(args.get("old_text", ""))
                    new_t = str(args.get("new_text", ""))
                    reason = str(args.get("reason", "微创精修"))
                    default_cat = "followup" if is_followup else "lint"
                    cat = str(args.get("category", default_cat) or default_cat)
                    _emit(step, "tool_call", tool=tc.name, summary=f"微创修改 P{p_idx} [{cat}] · {reason[:60]}")
                    ok, detail, _ = self.ws.edit_manuscript(p_idx, old_t, new_t, reason, cat)
                    tool_ok = ok
                    if ok:
                        step_edits_applied += 1
                    tool_output = ("✓ " if ok else "✗ ") + detail
                    _emit(step, "tool_result", tool=tc.name, summary=detail[:180], ok=ok)

                elif tc.name == "split_paragraph":
                    p_idx = _parse_para_index(args.get("para_index", -1))
                    fp = str(args.get("first_part", ""))
                    sp = str(args.get("second_part", ""))
                    reason = str(args.get("reason", "拆分砖头段"))
                    _emit(step, "tool_call", tool=tc.name, summary=f"拆分段落 P{p_idx} · {reason[:60]}")
                    ok, detail, _ = self.ws.split_paragraph(p_idx, fp, sp, reason)
                    tool_ok = ok
                    if ok:
                        step_edits_applied += 1
                    tool_output = ("✓ " if ok else "✗ ") + detail
                    _emit(step, "tool_result", tool=tc.name, summary=detail[:180], ok=ok)

                elif tc.name == "revert_paragraph":
                    p_idx = _parse_para_index(args.get("para_index", -1))
                    _emit(step, "tool_call", tool=tc.name, summary=f"撤回 P{p_idx} 改动")
                    ok, detail = self.ws.revert_paragraph(p_idx)
                    tool_ok = ok
                    tool_output = detail
                    _emit(step, "tool_result", tool=tc.name, summary=detail, ok=ok)

                elif tc.name == "view_diff":
                    p_idx_raw = args.get("para_index")
                    p_idx_opt = _parse_para_index(p_idx_raw) if p_idx_raw is not None else None
                    if p_idx_opt is not None and p_idx_opt < 0:
                        p_idx_opt = None
                    _emit(step, "tool_call", tool=tc.name, summary="自查 Diff" + (f" (P{p_idx_opt})" if p_idx_opt is not None else ""))
                    tool_output = self.ws.view_diff(p_idx_opt)
                    _emit(step, "tool_result", tool=tc.name, summary=f"Diff 输出 {len(tool_output)} 字符")

                elif tc.name == "submit_surgery":
                    cand_summary = str(args.get("summary", "")).strip()
                    cand_waived = [str(w).strip() for w in (args.get("waived_issues") or []) if str(w).strip()]
                    _emit(step, "tool_call", tool=tc.name, summary="提交终检门禁验收")

                    cur_report, cur_mapped = self.ws.lint_with_stable_ids()
                    cur_chars = count_prose_chars(self.ws.render_manuscript())
                    gate_errors: list[str] = []

                    # Gate 1: 本轮字数防塌缩（继续对话中若是用户要求大删则放宽到 45%，常规 25%）
                    drop_limit = 0.45 if is_followup else self.max_word_drop_ratio
                    if turn_start_chars > 0 and (turn_start_chars - cur_chars) / turn_start_chars > drop_limit:
                        drop_pct = round((turn_start_chars - cur_chars) / turn_start_chars * 100, 1)
                        gate_errors.append(
                            f"正文总字数下降 {drop_pct}%（超过阈值 {int(drop_limit * 100)}%），请检查过度删减的段落并补回细节或 revert_paragraph。"
                        )

                    # Gate 2: Lint 不得反增
                    if cur_report.total_count > turn_start_report.total_count:
                        gate_errors.append(
                            f"Lint 报错数不降反增（{turn_start_report.total_count} → {cur_report.total_count}），必须修复新增报错。"
                        )

                    # Gate 3: 所有 error 级 Lint 必须清零
                    rem_errors = [(sid, iss) for sid, iss in cur_mapped if iss.severity == "error"]
                    if rem_errors:
                        sample = "；".join(f"P{sid}({iss.rule}:{iss.snippet})" for sid, iss in rem_errors[:8])
                        gate_errors.append(f"仍有 {len(rem_errors)} 条 error 级硬报错未清零：{sample}")

                    # Gate 4: 首轮人工批注段落必须全部处理
                    if not is_followup and self.norm_annotations:
                        untouched_anns = [a for a in self.norm_annotations if a.para_index not in self.ws.touched_paragraphs]
                        if untouched_anns:
                            sample = "；".join(f"P{a.para_index}({a.comment[:30]})" for a in untouched_anns[:6])
                            gate_errors.append(f"仍有 {len(untouched_anns)} 条人类精读批注尚未修改：{sample}")

                    has_budget_for_retry = True if self.max_steps <= 0 else (self.max_steps - turn_steps) >= 2
                    has_at_least_one_left = True if self.max_steps <= 0 else (self.max_steps - turn_steps) >= 1

                    # Gate 5: 首轮主动巡检门禁（仅拦截一次）
                    if not is_followup and not self.used_investigation_tool and not self.investigation_gate_used and has_budget_for_retry:
                        self.investigation_gate_used = True
                        gate_errors.append(
                            "你尚未阅读设定积木/细纲/用户输入，也未运行 `run_analysis`（如 dialogue/repetition/rhythm）或 `grep_search` 主动排查脚本漏网的文病（霸总截断对白、高频复读词、OOC、AI总结腔等）。请先主动巡检并顺手修掉明显文病后再提交！"
                        )

                    # Gate 6: 首轮剩余 warning 级 Lint 拦截一次（除非已显式豁免）
                    rem_warnings = [(sid, iss) for sid, iss in cur_mapped if iss.severity == "warning"]
                    if not is_followup and rem_warnings and not cand_waived and not self.warning_gate_used and has_budget_for_retry:
                        self.warning_gate_used = True
                        warn_paras = sorted({sid for sid, _ in rem_warnings})
                        gate_errors.append(
                            f"仍有 {len(rem_warnings)} 条 warning 级静态问题未修复（涉及段落：{warn_paras[:15]}）。请调用 `read_paragraphs` 批量修复，或若确属刻意修辞请在 waived_issues 中逐条说明后重新提交。"
                        )

                    if gate_errors and has_at_least_one_left:
                        tool_ok = False
                        tool_output = "✗ 终检门禁未通过，已打回：\n" + "\n".join(f"- {g}" for g in gate_errors)
                        _emit(step, "gate_reject", tool=tc.name, summary=f"门禁打回（{len(gate_errors)} 项未通过）", detail=tool_output, ok=False)
                    else:
                        submitted = True
                        final_summary = cand_summary
                        self.waived_issues = cand_waived
                        stop_reason = "submitted"
                        tool_output = (
                            f"✓ 终检门禁通过！Lint {turn_start_report.total_count} → {cur_report.total_count}，"
                            f"字数 {turn_start_chars} → {cur_chars}。"
                        )
                        done_report = cand_summary or tool_output
                        _emit(step, "done", tool=tc.name, summary=done_report, detail=tool_output, ok=True)

                else:
                    tool_ok = False
                    tool_output = f"未知工具：{tc.name}"
                    _emit(step, "tool_result", tool=tc.name, summary=tool_output, ok=False)

                if tool_ok:
                    step_any_ok = True

                self.messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "name": tc.name,
                        "content": tool_output,
                    }
                )

            if submitted:
                break

            # 仅当静态报错已清零、人工批注已响应，且 Agent 连续 4 步没有任何新改动（疑似巡检已无硬伤却还在原地打转）时，
            # 才附带温和的“达标核对提示”；只要它还在针对积木块/用户要求切实改稿，绝不打断！
            cur_rep_check, _ = self.ws.lint_with_stable_ids()
            anns_done = all(a.para_index in self.ws.touched_paragraphs for a in self.norm_annotations)
            if (
                cur_rep_check.total_count == 0
                and anns_done
                and (self.used_investigation_tool or is_followup)
                and step_edits_applied == 0
            ):
                idle_clean_steps += 1
                if idle_clean_steps >= 4 and self.messages and self.messages[-1].get("role") == "tool":
                    self.messages[-1]["content"] = (
                        str(self.messages[-1]["content"])
                        + "\n\n【达标核对提示】全章静态报错已清零，且你已连续多步未再改动正文。如果全文已经满足 `blocks/*.md` 与 `user_prompt.md` 中的各项具体要求，请直接向作者汇报验收情况并调用 `submit_surgery` 收工。"
                    )
            else:
                idle_clean_steps = 0

            # 防止上游模型持续吐错陷入死循环（连续 6 步零成功调用时安全熔断）
            if step_any_ok:
                consecutive_empty_errors = 0
            else:
                consecutive_empty_errors += 1
                if consecutive_empty_errors >= 6:
                    stop_reason = "consecutive_errors"
                    _emit(step, "done", summary="连续多步工具调用均未成功，已安全中止防死循环", ok=False)
                    break

        # 最终全局安全兜底检查（只回滚本轮异常改动，不毁掉前几轮已验收的成果）
        candidate_text = self.ws.render_manuscript()
        after_chars = count_prose_chars(candidate_text)
        after_overall = self.linter.lint(candidate_text)
        rolled_back = False
        rollback_reason: str | None = None
        final_drop_limit = 0.45 if is_followup else self.max_word_drop_ratio

        if turn_start_chars > 0 and (turn_start_chars - after_chars) / turn_start_chars > final_drop_limit:
            rolled_back = True
            drop_pct = round((turn_start_chars - after_chars) / turn_start_chars * 100, 1)
            rollback_reason = f"本轮字数骤降 {drop_pct}%（超过阈值 {int(final_drop_limit * 100)}%），已自动回滚至本轮前快照"
        elif after_overall.total_count > turn_start_report.total_count:
            rolled_back = True
            rollback_reason = f"本轮 Lint 报错数反增（{turn_start_report.total_count} → {after_overall.total_count}），已自动回滚至本轮前快照"

        if rolled_back:
            self.ws.slots = turn_start_slots_backup
            self.ws.original_paragraphs = turn_start_orig_paras_backup
            self.ws.touched_paragraphs = turn_start_touched_backup
            final_text = turn_start_text
            final_report = turn_start_report
        else:
            final_text = candidate_text
            final_report = after_overall
            new_ops = [
                op
                for op in self.ws.edit_history[turn_start_edit_len:]
                if op.applied and op.args.get("para_index") in self.ws.touched_paragraphs
            ]
            self.all_committed_ops.extend(new_ops)

        combined_diff = (
            ""
            if final_text == self.ws.original_text
            else make_unified_diff(
                self.ws.original_text,
                final_text,
                fromfile="draft_before_surgery.txt",
                tofile="final_after_surgery.txt",
            )
        )

        lint_cnt = sum(1 for op in self.all_committed_ops if op.args.get("category", "lint") == "lint")
        sem_cnt = sum(1 for op in self.all_committed_ops if op.args.get("category") == "semantic")
        ann_cnt = sum(1 for op in self.all_committed_ops if op.args.get("category") == "annotation")
        fu_cnt = sum(1 for op in self.all_committed_ops if op.args.get("category") == "followup")

        round_report = SurgeryRoundReport(
            round_index=self.turn_count,
            target_paragraphs=sorted(self.ws.touched_paragraphs),
            before_issue_count=self.initial_report.total_count,
            after_issue_count=final_report.total_count,
            before_char_count=self.initial_chars,
            after_char_count=count_prose_chars(final_text),
            operations=list(self.all_committed_ops),
            summary=final_summary
            or (
                rollback_reason
                if rolled_back
                else f"Agent 累计 {self.steps_executed} 步（{self.turn_count} 轮对话），完成 {len(self.all_committed_ops)} 处微创修改"
            ),
            unified_diff=combined_diff,
            rolled_back=rolled_back,
            rollback_reason=rollback_reason,
        )

        return CodeHarnessResult(
            original_text=self.ws.original_text,
            final_text=final_text,
            before_report=self.initial_report,
            after_report=final_report,
            rounds_executed=max(1, self.steps_executed),
            rounds=[round_report],
            combined_diff=combined_diff,
            rolled_back_any=rolled_back,
            trace=list(self.trace),
            steps_executed=self.steps_executed,
            stop_reason="rolled_back" if rolled_back else stop_reason,
            semantic_edits_count=sem_cnt,
            lint_edits_count=lint_cnt,
            annotation_edits_count=ann_cnt,
            followup_edits_count=fu_cnt,
            turn_count=self.turn_count,
            files_inspected=list(self.files_inspected),
            searches_performed=list(self.searches_performed),
            waived_issues=list(self.waived_issues),
        )


class ProseCodeHarness:
    """真正的多轮有状态 Prose-as-Code Agent Harness（支持无步数上限与继续对话）。"""

    def __init__(
        self,
        llm_client: LLMClient,
        linter: ProseLinter | None = None,
        *,
        max_steps: int = 0,
        max_word_drop_ratio: float = 0.25,
    ) -> None:
        self.llm = llm_client
        self.linter = linter or ProseLinter()
        self.max_steps = int(max_steps) if int(max_steps) > 0 else 0
        self.max_word_drop_ratio = max_word_drop_ratio

    @staticmethod
    def _build_system_prompt() -> str:
        return (
            "你是一个专业的 **Prose-as-Code 小说代码化审校 Agent（Code Harness）**。\n"
            "你的工作区挂载了本章的完整“源码与规范文档”：\n"
            "- `manuscript.md`：待审校的正文（带稳定段号 `[P0]`, `[P1]`...，拆段不会导致其他段号改变）\n"
            "- `blocks/*.md`：设定积木（世界观、角色卡、文风要求、防 AI 规则、自然对话规则等）\n"
            "- `outline.md`：本章结构化细纲与关键细节\n"
            "- `user_prompt.md`：用户原始创作需求与自定义禁词\n"
            "- `annotations.md`：用户手动圈选的人工精读批注\n"
            "- `lint_report.md`：确定性脚本自动扫描出的静态体检报告（每次修改后自动刷新）\n\n"
            "请严格按真正的 Code Agent 工作流执行：\n"
            "### 阶段 1：主动读档与全维巡检（绝不只看静态报错！）\n"
            "1. 先调用 `list_files` / `read_file` 阅读 `user_prompt.md`、`outline.md`、`lint_report.md`、`annotations.md` 以及关键设定积木（尤其是人物设定、防 AI 规则、对话风格积木），彻底搞清楚人物该怎么说话、本章想要什么味道、有哪些红线。\n"
            "2. 再主动调用 `run_analysis`（如 `repetition`、`dialogue`、`rhythm`）和 `grep_search`（自己写正则/关键词去搜！），主动排查脚本抓不到的隐患：\n"
            "   - 霸总式截断冷漠对白（人物说话一顿一顿、不像活人）或与角色卡 OOC 的语气；\n"
            "   - 全章高频复读的 AI 口癖词/微动作（如反复出现「微微」「轻轻」「缓缓」「不由得」「一丝」「眼底」）；\n"
            "   - 隐性“不是……而是……”变体、说教总结尾句、道具/人名/细节与细纲矛盾；\n"
            "   - 关键场景描写过于干瘪抽象、缺少设定里要求的感官张力。\n\n"
            "### 阶段 2：精准微创修改（带实时复检反馈）\n"
            "3. 使用 `read_paragraphs` 批量精读待修段落及前后上下文（每次可读 8~12 段），然后在同一轮并行发出多个 `edit_manuscript` / `split_paragraph` 工具调用高效修改。\n"
            "4. 每次 `edit_manuscript` 都会立刻返回实时 Lint 复检结果；若被拒收（匹配失败、引入新报错或字数骤降），请立刻根据反馈调整重写。\n"
            "5. 【文学笔法铁律 — 严禁机械删词！】\n"
            "   - 修复 `negation_contrast`（隐性否定转折）时，严禁直接把前半句剪掉了事！必须把“压住情绪/克制停顿”转化为具体微动作、神态、呼吸或视线细节来承接后半句；\n"
            "   - 修复 `redundant_dash`（冗余解释型破折号）时，重塑为紧凑自然的动作/感官短句，去掉解释腔并保留画面节奏；\n"
            "   - 保持整章剧情连贯与篇幅相当，严禁擅自大段删减剧情、严禁引入 Markdown/HTML 标记或未闭合引号。\n"
            "   - `category` 字段如实标记：修复静态报告问题填 `lint`，自主搜寻发现的文病/人设/对话/复读优化填 `semantic`，响应人工批注填 `annotation`，响应用户在后续轮次提出的继续修改要求填 `followup`。\n\n"
            "### 阶段 3：严禁无效重复检查 & 验收停止标准（重要！）\n"
            "6. **【严禁对 0 报错反复跑分析！】** 每次 `edit_manuscript` 返回结果里都已实时附带「本段 Lint」和「全章剩余 Lint」数字，且 `submit_surgery` 提交时会自动做全章终检。因此：\n"
            "   - 只要上一步返回已显示「全章剩余 Lint 0」，**绝对不要**再反复调用 `run_analysis(check='lint')` 或 `run_analysis(check='stats')` 或 `view_diff` 浪费轮次！\n"
            "   - 同类全局分析脚本（`dialogue` / `repetition` / `rhythm`）整次任务最多各跑 **1 次**，拿到清单后集中批量修完。\n"
            "7. **【停止条件：以全文满足积木块与用户输入的具体要求为准】** 本工作流不设死步数上限，请以内容本身是否达标作为唯一收手标准：\n"
            "   - 读完 `blocks/*.md`（全部已启用设定积木）和 `user_prompt.md`（用户本次需求与禁词）后，把里面的具体要求逐条作为你的验收清单（例如人物说话口吻、防 AI 红线、描写质感/节奏要求、细纲关键细节、人工批注以及 `lint_report.md` 静态报错清零）。\n"
            "   - 只要还有哪条积木块要求或用户要求没达到，就继续针对性检索并修改；**一旦确认全文已经实质性满足全部积木块具体要求、用户要求且静态硬报错清零，请立刻调用 `submit_surgery` 结束本轮！**\n"
            "   - 已达标后严禁对通顺自然的句子反复改词炫技，严禁同一段落来回反复修改超过 2 次。\n"
            "8. **【阶段性主动汇报（想好再说、干完再报，不要每调一个工具就刷屏）】**：\n"
            "   - **不要**在每次单纯 `read_file` / `read_paragraphs` / `grep_search` 时都机械汇报一句“我现在读某某文件”。\n"
            "   - 应该像靠谱的责编一样，在**关键节点**用简洁大白话向作者汇报：\n"
            "     1. **摸清情况、想好计划时**：读完设定/细纲/用户输入/体检并排查完线索后，汇报你发现全文还有哪些地方没达到积木块或用户要求，以及你接下来打算先处理哪几块；\n"
            "     2. **干完一批活后**：汇报刚才改完了什么、对照积木块与用户要求还剩哪些没达标，并明确决定接下来要干什么（继续处理下一块，还是已经全部达标准备交卷）；\n"
            "     3. **交卷时**：在 `submit_surgery` 的 `summary` 中给出一份清晰直观的完工验收汇报（逐项说明积木块要求与用户要求的达成情况）。"
        )

    def create_session(
        self,
        text: str,
        *,
        blocks: list[ContextBlock] | None = None,
        plan: dict[str, Any] | None = None,
        user_prompt: str = "",
        chapter_title: str = "",
        custom_banned_words: list[str] | None = None,
        annotations: list[HumanAnnotation | dict[str, Any]] | None = None,
    ) -> ProseCodeSession:
        return ProseCodeSession(
            self.llm,
            self.linter,
            text=text,
            blocks=blocks,
            plan=plan,
            user_prompt=user_prompt,
            chapter_title=chapter_title,
            custom_banned_words=custom_banned_words,
            annotations=annotations,
            max_steps=self.max_steps,
            max_word_drop_ratio=self.max_word_drop_ratio,
        )

    def run(
        self,
        text: str,
        *,
        blocks: list[ContextBlock] | None = None,
        plan: dict[str, Any] | None = None,
        user_prompt: str = "",
        chapter_title: str = "",
        custom_banned_words: list[str] | None = None,
        annotations: list[HumanAnnotation | dict[str, Any]] | None = None,
        temperature: float = 0.25,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> CodeHarnessResult:
        session = self.create_session(
            text,
            blocks=blocks,
            plan=plan,
            user_prompt=user_prompt,
            chapter_title=chapter_title,
            custom_banned_words=custom_banned_words,
            annotations=annotations,
        )
        return session.run_turn(
            temperature=temperature,
            on_event=on_event,
            cancel_event=cancel_event,
        )
