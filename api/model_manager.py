from typing import Dict, Optional
from api.api_manager import APIManager
from utils.logger import Logger
from utils.config_loader import ConfigLoader

MODEL_CONFIG = {
    "GPT-4": {
        "endpoint": "https://api.openai.com/v1/chat/completions",
        "headers": {"Authorization": "Bearer {api_key}"},
        "payload": {
            "model": "gpt-4",
            "messages": [],
            "temperature": 0.7
        }
    },
    "Claude-3": {
        "endpoint": "https://api.anthropic.com/v1/messages",
        "headers": {"x-api-key": "{api_key}", "anthropic-version": "2023-06-01"},
        "payload": {
            "model": "claude-3-opus-20240229",
            "messages": []
        }
    },
    "Gemini Pro": {
        "endpoint": "https://generativelanguage.googleapis.com/v1beta/models/gemini-pro:generateContent",
        "headers": {"Content-Type": "application/json"},
        "params": {"key": "{api_key}"},
        "payload": {
            "contents": [],
            "generationConfig": {
                "temperature": 0.7
            }
        }
    },
    "DeepSeek-V2": {
        "endpoint": "https://api.deepseek.com/v1/chat/completions",
        "headers": {"Authorization": "Bearer {api_key}"},
        "payload": {
            "model": "deepseek-v2",
            "messages": [],
            "temperature": 0.7
        }
    },
    "DeepSeek-Coder": {
        "endpoint": "https://api.deepseek.com/v1/chat/completions",
        "headers": {"Authorization": "Bearer {api_key}"},
        "payload": {
            "model": "deepseek-coder",
            "messages": [],
            "temperature": 0.7
        }
    }
}

class ModelManager:
    def __init__(self):
        self.logger = Logger(__name__)
        self.api_manager = APIManager()  # 改为api_manager以匹配main.py中的引用
        self.config_loader = ConfigLoader()
        self.api_config = self.config_loader.load('api_config')
        
    def generate_response(self, model_name: str, messages: list, 
                         temperature: float) -> Dict:
        """生成模型响应"""
        # 使用新的API管理器直接生成响应
        try:
            # 使用共享的API管理器实例
            response = self.api_manager.generate_response(
                model_name=model_name,
                messages=messages,
                temperature=temperature
            )
            return response
        except Exception as e:
            self.logger.error(f"模型请求失败: {str(e)}")
            return {'error': str(e)}
            
    def _format_response(self, model_name: str, raw_response: Dict) -> Dict:
        """格式化模型响应"""
        # 通用响应格式
        result = {
            'content': '',
            'usage': raw_response.get('usage', {}),
            'model': model_name
        }
        
        # 根据不同模型提取内容
        if model_name in ["GPT-4", "DeepSeek-V2", "DeepSeek-Coder"]:
            result['content'] = raw_response.get('choices', [{}])[0].get('message', {}).get('content', '')
        elif model_name == "Claude-3":
            result['content'] = raw_response.get('content', [{}])[0].get('text', '')
        elif model_name == "Gemini Pro":
            result['content'] = raw_response.get('candidates', [{}])[0].get('content', {}).get('parts', [{}])[0].get('text', '')
        
        return result
        
    def add_model_provider(self, name: str, config: Dict) -> None:
        """添加新的模型提供商"""
        if 'base_url' not in config or 'endpoint' not in config:
            raise ValueError("配置必须包含base_url和endpoint")
        self.model_providers[name] = config
