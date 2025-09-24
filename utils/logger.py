import logging
from logging.handlers import RotatingFileHandler
import os
from datetime import datetime
from .config_loader import ConfigLoader

class Logger:
    def __init__(self, name: str):
        self.config = ConfigLoader().load('logger')
        self.logger = logging.getLogger(name)
        self.logger.setLevel(self._get_log_level())
        
        formatter = logging.Formatter(
            '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
        )
        
        # 控制台输出
        console_handler = logging.StreamHandler()
        console_handler.setFormatter(formatter)
        self.logger.addHandler(console_handler)
        
        # 文件输出
        log_dir = self.config.get('log_dir', 'logs')
        os.makedirs(log_dir, exist_ok=True)
        
        file_handler = RotatingFileHandler(
            filename=os.path.join(log_dir, f'{datetime.now().strftime("%Y%m%d")}.log'),
            maxBytes=self.config.get('max_size', 10*1024*1024),  # 10MB
            backupCount=self.config.get('backup_count', 5)
        )
        file_handler.setFormatter(formatter)
        self.logger.addHandler(file_handler)
        
        # 错误显示回调函数
        self.error_display_callback = None
        
    def _get_log_level(self) -> int:
        level = self.config.get('level', 'INFO').upper()
        return getattr(logging, level, logging.INFO)
        
    def debug(self, message: str) -> None:
        self.logger.debug(message)
        
    def info(self, message: str) -> None:
        self.logger.info(message)
        
    def warning(self, message: str) -> None:
        self.logger.warning(message)
        
    def error(self, message: str) -> None:
        self.logger.error(message)
        if self.error_display_callback:
            self.error_display_callback(message)
            
    def set_error_display_callback(self, callback):
        """设置错误显示回调函数"""
        self.error_display_callback = callback
        
    def critical(self, message: str) -> None:
        self.logger.critical(message)
