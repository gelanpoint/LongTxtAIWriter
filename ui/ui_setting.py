from PyQt5.QtWidgets import (QApplication, QMainWindow, QWidget, 
                            QVBoxLayout, QHBoxLayout, QTextEdit,
                            QPushButton, QLabel, QLineEdit,
                            QSplitter, QComboBox, QFormLayout,
                            QSlider, QGroupBox, QMessageBox, QScrollArea, QSizePolicy)
from api.api_manager import APIManager
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFont, QColor, QPalette
from utils.config_loader import ConfigLoader
from utils.file_manager import FileManager
from markdown import markdown as md_convert

# 主题样式配置
DARK_STYLE = {
    'window_bg': '#1E2A38',
    'text_color': '#FFFFFF',
    'input_bg': '#1E2A38',
    'input_border': '#3A506B',
    'button_bg': '#3A506B',
    'button_hover': '#4F6B8D',
    'status_ready': '#5BC0BE',
    'status_processing': '#FF6B6B',
    'status_waiting': '#F78154',
    'status_merging': '#F2C14E'
}

WHITE_STYLE = {
    'window_bg': '#F5F5F5',
    'text_color': '#333333',
    'input_bg': '#FFFFFF',
    'input_border': '#CCCCCC',
    'button_bg': '#E0E0E0',
    'button_hover': '#BDBDBD',
    'status_ready': '#81C784',
    'status_processing': '#E57373',
    'status_waiting': '#FFB74D',
    'status_merging': '#FFF176'
}

class UISetting:
    def __init__(self, ui_manager):
        self.ui_manager = ui_manager
        self.file_manager = FileManager()
        self._init_fill_mode_setting()
        
    def _init_fill_mode_setting(self):
        """初始化补全模式设置"""
        if not hasattr(self.ui_manager, 'fill_mode_group'):
            return
            
        # 设置初始值
        current_mode = self.ui_manager.app.api_manager.get_fill_mode()
        if current_mode == 0:
            self.ui_manager.fill_mode_group.buttons()[0].setChecked(True)
        else:
            self.ui_manager.fill_mode_group.buttons()[1].setChecked(True)
            
        # 连接信号
        for btn in self.ui_manager.fill_mode_group.buttons():
            btn.toggled.connect(self._on_fill_mode_changed)
            
    def _on_fill_mode_changed(self, checked):
        """处理补全模式变更"""
        if checked:
            sender = self.ui_manager.fill_mode_group.sender()
            mode = 0 if sender.text() == "对话补全" else 1
            try:
                self.ui_manager.app.api_manager.set_fill_mode(mode)
            except Exception as e:
                self.show_error_dialog(f"设置补全模式失败: {str(e)}")

    def _show_fill_mode_menu(self, pos):
        """显示填充模式菜单"""
        from PyQt5.QtWidgets import QMenu
        
        menu = QMenu()
        dialog_action = menu.addAction("对话补全 ")
        text_action = menu.addAction("文本补全 ")
        
        # 设置当前选中状态
        dialog_action.setCheckable(True)
        text_action.setCheckable(True)
        dialog_action.setChecked(self.ui_manager.fill_mode == 0)
        text_action.setChecked(self.ui_manager.fill_mode == 1)
        
        # 连接动作
        dialog_action.triggered.connect(lambda: self._set_fill_mode(0))
        text_action.triggered.connect(lambda: self._set_fill_mode(1))
        
        # 显示菜单
        menu.exec_(self.ui_manager.send_btn.mapToGlobal(pos))
        
    def _set_fill_mode(self, mode):
        """设置填充模式"""
        self.ui_manager.fill_mode = mode
        try:
            # 确保api_manager存在
            if not hasattr(self.ui_manager, 'api_manager'):
                if hasattr(self.ui_manager, 'app') and hasattr(self.ui_manager.app, 'api_manager'):
                    self.ui_manager.api_manager = self.ui_manager.app.api_manager
                else:
                    self.ui_manager.api_manager = APIManager()
            
            self.ui_manager.api_manager.set_fill_mode(mode)
            mode_name = "对话补全 " if mode == 0 else "文本补全 "
            self.ui_manager.show_info_message(f"已切换到{mode_name}")
        except Exception as e:
            self.show_error_dialog(f"设置补全模式失败: {str(e)}")
        
    def _toggle_long_text_mode(self, state):
        """切换长文本模式并保存到api_config"""
        # 确保获取正确的Qt.Checked状态
        long_text_mode = bool(state)
        print(f"设置长文本模式: {long_text_mode}")  # 调试输出
        
        # 确保api_manager已初始化
        if not hasattr(self.ui_manager, 'api_manager'):
            self.ui_manager.api_manager = APIManager()
            
        # 设置长文本模式并保存到配置文件
        try:
            self.ui_manager.api_manager.set_long_text_mode(long_text_mode)
            current_state = self.ui_manager.api_manager.get_long_text_mode()
            print(f"当前长文本模式状态: {current_state}")  # 调试输出
            
            # 更新UI显示
            self.ui_manager.segments_input.setVisible(current_state)
            
            # 长文本模式自动切换到文本补全
            if current_state:
                self._set_fill_mode(1)  # 1表示文本补全模式
                self.ui_manager.show_info_message("长文本模式已启用，补全选项已切换到文本补全(对话补全此模式下无效)")
                print("已切换到文本补全模式")  # 调试输出
            else:
                self.ui_manager.show_info_message("长文本模式已禁用")
        except Exception as e:
            self.show_error_dialog(f"保存长文本模式设置失败: {str(e)}")
        

    def _import_history(self):
        """导入历史记录"""
        from PyQt5.QtWidgets import QMessageBox, QFileDialog
        from function.history_input_manager import HistoryInputManager
        
        # 显示确认对话框
        msg_box = QMessageBox()
        msg_box.setWindowTitle('确认导入')
        msg_box.setText('导入历史记录将会执行以下操作：')
        msg_box.setInformativeText(
            '1. 当前对话将被移动到历史记录目录\n'
            '2. 当前对话内容将被清空\n'
            '3. 您需要选择要导入的历史记录文件'
        )
        msg_box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        msg_box.setDefaultButton(QMessageBox.No)
        
        # 应用统一对话框样式
        msg_box.setStyleSheet(self.ui_manager.dialog_style)
        # 设置对话框标题和图标
        msg_box.setWindowIcon(self.ui_manager.window.windowIcon())
        
        reply = msg_box.exec_()
        
        if reply == QMessageBox.No:
            return
            
        # 移动当前对话到历史记录
        history_manager = HistoryInputManager()
        if not history_manager.move_current_to_history():
            self.show_error_dialog("移动当前对话到历史记录失败")
            return
            
        # 显示文件选择对话框
        file_path, _ = QFileDialog.getOpenFileName(
            self.ui_manager.window,
            "选择历史记录文件",
            "history",
            "Text Files (*.txt);;All Files (*)"
        )
        
        if not file_path:
            return
            
        try:
            # 导入选中的历史记录文件
            if history_manager.import_history_file(file_path):
                # 更新UI显示
                messages = history_manager.get_current_session_history()
                if messages:
                    self.ui_manager.turn_history = []
                    for msg in messages:
                        if msg['sender'] == '用户':
                            self.ui_manager.turn_history.append({
                                'user': msg['content'],
                                'ai': ''
                            })
                        elif msg['sender'] == 'AI' and self.ui_manager.turn_history:
                            self.ui_manager.turn_history[-1]['ai'] = msg['content']
                    
                    # 显示最新轮次
                    self.ui_manager.current_turn = len(self.ui_manager.turn_history) - 1
                    self._update_display()
                    
                self.ui_manager.show_info_message("历史记录导入成功")
        except Exception as e:
            self.show_error_dialog(f"导入历史记录失败: {str(e)}")

    def show_error_dialog(self, error_message: str):
        """显示错误对话框"""
        from PyQt5.QtWidgets import QMessageBox
        msg_box = QMessageBox()
        msg_box.setIcon(QMessageBox.Critical)
        msg_box.setWindowTitle("系统错误")
        msg_box.setText(f"发生错误: {error_message}")
        msg_box.setDetailedText(error_message)
        msg_box.setStandardButtons(QMessageBox.Ok)
        msg_box.exec_()

    def _display_output(self, text: str, role: str = None):
        """显示输出(按对话轮次组织)"""
        if self.ui_manager.mode == 'gui' and self.ui_manager._ui_initialized:
            if role == "用户":
                # 用户输入开始新轮次
                self.ui_manager.current_turn = len(self.ui_manager.turn_history)
                self.ui_manager.turn_history.append({"user": text, "ai": ""})
            elif role == "AI" and self.ui_manager.turn_history:
                # 先处理HTML格式，然后处理Markdown格式
                html_content = md_convert(text)  # 对所有内容进行Markdown转换
                self.ui_manager.turn_history[self.ui_manager.current_turn]["ai"] = html_content
                # 自动切换到最新轮次
                self.ui_manager.current_turn = len(self.ui_manager.turn_history) - 1
            
            # 更新显示
            self._update_display()
        else:
            print(text)

    def _update_display(self):
        """更新显示当前对话轮次"""
        self.ui_manager.history_display.clear()
        
        if 0 <= self.ui_manager.current_turn < len(self.ui_manager.turn_history):
            turn = self.ui_manager.turn_history[self.ui_manager.current_turn]
            
            # 显示用户输入（纯文本）
            self.ui_manager.history_display.append(f"用户: {turn['user']}")
            
            # 显示AI回复（HTML格式）
            if turn['ai']:
                # 直接设置HTML内容
                self.ui_manager.history_display.setHtml(turn['ai'])
                # 确保HTML渲染
                self.ui_manager.history_display.setHtml(self.ui_manager.history_display.toHtml())
        
        # 更新导航按钮状态
        self.ui_manager.prev_btn.setEnabled(self.ui_manager.current_turn > 0)
        self.ui_manager.next_btn.setEnabled(self.ui_manager.current_turn < len(self.ui_manager.turn_history) - 1)
        
        # 更新轮次标签
        if hasattr(self.ui_manager, 'turn_label'):
            total_turns = len(self.ui_manager.turn_history)
            current = self.ui_manager.current_turn + 1  # 显示从1开始计数
            self.ui_manager.turn_label.setText(f"轮次: {current}/{total_turns}")

    def _show_prev_turn(self):
        """显示上一轮对话"""
        if self.ui_manager.current_turn > 0:
            self.ui_manager.current_turn -= 1
            self._update_display()

    def _show_next_turn(self):
        """显示下一轮对话"""
        if self.ui_manager.current_turn < len(self.ui_manager.turn_history) - 1:
            self.ui_manager.current_turn += 1
            self._update_display()

    def _new_session(self):
        """处理新建对话请求"""
        from PyQt5.QtWidgets import QMessageBox
        
        # 显示确认对话框
        msg_box = QMessageBox()
        msg_box.setWindowTitle('确认新建对话')
        msg_box.setText('您确认要新建一个对话吗？')
        msg_box.setInformativeText('当前对话将被保存到历史记录中')
        msg_box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        msg_box.setDefaultButton(QMessageBox.No)
        
        # 应用统一对话框样式
        msg_box.setStyleSheet(self.ui_manager.dialog_style)
        # 设置对话框标题和图标
        msg_box.setWindowIcon(self.ui_manager.window.windowIcon())
        
        reply = msg_box.exec_()
        
        if reply == QMessageBox.Yes:
            try:
                # 移动当前对话到历史记录
                if not self.file_manager.move_current_to_history():
                    self.show_error_dialog("移动当前对话到历史记录失败")
                    return
                
                # 创建新对话记录
                new_file = self.file_manager.create_new_session()
                if new_file:
                    # 清空当前对话显示
                    self.ui_manager.turn_history = []
                    self.ui_manager.current_turn = 0
                    self._update_display()
                    self.ui_manager.show_info_message("已创建新对话")
            except Exception as e:
                self.show_error_dialog(f"新建对话失败: {str(e)}")
