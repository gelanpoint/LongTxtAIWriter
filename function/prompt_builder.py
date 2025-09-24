class PromptBuilder:
    @staticmethod
    def build_final_input(pre_input_text: str, history_content: str, input_text: str, next_turn: int) -> str:
        """构建最终输入文本
        Args:
            pre_input_text (str): 预输入文本
            history_content (str): 历史记录内容
            input_text (str): 用户输入文本
            next_turn (int): 当前对话轮次
        Returns:
            str: 构建好的最终输入文本
        """
        final_input = ""
        if pre_input_text:
            final_input += f"(PreInfo:{pre_input_text})\n"
        if history_content:
            final_input += f"(history:\n{history_content})\n"
        final_input += f"第{next_turn}轮对话开始：\nuser:{input_text}"
        return final_input
