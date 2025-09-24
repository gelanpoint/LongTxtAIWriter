from utils.file_manager import FileManager

class PreInputManager:
    def __init__(self):
        self.file_manager = FileManager()
        self.presets = {
            'format': 'markdown',
            'temperature': 0.7,
            'max_tokens': 1000,
            'system_prompt': '你是一个专业的人工智能助手'
        }
        self.load_preset_files()
        
    def load_preset_files(self):
        """从config/pre_input_preset/目录加载预设文件"""
        preset_dir = 'config/pre_input_preset'
        try:
            files = self.file_manager.list_files(preset_dir)
            for filename in files:
                if filename.endswith('.txt'):
                    preset_name = filename[:-4]  # 去掉.txt后缀
                    file_path = f'{preset_dir}/{filename}'
                    preset_content = self.file_manager.read_file(file_path)
                    self.presets[preset_name] = preset_content
        except Exception as e:
            print(f'加载预设文件失败: {str(e)}')
        
    def get_preset_config(self, config_type: str = None) -> dict:
        """获取预输入配置"""
        if config_type:
            return self.presets.get(config_type)
        return self.presets
        
    def update_preset(self, key: str, value) -> bool:
        """更新预设配置"""
        if key in self.presets:
            self.presets[key] = value
            # 如果是自定义预设，保存到文件
            if key not in ['format', 'temperature', 'max_tokens', 'system_prompt']:
                self.save_preset_to_file(key, value)
            return True
        return False
        
    def save_preset_to_file(self, preset_name: str, content: str) -> bool:
        """保存预设到文件"""
        try:
            file_path = f'config/pre_input_preset/{preset_name}.txt'
            self.file_manager.write_file(file_path, content)
            return True
        except Exception as e:
            print(f'保存预设文件失败: {str(e)}')
            return False
            
    def reset_presets(self) -> None:
        """重置为默认预设"""
        self.presets = {
            'format': 'markdown',
            'temperature': 0.7,
            'max_tokens': 1000,
            'system_prompt': '你是一个专业的人工智能助手'
        }
