import os
import yaml
import json
import configparser
from typing import Dict, Any

class ConfigLoader:
    def __init__(self):
        self.config_dir = "config"
        self.cached_configs = {}
        
    def load(self, config_name: str) -> Dict[str, Any]:
        """加载配置文件"""
        if config_name in self.cached_configs:
            return self.cached_configs[config_name]
            
        # 尝试不同格式的配置文件
        for ext in ['yaml', 'yml', 'json', 'ini']:
            config_path = os.path.join(self.config_dir, f"{config_name}.{ext}")
            if os.path.exists(config_path):
                try:
                    with open(config_path, 'r', encoding='utf-8') as f:
                        if ext in ['yaml', 'yml']:
                            config = yaml.safe_load(f)
                        elif ext == 'json':
                            config = json.load(f)
                        elif ext == 'ini':
                            config = configparser.ConfigParser()
                            config.read(config_path)
                            config = {s: dict(config.items(s)) for s in config.sections()}
                            
                    self.cached_configs[config_name] = config
                    return config
                except Exception as e:
                    raise Exception(f"加载配置文件失败: {config_path} - {str(e)}")
                    
        return {}  # 返回空配置如果文件不存在
        
    def reload(self, config_name: str) -> Dict[str, Any]:
        """重新加载配置文件"""
        if config_name in self.cached_configs:
            del self.cached_configs[config_name]
        return self.load(config_name)
        
    def validate_config(self, config: Dict[str, Any], schema: Dict[str, Any]) -> bool:
        """验证配置结构"""
        for key, value_type in schema.items():
            if key not in config:
                return False
            if not isinstance(config[key], value_type):
                return False
        return True
        
    def save(self, config_name: str, config_data: Dict[str, Any]) -> None:
        """保存配置文件"""
        # 确保配置目录存在
        os.makedirs(self.config_dir, exist_ok=True)
        
        # 默认使用YAML格式保存
        config_path = os.path.join(self.config_dir, f"{config_name}.yaml")
        
        with open(config_path, 'w', encoding='utf-8') as f:
            yaml.safe_dump(config_data, f, allow_unicode=True)
        
        # 更新缓存
        self.cached_configs[config_name] = config_data
