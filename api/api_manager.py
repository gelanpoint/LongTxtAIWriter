import aiohttp
import asyncio
import time
from typing import Dict, Optional, List, Any
from utils.logger import Logger
from utils.config_loader import ConfigLoader
from functools import wraps
from function.pre_input_manager import PreInputManager
import json

class APIManager:
    def __init__(self):
        self.logger = Logger(__name__)
        self.config_loader = ConfigLoader()
        self.api_config = self.config_loader.load("api_config")
        self.max_segments = self.api_config.get("max_segments", 3)
        self.fill_mode = self.api_config.get("fill_mode", 0)  # 0=对话补全 (模式0) 1=文本补全 (模式1)
        self.ui_manager = None  # 将在运行时通过依赖注入设置
        self.max_retries = self.api_config.get("max_retries", 3)
        self.retry_delay = self.api_config.get("retry_delay", 1)
        self.long_text_mode = self.api_config.get("long_text_mode", True)



        # 从配置加载API密钥和端点
        self.api_keys = self.api_config.get("api_keys", {})
        print(self.api_keys)
        self.default_params = self.api_config.get("default_params", {})
        
        # 模型端点映射
        self.endpoints = {
            "GPT-4": f"{self.api_keys.get('openai', {}).get('base_url', 'https://api.openai.com/v1')}/chat/completions",
            "Claude-3": f"{self.api_keys.get('claude', {}).get('base_url', 'https://api.anthropic.com/v1')}/messages",
            "Gemini Pro": "https://generativelanguage.googleapis.com/v1beta/models/gemini-pro:generateContent",
            "DeepSeek-V2": f"{self.api_keys.get('deepseek', {}).get('base_url', 'https://api.deepseek.com/v1')}/chat/completions",
            "DeepSeek-Coder": f"{self.api_keys.get('deepseek', {}).get('base_url', 'https://api.deepseek.com/v1')}/chat/completions",
        }
        # Add other model endpoint if configured
        if 'other_model' in self.api_config and self.api_config['other_model'].get('base_url'):
            base_url = self.api_config['other_model']['base_url']
            # Assuming it's an OpenAI-compatible endpoint, add /chat/completions if not present
            if not base_url.endswith('/chat/completions'):
                self.endpoints["其他模型"] = f"{base_url.rstrip('/')}/chat/completions"
            else:
                self.endpoints["其他模型"] = base_url
        
        # DeepSeek模型名称映射
        self.deepseek_model_mapping = {
            "DeepSeek-V2": "deepseek-chat",
            "DeepSeek-Coder": "deepseek-reasoner"
        }
    
    def retry_on_failure(func):
        @wraps(func)
        async def wrapper(self, *args, **kwargs):
            for attempt in range(self.max_retries):
                try:
                    return await func(self, *args, **kwargs)
                except Exception as e:
                    self.logger.error(f"尝试 {attempt+1}/{self.max_retries} 失败: {str(e)}")
                    if attempt < self.max_retries - 1:
                        await asyncio.sleep(self.retry_delay * (2 ** attempt))
                    else:
                        raise
        return wrapper
    
    @retry_on_failure
    async def generate_response(self, model_name: str, messages: List[Dict[str, str]], 
                         temperature: float) -> Dict[str, Any]:
        """生成AI响应"""
        if model_name == "其他模型":
            other_model_config = self.api_config.get('other_model', {})
            api_key = other_model_config.get('api_key')
            model_param = other_model_config.get('model_name')
        elif "DeepSeek" in model_name:
            api_key = self.api_keys.get("deepseek", {}).get("key")
            model_param = self.deepseek_model_mapping.get(model_name, model_name.lower())
        elif "GPT" in model_name:
            api_key = self.api_keys.get("openai", {}).get("key")
            model_param = model_name
        elif "Claude" in model_name:
            api_key = self.api_keys.get("claude", {}).get("key")
            model_param = model_name
        else:
            api_key = None
            model_param = model_name
            
        if not api_key:
            return {"error": f"{model_name} API密钥未配置"}

        endpoint = self.endpoints.get(model_name)
        if not endpoint:
            return {"error": "不支持的模型"}
            
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json"
        }
        
        
        # 获取模型默认参数
        model_type = "deepseek" if "DeepSeek" in model_name else \
                    "openai" if "GPT" in model_name else \
                    "claude" if "Claude" in model_name else None
                    
        default_params = self.default_params.get(model_type, {})
        
        # 根据模型类型设置max_tokens
        if model_name == "DeepSeek-V2":
            max_tokens_limit = 8000
        elif model_name == "DeepSeek-Coder":
            max_tokens_limit = 64000
        else:
            max_tokens_limit = default_params.get("max_tokens", 64000)
            
        payload = {
            "model": model_param,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": min(default_params.get("max_tokens", 64000), max_tokens_limit),
            "top_p": default_params.get("top_p", 0.9),
            "stream": False
        }

        # 特殊处理Gemini Pro
        if model_name == "Gemini Pro":
            payload = {
                "contents": [{
                    "role": "user" if msg["role"] == "user" else "model",
                    "parts": [{"text": msg["content"]}]
                } for msg in messages],
                "generationConfig": {
                    "temperature": temperature
                }
            }
            
        # 非长文本模式直接发送请求
        if not self.long_text_mode:
            return await self._send_single_request(endpoint, headers, payload, model_name)
        
        origin_messages = payload.get("messages", [])
        segment_contents = []
        # 第一步：生成细纲
        outline_messages = origin_messages.copy()
        outline_messages.append({
            "role": "system",
            "content": f"1.请注意，你正在书写长文本内容，当用户给出内容时，你要严格按照用户给的内容构思好将要书写内容至少10000字，将其分成{self.max_segments}份连续的承接且不重复的详细的细纲，同时给你分出来的各部分标明细纲一、细纲二细纲三等说明信息。暂时不完成内容的书写。生成细纲时必须严格采用细纲格式，格式:<细纲一>\n细纲一内容\n<\细纲一>\n<细纲二>\n细纲二内容\n<\细纲二>以此类推直到完成要求的细纲数目，一定要标明细纲，每份细纲不得少于3000字。书写细纲时不要写用户没提到的内容，一定要确定被分出来的几份细纲的内容都在用户提供的内容内而且完整的呈现了用户的所有内容\n2.细纲是指在创作过程中，对故事的具体展开和情节发展进行详细规划的步骤。它通常包括以下几个特点：\n视角：细纲通常从一个或几个人物的角度来叙事，通过他们的经历和发现来逐步揭示故事的全貌。\n信息披露：在细纲中，故事的前因后果通过人物的行动和对话逐渐展现，而不是一次性全部披露。\n顺序：细纲按照人物的经历和发现的顺序来组织情节，而不是简单地按照时间顺序。\n情节设计：细纲中会详细规划每个章节或情节的发展，包括人物的行动、对话、心理活动等，以确保故事的连贯性和吸引力,同时会规定重点描写点，以提醒该在何处重用笔墨，细纲应该足够详细，避免接下来按照细纲书写剧情的人产生误解或者忽略某些重要情节。\n确定好每份细纲需要书写的内容后请在该份细纲结束前用字数要求作为结束要求，字数要求根据细纲所设计情节和总体剧情框架来定。比如用户需要三份细纲，总体字数要求20000字，这份细纲的剧情比较重要且多，那么我就需要分配10000字，其他地方就需要分配得少一点。"
        })
        
        # 发送生成细纲的请求
        outline_payload = payload.copy()
        outline_payload["messages"] = outline_messages
        outline_response = await self._send_single_request(endpoint, headers, outline_payload, model_name)

        if "error" in outline_response:
            return outline_response
            
        outline_content = outline_response["content"]
 
        origin_messages.append({"role": "assistant", "content": outline_content})
        print(f"细纲生成完成:\n{outline_content}\n")

        # 第二步：按细纲分阶段生成内容
        for i in range(self.max_segments):
            # 更新状态显示当前进度

            print(f"尝试更新状态: 处理中 {i+1}/{self.max_segments}")  # 调试输出
            if hasattr(self, 'app') and self.app and hasattr(self.app, 'ui_manager'):
                print("找到有效的app.ui_manager引用")  # 调试输出
                try:
                    self.app.ui_manager.update_status(
                        "处理中", 
                        f"正在填充: {i+1}/{self.max_segments}"
                    )
                    print("状态更新调用完成")  # 调试输出
                except Exception as e:
                    print(f"更新状态失败: {str(e)}")  # 调试输出
            else:
                print("缺少有效的app或ui_manager引用")  # 调试输出
            
            segment_messages = origin_messages.copy()
            segment_messages.append({
                "role": "user",
                "content": f"接下来，请按照细纲{i+1}板块的内容完成第{i+1}份内容的书写，严格按照其要求的字数要求进行书写，把提纲里的每个内容都展开细说不漏过任何细节，不要随意曲解或增加用户未提到的内容，不要随意埋下用户没要求的伏笔，保证情节连贯不突兀，结构设置合理，禁止书写其他细纲的内容，只能书写当前细纲的内容，每次书写内容时，检测其与前文的重复度，保证不重复内容，不需要写情节回顾，你只需要接着前面的继续写就行"
            })
            
            segment_payload = payload.copy()
            segment_payload["messages"] = segment_messages
            segment_response = await self._send_single_request(endpoint, headers, segment_payload, model_name)

            if "error" in segment_response:
                return segment_response
                
            segment_content = segment_response["content"]
            origin_messages.append({"role": "assistant", "content": segment_content})
            segment_contents.append(segment_content)
            print(f"第{i+1}部分内容生成完成:\n{segment_content}\n")
        
        # 返回最终合并的完整内容
        full_content = "\n\n".join(segment_contents)
        
        return {
            "content": full_content,
            "usage": outline_response.get("usage", {})
        }
        
    async def _send_single_request(self, endpoint: str, headers: Dict, payload: Dict, original_model_name: str) -> Dict[str, Any]:
        """发送单个API请求的辅助函数"""
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(endpoint, headers=headers, json=payload, timeout=None) as response:
                    # 获取详细的错误信息
                    response_text = await response.text()
                    
                    if response.status == 403:
                        # 403 Forbidden错误，提供更详细的诊断信息
                        try:
                            error_data = json.loads(response_text)
                            error_message = error_data.get('error', {}).get('message', '未知错误')
                            error_detail = f"API访问被拒绝(403 Forbidden)\n"
                            error_detail += f"错误信息: {error_message}\n"
                            error_detail += f"端点: {endpoint}\n"
                            error_detail += f"模型: {payload.get('model', '未知')}\n"
                            if "无权访问模型" in error_message:
                                error_detail += f"💡 建议: 您的API密钥可能没有权限访问此模型，请检查模型名称或联系API提供商\n"
                            return {"error": error_detail}
                        except:
                            error_detail = f"API访问被拒绝(403 Forbidden)\n"
                            error_detail += f"端点: {endpoint}\n"
                            error_detail += f"响应: {response_text[:200]}..."
                            return {"error": error_detail}
                    
                    elif response.status == 401:
                        # 401 Unauthorized错误
                        error_detail = f"API认证失败(401 Unauthorized)\n"
                        error_detail += f"请检查API密钥是否正确配置\n"
                        error_detail += f"端点: {endpoint}\n"
                        error_detail += f"响应详情: {response_text[:200]}..." if response_text else "无响应内容"
                        return {"error": error_detail}
                    
                    elif response.status >= 400:
                        # 其他HTTP错误
                        error_detail = f"API请求失败: HTTP {response.status}\n"
                        error_detail += f"端点: {endpoint}\n"
                        error_detail += f"响应: {response_text[:200]}..." if response_text else "无响应内容"
                        return {"error": error_detail}
                    
                    response.raise_for_status()
                    return self._parse_response(original_model_name, await response.json())
        except aiohttp.ClientError as e:
            return {"error": f"API请求失败: {str(e)}"}
        except Exception as e:
            return {"error": f"未知错误: {str(e)}"}
    
    def _parse_response(self, model_name: str, response: Dict[str, Any]) -> Dict[str, Any]:
        """解析不同模型的响应格式"""
        if not response:
            self.logger.error("API返回空响应")
            return {"error": "API返回空响应"}
            
        if model_name == "GPT-4" or "DeepSeek" in model_name or model_name == "其他模型":
            try:
                if not response.get("choices") or not isinstance(response["choices"], list):
                    raise KeyError("无效的choices字段")
                choice = response["choices"][0]
                if not choice.get("message") or not isinstance(choice["message"], dict):
                    raise KeyError("无效的message字段")
                return {
                    "content": choice["message"].get("content", ""),
                    "usage": response.get("usage", {})
                }
            except (KeyError, IndexError, TypeError) as e:
                self.logger.error(f"解析GPT/DeepSeek响应失败: {str(e)}, 响应: {response}")
                return {"error": f"解析GPT/DeepSeek响应失败: {str(e)}"}
        
        elif model_name == "Claude-3":
            try:
                if not response.get("content") or not isinstance(response["content"], list):
                    raise KeyError("无效的content字段")
                content = response["content"][0]
                if not content.get("text") or not isinstance(content["text"], str):
                    raise KeyError("无效的text字段")
                return {
                    "content": content["text"],
                    "usage": response.get("usage", {})
                }
            except (KeyError, IndexError, TypeError) as e:
                self.logger.error(f"解析Claude响应失败: {str(e)}, 响应: {response}")
                return {"error": f"解析Claude响应失败: {str(e)}"}
        
        elif model_name == "Gemini Pro":
            try:
                if not response.get("candidates") or not isinstance(response["candidates"], list):
                    raise KeyError("无效的candidates字段")
                candidate = response["candidates"][0]
                if not candidate.get("content") or not isinstance(candidate["content"], dict):
                    raise KeyError("无效的content字段")
                if not candidate["content"].get("parts") or not isinstance(candidate["content"]["parts"], list):
                    raise KeyError("无效的parts字段")
                return {
                    "content": candidate["content"]["parts"][0].get("text", ""),
                    "usage": {}
                }
            except (KeyError, IndexError, TypeError) as e:
                self.logger.error(f"解析Gemini响应失败: {str(e)}, 响应: {response}")
                return {"error": f"解析Gemini响应失败: {str(e)}"}
        
        else:
            self.logger.error(f"未知模型: {model_name}, 响应: {response}")
            return {"error": f"无法解析响应 - 未知模型: {model_name}"}
    
    def set_retry_policy(self, max_retries: int, delay: float) -> None:
        """设置重试策略"""
        self.max_retries = max_retries
        self.retry_delay = delay
        
    def get_max_segments(self) -> int:
        """获取最大分段数"""
        return self.max_segments
        
    def set_max_segments(self, segments: int) -> None:
        """设置最大分段数"""
        if 1 <= segments <= 10:  # 合理范围限制
            self.max_segments = segments
            # 保存到配置文件
            self.api_config['max_segments'] = segments
            try:
                self.config_loader.save('api_config', self.api_config)
                print(f"成功保存max_segments配置: {segments}")
            except Exception as e:
                print(f"保存max_segments配置失败: {str(e)}")
                raise
        else:
            raise ValueError("分段数必须在1-10之间")
            
    def set_long_text_mode(self, enabled: bool) -> None:
        """设置长文本模式"""
        self.long_text_mode = enabled
        self.api_config['long_text_mode'] = enabled
        self.config_loader.save('api_config', self.api_config)
        
    def get_long_text_mode(self) -> bool:
        """获取当前长文本模式状态"""
        return self.long_text_mode
        
    def get_fill_mode(self) -> int:
        """获取当前补全模式: 0=对话补全 (模式0) 1=文本补全 (模式1)"""
        # 从配置文件读取最新值
        self.fill_mode = self.api_config.get('fill_mode', 0)
        return self.fill_mode
        
    def set_fill_mode(self, mode: int) -> None:
        """设置补全模式: 0=对话补全 (模式0) 1=文本补全 (模式1)"""
        if mode in (0, 1):
            self.fill_mode = mode
            # 保存到配置文件
            self.api_config['fill_mode'] = mode
            try:
                self.config_loader.save('api_config', self.api_config)
            except Exception as e:
                raise RuntimeError(f"保存fill_mode配置失败: {str(e)}")
        else:
            raise ValueError("补全模式必须是0(对话补全)或1(文本补全)")


    def set_app(self, app):
        """设置主应用引用"""
        self.app = app
        if hasattr(app, 'ui_manager'):
            self.ui_manager = app.ui_manager
        else:
            import logging
            logging.warning("传入的app对象缺少ui_manager属性")
