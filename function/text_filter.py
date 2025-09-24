import re
from typing import List

class TextFilter:
    def __init__(self):
        self.default_filters = [
            r'(密码|账号|token|密钥)\s*[:：=]\s*\S+',  # 敏感信息
            r'<script[^>]*>.*?</script>',  # 脚本标签
            r'on\w+\s*=',  # 事件处理器
            r'javascript:',  # JS协议
            r'eval\s*\(',  # eval函数
        ]
        self.custom_filters = []
        
    def filter_content(self, text: str) -> str:
        """过滤文本中的不安全内容"""
        if not text:
            return text
            
        filtered = text
        for pattern in self.default_filters + self.custom_filters:
            filtered = re.sub(pattern, '[FILTERED]', filtered, flags=re.IGNORECASE)
        
        # 将*替换为空格
        filtered = filtered.replace('*', ' ')
            
        return filtered
        
    def add_custom_filter(self, pattern: str) -> None:
        """添加自定义过滤规则"""
        if pattern not in self.custom_filters:
            self.custom_filters.append(pattern)
            
    def remove_custom_filter(self, pattern: str) -> bool:
        """移除自定义过滤规则"""
        if pattern in self.custom_filters:
            self.custom_filters.remove(pattern)
            return True
        return False
        
    def get_active_filters(self) -> List[str]:
        """获取所有活跃的过滤规则"""
        return self.default_filters + self.custom_filters
        
    def check_sensitive(self, text: str) -> bool:
        """检查是否包含敏感内容"""
        if not text:
            return False
            
        for pattern in self.default_filters + self.custom_filters:
            if re.search(pattern, text, re.IGNORECASE):
                return True
        return False
