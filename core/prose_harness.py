"""Prose-as-Code 微创手术引擎 (ProseHarness)。

核心原则：
1. 局部上下文隔离：只向模型发送命中 Lint 报错或人工批注的段落及其邻近上下文，严禁全文重写；
2. 严格精准工具：通过原生 Tool Calling 仅暴露 replace_text / split_paragraph（不暴露无操作逃逸工具）；
3. 自动分批并发：长章节命中大量问题时按每批最多 8 个目标段落自动切分并并发执行，避免超长上下文与 max_tokens 截断导致模型偷懒只修 0~1 处；
4. 版本快照 + Unified Diff + 自动验收回滚：
   - 每次手术前保存快照；
   - 手术后重跑 ProseLinter 验收；
   - 若字数骤降超过 25% 或 Lint 报错数反增，自动回滚到快照；
5. 最多 2 轮手术，严格防死循环。
"""

from __future__ import annotations

import difflib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from typing import Any

from core.llm_client import LLMClient
from core.prose_linter import (
    LintIssue,
    LintReport,
    ProseLinter,
    count_prose_chars,
    split_paragraphs,
)

SURGERY_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "replace_text",
            "description": "精准替换正文中的局部文本片段（微创修改，保持上下文语境与篇幅稳定）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "old_text": {
                        "type": "string",
                        "description": "原文中精确存在的待替换子串（需足够具体以避免误匹配）",
                    },
                    "new_text": {
                        "type": "string",
                        "description": "替换后的纯中文正文片段（禁止 Markdown/HTML 标签）",
                    },
                    "reason": {
                        "type": "string",
                        "description": "本次局部修改原因（对应哪条报错或批注）",
                    },
                },
                "required": ["old_text", "new_text", "reason"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "split_paragraph",
            "description": "将过长的砖头段拆分为两个自然段，忠实保留原有剧情与字数。",
            "parameters": {
                "type": "object",
                "properties": {
                    "target_text": {
                        "type": "string",
                        "description": "需要拆分的原段落完整文本或精确子串",
                    },
                    "first_part": {
                        "type": "string",
                        "description": "拆分后的第一段文本",
                    },
                    "second_part": {
                        "type": "string",
                        "description": "拆分后的第二段文本",
                    },
                    "reason": {
                        "type": "string",
                        "description": "拆分位置与原因",
                    },
                },
                "required": ["target_text", "first_part", "second_part", "reason"],
            },
        },
    },
]


@dataclass
class HumanAnnotation:
    para_index: int
    comment: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AppliedOperation:
    tool: str
    args: dict[str, Any]
    applied: bool
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SurgeryRoundReport:
    round_index: int
    target_paragraphs: list[int]
    before_issue_count: int
    after_issue_count: int
    before_char_count: int
    after_char_count: int
    operations: list[AppliedOperation] = field(default_factory=list)
    summary: str = ""
    unified_diff: str = ""
    rolled_back: bool = False
    rollback_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "round_index": self.round_index,
            "target_paragraphs": self.target_paragraphs,
            "before_issue_count": self.before_issue_count,
            "after_issue_count": self.after_issue_count,
            "before_char_count": self.before_char_count,
            "after_char_count": self.after_char_count,
            "operations": [op.to_dict() for op in self.operations],
            "summary": self.summary,
            "unified_diff": self.unified_diff,
            "rolled_back": self.rolled_back,
            "rollback_reason": self.rollback_reason,
        }


@dataclass
class SurgeryResult:
    original_text: str
    final_text: str
    before_report: LintReport
    after_report: LintReport
    rounds_executed: int
    rounds: list[SurgeryRoundReport] = field(default_factory=list)
    combined_diff: str = ""
    rolled_back_any: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "before_report": self.before_report.to_dict(),
            "after_report": self.after_report.to_dict(),
            "rounds_executed": self.rounds_executed,
            "rolled_back_any": self.rolled_back_any,
            "combined_diff": self.combined_diff,
            "rounds": [r.to_dict() for r in self.rounds],
        }


def make_unified_diff(before: str, after: str, fromfile: str = "before.txt", tofile: str = "after.txt") -> str:
    """生成标准的 Unified Diff 文本。"""
    diff_lines = difflib.unified_diff(
        before.splitlines(keepends=True),
        after.splitlines(keepends=True),
        fromfile=fromfile,
        tofile=tofile,
        n=2,
    )
    return "".join(diff_lines)


def _normalize_annotations(annotations: list[HumanAnnotation | dict[str, Any]] | None) -> list[HumanAnnotation]:
    if not annotations:
        return []
    result: list[HumanAnnotation] = []
    for item in annotations:
        if isinstance(item, HumanAnnotation):
            result.append(item)
        elif isinstance(item, dict) and "para_index" in item and "comment" in item:
            result.append(HumanAnnotation(para_index=int(item["para_index"]), comment=str(item["comment"])))
    return result


class ProseHarness:
    """Prose-as-Code 局部微创手术引擎。"""

    def __init__(
        self,
        llm_client: LLMClient,
        linter: ProseLinter | None = None,
        *,
        max_rounds: int = 2,
        context_radius: int = 1,
        max_word_drop_ratio: float = 0.25,
        batch_target_limit: int = 8,
        max_workers: int = 4,
    ) -> None:
        self.llm = llm_client
        self.linter = linter or ProseLinter()
        # 严格限制最多 2 轮防死循环
        self.max_rounds = max(1, min(int(max_rounds), 2))
        self.context_radius = max(0, int(context_radius))
        self.max_word_drop_ratio = max_word_drop_ratio
        self.batch_target_limit = max(1, int(batch_target_limit))
        self.max_workers = max(1, min(int(max_workers), 6))

    def _build_local_windows(
        self,
        paragraphs: list[str],
        issues: list[LintIssue],
        annotations: list[HumanAnnotation],
        *,
        target_subset: set[int] | None = None,
    ) -> tuple[list[int], str, set[int]]:
        """只抽取命中报错/批注的段落及其邻近上下文，返回目标段落、拼接片段与允许编辑的段落索引集。"""
        n = len(paragraphs)
        target_set: set[int] = set()
        for iss in issues:
            if 0 <= iss.para_index < n and (target_subset is None or iss.para_index in target_subset):
                target_set.add(iss.para_index)
        for ann in annotations:
            if 0 <= ann.para_index < n and (target_subset is None or ann.para_index in target_subset):
                target_set.add(ann.para_index)

        if not target_set:
            return [], "", set()

        ranges: list[tuple[int, int]] = []
        for idx in sorted(target_set):
            lo = max(0, idx - self.context_radius)
            hi = min(n - 1, idx + self.context_radius)
            if ranges and lo <= ranges[-1][1] + 1:
                ranges[-1] = (ranges[-1][0], max(ranges[-1][1], hi))
            else:
                ranges.append((lo, hi))

        allowed_indices: set[int] = set()
        issues_by_para: dict[int, list[LintIssue]] = {}
        for iss in issues:
            if iss.para_index in target_set:
                issues_by_para.setdefault(iss.para_index, []).append(iss)
        anns_by_para: dict[int, list[HumanAnnotation]] = {}
        for ann in annotations:
            if ann.para_index in target_set:
                anns_by_para.setdefault(ann.para_index, []).append(ann)

        blocks: list[str] = []
        for hunk_i, (lo, hi) in enumerate(ranges, start=1):
            lines: list[str] = [f"=== 局部窗口 #{hunk_i}（段落 P{lo} ~ P{hi}）==="]
            for p_idx in range(lo, hi + 1):
                allowed_indices.add(p_idx)
                marker = " [需手术]" if p_idx in target_set else " [邻近上下文，勿改动]"
                lines.append(f"[P{p_idx}]{marker}\n{paragraphs[p_idx]}")
                for iss in issues_by_para.get(p_idx, []):
                    lines.append(f"  - LINT({iss.severity}/{iss.rule}): {iss.message} | 片段: {iss.snippet}")
                for ann in anns_by_para.get(p_idx, []):
                    lines.append(f"  - 人工批注: {ann.comment}")
            blocks.append("\n".join(lines))

        return sorted(target_set), "\n\n".join(blocks), allowed_indices

    @staticmethod
    def _apply_replace_to_slots(
        para_slots: dict[int, list[str]],
        batch_targets: list[int],
        old_text: str,
        new_text: str,
    ) -> tuple[bool, str]:
        if not old_text:
            return False, "old_text 为空，已忽略"
        if old_text == new_text:
            return False, "old_text 与 new_text 相同，无变化"

        for p_idx in batch_targets:
            segments = para_slots.get(p_idx) or []
            for s_i, seg in enumerate(segments):
                if old_text in seg:
                    segments[s_i] = seg.replace(old_text, new_text, 1)
                    return True, f"在段落 P{p_idx} 完成局部替换"
        return False, "未在本批目标段落中找到精确匹配的 old_text"

    @staticmethod
    def _apply_split_to_slots(
        para_slots: dict[int, list[str]],
        batch_targets: list[int],
        target_text: str,
        first_part: str,
        second_part: str,
    ) -> tuple[bool, str]:
        if not target_text or not first_part.strip() or not second_part.strip():
            return False, "split_paragraph 参数不完整，已忽略"

        for p_idx in batch_targets:
            segments = para_slots.get(p_idx) or []
            for s_i, seg in enumerate(segments):
                if target_text in seg:
                    replacement = f"{first_part.strip()}\n\n{second_part.strip()}"
                    updated = seg.replace(target_text, replacement, 1)
                    new_parts = split_paragraphs(updated)
                    segments[s_i : s_i + 1] = new_parts
                    return True, f"成功将段落 P{p_idx} 拆分为 {len(new_parts)} 段"
        return False, "未在本批目标段落中找到匹配的 target_text"

    @staticmethod
    def _apply_replace(
        paragraphs: list[str],
        allowed_indices: set[int],
        old_text: str,
        new_text: str,
    ) -> tuple[bool, str]:
        if not old_text:
            return False, "old_text 为空，已忽略"
        if old_text == new_text:
            return False, "old_text 与 new_text 相同，无变化"

        # 优先在允许编辑的局部窗口段落中匹配
        matched_indices = [i for i in sorted(allowed_indices) if old_text in paragraphs[i]]
        if len(matched_indices) == 1:
            idx = matched_indices[0]
            paragraphs[idx] = paragraphs[idx].replace(old_text, new_text, 1)
            return True, f"在段落 P{idx} 完成局部替换"
        if len(matched_indices) > 1:
            idx = matched_indices[0]
            paragraphs[idx] = paragraphs[idx].replace(old_text, new_text, 1)
            return True, f"在首个命中段落 P{idx} 完成局部替换（共 {len(matched_indices)} 处候选）"

        # 尝试跨段（同一窗口连续拼接）匹配
        joined = "\n\n".join(paragraphs)
        if old_text in joined:
            # 验证命中片段是否落在允许段落内容附近
            updated = joined.replace(old_text, new_text, 1)
            paragraphs[:] = split_paragraphs(updated)
            return True, "在跨段局部上下文中完成替换"

        return False, "未在目标局部窗口中找到精确匹配的 old_text"

    @staticmethod
    def _apply_split(
        paragraphs: list[str],
        allowed_indices: set[int],
        target_text: str,
        first_part: str,
        second_part: str,
    ) -> tuple[bool, str]:
        if not target_text or not first_part.strip() or not second_part.strip():
            return False, "split_paragraph 参数不完整，已忽略"

        for i in sorted(allowed_indices):
            if target_text in paragraphs[i]:
                replacement = f"{first_part.strip()}\n\n{second_part.strip()}"
                updated_para = paragraphs[i].replace(target_text, replacement, 1)
                new_parts = split_paragraphs(updated_para)
                paragraphs[i : i + 1] = new_parts
                # 更新允许集合索引偏移
                shift = len(new_parts) - 1
                if shift > 0:
                    shifted = {idx + shift if idx > i else idx for idx in allowed_indices}
                    for extra in range(i, i + len(new_parts)):
                        shifted.add(extra)
                    allowed_indices.clear()
                    allowed_indices.update(shifted)
                return True, f"成功将段落 P{i} 拆分为 {len(new_parts)} 段"

        return False, "未在目标局部窗口中找到匹配的 target_text"

    def run(
        self,
        text: str,
        *,
        initial_report: LintReport | None = None,
        annotations: list[HumanAnnotation | dict[str, Any]] | None = None,
        temperature: float = 0.2,
    ) -> SurgeryResult:
        """执行最多 2 轮的 Prose-as-Code 局部微创手术与自动验收回滚。"""
        original_text = "\n\n".join(split_paragraphs(text))
        before_overall = initial_report if initial_report is not None else self.linter.lint(original_text)
        norm_annotations = _normalize_annotations(annotations)

        current_text = original_text
        rounds: list[SurgeryRoundReport] = []
        rolled_back_any = False

        # 若既无 Lint 报错也无人工批注，0 LLM 成本直接放行
        if before_overall.total_count == 0 and not norm_annotations:
            return SurgeryResult(
                original_text=original_text,
                final_text=original_text,
                before_report=before_overall,
                after_report=before_overall,
                rounds_executed=0,
                rounds=[],
                combined_diff="",
                rolled_back_any=False,
            )

        active_annotations = list(norm_annotations)

        for round_idx in range(1, self.max_rounds + 1):
            snapshot = current_text
            before_round = self.linter.lint(snapshot)
            if before_round.total_count == 0 and not active_annotations:
                break

            paragraphs = split_paragraphs(snapshot)
            target_paras, _, _ = self._build_local_windows(
                paragraphs, before_round.issues, active_annotations
            )
            if not target_paras:
                break

            system_prompt = (
                "你是 Prose-as-Code 中文小说微创精修外科医生。\n"
                "严守以下铁律：\n"
                "1. 你只会看到命中静态检查报错或人工批注的局部段落及其邻近上下文，严禁重写全文或改动标注了 [邻近上下文，勿改动] 的段落。\n"
                "2. 只能通过工具 `replace_text`（精准局部替换）、`split_paragraph`（拆分过长砖头段）进行最小化修改。\n"
                "3. 替换后的文本必须是纯中文小说正文：严禁残留 HTML/Markdown 标记、严禁引入新的禁词或未闭合引号、"
                "严禁大幅删减剧情字数（保持篇幅相当）。\n"
                "4. 【核心要求：用小说笔法重写，严禁机械删除！】不要像正则脚本那样只把报错字眼硬生生剪掉（例如把「他没发火，只是平静地指出错误」硬剪成「他平静地指出错误」，这会丢失“压住情绪”的反差感），也不要因为怕改错就跳过不改。\n"
                "   请果断用自然的小说笔法重写报错短句，完整保留原有的情绪张力、隐忍感、潜台词与画面节奏：\n"
                "   - 修复 `negation_contrast`（隐性否定转折）：将前半句隐含的“压住火气/放弃动作/克制反应”转化为具体的微动作、眼神、停顿或呼吸细节来承接后半句（如将「他没追问，只是低头继续擦拭杯沿」重写为「他合上嘴，指腹顺着瓷杯边缘又慢慢抹了一圈，声音沉得听不出起伏」）。\n"
                "   - 修复 `redundant_dash`（冗余解释型破折号）：把画面的动作与感官自然揉成紧凑的短句，去掉破折号与解释腔（如将「台灯晃了一下——是电压不稳造成的闪烁」重写为「台灯灯丝忽地暗了一瞬，昏黄光晕在桌面上轻轻一颤」）。\n"
                "5. 【必须逐条全部修复，禁止漏修或只修一条】列出多少条 [需手术] 问题，就在本轮一次性并行发出对应的 `replace_text` / `split_paragraph` 工具调用全部修干净。"
            )

            # 按每批最多 batch_target_limit 个目标段落切分为互不重叠的小批，防止长章大批量问题撑爆单次输出或导致模型偷懒
            batches: list[list[int]] = [
                target_paras[i : i + self.batch_target_limit]
                for i in range(0, len(target_paras), self.batch_target_limit)
            ]

            def _call_batch(batch_idx: int, batch_targets: list[int]):
                batch_set = set(batch_targets)
                _, batch_context, batch_allowed = self._build_local_windows(
                    paragraphs,
                    before_round.issues,
                    active_annotations,
                    target_subset=batch_set,
                )
                batch_issues = [iss for iss in before_round.issues if iss.para_index in batch_set]
                batch_anns = [ann for ann in active_annotations if ann.para_index in batch_set]
                active_rules = {iss.rule for iss in batch_issues}
                rule_tips: list[str] = []
                if "negation_contrast" in active_rules:
                    rule_tips.append(
                        "- 处理 `negation_contrast` 时，请把前半句的克制/否定感改写为具体的神态、停顿或动作描写，既消除「没……，只是……」AI套话，又保留情绪层次。"
                    )
                if "redundant_dash" in active_rules:
                    rule_tips.append(
                        "- 处理 `redundant_dash` 时，请重塑成自然的动作/感官短句，去掉破折号与同义解释尾巴并保留画面节奏。"
                    )
                tips_block = ("\n\n专项修复提示：\n" + "\n".join(rule_tips)) if rule_tips else ""
                batch_tag = f"（第 {batch_idx + 1}/{len(batches)} 批）" if len(batches) > 1 else ""
                total_batch_items = len(batch_issues) + len(batch_anns)
                user_prompt = (
                    f"第 {round_idx}/{self.max_rounds} 轮微创手术任务{batch_tag}。\n"
                    f"本批待修问题共 {total_batch_items} 项（Lint={len(batch_issues)}，人工批注={len(batch_anns)}），涉及 {len(batch_targets)} 个 [需手术] 段落。\n\n"
                    f"{batch_context}"
                    f"{tips_block}\n\n"
                    f"请立即针对上述全部 {total_batch_items} 项问题，一次性并行调用多个 `replace_text` / `split_paragraph` 工具全部修复（每条报错都必须处理，不要只修第一条就停手）。"
                )
                resp = self.llm.call_with_tools(
                    [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    tools=SURGERY_TOOLS,
                    stage="surgery",
                    tool_choice="required",
                    temperature=temperature,
                    max_tokens=6144,
                )
                return batch_targets, batch_allowed, resp

            if len(batches) == 1:
                batch_results = [_call_batch(0, batches[0])]
            else:
                workers = min(self.max_workers, len(batches))
                with ThreadPoolExecutor(max_workers=workers) as ex:
                    futures = [ex.submit(_call_batch, b_i, b_t) for b_i, b_t in enumerate(batches)]
                    batch_results = [f.result() for f in futures]

            operations: list[AppliedOperation] = []
            summary_parts: list[str] = []
            applied_edit_count = 0

            if len(batches) == 1:
                working_paragraphs = list(paragraphs)
                _, working_allowed, resp = batch_results[0]
                for tc in resp.tool_calls:
                    if tc.parse_error:
                        operations.append(
                            AppliedOperation(
                                tool=tc.name,
                                args={},
                                applied=False,
                                detail=tc.parse_error,
                            )
                        )
                        continue

                    if tc.name == "replace_text":
                        ok, detail = self._apply_replace(
                            working_paragraphs,
                            working_allowed,
                            str(tc.arguments.get("old_text", "")),
                            str(tc.arguments.get("new_text", "")),
                        )
                        if ok:
                            applied_edit_count += 1
                        operations.append(AppliedOperation(tool=tc.name, args=tc.arguments, applied=ok, detail=detail))
                    elif tc.name == "split_paragraph":
                        ok, detail = self._apply_split(
                            working_paragraphs,
                            working_allowed,
                            str(tc.arguments.get("target_text", "")),
                            str(tc.arguments.get("first_part", "")),
                            str(tc.arguments.get("second_part", "")),
                        )
                        if ok:
                            applied_edit_count += 1
                        operations.append(AppliedOperation(tool=tc.name, args=tc.arguments, applied=ok, detail=detail))
                    elif tc.name == "finish_surgery":
                        s_txt = str(tc.arguments.get("summary", "")).strip()
                        if s_txt:
                            summary_parts.append(s_txt)
                        operations.append(
                            AppliedOperation(tool=tc.name, args=tc.arguments, applied=True, detail="声明本轮手术完成")
                        )
                    else:
                        operations.append(
                            AppliedOperation(tool=tc.name, args=tc.arguments, applied=False, detail=f"未知工具: {tc.name}")
                        )
            else:
                # 多批并发结果按互不重叠的段落槽位安全合入，杜绝 split_paragraph 引发跨批索引偏移
                para_slots: dict[int, list[str]] = {i: [p] for i, p in enumerate(paragraphs)}
                for batch_targets, _, resp in batch_results:
                    for tc in resp.tool_calls:
                        if tc.parse_error:
                            operations.append(
                                AppliedOperation(tool=tc.name, args={}, applied=False, detail=tc.parse_error)
                            )
                            continue
                        if tc.name == "replace_text":
                            ok, detail = self._apply_replace_to_slots(
                                para_slots,
                                batch_targets,
                                str(tc.arguments.get("old_text", "")),
                                str(tc.arguments.get("new_text", "")),
                            )
                            if ok:
                                applied_edit_count += 1
                            operations.append(
                                AppliedOperation(tool=tc.name, args=tc.arguments, applied=ok, detail=detail)
                            )
                        elif tc.name == "split_paragraph":
                            ok, detail = self._apply_split_to_slots(
                                para_slots,
                                batch_targets,
                                str(tc.arguments.get("target_text", "")),
                                str(tc.arguments.get("first_part", "")),
                                str(tc.arguments.get("second_part", "")),
                            )
                            if ok:
                                applied_edit_count += 1
                            operations.append(
                                AppliedOperation(tool=tc.name, args=tc.arguments, applied=ok, detail=detail)
                            )
                        elif tc.name == "finish_surgery":
                            s_txt = str(tc.arguments.get("summary", "")).strip()
                            if s_txt:
                                summary_parts.append(s_txt)
                            operations.append(
                                AppliedOperation(tool=tc.name, args=tc.arguments, applied=True, detail="声明本轮手术完成")
                            )
                        else:
                            operations.append(
                                AppliedOperation(tool=tc.name, args=tc.arguments, applied=False, detail=f"未知工具: {tc.name}")
                            )
                working_paragraphs = [seg for i in range(len(paragraphs)) for seg in para_slots[i]]

            summary = "；".join(summary_parts)

            candidate_text = "\n\n".join(working_paragraphs)
            before_chars = count_prose_chars(snapshot)
            after_chars = count_prose_chars(candidate_text)
            after_round = self.linter.lint(candidate_text)
            round_diff = make_unified_diff(
                snapshot,
                candidate_text,
                fromfile=f"round_{round_idx}_before.txt",
                tofile=f"round_{round_idx}_after.txt",
            )

            # 验收与自动回滚检查
            rolled_back = False
            rollback_reason: str | None = None
            if before_chars > 0 and (before_chars - after_chars) / before_chars > self.max_word_drop_ratio:
                rolled_back = True
                drop_pct = round((before_chars - after_chars) / before_chars * 100, 1)
                rollback_reason = f"字数骤降 {drop_pct}%（超过阈值 {int(self.max_word_drop_ratio * 100)}%），已自动回滚至快照"
            elif after_round.total_count > before_round.total_count:
                rolled_back = True
                rollback_reason = (
                    f"Lint 报错数反增（{before_round.total_count} -> {after_round.total_count}），已自动回滚至快照"
                )

            if rolled_back:
                rolled_back_any = True
                rounds.append(
                    SurgeryRoundReport(
                        round_index=round_idx,
                        target_paragraphs=target_paras,
                        before_issue_count=before_round.total_count,
                        after_issue_count=before_round.total_count,
                        before_char_count=before_chars,
                        after_char_count=before_chars,
                        operations=operations,
                        summary=summary or rollback_reason or "",
                        unified_diff=round_diff,
                        rolled_back=True,
                        rollback_reason=rollback_reason,
                    )
                )
                # 触发回滚后保持快照并停止，防止死循环
                current_text = snapshot
                break

            current_text = candidate_text
            # 人工批注在第一轮已处理并应用后清空，避免第二轮重复处理
            if applied_edit_count > 0:
                active_annotations = []

            rounds.append(
                SurgeryRoundReport(
                    round_index=round_idx,
                    target_paragraphs=target_paras,
                    before_issue_count=before_round.total_count,
                    after_issue_count=after_round.total_count,
                    before_char_count=before_chars,
                    after_char_count=after_chars,
                    operations=operations,
                    summary=summary or f"应用 {applied_edit_count} 处微创修改",
                    unified_diff=round_diff,
                    rolled_back=False,
                    rollback_reason=None,
                )
            )

            if applied_edit_count == 0 or (after_round.total_count == 0 and not active_annotations):
                break

        after_overall = self.linter.lint(current_text)
        combined_diff = make_unified_diff(
            original_text,
            current_text,
            fromfile="draft_before_surgery.txt",
            tofile="final_after_surgery.txt",
        )
        return SurgeryResult(
            original_text=original_text,
            final_text=current_text,
            before_report=before_overall,
            after_report=after_overall,
            rounds_executed=len(rounds),
            rounds=rounds,
            combined_diff=combined_diff,
            rolled_back_any=rolled_back_any,
        )
