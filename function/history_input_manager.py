import os
from datetime import datetime
from utils.file_manager import FileManager

class HistoryInputManager:
    def __init__(self, history_dir="history"):
        self.file_manager = FileManager()
        self.history_dir = history_dir
        self.current_dir = os.path.join(history_dir, "current")
        os.makedirs(self.current_dir, exist_ok=True)
        self.current_turn = 0  # 初始化轮次计数器
        
        # 创建当前会话文件
        self.current_session_file = os.path.join(
            self.current_dir,
            f"session_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
        )
        self.file_manager.write_file(self.current_session_file, "")
        
    def append_message(self, role: str, content: str):
        """追加消息到当前会话文件(带对话轮次标注)"""
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        
        if role == "用户":
            # 用户消息前添加轮次标记
            self.current_turn += 1
            turn_header = f"第{self.current_turn}轮\n"
            self.file_manager.append_file(self.current_session_file, turn_header)
            
        # 写入消息内容
        message = f"[{timestamp}] {role}: {content}\n\n"
        self.file_manager.append_file(self.current_session_file, message)
        
    def archive_current_session(self):
        """归档当前会话"""
        if not os.path.exists(self.current_session_file):
            return
            
        # 创建按日期分类的目录
        date_dir = datetime.now().strftime("%Y%m%d")
        archive_dir = os.path.join(self.history_dir, date_dir)
        os.makedirs(archive_dir, exist_ok=True)
        
        # 移动文件到归档目录
        archive_path = os.path.join(
            archive_dir,
            os.path.basename(self.current_session_file)
        )
        os.rename(self.current_session_file, archive_path)
        
    def load_history(self, date=None):
        """加载历史会话记录"""
        if date:
            path = os.path.join(self.history_dir, date)
            return self.file_manager.read_file(path)
        return None
        
    def get_current_session_history(self):
        """获取当前会话的历史记录"""
        if not os.path.exists(self.current_session_file):
            return []
            
        content = self.file_manager.read_file(self.current_session_file)
        if not content:
            return []
            
        messages = []
        for line in content.split('\n\n'):
            if not line.strip():
                continue
                
            # 解析消息格式: [timestamp] role: content
            parts = line.split('] ', 1)
            if len(parts) < 2:
                continue
                
            role_part = parts[1].split(': ', 1)
            if len(role_part) < 2:
                continue
                
            messages.append({
                "timestamp": parts[0][1:],  # 去掉开头的[
                "sender": role_part[0],
                "content": role_part[1]
            })
            
        return messages
        
    def clean_empty_history_files(self):
        """清理历史目录中的空文件(0KB)"""
        import os
        if not os.path.exists(self.history_dir):
            return 0
            
        deleted_count = 0
        for root, dirs, files in os.walk(self.history_dir):
            for filename in files:
                filepath = os.path.join(root, filename)
                try:
                    if os.path.isfile(filepath) and os.path.getsize(filepath) == 0:
                        os.remove(filepath)
                        deleted_count += 1
                except Exception:
                    pass
        return deleted_count

    def move_current_to_history(self):
        """将当前对话移动到历史记录目录"""
        if not os.path.exists(self.current_session_file):
            return False
            
        # 创建按日期分类的目录
        date_dir = datetime.now().strftime("%Y%m%d")
        archive_dir = os.path.join(self.history_dir, date_dir)
        os.makedirs(archive_dir, exist_ok=True)
        
        # 移动文件到归档目录
        archive_path = os.path.join(
            archive_dir,
            os.path.basename(self.current_session_file)
        )
        os.rename(self.current_session_file, archive_path)
        
        # 重置当前会话文件
        self.current_session_file = os.path.join(
            self.current_dir,
            f"session_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
        )
        self.file_manager.write_file(self.current_session_file, "")
        self.current_turn = 0
        
        return True

    def import_history_file(self, source_path: str):
        """导入历史记录文件到当前会话"""
        if not os.path.exists(source_path):
            raise FileNotFoundError(f"源文件不存在: {source_path}")
            
        # 确保current目录存在
        os.makedirs(self.current_dir, exist_ok=True)
        
        # 创建新的当前会话文件
        new_filename = f"session_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
        dest_path = os.path.join(self.current_dir, new_filename)
        
        # 复制文件内容
        with open(source_path, 'r', encoding='utf-8') as src_file:
            content = src_file.read()
            with open(dest_path, 'w', encoding='utf-8') as dest_file:
                dest_file.write(content)
        
        # 更新当前会话文件引用
        self.current_session_file = dest_path
        
        # 解析历史记录轮次
        self.current_turn = 0
        if content:
            # 计算"第X轮"出现的次数作为轮次
            self.current_turn = content.count("第")  # 简单实现，可能需要改进
            
        return True
