"""基于原生 Tool Calling 的章节细纲拆解器（彻底替代脆弱的正则/XML 切分）。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from core.llm_client import LLMClient


class OutlineSegment(BaseModel):
    index: int = Field(..., ge=1, description="细纲段落序号，从 1 开始")
    title: str = Field(..., min_length=1, description="本段场景小标题")
    plot: str = Field(..., min_length=1, description="具体可演出的剧情推进与动作事件")
    characters: list[str] = Field(default_factory=list, description="本段出场角色名单")
    target_words: int = Field(..., ge=200, description="本段目标中文字数")
    key_details: list[str] = Field(
        default_factory=list, description="必须落地的细节、伏笔、物件、性格小动作"
    )


class OutlinePlan(BaseModel):
    chapter_title: str = Field(default="未命名章节", description="本章标题")
    total_target_words: int = Field(default=3000, ge=300, description="本章总目标字数")
    segments: list[OutlineSegment] = Field(..., min_length=1, description="细纲分段列表")


SUBMIT_OUTLINE_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "submit_outline_plan",
        "description": "提交结构化的小说章节细纲拆解方案。",
        "parameters": {
            "type": "object",
            "properties": {
                "chapter_title": {
                    "type": "string",
                    "description": "本章标题（简洁有画面感）",
                },
                "total_target_words": {
                    "type": "integer",
                    "description": "本章总目标字数",
                },
                "segments": {
                    "type": "array",
                    "description": "按时间顺序推进的细纲段落数组",
                    "minItems": 1,
                    "items": {
                        "type": "object",
                        "properties": {
                            "index": {
                                "type": "integer",
                                "description": "段落序号，从 1 开始递增",
                            },
                            "title": {
                                "type": "string",
                                "description": "本段场景标题",
                            },
                            "plot": {
                                "type": "string",
                                "description": "本段具体发生的事件、冲突、转折与结尾悬念",
                            },
                            "characters": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "本段出场人物",
                            },
                            "target_words": {
                                "type": "integer",
                                "description": "本段建议写作字数",
                            },
                            "key_details": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "必须写入正文的道具、人物习惯、环境感官或伏笔细节",
                            },
                        },
                        "required": [
                            "index",
                            "title",
                            "plot",
                            "characters",
                            "target_words",
                            "key_details",
                        ],
                    },
                },
            },
            "required": ["chapter_title", "total_target_words", "segments"],
        },
    },
}


class OutlinePlanner:
    """调用原生 Tool Calling (`submit_outline_plan`) 生成结构化细纲。"""

    def __init__(self, llm_client: LLMClient) -> None:
        self.llm = llm_client

    def build_messages(
        self,
        user_prompt: str,
        *,
        context_prompt: str = "",
        segment_count: int | None = None,
        total_words: int | None = None,
        seed_keywords: list[str] | None = None,
        seed_number: int | None = None,
    ) -> list[dict[str, Any]]:
        constraints: list[str] = []
        if segment_count is not None:
            constraints.append(f"必须严格拆分为 {segment_count} 个细纲段落（segments 长度必须等于 {segment_count}）。")
        if total_words is not None:
            constraints.append(f"各段 target_words 之和应接近 {total_words} 字。")
        constraint_text = "\n".join(f"- {c}" for c in constraints)

        system_msg = (
            "你是资深小说策划编辑。你的唯一职责是将用户的创作需求拆解为节奏清晰、"
            "细节饱满、可直接用于逐段写作的细纲，并调用工具 `submit_outline_plan` 提交结果。\n"
            "要求：\n"
            "1. 每一段细纲必须有明确的场景起承转合、人物互动动作和自然衔接，严禁空洞概括。\n"
            "2. 严格尊重用户设定中的人物性格、身份语气与氛围基调，不要擅自把温和/日常角色改成冷酷或压迫感人设。\n"
            "3. 细纲描述简洁直接，避免「这不是……而是……」「拉开了……的序幕」等套话句式。\n"
            "4. 必须且只需通过调用 `submit_outline_plan` 工具输出，不要输出普通正文。"
        )

        user_parts: list[str] = []
        if context_prompt.strip():
            user_parts.append(f"## 设定积木块\n{context_prompt.strip()}")
        user_parts.append(f"## 本章创作需求\n{user_prompt.strip()}")
        clean_seeds = [k.strip() for k in (seed_keywords or []) if k and k.strip()]
        if clean_seeds:
            seed_label = f"（Seed #{seed_number}）" if seed_number is not None else ""
            kw_str = "、".join(f"「{k}」" for k in clean_seeds)
            user_parts.append(
                f"## 本轮细纲随机变数灵感{seed_label}\n"
                f"抽中灵感词：{kw_str}\n"
                "要求：在忠于用户核心剧情主线与人物设定的前提下，挑选其中 1~3 个自然织入分镜的 `key_details`、微冲突或结尾钩子里，打破平庸拆法；不适合主线的词可直接舍弃。"
            )
        if constraint_text:
            user_parts.append(f"## 规划硬约束\n{constraint_text}")

        return [
            {"role": "system", "content": system_msg},
            {"role": "user", "content": "\n\n".join(user_parts)},
        ]

    @staticmethod
    def parse_plan_arguments(arguments: dict[str, Any]) -> OutlinePlan:
        plan = OutlinePlan.model_validate(arguments)
        for i, seg in enumerate(plan.segments, start=1):
            seg.index = i
        if plan.total_target_words <= 0:
            plan.total_target_words = sum(s.target_words for s in plan.segments)
        return plan

    def plan(
        self,
        user_prompt: str,
        *,
        context_prompt: str = "",
        segment_count: int | None = None,
        total_words: int | None = None,
        temperature: float = 0.3,
        seed_keywords: list[str] | None = None,
        seed_number: int | None = None,
    ) -> OutlinePlan:
        messages = self.build_messages(
            user_prompt,
            context_prompt=context_prompt,
            segment_count=segment_count,
            total_words=total_words,
            seed_keywords=seed_keywords,
            seed_number=seed_number,
        )

        tool_choice = {"type": "function", "function": {"name": "submit_outline_plan"}}
        resp = self.llm.call_with_tools(
            messages,
            tools=[SUBMIT_OUTLINE_TOOL],
            stage="planning",
            tool_choice=tool_choice,
            temperature=temperature,
            max_tokens=4096,
        )

        plan_call = next((tc for tc in resp.tool_calls if tc.name == "submit_outline_plan"), None)
        if plan_call is None or plan_call.parse_error:
            # 最多补救 1 次，明确提示必须调用工具
            messages.append(
                {
                    "role": "assistant",
                    "content": resp.content or "（未调用工具）",
                }
            )
            messages.append(
                {
                    "role": "user",
                    "content": "请立即调用工具 `submit_outline_plan` 提交符合 schema 的 JSON 细纲参数，不要回复普通文本。",
                }
            )
            resp = self.llm.call_with_tools(
                messages,
                tools=[SUBMIT_OUTLINE_TOOL],
                stage="planning",
                tool_choice="required",
                temperature=0.2,
                max_tokens=4096,
            )
            plan_call = next((tc for tc in resp.tool_calls if tc.name == "submit_outline_plan"), None)

        if plan_call is None:
            raise RuntimeError(f"Planner 未返回 submit_outline_plan 工具调用。模型回复: {resp.content[:200]}")
        if plan_call.parse_error:
            raise RuntimeError(f"Planner 工具参数解析失败: {plan_call.parse_error}")

        return self.parse_plan_arguments(plan_call.arguments)
