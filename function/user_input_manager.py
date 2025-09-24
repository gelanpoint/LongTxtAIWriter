from .text_filter import TextFilter

class UserInputManager:
    def __init__(self):
        self.text_filter = TextFilter()
        
    def validate_input(self, input_str: str) -> dict:
        """验证用户输入并返回结果字典"""
        # 处理None输入
        if input_str is None:
            return {
                'is_valid': False,
                'clean_input': '',
                'message': '输入不能为空'
            }
            
        # 去除前后空格并过滤内容
        clean_input = self.text_filter.filter_content(input_str.strip())
        
        # 检查空输入
        if not clean_input:
            return {
                'is_valid': False,
                'clean_input': '',
                'message': '输入不能为空'
            }
            
        # 移除最小长度限制
            
        return {
            'is_valid': True,
            'clean_input': clean_input,
            'message': '输入验证通过'
        }
