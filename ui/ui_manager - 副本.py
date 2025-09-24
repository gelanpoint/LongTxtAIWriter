from PyQt5.QtWidgets import (QApplication, QMainWindow, QWidget, 
                            QVBoxLayout, QHBoxLayout, QTextEdit,
                            QPushButton, QLabel, QLineEdit,
                            QSplitter, QComboBox, QFormLayout,
                            QSlider, QGroupBox, QMessageBox)
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QFont, QColor, QPalette
import sys
from function.user_input_manager import UserInputManager
from function.ai_output_manager import AIOutputManager

class UIManager:
    def __init__(self, mode='gui'):
        self.mode = mode
        self.input_manager = UserInputManager()
        self.output_manager = AIOutputManager()
        self._ui_initialized = False  # 标记UI是否已初始化
        
    def start_ui(self):
        """启动用户界面"""
        if self.mode == 'gui':
            self._start_gui()
        elif self.mode == 'cli':
            self._start_cli()
        else:
            raise ValueError(f"不支持的界面模式: {self.mode}")
            
    def _init_ui_components(self):
        """初始化所有UI控件"""
        # 模型最大令牌限制
        self.model_token_limits = {
            "GPT-4": 8192,
            "Claude-3": 100000,
            "Gemini Pro": 8192,
            "DeepSeek-V2": 128000,
            "DeepSeek-Coder": 16000
        }
        
        # 主窗口设置
        self.window = QMainWindow()
        self.window.setWindowTitle("AI交互系统")
        self.window.setGeometry(100, 100, 800, 600)
        
        # 中央部件
        central_widget = QWidget()
        self.window.setCentralWidget(central_widget)
        layout = QVBoxLayout()
        
        # 使用分割器将界面分为左右两部分
        splitter = QSplitter(Qt.Horizontal)
        
        # 左侧聊天区域
        chat_widget = QWidget()
        chat_layout = QVBoxLayout()
        
        # 历史记录显示
        self.history_display = QTextEdit()
        self.history_display.setReadOnly(True)
        self.history_display.setFont(QFont("Consolas", 10))
        chat_layout.addWidget(self.history_display)
        
        # 输入区域
        input_layout = QHBoxLayout()
        self.input_field = QLineEdit()
        self.input_field.setPlaceholderText("输入您的问题...")
        self.input_field.setStyleSheet("""
            color: #FFFFFF;
            background-color: #1E2A38;
            border: 1px solid #3A506B;
            padding: 5px;
            border-radius: 4px;
        """)
        input_layout.addWidget(self.input_field)
        
        self.send_btn = QPushButton("发送")
        self.send_btn.clicked.connect(self._process_input)
        input_layout.addWidget(self.send_btn)
        
        chat_layout.addLayout(input_layout)
        chat_widget.setLayout(chat_layout)
        
        # 右侧设置区域
        settings_widget = QWidget()
        settings_layout = QVBoxLayout()
        
        # 模型选择
        model_layout = QHBoxLayout()
        model_label = QLabel("模型选择:")
        model_layout.addWidget(model_label)
        self.model_combo = QComboBox()
        self.model_combo.addItems(["GPT-4", "Claude-3", "Gemini Pro", "DeepSeek-V2", "DeepSeek-Coder"])
        self.model_combo.setStyleSheet("""
            color: #FFFFFF;
            background-color: #1E2A38;
            border: 1px solid #3A506B;
            padding: 5px;
            border-radius: 4px;
        """)
        model_layout.addWidget(self.model_combo)
        settings_layout.addLayout(model_layout)
        
        # 模型参数
        params_layout = QFormLayout()
        
        # 温度设置 (滑块+输入框)
        temp_layout = QHBoxLayout()
        self.temp_slider = QSlider(Qt.Horizontal)
        self.temp_slider.setRange(0, 100)
        self.temp_slider.setValue(70)
        temp_layout.addWidget(self.temp_slider)
        
        self.temperature_input = QLineEdit("0.7")
        self.temperature_input.setStyleSheet("""
            color: #FFFFFF;
            background-color: #1E2A38;
            border: 1px solid #3A506B;
            padding: 5px;
            border-radius: 4px;
            width: 60px;
        """)
        temp_layout.addWidget(self.temperature_input)
        params_layout.addRow("Temperature:", temp_layout)
        
        # 滑块和输入框双向绑定
        self.temp_slider.valueChanged.connect(
            lambda value: self.temperature_input.setText(str(value / 100.0)))
        self.temperature_input.textChanged.connect(
            lambda text: self._update_slider_from_text(text, self.temp_slider, 100))
        
        # 最大令牌设置 (滑块+输入框)
        tokens_layout = QHBoxLayout()
        self.tokens_slider = QSlider(Qt.Horizontal)
        self.tokens_slider.setRange(0, 4000)
        self.tokens_slider.setValue(1000)
        tokens_layout.addWidget(self.tokens_slider)
        
        self.max_tokens_input = QLineEdit("1000")
        self.max_tokens_input.setStyleSheet("""
            color: #FFFFFF;
            background-color: #1E2A38;
            border: 1px solid #3A506B;
            padding: 5px;
            border-radius: 4px;
            width: 60px;
        """)
        tokens_layout.addWidget(self.max_tokens_input)
        params_layout.addRow("Max Tokens:", tokens_layout)
        
        # 滑块和输入框双向绑定
        self.tokens_slider.valueChanged.connect(
            lambda value: self.max_tokens_input.setText(str(value)))
        self.max_tokens_input.textChanged.connect(
            lambda text: self._update_slider_from_text(text, self.tokens_slider, 1))
        settings_layout.addLayout(params_layout)
        
        # 模型选择变化时更新令牌限制并保存配置
        self.model_combo.currentTextChanged.connect(self._update_token_limit)
        self.model_combo.currentTextChanged.connect(self.save_config)
        self._update_token_limit(self.model_combo.currentText())
        
        # 连接其他控件的值变化信号到保存配置
        self.temperature_input.textChanged.connect(self.save_config)
        self.max_tokens_input.textChanged.connect(self.save_config)
        if hasattr(self, 'pre_input_edit'):
            self.pre_input_edit.textChanged.connect(self.save_config)
        
        # 预输入设置（可折叠区域）
        self.pre_input_group = QGroupBox("预输入设置")
        self.pre_input_group.setCheckable(True)
        self.pre_input_group.setChecked(False)
        pre_input_layout = QVBoxLayout()
        
        self.pre_input_edit = QTextEdit()
        self.pre_input_edit.setPlaceholderText("在此设置每次输入前的固定前缀...")
        pre_input_layout.addWidget(self.pre_input_edit)
        
        self.pre_input_group.setLayout(pre_input_layout)
        settings_layout.addWidget(self.pre_input_group)
        
        # 历史记录导入
        self.import_btn = QPushButton("导入历史记录")
        self.import_btn.clicked.connect(self._import_history)
        settings_layout.addWidget(self.import_btn)
        
        settings_widget.setLayout(settings_layout)
        
        # 添加左右部件到分割器
        splitter.addWidget(chat_widget)
        splitter.addWidget(settings_widget)
        splitter.setSizes([600, 200])
        
        layout.addWidget(splitter)
        central_widget.setLayout(layout)
        
    def _start_gui(self):
        """启动图形界面"""
        app = QApplication(sys.argv)
        
        # 设置科技感主题
        palette = QPalette()
        palette.setColor(QPalette.Window, QColor(25, 35, 45))
        palette.setColor(QPalette.WindowText, Qt.white)
        palette.setColor(QPalette.Base, QColor(15, 25, 35))
        palette.setColor(QPalette.Text, Qt.white)
        app.setPalette(palette)
        
        # 初始化所有UI控件
        self._init_ui_components()
        self._ui_initialized = True
        
        # 显示窗口并加载配置
        self.window.show()
        self.load_config()
        
        # 重写窗口关闭事件
        self.window.closeEvent = self.closeEvent
        
        app.exec_()

    def closeEvent(self, event):
        """处理窗口关闭事件"""
        from utils.file_manager import FileManager
        import os
        import shutil
        from datetime import datetime
        
        try:
            # 获取当前日期作为目标目录名
            today = datetime.now().strftime("%Y%m%d")
            current_dir = "history/current"
            target_dir = f"history/{today}"
            
            # 确保目标目录存在
            os.makedirs(target_dir, exist_ok=True)
            
            # 移动current目录下的所有文件
            file_manager = FileManager()
            files = file_manager.list_files(current_dir)
            for file in files:
                if file != ".gitkeep":  # 跳过.gitkeep文件
                    src = os.path.join(current_dir, file)
                    dst = os.path.join(target_dir, file)
                    shutil.move(src, dst)
            
            # 允许窗口关闭
            event.accept()
        except Exception as e:
            print(f"移动历史记录失败: {str(e)}")
            event.accept()  # 即使失败也允许关闭
        
        # 主窗口设置
        window = QMainWindow()
        window.setWindowTitle("AI交互系统")
        window.setGeometry(100, 100, 800, 600)
        
        # 设置科技感主题
        palette = QPalette()
        palette.setColor(QPalette.Window, QColor(25, 35, 45))
        palette.setColor(QPalette.WindowText, Qt.white)
        palette.setColor(QPalette.Base, QColor(15, 25, 35))
        palette.setColor(QPalette.Text, Qt.white)
        app.setPalette(palette)
        
        # 注意：控件创建将在下面完成，然后才加载配置
        
        # 模型最大令牌限制
        self.model_token_limits = {
            "GPT-4": 8192,
            "Claude-3": 100000,
            "Gemini Pro": 8192,
            "DeepSeek-V2": 128000,
            "DeepSeek-Coder": 16000
        }
        
        # 中央部件
        central_widget = QWidget()
        window.setCentralWidget(central_widget)
        layout = QVBoxLayout()
        
        # 使用分割器将界面分为左右两部分
        splitter = QSplitter(Qt.Horizontal)
        
        # 左侧聊天区域
        chat_widget = QWidget()
        chat_layout = QVBoxLayout()
        
        # 历史记录显示
        self.history_display = QTextEdit()
        self.history_display.setReadOnly(True)
        self.history_display.setFont(QFont("Consolas", 10))
        chat_layout.addWidget(self.history_display)
        
        # 输入区域
        input_layout = QHBoxLayout()
        self.input_field = QLineEdit()
        self.input_field.setPlaceholderText("输入您的问题...")
        # 显式设置文本颜色和背景色，确保足够对比度
        self.input_field.setStyleSheet("""
            color: #FFFFFF;
            background-color: #1E2A38;
            border: 1px solid #3A506B;
            padding: 5px;
            border-radius: 4px;
        """)
        input_layout.addWidget(self.input_field)
        
        self.send_btn = QPushButton("发送")
        self.send_btn.clicked.connect(self._process_input)
        input_layout.addWidget(self.send_btn)
        
        chat_layout.addLayout(input_layout)
        chat_widget.setLayout(chat_layout)
        
        # 右侧设置区域
        settings_widget = QWidget()
        settings_layout = QVBoxLayout()
        
        # 模型选择
        model_layout = QHBoxLayout()
        model_label = QLabel("模型选择:")
        model_layout.addWidget(model_label)
        self.model_combo = QComboBox()
        self.model_combo.addItems(["GPT-4", "Claude-3", "Gemini Pro", "DeepSeek-V2", "DeepSeek-Coder"])
        # 设置下拉框样式
        self.model_combo.setStyleSheet("""
            color: #FFFFFF;
            background-color: #1E2A38;
            border: 1px solid #3A506B;
            padding: 5px;
            border-radius: 4px;
        """)
        model_layout.addWidget(self.model_combo)
        settings_layout.addLayout(model_layout)
        
        # 模型参数
        params_layout = QFormLayout()
        
        # 温度设置 (滑块+输入框)
        temp_layout = QHBoxLayout()
        self.temp_slider = QSlider(Qt.Horizontal)
        self.temp_slider.setRange(0, 100)
        self.temp_slider.setValue(70)  # 0.7 * 100
        temp_layout.addWidget(self.temp_slider)
        
        self.temperature_input = QLineEdit("0.7")
        self.temperature_input.setStyleSheet("""
            color: #FFFFFF;
            background-color: #1E2A38;
            border: 1px solid #3A506B;
            padding: 5px;
            border-radius: 4px;
            width: 60px;
        """)
        temp_layout.addWidget(self.temperature_input)
        params_layout.addRow("Temperature:", temp_layout)
        
        # 滑块和输入框双向绑定
        self.temp_slider.valueChanged.connect(
            lambda value: self.temperature_input.setText(str(value / 100.0)))
        self.temperature_input.textChanged.connect(
            lambda text: self._update_slider_from_text(text, self.temp_slider, 100))
        
        # 最大令牌设置 (滑块+输入框)
        tokens_layout = QHBoxLayout()
        self.tokens_slider = QSlider(Qt.Horizontal)
        self.tokens_slider.setRange(0, 4000)  # 初始范围，会在模型选择后更新
        self.tokens_slider.setValue(1000)
        tokens_layout.addWidget(self.tokens_slider)
        
        self.max_tokens_input = QLineEdit("1000")
        self.max_tokens_input.setStyleSheet("""
            color: #FFFFFF;
            background-color: #1E2A38;
            border: 1px solid #3A506B;
            padding: 5px;
            border-radius: 4px;
            width: 60px;
        """)
        tokens_layout.addWidget(self.max_tokens_input)
        params_layout.addRow("Max Tokens:", tokens_layout)
        
        # 滑块和输入框双向绑定
        self.tokens_slider.valueChanged.connect(
            lambda value: self.max_tokens_input.setText(str(value)))
        self.max_tokens_input.textChanged.connect(
            lambda text: self._update_slider_from_text(text, self.tokens_slider, 1))
        settings_layout.addLayout(params_layout)
        
        # 模型选择变化时更新令牌限制并保存配置
        self.model_combo.currentTextChanged.connect(self._update_token_limit)
        self.model_combo.currentTextChanged.connect(self.save_config)
        # 初始化令牌限制
        self._update_token_limit(self.model_combo.currentText())
        
        # 连接其他控件的值变化信号到保存配置
        self.temperature_input.textChanged.connect(self.save_config)
        self.max_tokens_input.textChanged.connect(self.save_config)
        # 在控件创建后重新连接信号
        if self.api_key_input:
            self.api_key_input.textChanged.connect(self.save_config)
        if self.pre_input_edit:
            self.pre_input_edit.textChanged.connect(self.save_config)
        
        # API密钥
        api_layout = QFormLayout()
        self.api_key_input = QLineEdit()
        self.api_key_input.setEchoMode(QLineEdit.Password)
        self.api_key_input.setStyleSheet("""
            color: #FFFFFF;
            background-color: #1E2A38;
            border: 1px solid #3A506B;
            padding: 5px;
            border-radius: 4px;
        """)
        api_layout.addRow("API密钥:", self.api_key_input)
        settings_layout.addLayout(api_layout)
        
        # 预输入设置（可折叠区域）
        self.pre_input_group = QGroupBox("预输入设置")
        self.pre_input_group.setCheckable(True)
        self.pre_input_group.setChecked(False)
        pre_input_layout = QVBoxLayout()
        
        self.pre_input_edit = QTextEdit()
        self.pre_input_edit.setPlaceholderText("在此设置每次输入前的固定前缀...")
        pre_input_layout.addWidget(self.pre_input_edit)
        
        self.pre_input_group.setLayout(pre_input_layout)
        settings_layout.addWidget(self.pre_input_group)
        
        # 历史记录导入
        self.import_btn = QPushButton("导入历史记录")
        self.import_btn.clicked.connect(self._import_history)
        settings_layout.addWidget(self.import_btn)
        
        settings_widget.setLayout(settings_layout)
        
        # 添加左右部件到分割器
        splitter.addWidget(chat_widget)
        splitter.addWidget(settings_widget)
        splitter.setSizes([600, 200])  # 设置左右区域的比例
        
        layout.addWidget(splitter)
        central_widget.setLayout(layout)
        
        window.show()
        
        # 在所有控件创建完成后加载配置
        self.load_config()
        
        sys.exit(app.exec_())
        
    def _start_cli(self):
        """启动命令行界面"""
        print("=== AI交互系统 CLI模式 ===")
        while True:
            user_input = input("> ")
            self._process_input(user_input)
            
    def _import_history(self):
        """导入历史记录"""
        # TODO: 实现历史记录导入功能
        self._display_output("历史记录导入功能待实现")
        
    def _update_slider_from_text(self, text, slider, scale_factor=1):
        """根据文本框更新滑块位置"""
        try:
            value = float(text) * scale_factor
            # 确保值在滑块范围内
            value = max(slider.minimum(), min(value, slider.maximum()))
            slider.setValue(int(value))
        except ValueError:
            pass
            
    def _update_token_limit(self, model_name):
        """更新令牌滑块限制"""
        if model_name in self.model_token_limits:
            max_limit = self.model_token_limits[model_name]
            # 设置滑块范围
            self.tokens_slider.setMaximum(max_limit)
            
            # 如果当前值超过新上限，设置为上限
            current_value = int(self.max_tokens_input.text() or "1000")
            if current_value > max_limit:
                self.max_tokens_input.setText(str(max_limit))
                self.tokens_slider.setValue(max_limit)
                
            # 更新滑块提示
            self.tokens_slider.setToolTip(f"最大令牌数: 0-{max_limit}")
            self.max_tokens_input.setToolTip(f"最大令牌数: 0-{max_limit}")
            self.max_tokens_input.setPlaceholderText(f"最大 {max_limit}")
            
            
    def _process_input(self, checked=None):
        """处理用户输入"""
        # 从输入字段获取文本
        input_text = self.input_field.text()
        self.input_field.clear()
        
        # 验证输入
        validation = self.input_manager.validate_input(input_text)
        if not validation['is_valid']:
            self._display_output(validation['message'])
            return
            
        # 触发主应用程序处理输入
        self.app.process_input(input_text)
        
    def _display_output(self, text: str):
        """显示输出"""
        if self.mode == 'gui' and self._ui_initialized:
            self.history_display.append(text)
        else:
            print(text)
            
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
        
    def set_logger_callback(self, logger):
        """设置日志回调"""
        logger.set_error_display_callback(self.show_error_dialog)
        
    def load_config(self):
        """加载UI配置"""
        from utils.config_loader import ConfigLoader
        config_loader = ConfigLoader()
        config = config_loader.load('ui_settings')
        
        # 应用配置到UI控件
        if 'model' in config:
            index = self.model_combo.findText(config['model'])
            if index >= 0:
                self.model_combo.setCurrentIndex(index)
                
        if 'temperature' in config:
            self.temperature_input.setText(str(config['temperature']))
            
        if 'max_tokens' in config:
            self.max_tokens_input.setText(str(config['max_tokens']))
            
            
        if 'pre_input' in config:
            self.pre_input_edit.setPlainText(config['pre_input'])
            
    def save_config(self):
        """保存UI配置"""
        from utils.config_loader import ConfigLoader
        config_loader = ConfigLoader()
        
        try:
            config = {
                'model': self.model_combo.currentText(),
                'temperature': float(self.temperature_input.text() or "0.7"),
                'max_tokens': int(self.max_tokens_input.text() or "1000"),
                'pre_input': self.pre_input_edit.toPlainText() if self.pre_input_edit else ""
            }
            
            # 确保配置目录存在
            import os
            os.makedirs("config", exist_ok=True)
            
            config_loader.save('ui_settings', config)
            return True
        except Exception as e:
            print(f"保存配置失败: {str(e)}")
            return False
