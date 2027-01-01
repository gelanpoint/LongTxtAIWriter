"""NovelWriter V1 Reborn 零成本单元测试（Mock LLM，不消耗真实 API）。

覆盖范围：
1. ContextBlockManager 积木块加载、启用/禁用、Token 估算与渲染；
2. ProseLinter 全部 6 类静态确定性检查规则；
3. ProseHarness 局部窗口隔离、正常微创替换 + split_paragraph + Unified Diff 生成；
4. ProseHarness 异常字数骤降 (>25%) 自动回滚、Lint 报错反增自动回滚、最多 2 轮防死循环；
5. OutlinePlanner 原生 Tool Calling 细纲拆解（Mock）。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.context_blocks import ContextBlockManager
from core.llm_client import LLMCallRecord, ToolCallItem, ToolCallResponse
from core.planner import OutlinePlanner
from core.prose_harness import HumanAnnotation, ProseHarness
from core.prose_linter import LinterConfig, ProseLinter


class MockLLMClient:
    """可控的 Mock LLM 客户端，记录每次收到的 messages 与 tools。"""

    def __init__(self, responses: list[ToolCallResponse]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def call_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        stage: str = "tool",
        tool_choice: Any = "auto",
        temperature: float = 0.2,
        max_tokens: int = 2048,
    ) -> ToolCallResponse:
        self.calls.append(
            {
                "stage": stage,
                "messages": messages,
                "tools": tools,
                "tool_choice": tool_choice,
            }
        )
        if not self._responses:
            return ToolCallResponse(
                content="",
                tool_calls=[
                    ToolCallItem(
                        id="call_fallback",
                        name="finish_surgery",
                        arguments={"summary": "无更多修改"},
                        raw_arguments='{"summary":"无更多修改"}',
                    )
                ],
                record=LLMCallRecord(
                    stage=stage,
                    mode="tool_call",
                    model="mock-model",
                    elapsed_sec=0.01,
                    prompt_tokens=10,
                    completion_tokens=10,
                    total_tokens=20,
                    usage_estimated=False,
                    estimated_prompt_tokens=10,
                    estimated_completion_tokens=10,
                    tool_calls_count=1,
                ),
            )
        return self._responses.pop(0)


# -------------------- 1. ContextBlockManager 测试 --------------------


def test_context_blocks_load_toggle_and_tokens(tmp_path: Path) -> None:
    (tmp_path / "01_a.md").write_text(
        "---\nname: alpha\ntitle: 设定A\nenabled: true\npriority: 10\n---\n主角林澈是一名钟表修复师。",
        encoding="utf-8",
    )
    (tmp_path / "02_b.md").write_text(
        "---\nname: beta\ntitle: 设定B\nenabled: false\npriority: 20\n---\n隐藏设定不应该默认进入上下文。",
        encoding="utf-8",
    )

    mgr = ContextBlockManager(tmp_path)
    assert [b.name for b in mgr.get_enabled_blocks()] == ["alpha"]
    tok_a = mgr.estimate_tokens(only_enabled=True)
    assert tok_a > 0
    assert "隐藏设定" not in mgr.render_prompt()

    assert mgr.enable("beta") is True
    assert [b.name for b in mgr.get_enabled_blocks()] == ["alpha", "beta"]
    assert mgr.estimate_tokens(only_enabled=True) > tok_a
    assert "隐藏设定" in mgr.render_prompt()

    mgr.disable("alpha")
    assert [b.name for b in mgr.get_enabled_blocks()] == ["beta"]


# -------------------- 2. ProseLinter 各类规则测试 --------------------


def test_prose_linter_detects_all_rules() -> None:
    long_brick = "雨滴顺着老街橱窗的玻璃滑落下来，柜台上的台灯投下一圈惨白的光晕。" * 12  # > 320 chars
    sample = "\n\n".join(
        [
            "他握紧螺丝刀，指尖泛白，心头一震，意识到这不是普通的怀表，而是拉开了灾难的序幕，仿佛被雷电击中。",
            "林测推门走进来，手里拿着**加粗的怀表**，嘴里念叨着<p>标签</p>。",
            "### 违规标题\n- 违规列表项",
            "苏晚咬碎一颗薄荷糖说道：“凌晨三点前必须修好。",
            long_brick,
            "他在冷风里冷冷一笑，对着橱窗冷冷一笑，转过身又对着门外冷冷一笑。",
        ]
    )

    linter = ProseLinter(
        LinterConfig(
            custom_banned_words=["螺丝刀"],
            max_paragraph_chars=320,
            repeat_threshold=3,
            character_typos={"林测": "林澈"},
        )
    )
    report = linter.lint(sample)
    rules = {iss.rule for iss in report.issues}

    assert "banned_cliche" in rules
    assert "markup_leak" in rules
    assert "unclosed_quotes" in rules
    assert "brick_paragraph" in rules
    assert "character_typo" in rules
    assert "repetition_density" in rules

    # 验证具体命中细节
    banned_msgs = [i.message for i in report.issues if i.rule == "banned_cliche"]
    assert any("指尖泛白" in m for m in banned_msgs)
    assert any("心头一震" in m for m in banned_msgs)
    assert any("这不是……而是……" in m for m in banned_msgs)
    assert any("拉开了……的序幕" in m for m in banned_msgs)
    assert any("仿佛被……击中" in m for m in banned_msgs)
    assert any("螺丝刀" in m for m in banned_msgs)

    typo_issues = [i for i in report.issues if i.rule == "character_typo"]
    assert len(typo_issues) == 1 and "林测" in typo_issues[0].message


def test_prose_linter_clean_text_has_zero_issues() -> None:
    clean = (
        "十一点五十分，暴雨敲打着老街拐角的玻璃橱窗。\n\n"
        "林澈把放大镜搁在橡胶垫上，右手食指指节轻敲桌面，听着墙上十几只挂钟参差不齐的滴答声。\n\n"
        "门铃突然响了。苏晚推开门，蓝牛仔外套滴着水，开口就说：“修表，凌晨三点前。”"
    )
    report = ProseLinter().lint(clean)
    assert report.total_count == 0


def test_prose_linter_negation_contrast() -> None:
    linter = ProseLinter()

    hit_1 = linter.lint("他没去看，只是扯了扯黏在身上的衬衫领口。")
    assert len(hit_1.issues) == 1
    assert hit_1.issues[0].rule == "negation_contrast"
    assert hit_1.issues[0].severity == "warning"

    hit_2 = linter.lint("他什么也没想，只是站在那里。")
    assert len(hit_2.issues) == 1
    assert hit_2.issues[0].rule == "negation_contrast"
    assert hit_2.issues[0].snippet.startswith("什么也没")

    hit_3 = linter.lint("他没急着去捡，只是把外套搭在椅背上。")
    assert any(i.rule == "negation_contrast" for i in hit_3.issues)

    hit_4 = linter.lint("这并非巧合，而是早有准备。她不再追问，只是收起纸条。他并不在意，仅仅是嫌吵。")
    assert len([i for i in hit_4.issues if i.rule == "negation_contrast"]) == 3

    # 不应误报正常动作句、沉没等非否定字、或跨引号对话
    assert linter.lint("他拉开抽屉拿出一把钥匙，顺手关上了门。").total_count == 0
    assert linter.lint("船体缓缓沉没，只是海面依旧平静。").total_count == 0
    assert linter.lint("他没接话，“只是雨太大了。”").total_count == 0

    # 支持通过 LinterConfig 关闭
    disabled = ProseLinter(LinterConfig(enable_negation_contrast=False))
    assert disabled.lint("他没去看，只是扯了扯黏在身上的衬衫领口。").total_count == 0


def test_prose_linter_redundant_dash() -> None:
    linter = ProseLinter()

    hit_exp = linter.lint("屏幕无声地亮了一下——是静音后微信消息的提示光。")
    assert len(hit_exp.issues) == 1
    assert hit_exp.issues[0].rule == "redundant_dash"
    assert hit_exp.issues[0].severity == "warning"
    assert hit_exp.issues[0].snippet.startswith("——是")

    hit_exp2 = linter.lint("一丝带着青苔腥气的风从缝隙钻进来——那是从窗台外沿吹来的。")
    assert len(hit_exp2.issues) == 1
    assert hit_exp2.issues[0].rule == "redundant_dash"

    hit_multi = linter.lint("他停顿了一下——门外雨声骤紧——然后缓缓拉开了门栓。")
    assert len(hit_multi.issues) == 1
    assert hit_multi.issues[0].rule == "redundant_dash"
    assert hit_multi.issues[0].snippet == "——"

    # 不应误报单个打断型戏剧破折号
    assert linter.lint("“你别——”他话没说完。").total_count == 0

    # 支持通过 LinterConfig 关闭
    disabled = ProseLinter(LinterConfig(enable_redundant_dash=False))
    assert disabled.lint("屏幕无声地亮了一下——是静音后微信消息的提示光。").total_count == 0


def test_prose_harness_fixes_negation_contrast_and_redundant_dash() -> None:
    draft = (
        "林澈没去看，只是扯了扯黏在身上的衬衫领口，听着窗外闷雷滚过老街屋檐。\n\n"
        "桌角手机的屏幕无声地亮了一下——是静音后微信消息的提示光，在昏暗店堂里格外刺眼。"
    )
    mock_llm = MockLLMClient(
        [
            ToolCallResponse(
                content="",
                tool_calls=[
                    ToolCallItem(
                        id="fix_neg",
                        name="replace_text",
                        arguments={
                            "old_text": "林澈没去看，只是扯了扯黏在身上的衬衫领口，",
                            "new_text": "林澈垂眼扯了扯黏在身上的衬衫领口，",
                            "reason": "移除隐性否定转折铺垫",
                        },
                        raw_arguments="{}",
                    ),
                    ToolCallItem(
                        id="fix_dash",
                        name="replace_text",
                        arguments={
                            "old_text": "屏幕无声地亮了一下——是静音后微信消息的提示光，",
                            "new_text": "屏幕无声地亮了一下，静音后的微信提示光，",
                            "reason": "移除冗余解释型破折号",
                        },
                        raw_arguments="{}",
                    ),
                    ToolCallItem(
                        id="done",
                        name="finish_surgery",
                        arguments={"summary": "已修复隐性否定转折与冗余解释破折号"},
                        raw_arguments="{}",
                    ),
                ],
            )
        ]
    )

    harness = ProseHarness(mock_llm, ProseLinter(), max_rounds=2)
    result = harness.run(draft)

    before_rules = {iss.rule for iss in result.before_report.issues}
    assert "negation_contrast" in before_rules
    assert "redundant_dash" in before_rules
    assert result.after_report.total_count == 0
    assert result.rolled_back_any is False
    assert "林澈垂眼扯了扯黏在身上的衬衫领口" in result.final_text
    assert "——" not in result.final_text

    sent_system_msg = mock_llm.calls[0]["messages"][0]["content"]
    sent_user_msg = mock_llm.calls[0]["messages"][1]["content"]
    assert "negation_contrast" in sent_system_msg
    assert "redundant_dash" in sent_system_msg
    assert "negation_contrast" in sent_user_msg
    assert "redundant_dash" in sent_user_msg


# -------------------- 3. ProseHarness 局部替换 + Diff + 局部窗口隔离 --------------------


def test_prose_harness_normal_replace_split_and_diff() -> None:
    first_half = (
        "台灯的冷白光压在墨绿色防静电工作垫上，机芯内部的黄铜齿轮排列得密密麻麻，那根沾着陈年表油的游丝细得几乎融进阴影里。"
        "林澈夹着尖头镊子，把单眼放大镜重新扣回左眉骨下方，呼吸放得很缓，生怕吐出的热气在镜片上凝出一层白雾。"
        "墙上挂着的十来只老式机械座钟各自走着节拍，嗒、嗒、嗒的轻响交错叠加，衬得巷口深夜格外死寂。"
        "柜台角落的紫砂茶杯早已凉透，水面浮着两片沉不下去的铁观音茶叶。"
    )
    second_half = (
        "外头的暴雨却丝毫没有转弱的意思，豆大的雨点顺着生锈的铁皮雨棚滚落下来，啪嗒啪嗒砸在青石板积水里，溅起细碎水花。"
        "街对面那盏老旧钠灯忽明忽暗，昏黄光线斜穿过布满水痕的玻璃橱窗，把陈列架上几只褪色闹钟拉出歪斜的长影。"
        "苏晚靠在木门边没再催促，只把兜里那盒铁皮薄荷糖捏得咔哒轻响，视线却始终越过雨幕，牢牢锁在巷尾那片被霓虹染红的黑暗处。"
        "潮湿的冷风顺着门缝挤进来，带着铁锈和柏油马路被雨水冲刷后的腥味。"
    )
    brick = first_half + second_half
    assert len(brick) > 320

    draft = "\n\n".join(
        [
            "第一段完全干净，不应该在局部上下文之外被改动，也不该出现在远离报错段的提示词中。",
            "第二段也很干净，离问题段还有距离，用于验证局部窗口隔离。",
            "第三段是邻近前文，林澈坐在柜台后盯着表盘。",
            "第四段出了问题：林澈心头一震，指尖泛白地放下镊子。",
            "第五段是邻近后文，苏晚把薄荷糖铁盒按在桌上。",
            brick,
        ]
    )

    mock_llm = MockLLMClient(
        [
            ToolCallResponse(
                content="",
                tool_calls=[
                    ToolCallItem(
                        id="c1",
                        name="replace_text",
                        arguments={
                            "old_text": "林澈心头一震，指尖泛白地放下镊子。",
                            "new_text": "林澈动作一顿，把镊子稳稳搁回垫子上。",
                            "reason": "移除禁词 心头一震、指尖泛白",
                        },
                        raw_arguments="{}",
                    ),
                    ToolCallItem(
                        id="c2",
                        name="split_paragraph",
                        arguments={
                            "target_text": brick,
                            "first_part": first_half,
                            "second_part": second_half,
                            "reason": "拆分超过 320 字的砖头段",
                        },
                        raw_arguments="{}",
                    ),
                    ToolCallItem(
                        id="c3",
                        name="finish_surgery",
                        arguments={"summary": "已替换禁词并拆分过长段落"},
                        raw_arguments="{}",
                    ),
                ],
            )
        ]
    )

    harness = ProseHarness(mock_llm, ProseLinter(), max_rounds=2, context_radius=1)
    result = harness.run(draft)

    assert result.before_report.total_count == 3  # 心头一震 + 指尖泛白 + brick_paragraph
    assert result.after_report.total_count == 0
    assert result.rounds_executed == 1
    assert result.rolled_back_any is False
    assert "林澈动作一顿，把镊子稳稳搁回垫子上。" in result.final_text
    assert "心头一震" not in result.final_text
    assert "指尖泛白" not in result.final_text
    assert "--- draft_before_surgery.txt" in result.combined_diff
    assert "+++ final_after_surgery.txt" in result.combined_diff
    assert "-第四段出了问题：林澈心头一震，指尖泛白地放下镊子。" in result.combined_diff
    assert "+第四段出了问题：林澈动作一顿，把镊子稳稳搁回垫子上。" in result.combined_diff

    # 验证局部上下文隔离：P0 和 P1 远离报错段 P3/P5，未发送给 LLM
    sent_user_msg = mock_llm.calls[0]["messages"][1]["content"]
    assert "第一段完全干净" not in sent_user_msg
    assert "第二段也很干净" not in sent_user_msg
    assert "第三段是邻近前文" in sent_user_msg
    assert "第四段出了问题" in sent_user_msg


# -------------------- 4. ProseHarness 异常字数骤降自动回滚 --------------------


def test_prose_harness_auto_rollback_on_word_drop_over_25_percent() -> None:
    para0 = "夜雨下得正急，钟表店的木门被推开时，门楣上的黄铜铃铛发出一连串清脆的撞击声，潮湿的冷风顺着门缝灌进来，吹动了桌角几张泛黄的修表登记单。"
    para1 = "林澈皱了皱眉，心头一震，手里那枚刚拆下来的发条盒险些滑落，他抬眼看向闯进来的少女，只见对方穿着洗得发白的牛仔外套，嘴里还含着一颗薄荷糖，神情比店外凌晨的雨夜还要冷硬。"
    draft = f"{para0}\n\n{para1}"

    # 模拟模型恶意把整段删成极短一句，造成字数骤降超过 25%
    mock_llm = MockLLMClient(
        [
            ToolCallResponse(
                content="",
                tool_calls=[
                    ToolCallItem(
                        id="c_drop",
                        name="replace_text",
                        arguments={
                            "old_text": para1,
                            "new_text": "林澈抬头看了她一眼。",
                            "reason": "过度精简导致字数骤降",
                        },
                        raw_arguments="{}",
                    ),
                    ToolCallItem(
                        id="c_done",
                        name="finish_surgery",
                        arguments={"summary": "删减完成"},
                        raw_arguments="{}",
                    ),
                ],
            )
        ]
    )

    harness = ProseHarness(mock_llm, ProseLinter(), max_rounds=2)
    result = harness.run(draft)

    assert result.rolled_back_any is True
    assert result.rounds_executed == 1
    assert result.rounds[0].rolled_back is True
    assert "字数骤降" in (result.rounds[0].rollback_reason or "")
    # 确认文本已完整回滚至原始快照
    assert result.final_text == draft
    assert result.combined_diff == ""


def test_prose_harness_auto_rollback_when_lint_issues_increase() -> None:
    draft = "林澈盯着怀表，心头一震。\n\n门外的雨声没有停。"
    mock_llm = MockLLMClient(
        [
            ToolCallResponse(
                content="",
                tool_calls=[
                    ToolCallItem(
                        id="c_worse",
                        name="replace_text",
                        arguments={
                            "old_text": "林澈盯着怀表，心头一震。",
                            "new_text": "**林澈**指尖泛白，这不是普通怀表，而是拉开了灾难的序幕：“未闭合",
                            "reason": "错误改写引入更多 lint 报错",
                        },
                        raw_arguments="{}",
                    )
                ],
            )
        ]
    )

    harness = ProseHarness(mock_llm, ProseLinter(), max_rounds=2)
    result = harness.run(draft)

    assert result.rolled_back_any is True
    assert result.rounds[0].rolled_back is True
    assert "反增" in (result.rounds[0].rollback_reason or "")
    assert result.final_text == draft


def test_prose_harness_respects_max_two_rounds_and_annotations() -> None:
    # 两轮后依然有残余问题，验证严格停在最多 2 轮防死循环
    draft = "林澈心头一震，指尖泛白。\n\n门外雨声淅沥。"
    mock_llm = MockLLMClient(
        [
            ToolCallResponse(
                content="",
                tool_calls=[
                    ToolCallItem(
                        id="r1",
                        name="replace_text",
                        arguments={
                            "old_text": "心头一震，",
                            "new_text": "微微蹙眉，",
                            "reason": "先修一个",
                        },
                        raw_arguments="{}",
                    )
                ],
            ),
            ToolCallResponse(
                content="",
                tool_calls=[
                    ToolCallItem(
                        id="r2",
                        name="replace_text",
                        arguments={
                            "old_text": "门外雨声淅沥。",
                            "new_text": "门外暴雨拍打着铁皮雨棚。",
                            "reason": "回应人工批注",
                        },
                        raw_arguments="{}",
                    )
                ],
            ),
        ]
    )

    harness = ProseHarness(mock_llm, ProseLinter(), max_rounds=5)  # 故意传 >2，内部硬上限应为 2
    assert harness.max_rounds == 2
    result = harness.run(draft, annotations=[HumanAnnotation(para_index=1, comment="加强雨声压迫感")])
    assert result.rounds_executed == 2
    assert len(mock_llm.calls) == 2
    assert "暴雨拍打着铁皮雨棚" in result.final_text


# -------------------- 5. OutlinePlanner 原生 Tool Calling 测试 --------------------


def test_outline_planner_parses_tool_call() -> None:
    mock_llm = MockLLMClient(
        [
            ToolCallResponse(
                content="",
                tool_calls=[
                    ToolCallItem(
                        id="plan_1",
                        name="submit_outline_plan",
                        arguments={
                            "chapter_title": "逆行的怀表",
                            "total_target_words": 3000,
                            "segments": [
                                {
                                    "index": 1,
                                    "title": "雨夜来客与预知碎窗",
                                    "plot": "苏晚雨夜闯入钟表店要求修好逆行怀表，林澈拒绝却在触碰时预见三分钟后橱窗碎裂。",
                                    "characters": ["林澈", "苏晚"],
                                    "target_words": 1500,
                                    "key_details": ["左手腕旧伤疤", "指节轻敲桌面", "薄荷糖", "逆走怀表"],
                                },
                                {
                                    "index": 2,
                                    "title": "拆表与门外追踪者",
                                    "plot": "林澈被迫接单开盖检修，两人察觉异常静默，追踪者已抵达橱窗之外。",
                                    "characters": ["林澈", "苏晚"],
                                    "target_words": 1500,
                                    "key_details": ["洗发白蓝色牛仔外套", "凌晨三点死循环倒计时", "玻璃橱窗危机"],
                                },
                            ],
                        },
                        raw_arguments="{}",
                    )
                ],
            )
        ]
    )

    planner = OutlinePlanner(mock_llm)
    plan = planner.plan("测试需求", segment_count=2, total_words=3000)
    assert plan.chapter_title == "逆行的怀表"
    assert len(plan.segments) == 2
    assert plan.segments[0].target_words == 1500
    assert "林澈" in plan.segments[0].characters


def test_thinking_params_and_fallback() -> None:
    import httpx
    from openai import BadRequestError
    from core.llm_client import LLMClient

    class DummyClient:
        pass

    # auto 模式不注入任何思考参数
    c_auto = LLMClient(api_key="k", base_url="http://x", model="m", client=DummyClient(), reasoning_effort="auto", thinking_budget=0)
    kw: dict[str, Any] = {"model": "m", "messages": []}
    c_auto.apply_thinking_params(kw)
    assert "reasoning_effort" not in kw
    assert "extra_body" not in kw

    # none 模式注入 reasoning_effort=none，且即使传了 budget 也不启用 thinking
    c_none = LLMClient(api_key="k", base_url="http://x", model="m", client=DummyClient(), reasoning_effort="none", thinking_budget=2048)
    kw2: dict[str, Any] = {"model": "m", "messages": []}
    c_none.apply_thinking_params(kw2)
    assert kw2["reasoning_effort"] == "none"
    assert "extra_body" not in kw2

    # low + budget=2048 正常注入，遇到 BadRequestError 时逐级降级 extra_body -> reasoning_effort
    c_low = LLMClient(api_key="k", base_url="http://x", model="m", client=DummyClient(), reasoning_effort="low", thinking_budget=2048)
    kw3: dict[str, Any] = {"model": "m", "messages": [], "stream_options": {"include_usage": True}}
    c_low.apply_thinking_params(kw3)
    assert kw3["reasoning_effort"] == "low"
    assert kw3["extra_body"]["thinking"]["budget_tokens"] == 2048

    seen_calls: list[dict[str, Any]] = []

    def fake_create_stream(kwargs: dict[str, Any]):
        seen_calls.append(dict(kwargs))
        if "extra_body" in kwargs or "reasoning_effort" in kwargs:
            req = httpx.Request("POST", "http://x/chat/completions")
            resp = httpx.Response(400, request=req)
            raise BadRequestError("unsupported", response=resp, body={})
        return "ok-stream"

    c_low._create_stream = fake_create_stream  # type: ignore[method-assign]
    assert c_low.create_stream_with_fallback(kw3) == "ok-stream"
    assert len(seen_calls) == 3
    assert "extra_body" in seen_calls[0]
    assert "extra_body" not in seen_calls[1] and "reasoning_effort" in seen_calls[1]
    assert "extra_body" not in seen_calls[2] and "reasoning_effort" not in seen_calls[2]


def test_full_chapter_context_outline_dir_and_seed_injection() -> None:
    from core.pipeline import NovelPipeline, PipelineConfig
    from core.planner import OutlinePlan, OutlineSegment

    plan = OutlinePlan(
        chapter_title="雨夜老街",
        total_target_words=3000,
        segments=[
            OutlineSegment(index=1, title="进门脱外套", plot="沈清穿浅灰T恤进门放下包。", characters=["沈清"], target_words=1000, key_details=["浅灰T恤"]),
            OutlineSegment(index=2, title="灯下对话", plot="两人坐下聊起旧事。", characters=["沈清", "陆远"], target_words=1000, key_details=["暖黄壁灯"]),
            OutlineSegment(index=3, title="门外敲门", plot="深夜有人拍门。", characters=["沈清", "陆远"], target_words=1000, key_details=["卷帘门"]),
        ],
    )
    # 超过 1200 字的第一段前文，头部有关键道具“浅灰T恤”
    long_seg1 = "她穿着那件洗得发软的浅灰T恤推门进来。" + ("雨声顺着屋檐滴答往下落，老街的夜晚格外安静。" * 60)
    pipe = NovelPipeline(MockLLMClient([]), config=PipelineConfig(tail_context_chars=0))

    # 验证第 1 段与第 2 段共享字节完全一致的静态 system 前缀（无动态 [已写]/[当前正在写] 标记）
    msgs_seg1 = pipe.build_writer_messages_multiturn(
        context_prompt="角色：沈清、陆远",
        plan=plan,
        segment=plan.segments[0],
        prior_turns=[],
    )
    prior_turns = [
        {"role": "user", "content": msgs_seg1[1]["content"]},
        {"role": "assistant", "content": long_seg1},
    ]
    msgs_seg2 = pipe.build_writer_messages_multiturn(
        context_prompt="角色：沈清、陆远",
        plan=plan,
        segment=plan.segments[1],
        prior_turns=prior_turns,
        seed_keywords=["发圈崩开滚进床缝", "扣眼太紧指尖滑了一下"],
        seed_number=204917,
    )
    assert msgs_seg1[0]["content"] == msgs_seg2[0]["content"]  # 静态 system 前缀 100% 不变 -> 命中 KV Cache
    sys_msg = msgs_seg2[0]["content"]
    assert "角色：沈清、陆远" in sys_msg
    assert "《进门脱外套》" in sys_msg
    assert "《灯下对话》" in sys_msg
    assert "《门外敲门》" in sys_msg
    assert "严禁出现任何 Markdown 标记" in sys_msg
    assert "[已写]" not in sys_msg and "[当前正在写]" not in sys_msg

    # 验证多轮追加历史：msgs[2] 为完整第 1 段正文，msgs[3] 为第 2 段指令 + 种子
    assert len(msgs_seg2) == 4
    assert msgs_seg2[2]["role"] == "assistant"
    assert "洗得发软的浅灰T恤推门进来" in msgs_seg2[2]["content"]  # 完整保留前文开头，未被截断
    user_seg2 = msgs_seg2[3]["content"]
    assert "本段细纲（第 2/3 段：灯下对话）" in user_seg2
    assert "Seed #204917" in user_seg2
    assert "发圈崩开滚进床缝" in user_seg2

    # 兼容 _build_writer_messages 包装器 + 当显式设置上限为 200 字时按上限截取末尾
    pipe_limited = NovelPipeline(MockLLMClient([]), config=PipelineConfig(tail_context_chars=200))
    msgs_lim = pipe_limited._build_writer_messages(
        context_prompt="",
        plan=plan,
        segment=plan.segments[1],
        prev_tail=long_seg1,
    )
    assert len(msgs_lim) == 4
    assert "洗得发软的浅灰T恤推门进来" not in msgs_lim[2]["content"]
    assert len(msgs_lim[2]["content"]) <= 210


def test_extract_cached_tokens_and_cost_accumulation() -> None:
    from types import SimpleNamespace
    from core.llm_client import LLMClient, extract_cached_tokens, extract_usage_cost_usd

    # 1) OpenAI / DeepSeek / Kimi prompt_tokens_details.cached_tokens
    u1 = SimpleNamespace(
        prompt_tokens=2000,
        completion_tokens=400,
        total_tokens=2400,
        prompt_tokens_details=SimpleNamespace(cached_tokens=1280),
        cost=0.00123,
    )
    assert extract_cached_tokens(u1) == 1280
    assert extract_usage_cost_usd(u1) == pytest.approx(0.00123)

    # 2) DeepSeek prompt_cache_hit_tokens & buyer_cost_micro
    u2 = {
        "prompt_tokens": 1000,
        "completion_tokens": 200,
        "total_tokens": 1200,
        "prompt_cache_hit_tokens": 640,
        "buyer_cost_micro": 500,  # $0.0005
    }
    assert extract_cached_tokens(u2) == 640
    assert extract_usage_cost_usd(u2) == pytest.approx(0.0005)

    # 3) Anthropic cache_read_input_tokens
    u3 = {"prompt_tokens": 500, "cache_read_input_tokens": 300}
    assert extract_cached_tokens(u3) == 300

    # 4) LLMClient metrics summary 累加校验
    class DummyClient:
        pass

    c = LLMClient(api_key="k", base_url="http://x", model="m", client=DummyClient())
    c._record_call(stage="writing", mode="stream_text", elapsed_sec=1.2, est_prompt=2000, est_completion=400, usage=u1)
    c._record_call(stage="writing", mode="stream_text", elapsed_sec=0.8, est_prompt=1000, est_completion=200, usage=u2)
    summary = c.get_metrics_summary()
    assert summary["total_prompt_tokens"] == 3000
    assert summary["total_cached_tokens"] == 1920
    assert summary["cache_hit_rate_pct"] == pytest.approx(64.0)
    assert summary["total_cost_usd"] == pytest.approx(0.00173)
    assert summary["by_stage"]["writing"]["cached_tokens"] == 1920
    assert summary["by_stage"]["writing"]["cost_usd"] == pytest.approx(0.00173)


def test_keyword_bank_parse_save_draw_and_custom_prompt(tmp_path: Path) -> None:
    from core.keyword_bank import KeywordBankManager, draw_from_keywords, parse_keyword_lines

    raw = "\n".join(
        [
            "### 标题行应被忽略",
            "1. **掌心余温压住肩胛凉意**",
            "2. 掌心余温压住肩胛凉意",  # 重复应去重
            "3. 发圈崩开滚进床缝",
            "4. 垃圾桶里揉皱的坐标纸",
            "- 扣眼太紧指尖滑了一下",
        ]
    )
    parsed = parse_keyword_lines(raw)
    assert parsed == [
        "掌心余温压住肩胛凉意",
        "发圈崩开滚进床缝",
        "垃圾桶里揉皱的坐标纸",
        "扣眼太紧指尖滑了一下",
    ]

    bm = KeywordBankManager(tmp_path)
    items_60 = [f"细节词条_{i}" for i in range(1, 61)]
    saved = bm.save_bank("write", items=items_60, focus_preset="sensory_tension", custom_instruction="严禁文青比喻", model="deepseek-v4-pro-0813")
    assert saved["count"] == 60
    reloaded = bm.load_bank("write")
    assert len(reloaded["items"]) == 60
    assert reloaded["custom_instruction"] == "严禁文青比喻"

    # 同种子确定性复现 + 跳过前 25 条头部词
    s1, p1 = draw_from_keywords(reloaded["items"], seed=123456, count=3, skip_head=25)
    s2, p2 = draw_from_keywords(reloaded["items"], seed=123456, count=3, skip_head=25)
    assert s1 == s2 == 123456
    assert p1 == p2
    assert len(p1) == 3
    for kw in p1:
        idx_num = int(kw.split("_")[1])
        assert idx_num > 25

    # 验证自定义额外提示词 + 第 2 段实时前文 & 聚焦段落以同等上下文进入生成消息
    from core.planner import OutlinePlan, OutlineSegment

    plan = OutlinePlan(
        chapter_title="铁匠铺雨夜",
        total_target_words=2000,
        segments=[
            OutlineSegment(index=1, title="硬架重劈", plot="林烬硬架重陌刀", characters=["林烬"], target_words=1000, key_details=["卷刃残刀"]),
            OutlineSegment(index=2, title="逆撩反杀", plot="林烬错身逆撩崩碎护臂", characters=["林烬", "陆煞"], target_words=1000, key_details=["青石阶"]),
        ],
    )
    msgs = bm.build_generation_messages(
        stage="write",
        context_prompt="主角林烬",
        user_prompt="暴雨铁匠铺对决",
        plan=plan,
        segment=plan.segments[1],
        prev_text="第1段刚刚写完的正文：林烬左臂骨裂，手里的卷刃残刀崩出半寸缺口。",
        tail_context_chars=0,
        focus_preset="action_impact",
        custom_instruction="全部聚焦物理冲击与铁器断裂，禁止抒情",
        target_count=120,
    )
    assert "全部聚焦物理冲击与铁器断裂，禁止抒情" in msgs[1]["content"]
    assert "主角林烬" in msgs[1]["content"]
    assert "暴雨铁匠铺对决" in msgs[1]["content"]
    assert "第1段刚刚写完的正文：林烬左臂骨裂" in msgs[1]["content"]
    assert "本轮聚焦段落（第 2 段：逆撩反杀）" in msgs[1]["content"]
    assert "[已写]" in msgs[1]["content"] and "[本轮即将写作]" in msgs[1]["content"]


# -------------------- 6. 动态多口令租户隔离 API 单元测试 --------------------


def _setup_isolated_web_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """将 web_server 的全部持久化目录重定向至 tmp_path，确保绝不污染真实 workspace。"""
    import web_server

    ws = tmp_path / "workspace"
    blocks = ws / "blocks"
    chapters = ws / "chapters"
    banks = ws / "keyword_banks"
    tenants = ws / "tenants"
    passcodes = ws / "passcodes.json"
    prefs = ws / "studio_prefs.json"
    blocks.mkdir(parents=True, exist_ok=True)
    chapters.mkdir(parents=True, exist_ok=True)
    banks.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(web_server, "WORKSPACE_DIR", ws)
    monkeypatch.setattr(web_server, "BLOCKS_DIR", blocks)
    monkeypatch.setattr(web_server, "CHAPTERS_DIR", chapters)
    monkeypatch.setattr(web_server, "KEYWORD_BANKS_DIR", banks)
    monkeypatch.setattr(web_server, "TENANTS_DIR", tenants)
    monkeypatch.setattr(web_server, "PASSCODES_PATH", passcodes)
    monkeypatch.setattr(web_server, "PREFS_PATH", prefs)
    monkeypatch.setattr(web_server, "_CHAPTER_META_CACHE", {})
    monkeypatch.setenv("NOVELWRITER_ACCESS_PASSWORD", "master-secret-2026")
    monkeypatch.setenv("NOVELWRITER_ADMIN_PASSWORD", "")
    return web_server


def test_multi_passcode_tenant_isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient

    ws_mod = _setup_isolated_web_server(tmp_path, monkeypatch)
    # 预先在主空间放置一个默认积木块，用于测试克隆开关与零数据丢失
    (ws_mod.BLOCKS_DIR / "base_world.md").write_text(
        "---\nname: base_world\ntitle: 主空间世界观\nenabled: true\npriority: 10\n---\n主空间独有设定内容。",
        encoding="utf-8",
    )

    admin_client = TestClient(ws_mod.app)
    client_a = TestClient(ws_mod.app)
    client_b = TestClient(ws_mod.app)

    # 未登录访问受保护 API 返回 401
    assert admin_client.get("/api/config").status_code == 401
    assert admin_client.get("/api/health").status_code == 200

    # 1. 主口令登录拿到 is_admin=True & tenant_id="default"
    r_login = admin_client.post(
        "/__auth/login",
        json={"password": "master-secret-2026"},
        headers={"Accept": "application/json"},
    )
    assert r_login.status_code == 200
    assert r_login.json()["tenant_id"] == "default"
    assert r_login.json()["is_admin"] is True

    cfg_admin = admin_client.get("/api/config").json()
    assert cfg_admin["auth"] == {
        "enabled": True,
        "tenant_id": "default",
        "label": "主空间（管理员）",
        "is_admin": True,
        "has_second_password": False,
        "admin_unlocked": True,
    }
    assert cfg_admin["quota"] is None
    boot_admin = admin_client.get("/api/bootstrap").json()
    assert boot_admin["config"]["auth"]["is_admin"] is True
    assert [b["name"] for b in boot_admin["blocks_data"]["blocks"]] == ["base_world"]

    # 动态分配子口令 A（随机口令，不克隆默认积木）与 B（自定义口令，克隆默认积木）
    r_a = admin_client.post("/api/passcodes", json={"label": "作者A", "clone_default_blocks": False})
    assert r_a.status_code == 200
    data_a = r_a.json()
    tid_a, pwd_a = data_a["tenant_id"], data_a["passcode"]
    assert tid_a.startswith("t_")
    assert pwd_a.startswith("nw-")

    r_b = admin_client.post(
        "/api/passcodes",
        json={"label": "作者B", "passcode": "custom-b-8899", "clone_default_blocks": True},
    )
    assert r_b.status_code == 200
    tid_b, pwd_b = r_b.json()["tenant_id"], r_b.json()["passcode"]
    assert pwd_b == "custom-b-8899"

    # 口令冲突校验（与主口令或已有子口令冲突返回 400）
    assert admin_client.post("/api/passcodes", json={"label": "冲突1", "passcode": "master-secret-2026"}).status_code == 400
    assert admin_client.post("/api/passcodes", json={"label": "冲突2", "passcode": "custom-b-8899"}).status_code == 400

    # 禁止删除 default
    assert admin_client.delete("/api/passcodes/default").status_code == 400

    # 列表不暴露 salt / passcode_hash
    listed = admin_client.get("/api/passcodes").json()["passcodes"]
    assert len(listed) == 2
    for row in listed:
        assert "passcode_hash" not in row
        assert "salt" not in row

    # 子口令 A、B 登录
    assert client_a.post("/__auth/login", json={"password": pwd_a}).status_code == 200
    assert client_b.post("/__auth/login", json={"password": pwd_b}).status_code == 200

    # 验证 Cookie 为 v2 带租户标识格式
    cookie_a = client_a.cookies.get("nw_studio_auth", "")
    assert cookie_a.startswith(f"{tid_a}.")

    # 验证 B 克隆了默认积木，A 没有
    assert client_a.get("/api/blocks").json()["total_blocks"] == 0
    assert [b["name"] for b in client_b.get("/api/blocks").json()["blocks"]] == ["base_world"]

    # 验证 auth 字段
    assert client_a.get("/api/config").json()["auth"] == {
        "enabled": True,
        "tenant_id": tid_a,
        "label": "作者A",
        "is_admin": False,
        "has_second_password": False,
        "admin_unlocked": False,
    }

    # 2. 租户 A 创建积木块、长尾词库与章节；租户 B 与主空间均完全看不到
    r_blk_a = client_a.post(
        "/api/blocks",
        json={"name": "secret_a", "title": "A的绝密设定", "content": "只有租户A能看到", "enabled": True, "priority": 5},
    )
    assert r_blk_a.status_code == 200
    assert [b["name"] for b in r_blk_a.json()["blocks"]] == ["secret_a"]

    r_bank_a = client_a.post(
        "/api/keyword-banks/save",
        json={"stage": "write", "items": ["A独有词条1", "A独有词条2"], "focus_preset": "scene_life"},
    )
    assert r_bank_a.status_code == 200

    r_ch_a = client_a.post(
        "/api/chapters",
        json={"title": "A的第一章", "text": "这是租户A的专属章节正文。", "user_prompt": "测试A"},
    )
    assert r_ch_a.status_code == 200
    ch_id_a = r_ch_a.json()["saved"]["chapter_id"]

    # B 和主空间看不到 A 的积木、词库、章节
    assert "secret_a" not in [b["name"] for b in client_b.get("/api/blocks").json()["blocks"]]
    assert "secret_a" not in [b["name"] for b in admin_client.get("/api/blocks").json()["blocks"]]
    assert client_b.get("/api/keyword-banks").json()["write"]["items"] == []
    assert admin_client.get("/api/keyword-banks").json()["write"]["items"] == []
    assert client_b.get("/api/chapters").json()["chapters"] == []
    assert admin_client.get("/api/chapters").json()["chapters"] == []

    # 租户 B 与主空间直接按 chapter_id 读取或导出 A 的章节均返回 404
    assert client_b.get(f"/api/chapters/{ch_id_a}").status_code == 404
    assert client_b.get(f"/api/chapters/{ch_id_a}/export").status_code == 404
    assert admin_client.get(f"/api/chapters/{ch_id_a}").status_code == 404

    # 租户 B 尝试切换/删除 A 的积木返回 404，删除 A 的章节不影响 A
    assert client_b.patch("/api/blocks/secret_a/toggle", json={"enabled": False}).status_code == 404
    assert client_b.delete("/api/blocks/secret_a").status_code == 404
    client_b.delete(f"/api/chapters/{ch_id_a}")
    assert client_a.get(f"/api/chapters/{ch_id_a}").status_code == 200

    # 管理员查看列表时计数准确
    listed_after = {row["tenant_id"]: row for row in admin_client.get("/api/passcodes").json()["passcodes"]}
    assert listed_after[tid_a]["blocks_count"] == 1
    assert listed_after[tid_a]["chapters_count"] == 1
    assert listed_after[tid_b]["blocks_count"] == 1
    assert listed_after[tid_b]["chapters_count"] == 0

    # 3. 非管理员调用 GET/POST/DELETE /api/passcodes 返回 403
    assert client_a.get("/api/passcodes").status_code == 403
    assert client_a.post("/api/passcodes", json={"label": "越权"}).status_code == 403
    assert client_a.delete(f"/api/passcodes/{tid_b}").status_code == 403

    # Bearer 明文口令兼容校验
    anon = TestClient(ws_mod.app)
    r_bearer = anon.get("/api/blocks", headers={"Authorization": f"Bearer {pwd_a}"})
    assert r_bearer.status_code == 200
    assert [b["name"] for b in r_bearer.json()["blocks"]] == ["secret_a"]

    # 4. 管理员撤销子口令 A 后，A 的原 Cookie 与 Bearer 立刻返回 401，且磁盘数据保留
    r_del = admin_client.delete(f"/api/passcodes/{tid_a}")
    assert r_del.status_code == 200
    assert all(row["tenant_id"] != tid_a for row in r_del.json()["passcodes"])
    assert client_a.get("/api/config").status_code == 401
    assert client_a.get("/api/chapters").status_code == 401
    assert anon.get("/api/blocks", headers={"Authorization": f"Bearer {pwd_a}"}).status_code == 401
    assert (ws_mod.TENANTS_DIR / tid_a / "chapters" / f"{ch_id_a}.json").exists()

    # 子口令 B 不受影响
    assert client_b.get("/api/config").status_code == 200


def test_no_password_mode_defaults_to_admin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient

    ws_mod = _setup_isolated_web_server(tmp_path, monkeypatch)
    monkeypatch.setenv("NOVELWRITER_ACCESS_PASSWORD", "")

    client = TestClient(ws_mod.app)
    cfg = client.get("/api/config")
    assert cfg.status_code == 200
    assert cfg.json()["auth"] == {
        "enabled": False,
        "tenant_id": "default",
        "label": "主空间（管理员）",
        "is_admin": True,
        "has_second_password": False,
        "admin_unlocked": True,
    }
    assert cfg.json()["quota"] is None
    assert client.get("/api/passcodes").status_code == 200


def test_admin_second_password_and_tenant_quota_isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace
    from fastapi import HTTPException
    from fastapi.testclient import TestClient

    ws_mod = _setup_isolated_web_server(tmp_path, monkeypatch)
    monkeypatch.setenv("NOVELWRITER_ADMIN_PASSWORD", "sudo-pin-9988")

    # 隔离主号 STATE，便于校验零泄露与零污染
    monkeypatch.setattr(ws_mod.STATE, "base_url", "https://host-gateway.example/v1")
    monkeypatch.setattr(ws_mod.STATE, "api_key", "sk-host-SUPERSECRET-9999")
    monkeypatch.setattr(
        ws_mod.STATE,
        "total_metrics",
        {
            "calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "cached_tokens": 0,
            "cache_hit_rate_pct": 0.0,
            "cost_usd": 0.0,
            "elapsed_sec": 0.0,
            "by_stage": {},
        },
    )

    admin_client = TestClient(ws_mod.app)
    client_a = TestClient(ws_mod.app)
    client_b = TestClient(ws_mod.app)

    # 1. 环节 A：主号登录无二级密码 -> 401 + require_second_password=True
    r_no_2nd = admin_client.post(
        "/__auth/login",
        json={"password": "master-secret-2026"},
        headers={"Accept": "application/json"},
    )
    assert r_no_2nd.status_code == 401
    assert r_no_2nd.json()["ok"] is False
    assert r_no_2nd.json()["require_second_password"] is True

    # 表单提交无二级密码 -> 401 且返回包含二级密码输入框的 HTML
    r_form_no_2nd = admin_client.post(
        "/__auth/login",
        data={"password": "master-secret-2026"},
        headers={"Accept": "text/html"},
    )
    assert r_form_no_2nd.status_code == 401
    assert 'name="second_password"' in r_form_no_2nd.text
    assert 'id="secondPwdGroup" hidden' not in r_form_no_2nd.text

    # 错误二级密码 -> 401 + require_second_password=True
    r_bad_2nd = admin_client.post(
        "/__auth/login",
        json={"password": "master-secret-2026", "second_password": "wrong-pin"},
        headers={"Accept": "application/json"},
    )
    assert r_bad_2nd.status_code == 401
    assert r_bad_2nd.json()["require_second_password"] is True

    # 正确双密码 -> 登录成功，但尚未进行环节 B admin-verify
    r_ok = admin_client.post(
        "/__auth/login",
        json={"password": "master-secret-2026", "second_password": "sudo-pin-9988"},
        headers={"Accept": "application/json"},
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["is_admin"] is True
    assert r_ok.json()["has_second_password"] is True
    assert r_ok.json()["admin_unlocked"] is False
    cfg_locked = admin_client.get("/api/config").json()
    assert cfg_locked["auth"]["has_second_password"] is True
    assert cfg_locked["auth"]["admin_unlocked"] is False

    # 2. 环节 B：未 admin-verify 前调用 GET/POST/PATCH/DELETE /api/passcodes 均返回 403 + require_admin_verify=True
    for resp in (
        admin_client.get("/api/passcodes"),
        admin_client.post("/api/passcodes", json={"label": "未解锁"}),
        admin_client.patch("/api/passcodes/t_dummy", json={"quota_usd": 1.0}),
        admin_client.delete("/api/passcodes/t_dummy"),
    ):
        assert resp.status_code == 403
        assert resp.json().get("require_admin_verify") is True

    # X-Admin-Password header 可直接放行单次管理请求
    r_hdr = admin_client.get("/api/passcodes", headers={"X-Admin-Password": "sudo-pin-9988"})
    assert r_hdr.status_code == 200

    # 错误二级密码调用 admin-verify -> 401
    assert admin_client.post("/__auth/admin-verify", json={"password": "bad"}).status_code == 401

    # 正确 admin-verify -> 签发 nw_admin_sudo Cookie 并解锁管理台
    r_verify = admin_client.post("/__auth/admin-verify", json={"password": "sudo-pin-9988"})
    assert r_verify.status_code == 200
    assert r_verify.json()["admin_unlocked"] is True
    assert "nw_admin_sudo" in admin_client.cookies
    assert admin_client.get("/api/config").json()["auth"]["admin_unlocked"] is True

    # 分配两个子口令：A（quota_usd=0 仅自带 Key），B（quota_usd=0.5 赠送额度）
    r_a = admin_client.post("/api/passcodes", json={"label": "作者A-自带Key", "quota_usd": 0})
    assert r_a.status_code == 200
    tid_a, pwd_a = r_a.json()["tenant_id"], r_a.json()["passcode"]

    r_b = admin_client.post("/api/passcodes", json={"label": "作者B-赠送额度", "quota_usd": 0.5})
    assert r_b.status_code == 200
    tid_b, pwd_b = r_b.json()["tenant_id"], r_b.json()["passcode"]

    listed = {row["tenant_id"]: row for row in admin_client.get("/api/passcodes").json()["passcodes"]}
    assert listed[tid_a]["quota_usd"] == 0.0
    assert listed[tid_a]["used_usd"] == 0.0
    assert listed[tid_a]["remaining_usd"] == 0.0
    assert listed[tid_a]["has_own_api"] is False
    assert listed[tid_b]["quota_usd"] == 0.5
    assert listed[tid_b]["remaining_usd"] == 0.5
    assert listed[tid_b]["has_own_api"] is False

    # 3. 子号单步登录（无需二级密码）
    assert client_a.post("/__auth/login", json={"password": pwd_a}).status_code == 200
    assert client_b.post("/__auth/login", json={"password": pwd_b}).status_code == 200
    # 子号不能调用 admin-verify
    assert client_a.post("/__auth/admin-verify", json={"password": "sudo-pin-9988"}).status_code == 403

    # 4. 子号 A（无额度、无自有 Key）：零泄露 + make_client_for_request 402
    cfg_a0 = client_a.get("/api/config").json()
    assert cfg_a0["base_url"] == ""
    assert cfg_a0["has_api_key"] is False
    assert cfg_a0["api_key_masked"] == ""
    assert "SUPERSECRET" not in str(cfg_a0)
    assert "host-gateway.example" not in str(cfg_a0)
    assert cfg_a0["quota"] == {
        "quota_usd": 0.0,
        "used_usd": 0.0,
        "remaining_usd": 0.0,
        "has_host_quota": False,
        "use_own_api": True,
        "has_own_api_key": False,
        "own_api_key_masked": "",
        "own_base_url": "",
    }

    fake_req_a = SimpleNamespace(state=SimpleNamespace(tenant_id=tid_a, is_admin=False))
    with pytest.raises(HTTPException) as exc_a:
        ws_mod.STATE.make_client_for_request(fake_req_a)  # type: ignore[arg-type]
    assert exc_a.value.status_code == 402

    # 子号 A 填写自己的 Base URL + API Key 后，只看到自己的 Key，且完全不污染主号 STATE
    r_cfg_a = client_a.post(
        "/api/config",
        json={
            "base_url": "https://tenant-a-api.example/v1",
            "api_key": "sk-tenant-a-1234567890",
            "writer_model": "tenant-a-model",
        },
    )
    assert r_cfg_a.status_code == 200
    cfg_a1 = r_cfg_a.json()
    assert cfg_a1["base_url"] == "https://tenant-a-api.example/v1"
    assert cfg_a1["has_api_key"] is True
    assert cfg_a1["api_key_masked"] == "sk-ten...7890"
    assert cfg_a1["quota"]["has_own_api_key"] is True
    assert cfg_a1["quota"]["own_base_url"] == "https://tenant-a-api.example/v1"
    assert ws_mod.STATE.base_url == "https://host-gateway.example/v1"
    assert ws_mod.STATE.api_key == "sk-host-SUPERSECRET-9999"

    llm_a = ws_mod.STATE.make_client_for_request(fake_req_a)  # type: ignore[arg-type]
    assert llm_a.base_url == "https://tenant-a-api.example/v1"
    assert llm_a.api_key == "sk-tenant-a-1234567890"
    assert llm_a.model == "tenant-a-model"
    assert llm_a._billing_mode == "own"  # type: ignore[attr-defined]
    # 自有 API 调用记录不污染主号 total_metrics
    llm_a._record_call(stage="writing", mode="stream_text", elapsed_sec=0.5, est_prompt=1000, est_completion=500, usage=None)
    ws_mod.STATE.record_client_metrics(llm_a)
    assert ws_mod.STATE.total_metrics["calls"] == 0

    listed_mid = {row["tenant_id"]: row for row in admin_client.get("/api/passcodes").json()["passcodes"]}
    assert listed_mid[tid_a]["has_own_api"] is True

    # 5. 子号 B（0.5 额度）：默认走主号额度 + billing 返回 host_quota + 零泄露
    cfg_b = client_b.get("/api/config").json()
    assert cfg_b["base_url"] == ""
    assert cfg_b["api_key_masked"] == ""
    assert "SUPERSECRET" not in str(cfg_b)
    assert "host-gateway.example" not in str(cfg_b)
    assert cfg_b["quota"]["has_host_quota"] is True
    assert cfg_b["quota"]["use_own_api"] is False
    assert cfg_b["quota"]["remaining_usd"] == 0.5

    # billing 绝不查主号网关余额
    monkeypatch.setattr(
        ws_mod,
        "_fetch_billing_sync",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("子号 host_quota 不应查询主号网关余额！")),
    )
    billing_b = client_b.get("/api/billing").json()
    assert billing_b == {
        "ok": True,
        "mode": "host_quota",
        "total_granted": 0.5,
        "total_used": 0.0,
        "total_available": 0.5,
        "session_spent_usd": 0.0,
    }

    # make_client_for_request 返回主号客户端（host_quota 模式）
    fake_req_b = SimpleNamespace(state=SimpleNamespace(tenant_id=tid_b, is_admin=False))
    llm_b = ws_mod.STATE.make_client_for_request(fake_req_b)  # type: ignore[arg-type]
    assert llm_b.api_key == "sk-host-SUPERSECRET-9999"
    assert llm_b.base_url == "https://host-gateway.example/v1"
    assert llm_b._billing_mode == "host_quota"  # type: ignore[attr-defined]

    # 上游未返回 cost 时使用保底费率扣减并持久化到 passcodes.json
    llm_b._record_call(
        stage="writing",
        mode="stream_text",
        elapsed_sec=1.0,
        est_prompt=10000,
        est_completion=5000,
        usage={"prompt_tokens": 10000, "completion_tokens": 5000, "cached_tokens": 2000},
    )
    ws_mod.STATE.record_client_metrics(llm_b)
    # 10000 * 0.6e-6 + 5000 * 2.4e-6 - 2000 * 0.4e-6 = 0.006 + 0.012 - 0.0008 = 0.0172
    billing_b_after = client_b.get("/api/billing").json()
    assert billing_b_after["total_used"] == pytest.approx(0.0172, abs=1e-6)
    assert billing_b_after["total_available"] == pytest.approx(0.4828, abs=1e-6)

    # 6. 管理员通过 PATCH /api/passcodes/{id} 将 B 额度清零 -> 立刻拦截 402
    r_zero = admin_client.patch(f"/api/passcodes/{tid_b}", json={"quota_usd": 0.0})
    assert r_zero.status_code == 200
    assert r_zero.json()["quota_usd"] == 0.0
    with pytest.raises(HTTPException) as exc_b0:
        ws_mod.STATE.make_client_for_request(fake_req_b)  # type: ignore[arg-type]
    assert exc_b0.value.status_code == 402

    # 管理员调高额度并重置已用 -> 立刻恢复可用
    r_up = admin_client.patch(f"/api/passcodes/{tid_b}", json={"label": "作者B-VIP", "quota_usd": 2.0, "reset_used": True})
    assert r_up.status_code == 200
    assert r_up.json()["label"] == "作者B-VIP"
    assert r_up.json()["quota_usd"] == 2.0
    assert r_up.json()["used_usd"] == 0.0
    llm_b2 = ws_mod.STATE.make_client_for_request(fake_req_b)  # type: ignore[arg-type]
    assert llm_b2._billing_mode == "host_quota"  # type: ignore[attr-defined]

    # 7. admin-lock 后管理台再次拦截 403 + require_admin_verify=True
    r_lock = admin_client.post("/__auth/admin-lock")
    assert r_lock.status_code == 200
    assert r_lock.json()["admin_unlocked"] is False
    r_blocked = admin_client.get("/api/passcodes")
    assert r_blocked.status_code == 403
    assert r_blocked.json()["require_admin_verify"] is True
    assert admin_client.get("/api/config").json()["auth"]["admin_unlocked"] is False

    # logout 也一并清除 nw_admin_sudo
    assert admin_client.post("/__auth/admin-verify", json={"password": "sudo-pin-9988"}).status_code == 200
    assert "nw_admin_sudo" in admin_client.cookies
    assert admin_client.post("/__auth/logout").status_code == 200
    assert "nw_admin_sudo" not in admin_client.cookies
    assert "nw_studio_auth" not in admin_client.cookies


def test_prose_harness_parallel_batching_and_no_noop_tool() -> None:
    """验证长章大量报错自动分批并发修复，且工具集不再暴露零操作逃逸工具 finish_surgery。"""
    from core.prose_harness import SURGERY_TOOLS

    tool_names = {t["function"]["name"] for t in SURGERY_TOOLS}
    assert "replace_text" in tool_names
    assert "split_paragraph" in tool_names
    assert "finish_surgery" not in tool_names

    # 构造 10 个带报错的段落（batch_target_limit=4 -> 3 批并发）
    paras = [f"第{i}段，林澈心头一震，慢慢放下了手里的旧铜表。" for i in range(10)]
    draft = "\n\n".join(paras)

    class BatchMockLLM:
        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

        def call_with_tools(self, messages, tools, **kwargs):
            self.calls.append({"messages": messages, "tools": tools, "kwargs": kwargs})
            user_text = messages[1]["content"]
            tcs: list[ToolCallItem] = []
            for i in range(10):
                marker = f"[P{i}] [需手术]"
                if marker in user_text:
                    tcs.append(
                        ToolCallItem(
                            id=f"fix_{i}",
                            name="replace_text",
                            arguments={
                                "old_text": f"第{i}段，林澈心头一震，慢慢放下了手里的旧铜表。",
                                "new_text": f"第{i}段，林澈动作一顿，慢慢放下了手里的旧铜表。",
                                "reason": f"修复 P{i}",
                            },
                            raw_arguments="{}",
                        )
                    )
            return ToolCallResponse(content="", tool_calls=tcs)

    mock_llm = BatchMockLLM()
    harness = ProseHarness(mock_llm, ProseLinter(), max_rounds=1, batch_target_limit=4, max_workers=3)
    res = harness.run(draft)

    assert len(mock_llm.calls) == 3  # 10 个目标段按每批 4 段拆分为 3 批
    assert res.before_report.total_count == 10
    assert res.after_report.total_count == 0
    assert res.rolled_back_any is False
    assert "心头一震" not in res.final_text


def test_prose_code_harness_agent_loop_rejection_and_ci_gate(tmp_path: Path) -> None:
    """验证完全体 ProseCodeHarness：虚拟文件挂载、自主搜索、单段坏改动当场拒收自纠、CI 门禁打回与通过。"""
    from core.code_harness import ProseCodeHarness
    from core.context_blocks import ContextBlock

    draft = "\n\n".join(
        [
            "夜雨敲打着老街橱窗，林澈微微抬头，又微微皱眉，轻轻放下杯子，轻轻叹气。",
            "他心头一震，说道：“进去，里间。坐椅子，脱鞋。”",
            "苏晚把薄荷糖铁盒按在柜台上。",
        ]
    )
    blk = ContextBlock(
        name="natural_dialogue",
        title="自然对话规范",
        enabled=True,
        priority=10,
        content="禁止霸总式截断冷漠短句，人物说话要自然口语化。",
        path=tmp_path / "06_natural_dialogue.md",
    )
    plan = {
        "chapter_title": "雨夜修表",
        "total_target_words": 1000,
        "segments": [
            {"index": 1, "title": "来客", "plot": "苏晚夜访", "characters": ["林澈", "苏晚"], "target_words": 500, "key_details": ["薄荷糖"]},
        ],
    }

    # 多轮 Mock Agent 剧本：
    # Step 1: 偷懒直接 submit_surgery -> 应被 CI 门禁打回（未修 error + 未回应批注 + 未主动巡检）
    # Step 2: 读积木 + 跑 dialogue 分析 + grep_search + 故意给 P1 写一个引入未闭合引号的坏替换（应被当场拒收！）
    # Step 3: 根据拒收反馈正确重写 P1（修掉禁词与霸总腔）+ 响应 P2 人工批注
    # Step 4: 再次 submit_surgery -> 通过 CI 门禁！
    mock_llm = MockLLMClient(
        [
            ToolCallResponse(
                content="准备直接提交",
                tool_calls=[
                    ToolCallItem(id="s1_sub", name="submit_surgery", arguments={"summary": "直接交卷"}, raw_arguments="{}"),
                ],
            ),
            ToolCallResponse(
                content="门禁打回了，先读规范并主动排查",
                tool_calls=[
                    ToolCallItem(id="s2_rf", name="read_file", arguments={"path": "blocks/06_natural_dialogue.md"}, raw_arguments="{}"),
                    ToolCallItem(id="s2_da", name="run_analysis", arguments={"check": "dialogue"}, raw_arguments="{}"),
                    ToolCallItem(id="s2_gp", name="grep_search", arguments={"pattern": "微微|轻轻"}, raw_arguments="{}"),
                    ToolCallItem(
                        id="s2_bad",
                        name="edit_manuscript",
                        arguments={
                            "para_index": 1,
                            "old_text": "他心头一震，说道：“进去，里间。坐椅子，脱鞋。”",
                            "new_text": "他抬眼看过来：“先里边坐吧，外头湿透了。",  # 故意漏掉右引号 -> 必须当场拒收！
                            "reason": "修复禁词与霸总腔",
                            "category": "lint",
                        },
                        raw_arguments="{}",
                    ),
                ],
            ),
            ToolCallResponse(
                content="刚才漏了引号被工具拒收，立刻补正并回应批注",
                tool_calls=[
                    ToolCallItem(
                        id="s3_fix1",
                        name="edit_manuscript",
                        arguments={
                            "para_index": 1,
                            "old_text": "他心头一震，说道：“进去，里间。坐椅子，脱鞋。”",
                            "new_text": "他手指在柜台边一顿，招呼道：“外头雨大，先去里间坐着把鞋脱了吧。”",
                            "reason": "消除禁词心头一震并改写霸总截断对白",
                            "category": "lint",
                        },
                        raw_arguments="{}",
                    ),
                    ToolCallItem(
                        id="s3_fix0",
                        name="edit_manuscript",
                        arguments={
                            "para_index": 0,
                            "old_text": "林澈微微抬头，又微微皱眉，轻轻放下杯子，轻轻叹气。",
                            "new_text": "林澈抬眼望向门外，眉梢微敛，把凉透的茶杯搁回垫子上。",
                            "reason": "消解自主检索发现的高频口癖微微/轻轻",
                            "category": "semantic",
                        },
                        raw_arguments="{}",
                    ),
                    ToolCallItem(
                        id="s3_fix2",
                        name="edit_manuscript",
                        arguments={
                            "para_index": 2,
                            "old_text": "苏晚把薄荷糖铁盒按在柜台上。",
                            "new_text": "苏晚指尖敲开薄荷糖铁盒，咔嗒一声按在玻璃柜台上。",
                            "reason": "按人工批注增加声响细节",
                            "category": "annotation",
                        },
                        raw_arguments="{}",
                    ),
                ],
            ),
            ToolCallResponse(
                content="所有问题与门禁已满足，正式提交",
                tool_calls=[
                    ToolCallItem(id="s4_sub", name="submit_surgery", arguments={"summary": "完成静态、语义与批注修复"}, raw_arguments="{}"),
                ],
            ),
        ]
    )

    events: list[dict[str, Any]] = []
    harness = ProseCodeHarness(mock_llm, ProseLinter(), max_steps=8)
    res = harness.run(
        draft,
        blocks=[blk],
        plan=plan,
        user_prompt="写一场自然克制的雨夜开场",
        chapter_title="雨夜修表",
        annotations=[HumanAnnotation(para_index=2, comment="增加铁盒声响细节")],
        on_event=events.append,
    )

    assert res.stop_reason == "submitted"
    assert res.steps_executed == 4
    assert res.rolled_back_any is False
    assert res.after_report.total_count == 0
    assert "心头一震" not in res.final_text
    assert "进去，里间。坐椅子，脱鞋。" not in res.final_text
    assert "咔嗒一声" in res.final_text
    assert res.lint_edits_count == 1
    assert res.semantic_edits_count == 1
    assert res.annotation_edits_count == 1
    assert "blocks/06_natural_dialogue.md" in res.files_inspected
    assert any("grep:微微|轻轻" in s for s in res.searches_performed)
    # 确认 Step 1 门禁确实打回了，且 Step 2 坏替换确实被当场拒收
    assert any(e["kind"] == "gate_reject" for e in events)
    assert any(e["kind"] == "tool_result" and e["tool"] == "edit_manuscript" and e["ok"] is False for e in events)


def test_prose_code_session_unlimited_steps_and_followup_turn() -> None:
    """验证默认 max_steps=0（无步数上限）以及同会话多轮继续对话保留记忆与累计改动。"""
    from core.code_harness import ProseCodeHarness

    draft = "林澈心头一震，说道：“坐下。”\n\n门外暴雨敲着铁皮。"
    mock_llm = MockLLMClient(
        [
            # Turn 1: 读档 + 修 Lint + 提交
            ToolCallResponse(
                content="",
                tool_calls=[
                    ToolCallItem(id="t1_rf", name="read_file", arguments={"path": "user_prompt.md"}, raw_arguments="{}"),
                    ToolCallItem(
                        id="t1_ed",
                        name="edit_manuscript",
                        arguments={
                            "para_index": 0,
                            "old_text": "林澈心头一震，说道：“坐下。”",
                            "new_text": "林澈手上一顿，抬眼说：“先坐会儿吧。”",
                            "reason": "消除禁词并自然化对白",
                            "category": "lint",
                        },
                        raw_arguments="{}",
                    ),
                ],
            ),
            ToolCallResponse(
                content="",
                tool_calls=[
                    ToolCallItem(id="t1_sub", name="submit_surgery", arguments={"summary": "第一轮完成"}, raw_arguments="{}"),
                ],
            ),
            # Turn 2 (继续对话): 用户要求把 P1 暴雨改得更有压迫感
            ToolCallResponse(
                content="",
                tool_calls=[
                    ToolCallItem(
                        id="t2_ed",
                        name="edit_manuscript",
                        arguments={
                            "para_index": 1,
                            "old_text": "门外暴雨敲着铁皮。",
                            "new_text": "门外暴雨砸得铁皮雨棚嗡嗡作响，水线顺着门缝往屋里灌。",
                            "reason": "按用户继续要求强化暴雨压迫感",
                            "category": "followup",
                        },
                        raw_arguments="{}",
                    ),
                ],
            ),
            ToolCallResponse(
                content="",
                tool_calls=[
                    ToolCallItem(id="t2_sub", name="submit_surgery", arguments={"summary": "第二轮追问完成"}, raw_arguments="{}"),
                ],
            ),
        ]
    )

    harness = ProseCodeHarness(mock_llm, ProseLinter())  # 默认 max_steps=0（无上限）
    assert harness.max_steps == 0
    session = harness.create_session(draft, user_prompt="雨夜修表店")
    r1 = session.run_turn()
    assert r1.stop_reason == "submitted"
    assert r1.turn_count == 1
    assert r1.lint_edits_count == 1
    assert "先坐会儿吧" in r1.final_text

    # 在同一会话继续提要求，验证历史 messages 追加而非重建
    msg_len_before = len(session.messages)
    r2 = session.run_turn(followup_message="把门外暴雨写得更有压迫感一点", current_text=r1.final_text)
    assert len(session.messages) > msg_len_before
    assert r2.stop_reason == "submitted"
    assert r2.turn_count == 2
    assert r2.lint_edits_count == 1
    assert r2.followup_edits_count == 1
    assert "铁皮雨棚嗡嗡作响" in r2.final_text
    assert any(ev.kind == "user_followup" for ev in r2.trace)


def test_blocks_reorder_endpoint_persists_priority(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """验证 POST /api/blocks/reorder 能持久化调整积木块顺序并影响渲染提示词顺序。"""
    from fastapi.testclient import TestClient
    import web_server as ws_mod

    blocks_dir = tmp_path / "blocks"
    chapters_dir = tmp_path / "chapters"
    banks_dir = tmp_path / "banks"
    blocks_dir.mkdir(parents=True, exist_ok=True)
    chapters_dir.mkdir(parents=True, exist_ok=True)
    banks_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("NOVELWRITER_ACCESS_PASSWORD", "")
    monkeypatch.setenv("NOVELWRITER_ADMIN_PASSWORD", "")
    monkeypatch.setattr(ws_mod, "BLOCKS_DIR", blocks_dir)
    monkeypatch.setattr(ws_mod, "CHAPTERS_DIR", chapters_dir)
    monkeypatch.setattr(ws_mod, "KEYWORD_BANKS_DIR", banks_dir)

    client = TestClient(ws_mod.app)
    for idx, (name, title) in enumerate([("a_world", "世界观"), ("b_chars", "角色卡"), ("c_style", "文风规则")], start=1):
        r = client.post(
            "/api/blocks",
            json={"name": name, "title": title, "priority": idx * 10, "enabled": True, "content": f"内容_{name}"},
        )
        assert r.status_code == 200

    res = client.post("/api/blocks/reorder", json={"order": ["c_style", "a_world", "b_chars"]})
    assert res.status_code == 200
    names = [b["name"] for b in res.json()["blocks"]]
    assert names == ["c_style", "a_world", "b_chars"]
    assert [b["priority"] for b in res.json()["blocks"]] == [10, 20, 30]

    # 验证重新从磁盘加载后，render_prompt() 顺序严格一致
    mgr = ContextBlockManager(blocks_dir)
    rendered = mgr.render_prompt()
    assert rendered.index("内容_c_style") < rendered.index("内容_a_world") < rendered.index("内容_b_chars")


def test_prose_linter_localized_st_rules() -> None:
    """验证本地化下沉到 ProseLinter 的扩展否定套句、停顿读秒与高频 AI 生理烂梗。"""
    linter = ProseLinter()

    sample = (
        "与其说是商量，不如说是在通知。她看似平静，实则早就盘算好了。屋里没有灯火，只有窗外透进来的冷光。\n\n"
        "他沉默两秒，又盯着她看了半秒，喉结滚动，瞳孔骤缩，空气仿佛凝固。\n\n"
        "她把茶杯推到桌边，指尖敲了敲杯壁，抬头问了句什么时候动身。"
    )
    rep = linter.lint(sample)
    by_rule: dict[str, list[str]] = {}
    for iss in rep.issues:
        by_rule.setdefault(iss.rule, []).append(iss.snippet)

    assert len(by_rule.get("negation_contrast", [])) == 3
    assert len(by_rule.get("pause_seconds", [])) == 2
    assert any("喉结滚动" in s for s in by_rule.get("banned_cliche", []))
    assert any("瞳孔骤缩" in s for s in by_rule.get("banned_cliche", []))
    assert any("空气仿佛凝固" in s for s in by_rule.get("banned_cliche", []))
    # 第 3 段完全干净，零误报
    assert all(iss.para_index != 2 for iss in rep.issues)


def test_per_slot_stream_toggle_config_and_nonstream_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """验证 4 个槽位独立流式开关的持久化读写，以及 LLMClient(stream_enabled=False) 走非流式调用。"""
    from types import SimpleNamespace
    from fastapi.testclient import TestClient
    from core.llm_client import LLMClient
    import web_server as ws_mod

    # 1. 验证 LLMClient(stream_enabled=False) 下 stream_text 与 call_with_tools_stream 均不传 stream=True
    seen_kwargs: list[dict[str, Any]] = []

    class DummyClient:
        pass

    cli = LLMClient(api_key="k", base_url="http://x", model="m", client=DummyClient(), stream_enabled=False)

    def fake_create_completion(kwargs: dict[str, Any]):
        seen_kwargs.append(dict(kwargs))
        if "tools" in kwargs:
            tc = SimpleNamespace(
                id="call_1",
                function=SimpleNamespace(name="submit_surgery", arguments='{"summary":"ok"}'),
            )
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="汇报", reasoning_content="", tool_calls=[tc]))],
                usage=None,
            )
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="非流式纯正文"))],
            usage=None,
        )

    cli._create_completion = fake_create_completion  # type: ignore[method-assign]
    out_text = cli.stream_text([{"role": "user", "content": "写一段"}])
    assert out_text == "非流式纯正文"
    assert "stream" not in seen_kwargs[-1]

    out_tool = cli.call_with_tools_stream([{"role": "user", "content": "修一段"}], tools=[{"type": "function", "function": {"name": "submit_surgery"}}])
    assert out_tool.content == "汇报"
    assert len(out_tool.tool_calls) == 1 and out_tool.tool_calls[0].name == "submit_surgery"
    assert "stream" not in seen_kwargs[-1]

    # 2. 验证 /api/config 4 个独立流式开关读写
    monkeypatch.setenv("NOVELWRITER_ACCESS_PASSWORD", "")
    monkeypatch.setenv("NOVELWRITER_ADMIN_PASSWORD", "")
    monkeypatch.setattr(ws_mod, "PREFS_PATH", tmp_path / "studio_prefs.json")
    orig_flags = (
        ws_mod.STATE.writer_stream,
        ws_mod.STATE.tool_stream,
        ws_mod.STATE.surgery_stream,
        ws_mod.STATE.bank_stream,
    )
    try:
        client = TestClient(ws_mod.app)
        r = client.post(
            "/api/config",
            json={"writer_stream": False, "tool_stream": True, "surgery_stream": False, "bank_stream": False},
        )
        assert r.status_code == 200
        cfg = r.json()
        assert cfg["writer_stream"] is False
        assert cfg["tool_stream"] is True
        assert cfg["surgery_stream"] is False
        assert cfg["bank_stream"] is False
        saved = (tmp_path / "studio_prefs.json").read_text(encoding="utf-8")
        assert '"writer_stream": false' in saved
        assert '"surgery_stream": false' in saved
    finally:
        (
            ws_mod.STATE.writer_stream,
            ws_mod.STATE.tool_stream,
            ws_mod.STATE.surgery_stream,
            ws_mod.STATE.bank_stream,
        ) = orig_flags






