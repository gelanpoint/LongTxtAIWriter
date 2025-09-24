import os
import shutil
import zipfile
from datetime import datetime

class FileManager:
    def __init__(self, encoding='utf-8'):
        self.encoding = encoding
        
    def read_file(self, file_path: str) -> str:
        """读取文件内容"""
        try:
            with open(file_path, 'r', encoding=self.encoding) as f:
                return f.read()
        except FileNotFoundError:
            raise FileNotFoundError(f"文件不存在: {file_path}")
        except Exception as e:
            raise Exception(f"读取文件失败: {str(e)}")
            
    def write_file(self, file_path: str, content: str) -> bool:
        """写入文件内容"""
        try:
            os.makedirs(os.path.dirname(file_path), exist_ok=True)
            with open(file_path, 'w', encoding=self.encoding) as f:
                f.write(content)
            return True
        except Exception as e:
            raise Exception(f"写入文件失败: {str(e)}")
            
    def list_files(self, dir_path: str) -> list:
        """列出目录下所有文件"""
        try:
            if not os.path.exists(dir_path):
                return []
            return [f for f in os.listdir(dir_path) 
                   if os.path.isfile(os.path.join(dir_path, f))]
        except Exception as e:
            raise Exception(f"获取文件列表失败: {str(e)}")
            
    def backup_file(self, file_path: str, backup_dir: str) -> str:
        """备份文件到指定目录"""
        try:
            if not os.path.exists(file_path):
                raise FileNotFoundError(f"源文件不存在: {file_path}")
                
            os.makedirs(backup_dir, exist_ok=True)
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            backup_path = os.path.join(
                backup_dir, 
                f"{os.path.basename(file_path)}_{timestamp}"
            )
            shutil.copy2(file_path, backup_path)
            return backup_path
        except Exception as e:
            raise Exception(f"备份文件失败: {str(e)}")
            
    def compress_files(self, file_paths: list, output_path: str) -> bool:
        """压缩多个文件"""
        try:
            with zipfile.ZipFile(output_path, 'w') as zipf:
                for file in file_paths:
                    if os.path.exists(file):
                        zipf.write(file, os.path.basename(file))
            return True
        except Exception as e:
            raise Exception(f"压缩文件失败: {str(e)}")
            
    def append_file(self, file_path: str, content: str) -> bool:
        """追加内容到文件"""
        try:
            os.makedirs(os.path.dirname(file_path), exist_ok=True)
            with open(file_path, 'a', encoding=self.encoding) as f:
                f.write(content)
            return True
        except Exception as e:
            raise Exception(f"追加文件失败: {str(e)}")

    def delete_file(self, file_path: str) -> bool:
        """删除文件"""
        try:
            if os.path.exists(file_path):
                os.remove(file_path)
                return True
            return False
        except Exception as e:
            raise Exception(f"删除文件失败: {str(e)}")

    def move_current_to_history(self) -> bool:
        """将current文件夹下的对话记录移动到对应日期文件夹"""
        try:
            current_dir = "history/current"
            today = datetime.now().strftime("%Y%m%d")
            target_dir = f"history/{today}"
            
            # 确保目标目录存在
            os.makedirs(target_dir, exist_ok=True)
            
            # 移动current目录下的所有文件
            files = self.list_files(current_dir)
            for file in files:
                if file != ".gitkeep":  # 跳过.gitkeep文件
                    src = os.path.join(current_dir, file)
                    dst = os.path.join(target_dir, file)
                    shutil.move(src, dst)
            return True
        except Exception as e:
            raise Exception(f"移动对话记录失败: {str(e)}")

    def create_new_session(self) -> str:
        """创建新的空白对话记录文件"""
        try:
            current_dir = "history/current"
            os.makedirs(current_dir, exist_ok=True)
            
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"session_{timestamp}.txt"
            filepath = os.path.join(current_dir, filename)
            
            # 创建空文件
            with open(filepath, 'w', encoding=self.encoding) as f:
                f.write("")
            return filepath
        except Exception as e:
            raise Exception(f"创建新对话失败: {str(e)}")
