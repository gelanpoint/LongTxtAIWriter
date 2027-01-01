"""0 LLM 成本、纯 Python 确定性正文静态检查器 (Prose Linter)。

检查项：
1. banned_cliche: 禁词与 AI 高频烂梗正则（内置 + 自定义）
2. repetition_density: 局部高频词/短语重复密度（滑动窗口检测）
3. brick_paragraph: 过长“砖头段”（默认单段 > 320 字）
4. unclosed_quotes: 未闭合中文引号（“” / 「」 / 『』）
5. markup_leak: 混入 Markdown / HTML 标记（<p>、**、###、列表项 - 等）
6. character_typo: 可选的人名错别字检查
7. negation_contrast: 隐性否定转折（高级版“不是……而是……”AI腔）
8. redundant_dash: 冗余解释型破折号 / 单段破折号过密
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Any

DEFAULT_BANNED_PATTERNS: list[tuple[str, str]] = [
    ("指尖泛白", r"指尖泛白"),
    ("指节/骨节泛白", r"(?:指节|骨节)泛白"),
    ("心头一震", r"心头一震"),
    ("这不是……而是……", r"这不是.{1,25}?而是"),
    ("拉开了……的序幕", r"拉开了.{1,25}?序幕"),
    ("仿佛被……击中", r"仿佛被.{1,15}?击中"),
    ("瞳孔骤缩/微缩", r"瞳孔(?:骤缩|微缩)"),
    ("喉结滚动", r"喉结(?:上下)?滚动"),
    ("呼吸一滞", r"呼吸一滞"),
    ("倒吸凉气", r"倒吸(?:一口)?凉气"),
    ("空气仿佛凝固", r"空气仿佛凝固"),
    ("死一般的寂静", r"死一般的寂静"),
    ("似笑非笑/邪魅一笑", r"(?:似笑非笑|邪魅一笑)"),
    ("生理性泪水", r"生理性泪水"),
    ("命运的齿轮", r"命运的齿轮"),
]

# 局部重复检测中排除的极高频汉语虚词/连接词/常见动词片段，降低误报
_DEFAULT_STOP_GRAMS: set[str] = {
    "一个", "一种", "一下", "一点", "一丝", "一阵", "一声", "一道", "一只", "一张", "一条",
    "没有", "不是", "已经", "自己", "什么", "怎么", "为什么", "这样", "那样", "这个", "那个",
    "这里", "那里", "时候", "突然", "然后", "但是", "可是", "因为", "所以", "如果", "虽然",
    "只是", "还是", "或者", "而且", "不过", "其实", "大概", "似乎", "好像", "一样", "一般",
    "看着", "说道", "问道", "笑着", "知道", "觉得", "看到", "听到", "感觉", "声音", "目光",
    "眼神", "空气", "视线", "起来", "下来", "出来", "进去", "过去", "过来", "回去", "回来",
    "可以", "不能", "不会", "不要", "应该", "必须", "正在", "继续", "开始", "慢慢", "轻轻",
    "微微", "淡淡", "低声", "抬头", "低头", "转身", "伸手", "门口", "门外", "桌面上", "手腕",
    "表盘", "指针", "怀表", "玻璃", "雨声", "柜台", "钟表", "时间",
}

_MARKUP_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("HTML标签", re.compile(r"</?(?:p|div|br|span|b|strong|i|em|ul|ol|li|h[1-6])\b[^>]*>", re.I)),
    ("Markdown加粗", re.compile(r"\*\*[^*\n]{1,80}\*\*")),
    ("Markdown标题", re.compile(r"^\s*#{1,6}\s+\S")),
    ("Markdown列表项", re.compile(r"^\s*[-*+]\s+\S")),
    ("Markdown代码块", re.compile(r"```")),
]

_QUOTE_PAIRS: list[tuple[str, str]] = [
    ("“", "”"),
    ("「", "」"),
    ("『", "』"),
]

# 隐性否定转折与对称套句（AI 常见“没/不是……，只是/而是……”“与其说……不如说”“看似……实则”）
_NEGATION_CONTRAST_RE = re.compile(
    r"(?:什么也没|没有|并不|不再|并非|不是|(?<![沉淹隐埋])没)[^。！？!?\n“”「」『』]{1,18}[，,]\s*(?:仅仅是|只是|而是|只有|反倒)"
    r"|与其说[^。！？!?\n“”「」『』]{1,18}[，,]?\s*不如说"
    r"|(?:看似|表面上?)[^。！？!?\n“”「」『』]{1,16}[，,]\s*(?:实则|实际上?|其实)"
)

# 停顿读秒 AI 腔（如「看了两秒」「沉默两秒」「愣了半秒」）
_PAUSE_SECONDS_RE = re.compile(
    r"(?:看了|盯了|愣了|停了|顿了|沉默了?|静默了?|安静了?|对视了?|僵了|停顿了?|隔了|等了)\s*"
    r"(?:约莫?|大约|足足|整整|不到|将近)?\s*"
    r"(?:半|一两|两三|一|二|两|三|几|零点[一二三四五六七八九]|[0-9]+(?:\.[0-9]+)?)\s*秒钟?"
)

# 冗余解释型破折号（破折号后直接同义解释前文）
_EXPLANATORY_DASH_RE = re.compile(
    r"——\s*(?:是|那是|这是|像是|仿佛|似乎|一种|一个|某种|也就是|换句话说|因为)"
)
_SENTENCE_END_RE = re.compile(r"[。！？!?\n]")


@dataclass
class LintIssue:
    rule: str
    severity: str  # "error" | "warning"
    para_index: int
    snippet: str
    message: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class LintReport:
    issues: list[LintIssue] = field(default_factory=list)
    char_count: int = 0
    paragraph_count: int = 0

    @property
    def error_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == "error")

    @property
    def warning_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == "warning")

    @property
    def total_count(self) -> int:
        return len(self.issues)

    def issues_by_paragraph(self) -> dict[int, list[LintIssue]]:
        grouped: dict[int, list[LintIssue]] = {}
        for issue in self.issues:
            grouped.setdefault(issue.para_index, []).append(issue)
        return grouped

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_count": self.total_count,
            "error_count": self.error_count,
            "warning_count": self.warning_count,
            "char_count": self.char_count,
            "paragraph_count": self.paragraph_count,
            "issues": [i.to_dict() for i in self.issues],
        }


@dataclass
class LinterConfig:
    banned_patterns: list[tuple[str, str]] = field(
        default_factory=lambda: list(DEFAULT_BANNED_PATTERNS)
    )
    custom_banned_words: list[str] = field(default_factory=list)
    max_paragraph_chars: int = 320
    repeat_window_chars: int = 180
    repeat_threshold: int = 3
    repeat_min_len: int = 3
    repeat_max_len: int = 4
    ignore_repeat_terms: list[str] = field(default_factory=list)
    character_typos: dict[str, str] = field(default_factory=dict)
    enable_negation_contrast: bool = True
    enable_redundant_dash: bool = True
    enable_pause_seconds: bool = True


def split_paragraphs(text: str) -> list[str]:
    """按空行或换行稳定切分自然段（保留顺序与非空段落）。"""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return []
    # 优先按双换行切分；若全文为单换行分段则按单换行切分
    if "\n\n" in normalized:
        raw_parts = re.split(r"\n{2,}", normalized)
    else:
        raw_parts = normalized.split("\n")
    return [p.strip() for p in raw_parts if p.strip()]


def count_prose_chars(text: str) -> int:
    """统计正文有效字数（去除空白字符）。"""
    return len(re.sub(r"\s+", "", text))


class ProseLinter:
    """确定性中文小说静态检查器。"""

    def __init__(self, config: LinterConfig | None = None) -> None:
        self.config = config or LinterConfig()
        self._compiled_banned: list[tuple[str, re.Pattern[str]]] = [
            (label, re.compile(pattern)) for label, pattern in self.config.banned_patterns
        ]
        for word in self.config.custom_banned_words:
            w = word.strip()
            if not w:
                continue
            # 支持“不是……而是……”简写自动转为正则
            if "……" in w:
                parts = [re.escape(part) for part in w.split("……") if part]
                regex = r".{1,25}?".join(parts)
            else:
                regex = re.escape(w)
            self._compiled_banned.append((w, re.compile(regex)))

        self._stop_grams = set(_DEFAULT_STOP_GRAMS) | set(self.config.ignore_repeat_terms)

    def lint(self, text: str) -> LintReport:
        paragraphs = split_paragraphs(text)
        issues: list[LintIssue] = []

        for idx, para in enumerate(paragraphs):
            issues.extend(self._check_banned_cliches(idx, para))
            issues.extend(self._check_markup_leak(idx, para))
            issues.extend(self._check_unclosed_quotes(idx, para))
            issues.extend(self._check_brick_paragraph(idx, para))
            issues.extend(self._check_character_typos(idx, para))
            issues.extend(self._check_repetition_density(idx, para))
            if self.config.enable_negation_contrast:
                issues.extend(self._check_negation_contrast(idx, para))
            if self.config.enable_redundant_dash:
                issues.extend(self._check_redundant_dash(idx, para))
            if self.config.enable_pause_seconds:
                issues.extend(self._check_pause_seconds(idx, para))

        return LintReport(
            issues=issues,
            char_count=count_prose_chars(text),
            paragraph_count=len(paragraphs),
        )

    def _check_banned_cliches(self, idx: int, para: str) -> list[LintIssue]:
        found: list[LintIssue] = []
        for label, pattern in self._compiled_banned:
            for m in pattern.finditer(para):
                start = max(0, m.start() - 10)
                end = min(len(para), m.end() + 10)
                found.append(
                    LintIssue(
                        rule="banned_cliche",
                        severity="error",
                        para_index=idx,
                        snippet=para[start:end],
                        message=f"命中禁词/AI烂梗「{label}」: {m.group(0)}",
                    )
                )
        return found

    def _check_markup_leak(self, idx: int, para: str) -> list[LintIssue]:
        found: list[LintIssue] = []
        for label, pattern in _MARKUP_RULES:
            for line in para.split("\n"):
                m = pattern.search(line)
                if m:
                    found.append(
                        LintIssue(
                            rule="markup_leak",
                            severity="error",
                            para_index=idx,
                            snippet=m.group(0)[:60],
                            message=f"正文中混入{label}标记，请改写为纯中文小说正文。",
                        )
                    )
                    break
        return found

    def _check_unclosed_quotes(self, idx: int, para: str) -> list[LintIssue]:
        found: list[LintIssue] = []
        for open_q, close_q in _QUOTE_PAIRS:
            depth = 0
            mismatch = False
            for ch in para:
                if ch == open_q:
                    depth += 1
                elif ch == close_q:
                    depth -= 1
                    if depth < 0:
                        mismatch = True
                        break
            if mismatch or depth != 0:
                found.append(
                    LintIssue(
                        rule="unclosed_quotes",
                        severity="error",
                        para_index=idx,
                        snippet=para[:60] + ("…" if len(para) > 60 else ""),
                        message=f"中文引号 {open_q}{close_q} 未正确成对闭合（开={para.count(open_q)}, 闭={para.count(close_q)}）。",
                    )
                )
        return found

    def _check_brick_paragraph(self, idx: int, para: str) -> list[LintIssue]:
        length = count_prose_chars(para)
        if length > self.config.max_paragraph_chars:
            return [
                LintIssue(
                    rule="brick_paragraph",
                    severity="warning",
                    para_index=idx,
                    snippet=f"{para[:35]}……{para[-25:]}",
                    message=f"单段字数达 {length} 字，超过上限 {self.config.max_paragraph_chars} 字（砖头段），建议在自然停顿处拆分为两段。",
                )
            ]
        return []

    def _check_character_typos(self, idx: int, para: str) -> list[LintIssue]:
        if not self.config.character_typos:
            return []
        found: list[LintIssue] = []
        for wrong, correct in self.config.character_typos.items():
            if not wrong:
                continue
            pos = para.find(wrong)
            if pos != -1:
                start = max(0, pos - 10)
                end = min(len(para), pos + len(wrong) + 10)
                found.append(
                    LintIssue(
                        rule="character_typo",
                        severity="error",
                        para_index=idx,
                        snippet=para[start:end],
                        message=f"疑似人名错别字「{wrong}」，应为「{correct}」。",
                    )
                )
        return found

    def _check_repetition_density(self, idx: int, para: str) -> list[LintIssue]:
        """滑动窗口检测单段内高频重复词/短语密度。"""
        # 仅对连续中文片段做 n-gram 统计，避免跨标点伪短语
        clean_runs = re.findall(r"[\u4e00-\u9fff]{2,}", para)
        if not clean_runs:
            return []

        window_size = self.config.repeat_window_chars
        threshold = self.config.repeat_threshold
        min_len = max(2, self.config.repeat_min_len)
        max_len = max(min_len, self.config.repeat_max_len)

        # 生成窗口列表
        windows: list[str] = []
        if len(para) <= window_size:
            windows.append(para)
        else:
            step = max(40, window_size // 2)
            for start in range(0, len(para) - window_size + 1, step):
                windows.append(para[start : start + window_size])
            if not windows or windows[-1] != para[-window_size:]:
                windows.append(para[-window_size:])

        reported_phrases: list[str] = []
        found: list[LintIssue] = []

        # 从长到短检测，去重子串与重叠滑动片段，每段最多报 Top 3 最高频短语以保持诊断精炼
        for n in range(max_len, min_len - 1, -1):
            worst_counts: Counter[str] = Counter()
            for win in windows:
                counts: Counter[str] = Counter()
                for run in re.findall(r"[\u4e00-\u9fff]+", win):
                    if len(run) < n:
                        continue
                    for i in range(len(run) - n + 1):
                        gram = run[i : i + n]
                        # 过滤全叠字（如“哈哈哈哈”）或停用词
                        if len(set(gram)) == 1 or gram in self._stop_grams:
                            continue
                        if any(term in gram for term in self.config.ignore_repeat_terms if term):
                            continue
                        counts[gram] += 1
                for gram, cnt in counts.items():
                    if cnt > worst_counts[gram]:
                        worst_counts[gram] = cnt

            for gram, cnt in worst_counts.most_common():
                if cnt < threshold:
                    continue
                if any(
                    gram in existing
                    or existing in gram
                    or (len(set(gram) & set(existing)) >= min(len(gram), len(existing)) - 1 and cnt == worst_counts.get(existing, cnt))
                    for existing in reported_phrases
                ):
                    continue
                reported_phrases.append(gram)
                found.append(
                    LintIssue(
                        rule="repetition_density",
                        severity="warning",
                        para_index=idx,
                        snippet=gram,
                        message=f"局部 {window_size} 字窗口内短语「{gram}」高频重复 {cnt} 次，建议替换表达以减少复读感。",
                    )
                )
                if len(found) >= 3:
                    return found
        return found

    def _check_negation_contrast(self, idx: int, para: str) -> list[LintIssue]:
        """检测隐性否定转折 AI 腔句式（如「没……，只是……」）。"""
        found: list[LintIssue] = []
        for m in _NEGATION_CONTRAST_RE.finditer(para):
            found.append(
                LintIssue(
                    rule="negation_contrast",
                    severity="warning",
                    para_index=idx,
                    snippet=m.group(0),
                    message="命中隐性否定转折句式（「没/不是……，只是/而是……」AI腔），建议改写为具体的微动作、神态或停顿描写，既去掉套话又保留原本的情绪张力。",
                )
            )
        return found

    def _check_redundant_dash(self, idx: int, para: str) -> list[LintIssue]:
        """检测冗余解释型破折号及单段破折号过密。"""
        found: list[LintIssue] = []
        for m in _EXPLANATORY_DASH_RE.finditer(para):
            end_match = _SENTENCE_END_RE.search(para, m.end())
            tail_limit = min(len(para), m.end() + 18)
            snippet_end = min(end_match.start(), tail_limit) if end_match else tail_limit
            found.append(
                LintIssue(
                    rule="redundant_dash",
                    severity="warning",
                    para_index=idx,
                    snippet=para[m.start() : snippet_end],
                    message="命中冗余解释型破折号（破折号后直接同义解释前文），建议重塑为紧凑自然的动作或感官短句，去掉解释腔并保留画面节奏。",
                )
            )

        dash_count = para.count("——")
        if dash_count >= 2 and not found:
            found.append(
                LintIssue(
                    rule="redundant_dash",
                    severity="warning",
                    para_index=idx,
                    snippet="——",
                    message=f"单段出现 {dash_count} 处破折号「——」，存在过度依赖破折号停顿/解释的痕迹，建议重塑为自然断句或动作衔接以保留节奏。",
                )
            )
        return found

    def _check_pause_seconds(self, idx: int, para: str) -> list[LintIssue]:
        """检测停顿读秒 AI 腔（如「看了两秒」「沉默两秒」「愣了半秒」）。"""
        found: list[LintIssue] = []
        for m in _PAUSE_SECONDS_RE.finditer(para):
            found.append(
                LintIssue(
                    rule="pause_seconds",
                    severity="warning",
                    para_index=idx,
                    snippet=m.group(0),
                    message="命中停顿读秒 AI 腔（用秒数标停顿），建议改用具体动作、视线移开或环境声响来呈现停顿感。",
                )
            )
        return found
