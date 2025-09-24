import re
from typing import Dict, Any, List
from .text_filter import TextFilter
from datetime import datetime

class AIOutputManager:
    def __init__(self):
        self.text_filter = TextFilter()
        self.response_patterns = {
            'code_block': r'```(.*?)```',
            'inline_code': r'`(.*?)`',
            'url': r'https?://[^\s]+'
        }
        
    def format_response(self, raw_response: str) -> Dict[str, Any]:
        """格式化AI原始响应"""
        if not raw_response:
            return {'error': '空响应内容'}
            
        # 安全检查
        filtered_response = self.text_filter.filter_content(raw_response)
        
        # 分段处理
        filtered_response = self._segment_text(filtered_response)
        
        # 提取结构化内容
        structured = {
            'raw': filtered_response,
            'code_blocks': self._extract_pattern('code_block', filtered_response),
            'inline_codes': self._extract_pattern('inline_code', filtered_response),
            'urls': self._extract_pattern('url', filtered_response),
            'plain_text': self._remove_patterns(filtered_response)
        }
        
        return structured
        
    def _extract_pattern(self, pattern_name: str, text: str) -> list:
        """提取特定模式的内容"""
        pattern = self.response_patterns.get(pattern_name)
        if not pattern:
            return []
        return re.findall(pattern, text, re.DOTALL)
        
    def _remove_patterns(self, text: str) -> str:
        """移除所有特殊模式标记"""
        cleaned = text
        for pattern in self.response_patterns.values():
            cleaned = re.sub(pattern, '', cleaned)
        return cleaned.strip()
        
    def _segment_text(self, text: str) -> str:
        """将文本分段处理，每段用<p>标签包裹"""
        if not text:
            return text
            
        # 按空行分割段落
        paragraphs = [p.strip() for p in text.split('\n\n') if p.strip()]
        
        # 用<p>标签包裹每个段落
        return '\n\n'.join(f'<p>{p}</p>' for p in paragraphs)
        
    def generate_error_response(self, error_msg: str) -> Dict[str, Any]:
        """生成错误响应结构"""
        return {
            'error': error_msg,
            'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        }
