from PyQt5.QtWidgets import (QApplication, QMainWindow, QWidget, 
                            QVBoxLayout, QHBoxLayout, QTextEdit,
                            QPushButton, QLabel, QLineEdit,
                            QSplitter, QComboBox, QFormLayout,
                            QSlider, QGroupBox, QMessageBox, QScrollArea, QSizePolicy,QCheckBox)
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFont, QColor, QPalette
from api.api_manager import APIManager
import ui.ui_setting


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
import sys
import api
from function.user_input_manager import UserInputManager
from function.ai_output_manager import AIOutputManager
from function.pre_input_manager import PreInputManager
from utils.file_manager import FileManager

class UIManager:
    def __init__(self, mode='gui', app=None):
        self.mode = mode
        self.app = app  # 主应用实例
        self.input_manager = UserInputManager()
        self.output_manager = AIOutputManager()
        self.pre_input_manager = PreInputManager()
        self.file_manager = FileManager()
        self._ui_initialized = False  # 标记UI是否已初始化
        self.ui_setting = ui.ui_setting.UISetting(self)  # 初始化UISetting
        self.api_manager = APIManager()  # 实例化APIManager
        self.origin_input = []


        # 对话框统一样式
        self.dialog_style = """
            QMessageBox {
                background-color: #1E2A38;
                min-width: 400px;
                padding: 15px;
            }
            QMessageBox QLabel {
                color: #FFFFFF;
                font-size: 14px;
                margin: 10px 0;
            }
            QMessageBox QPushButton {
                background-color: #3A506B;
                color: #FFFFFF;
                padding: 8px 20px;
                border-radius: 4px;
                min-width: 80px;
                margin: 0 10px;
            }
            QMessageBox QPushButton:hover {
                background-color: #4F6B8D;
            }
        """
        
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
        # 初始化对话轮次管理
        self.current_turn = 0
        self.turn_history = []
        
        # 初始化状态
        self.current_status = "就绪"
        self.status_colors = {
            "就绪": "#5BC0BE",
            "合并消息中": "#F2C14E", 
            "等待回复中": "#F78154",
            "处理中": "#FF6B6B"
        }
        
        # 主窗口设置
        self.window = QMainWindow()
        self.window.setWindowTitle("AI交互系统")
        self.window.setGeometry(100, 100, 800, 600)
        
        # 添加菜单栏
        menubar = self.window.menuBar()
        settings_menu = menubar.addMenu("设置")
        
        # 添加"新建对话"菜单项
        new_session_action = settings_menu.addAction("新建对话")
        new_session_action.triggered.connect(self._new_session)

        # 添加"界面设置"子菜单
        appearance_menu = settings_menu.addMenu("界面设置")
        
        # 字体设置
        font_action = appearance_menu.addAction("字体设置")
        font_action.triggered.connect(self._set_output_font)
        
        # 字号设置
        font_size_action = appearance_menu.addAction("字号设置") 
        font_size_action.triggered.connect(self._set_output_font_size)
        
        # 主题设置
        theme_menu = appearance_menu.addMenu("主题设置")
        dark_theme = theme_menu.addAction("Dark")
        dark_theme.triggered.connect(lambda: self._set_theme('dark'))
        white_theme = theme_menu.addAction("White")
        white_theme.triggered.connect(lambda: self._set_theme('white'))
        
        # 长文本模式菜单项
        self.long_text_action = appearance_menu.addAction("长文本模式")
        self.long_text_action.setCheckable(True)
        self.long_text_action.setChecked(True)
        self.long_text_action.triggered.connect(self._toggle_long_text_mode)
        
        # 中央部件
        central_widget = QWidget()
        self.window.setCentralWidget(central_widget)
        layout = QVBoxLayout()
        
        # 初始化聊天区域布局
        self.chat_layout = QVBoxLayout()
        
        # 使用分割器将界面分为左右两部分
        splitter = QSplitter(Qt.Horizontal)
        
        # 左侧聊天区域
        chat_widget = QWidget()
        chat_layout = QVBoxLayout()
        chat_widget.setLayout(chat_layout)  # 确保widget有布局
        
        # 历史记录显示
        self.history_display = QTextEdit()
        self.history_display.setReadOnly(True)
        self.history_display.setFont(QFont("Consolas", 10))
        chat_layout.addWidget(self.history_display)
        
        # 初始化状态显示
        self._init_status_display()
        
        # 初始化导航按钮
        self._init_turn_navigation()
        
        # 确保布局应用到widget
        chat_widget.setLayout(chat_layout)
        
        # 输入区域
        input_layout = QHBoxLayout()
        
        self.input_field = QLineEdit()
        self.input_field.keyPressEvent = lambda event: self._handle_key_press(event, self.input_field)
        self.input_field.setPlaceholderText("输入您的问题... (Enter发送, Alt+Enter换行)")
        self.input_field.setStyleSheet("""
            color: #FFFFFF;
            background-color: #1E2A38;
            border: 1px solid #3A506B;
            padding: 5px;
            border-radius: 4px;
        """)
        input_layout.addWidget(self.input_field)
        
        # 发送按钮和回复模式设置
        self.send_btn = QPushButton("发送")
        self.send_btn.clicked.connect(self._process_input)
        
        # 右键菜单设置填充模式
        self.fill_mode = 0  # 默认模式0
        self.send_btn.setContextMenuPolicy(Qt.CustomContextMenu)
        self.send_btn.customContextMenuRequested.connect(self._show_fill_mode_menu)
        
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
        self.model_combo.addItems([
            "claude-opus-4-6",
            "claude-sonnet-5-6",
            "kimi-k3.1-pro",
            "kimi-k3.2-flash",
            "glm-5.4",
            "deepseek-v4-pro-0813",
            "deepseek-v4.1-flash",
            "其他模型",
        ])
        self.model_combo.setStyleSheet("""
            color: #FFFFFF;
            background-color: #1E2A38;
            border: 1px solid #3A506B;
            padding: 5px;
            border-radius: 4px;
        """)
        self.model_combo.currentTextChanged.connect(self._toggle_other_model_inputs)
        model_layout.addWidget(self.model_combo)
        settings_layout.addLayout(model_layout)

        # “其他模型”的特定输入字段
        self.other_model_group = QGroupBox("其他模型设置")
        other_model_layout = QFormLayout()
        self.other_model_base_url_input = QLineEdit()
        self.other_model_name_input = QLineEdit()
        self.other_model_api_key_input = QLineEdit()
        self.other_model_api_key_input.setEchoMode(QLineEdit.Password)
        other_model_layout.addRow("Base URL:", self.other_model_base_url_input)
        other_model_layout.addRow("Model Name:", self.other_model_name_input)
        other_model_layout.addRow("API Key:", self.other_model_api_key_input)
        self.other_model_group.setLayout(other_model_layout)
        settings_layout.addWidget(self.other_model_group)
        self.other_model_group.setVisible(False) # 默认隐藏
        
        # 模型参数
        params_layout = QFormLayout()
        
        # 温度设置 (滑块+输入框)
        temp_layout = QHBoxLayout()
        self.temp_slider = QSlider(Qt.Horizontal)
        self.temp_slider.setRange(0, 100)
        self.temp_slider.setValue(70)
        temp_layout.addWidget(self.temp_slider)
        
        self.temperature_input = QLineEdit("0.7")
        
        # 文本长度倍数设置
        segments_layout = QHBoxLayout()
        segments_label = QLabel("文本长度倍数:")
        segments_layout.addWidget(segments_label)
        
        # 确保api_manager已初始化
        if not hasattr(self, 'api_manager'):
            self.api_manager = APIManager()
        self.segments_input = QLineEdit(str(self.api_manager.get_max_segments()))
        self.segments_input.setStyleSheet("""
            color: #FFFFFF;
            background-color: #1E2A38;
            border: 1px solid #3A506B;
            padding: 5px;
            border-radius: 4px;
            width: 60px;
        """)
        segments_layout.addWidget(self.segments_input)
        
        # 保存按钮
        save_segments_btn = QPushButton("保存")
        save_segments_btn.clicked.connect(self._save_segments_setting)
        save_segments_btn.setStyleSheet("""
            QPushButton {
                color: #FFFFFF;
                background-color: #3A506B;
                padding: 5px 10px;
                border-radius: 4px;
                min-width: 60px;
            }
            QPushButton:hover {
                background-color: #4F6B8D;
            }
        """)
        segments_layout.addWidget(save_segments_btn)
        
        params_layout.addRow("", segments_layout)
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
        
        settings_layout.addLayout(params_layout)
        
        # 连接控件的值变化信号到保存配置
        self.model_combo.currentTextChanged.connect(self.save_config)
        self.temperature_input.textChanged.connect(self.save_config)
        self.other_model_base_url_input.textChanged.connect(self.save_config)
        self.other_model_name_input.textChanged.connect(self.save_config)
        self.other_model_api_key_input.textChanged.connect(self.save_config)
        
        # 预输入设置
        self.pre_input_group = QWidget()
        pre_input_layout = QVBoxLayout()
        pre_input_title = QLabel("预输入设置")
        pre_input_title.setStyleSheet("""
            QLabel {
                font-size: 16px;
                font-weight: bold;
                color: white;
                padding: 5px;
            }
        """)
        pre_input_layout.addWidget(pre_input_title)
        
        # 预输入条目容器
        self.pre_input_scroll = QScrollArea()
        self.pre_input_scroll.setWidgetResizable(True)
        self.pre_input_container = QWidget()
        self.pre_input_container_layout = QVBoxLayout()
        self.pre_input_container.setLayout(self.pre_input_container_layout)
        self.pre_input_scroll.setWidget(self.pre_input_container)
        
        # 添加"+"按钮
        self.add_pre_input_btn = QPushButton("+")
        self.add_pre_input_btn.clicked.connect(self._add_pre_input_item)
        self.add_pre_input_btn.setStyleSheet("""
            QPushButton {
                font-size: 16px;
                min-width: 30px;
                max-width: 30px;
                min-height: 30px;
                max-height: 30px;
                border-radius: 15px;
                background-color: #3A506B;
                color: white;
            }
            QPushButton:hover {
                background-color: #4F6B8D;
            }
        """)
        
        btn_layout = QHBoxLayout()
        btn_layout.addWidget(QLabel("预输入条目:"))
        btn_layout.addStretch()
        btn_layout.addWidget(self.add_pre_input_btn)
        
        pre_input_layout.addLayout(btn_layout)
        pre_input_layout.addWidget(self.pre_input_scroll)
        
        self.pre_input_group.setLayout(pre_input_layout)
        settings_layout.addWidget(self.pre_input_group)
        
        # 初始化预输入条目计数器
        self.pre_input_count = 0
        self.pre_input_items = []
        
        settings_widget.setLayout(settings_layout)
        
        # 在设置菜单中添加导入历史记录选项
        import_action = settings_menu.addAction("导入历史记录")
        import_action.triggered.connect(self._import_history)
        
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
        
    def _start_cli(self):
        """启动命令行界面"""
        print("=== AI交互系统 CLI模式 ===")
        while True:
            user_input = input("> ")
            self._process_input(user_input)
            
    def _import_history(self):
            return self.ui_setting._import_history()

    def _update_slider_from_text(self, text, slider, scale_factor=1):
        """根据文本框更新滑块位置"""
        try:
            value = float(text) * scale_factor
            # 确保值在滑块范围内
            value = max(slider.minimum(), min(value, slider.maximum()))
            slider.setValue(int(value))
        except ValueError:
            pass
            
            
            
    def _handle_key_press(self, event, input_field):
        """处理输入框按键事件"""
        if event.key() == Qt.Key_Return and event.modifiers() == Qt.AltModifier:
            # Alt+Enter 换行
            input_field.insert("\n")
        elif event.key() == Qt.Key_Return:
            # 单独按Enter 发送消息
            self._process_input()
            return
        else:
            # 调用原始的keyPressEvent
            QLineEdit.keyPressEvent(input_field, event)

    def _process_input(self, checked=None):
        """处理用户输入"""
        # 从输入字段获取文本
        input_text = self.input_field.text()
        self.origin_input = input_text
        self.input_field.clear()
        
        # 验证输入
        validation = self.input_manager.validate_input(input_text)
        if not validation['is_valid']:
            self._display_output(validation['message'])
            return
            
        # 根据填充模式处理输入
        if self.fill_mode == 1:  # 1表示文本补全模式
            
            input_text = f"<细纲>{input_text}</细纲>"
            
        # 触发主应用程序处理输入
        if self.app:
            self.app.process_input(input_text)
        else:
            self._display_output("错误: 主应用实例未初始化")
        
    def _init_status_display(self):
        """初始化状态显示区域"""
        # 状态显示布局
        status_layout = QHBoxLayout()
        status_layout.setContentsMargins(0, 0, 0, 5)  # 增加底部间距
        
        # 状态标签
        self.status_label = QLabel("状态: 就绪")
        self.status_label.setStyleSheet("""
            QLabel {
                font-size: 14px;
                color: white;
                padding: 5px 10px;
                background-color: #5BC0BE;
                border-radius: 5px;
                min-width: 120px;
                text-align: center;
            }
        """)
        status_layout.addWidget(self.status_label)
        
        # 状态描述
        self.status_desc = QLabel("系统已就绪，等待用户输入")
        self.status_desc.setStyleSheet("""
            QLabel {
                font-size: 12px;
                color: #AAAAAA;
                padding: 5px;
            }
        """)
        status_layout.addWidget(self.status_desc)
        
        # 添加到历史记录显示上方
        status_widget = QWidget()
        status_widget.setLayout(status_layout)
        status_widget.setStyleSheet("background-color: transparent;")
        
        parent_widget = self.history_display.parent()
        if parent_widget:
            parent_layout = parent_widget.layout()
            if parent_layout:
                parent_layout.insertWidget(0, status_widget)

    def _init_turn_navigation(self):
        """初始化对话轮次导航"""
        self.current_turn = 0
        self.turn_history = []
        
        # 创建导航按钮布局
        nav_layout = QHBoxLayout()
        nav_layout.setContentsMargins(0, 0, 0, 10)  # 增加底部间距
        
        # 上一轮按钮
        self.prev_btn = QPushButton("←")
        self.prev_btn.setEnabled(False)
        self.prev_btn.clicked.connect(self._show_prev_turn)
        self.prev_btn.setStyleSheet("""
            QPushButton {
                font-size: 16px;
                min-width: 30px;
                max-width: 30px;
                min-height: 30px;
                max-height: 30px;
                border-radius: 15px;
                background-color: #3A506B;
                color: white;
            }
            QPushButton:hover {
                background-color: #4F6B8D;
            }
            QPushButton:disabled {
                background-color: #1E2A38;
            }
        """)
        nav_layout.addWidget(self.prev_btn)
        
        # 轮次显示标签
        self.turn_label = QLabel("轮次: 1/1")
        self.turn_label.setStyleSheet("""
            QLabel {
                font-size: 14px;
                color: white;
                padding: 0 10px;
            }
        """)
        nav_layout.addWidget(self.turn_label)
        
        # 下一轮按钮
        self.next_btn = QPushButton("→")
        self.next_btn.setEnabled(False)
        self.next_btn.clicked.connect(self._show_next_turn)
        self.next_btn.setStyleSheet("""
            QPushButton {
                font-size: 16px;
                min-width: 30px;
                max-width: 30px;
                min-height: 30px;
                max-height: 30px;
                border-radius: 15px;
                background-color: #3A506B;
                color: white;
            }
            QPushButton:hover {
                background-color: #4F6B8D;
            }
            QPushButton:disabled {
                background-color: #1E2A38;
            }
        """)
        nav_layout.addWidget(self.next_btn)
        
        # 确保导航按钮可见
        nav_widget = QWidget()
        nav_widget.setLayout(nav_layout)
        nav_widget.setStyleSheet("background-color: transparent;")
        
        # 将导航按钮添加到历史记录显示上方
        if hasattr(self, 'history_display'):
            print(f"history_display存在: {self.history_display}")  # 调试输出
            parent_widget = self.history_display.parent()
            print(f"父控件: {parent_widget}")  # 调试输出
            if parent_widget:
                parent_layout = parent_widget.layout()
                print(f"父布局: {parent_layout}")  # 调试输出
                if parent_layout:
                    parent_layout.insertWidget(0, nav_widget)
                    print("导航按钮已添加到界面")  # 调试输出
                else:
                    print("错误: 父控件没有布局")  # 调试输出
            else:
                print("错误: history_display没有父控件")  # 调试输出
        else:
            print("错误: history_display属性不存在")  # 调试输出

    def update_status(self, status: str, description: str = None):
        """更新系统状态显示"""
        if status in self.status_colors:
            self.current_status = status
            display_text = f"状态: {status}"
            if description:
                display_text += f" ({description})"
            self.status_label.setText(display_text)
            self.status_label.setStyleSheet(f"""
                QLabel {{
                    font-size: 14px;
                    color: white;
                    padding: 5px 10px;
                    background-color: {self.status_colors[status]};
                    border-radius: 5px;
                    min-width: 120px;
                    text-align: center;
                }}
            """)
            
            if description:
                self.status_desc.setText(description)
            else:
                # 默认描述
                descriptions = {
                    "就绪": "系统已就绪，等待用户输入",
                    "合并消息中": "正在合并多条消息内容",
                    "等待回复中": "已发送请求，等待AI回复",
                    "处理中": "系统正在处理当前请求"
                }
                self.status_desc.setText(descriptions.get(status, ""))

    def _display_output(self, text: str, role: str = None):
        """显示输出(按对话轮次组织)"""
        return self.ui_setting._display_output(text,role)

    def _update_display(self):
        """更新显示当前对话轮次"""
        return self.ui_setting._update_display()

    def _show_prev_turn(self):
        """显示上一轮对话"""
        return self.ui_setting._show_prev_turn()

    def _show_next_turn(self):
        """显示下一轮对话"""
        return self.ui_setting._show_next_turn()
            
    def _create_dialog(self, title, message, icon=QMessageBox.Information, buttons=QMessageBox.Ok):
        """创建统一风格的对话框"""
        from PyQt5.QtWidgets import QMessageBox
        msg_box = QMessageBox()
        msg_box.setIcon(icon)
        msg_box.setWindowTitle(title)
        msg_box.setText(message)
        msg_box.setStandardButtons(buttons)
        msg_box.setStyleSheet(self.dialog_style)
        return msg_box
        
    def show_error_dialog(self, error_message: str):
        """显示错误对话框"""
        msg_box = self._create_dialog("错误", error_message, QMessageBox.Critical)
        return msg_box.exec_()
        
    def show_info_message(self, message: str):
        """显示信息提示框"""
        msg_box = self._create_dialog("系统信息", message)
        return msg_box.exec_()
        
    def set_logger_callback(self, logger):
        """设置日志回调"""
        logger.set_error_display_callback(self.show_error_dialog)
        
    def load_config(self):
        """加载UI配置"""
        from utils.config_loader import ConfigLoader
        config_loader = ConfigLoader()
        config = config_loader.load('ui_settings')
        
        # 加载“其他模型”的配置
        api_config_loader = ConfigLoader()
        api_config = api_config_loader.load('api_config')
        if 'other_model' in api_config:
            other_model_config = api_config['other_model']
            self.other_model_base_url_input.setText(other_model_config.get('base_url', ''))
            self.other_model_name_input.setText(other_model_config.get('model_name', ''))
            self.other_model_api_key_input.setText(other_model_config.get('api_key', ''))
                
        # 应用配置到UI控件
        if 'model' in config:
            index = self.model_combo.findText(config['model'])
            if index >= 0:
                self.model_combo.setCurrentIndex(index)
                
        if 'temperature' in config:
            self.temperature_input.setText(str(config['temperature']))
            
        # 加载字体配置
        if 'output_font' in config:
            font = QFont()
            if font.fromString(config['output_font']):
                self.history_display.setFont(font)
                
        # 加载字号配置
        if 'output_font_size' in config:
            font = self.history_display.font()
            font.setPointSize(config['output_font_size'])
            self.history_display.setFont(font)
            
        # 加载长文本模式设置
        if hasattr(self, 'api_manager'):
            long_text_mode = self.api_manager.get_long_text_mode()
            self.long_text_action.setChecked(long_text_mode)
            self.segments_input.setVisible(long_text_mode)
            
        if 'pre_inputs' in config:
            # 清除现有条目
            for item in self.pre_input_items:
                self.pre_input_container_layout.removeWidget(item['widget'])
                item['widget'].deleteLater()
            self.pre_input_items = []
            self.pre_input_count = 0
            
        # 只加载预设文件中的预输入条目
        presets = self.pre_input_manager.get_preset_config()
        for name, content in presets.items():
            if name not in ['format', 'temperature', 'max_tokens', 'system_prompt']:
                self._add_pre_input_item()
                item = self.pre_input_items[-1]
                item['content'] = content
                item['name'] = name
                item['label'].setText(name)
                item['check_box'].setChecked(False) # Default to unchecked

        # 加载预设的勾选状态
        if 'pre_input_names' in config and 'pre_inputs_enabled' in config:
            saved_names = config['pre_input_names']
            saved_states = config['pre_inputs_enabled']
            
            if len(saved_names) == len(saved_states):
                name_to_state = dict(zip(saved_names, saved_states))
                for item in self.pre_input_items:
                    if item['name'] in name_to_state:
                        item['check_box'].setChecked(name_to_state[item['name']])
            
    def _save_pre_input_to_file(self, name: str, content: str):
        """保存预输入条目到文件"""
        from utils.file_manager import FileManager
        file_manager = FileManager()
        file_path = f"config/pre_input_preset/{name}.txt"
        try:
            file_manager.write_file(file_path, content)
            return True
        except Exception as e:
            print(f"保存预输入条目失败: {str(e)}")
            return False

    def _add_pre_input_item(self):
        """添加新的预输入条目"""
        from PyQt5.QtWidgets import (QWidget, QHBoxLayout, QLabel, 
                                   QCheckBox, QPushButton, QMessageBox)
        from PyQt5.QtCore import Qt
        
        # 创建条目容器 (无间距)
        item_widget = QWidget()
        item_layout = QHBoxLayout()
        item_layout.setSpacing(0)  # 组件间无间距
        item_layout.setContentsMargins(0, 0, 0, 0)  # 无外边距
        item_widget.setLayout(item_layout)
        
        # 条目标签 (占5/7宽度)
        label = QLabel(f"预输入 {self.pre_input_count + 1}")
        label.setStyleSheet("""
            QLabel {
                color: white;
                background-color: transparent;
                padding: 2px;
                border: 1px solid #5BC0BE;
                border-radius: 5px;
                min-width: 100px;
                margin: 0;
            }
        """)
        label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        item_layout.addWidget(label, 5)  # 5/7宽度
        
        # 勾选框容器 (占1/7宽度)
        check_widget = QWidget()
        check_layout = QVBoxLayout()
        check_layout.setSpacing(0)
        check_layout.setContentsMargins(0, 0, 0, 0)
        check_widget.setLayout(check_layout)
        check_box = QCheckBox()
        check_box.setChecked(False)  # 初始不启用
        
        check_box.stateChanged.connect(self.save_config)
        check_box.setStyleSheet("""
            QCheckBox::indicator {
                width: 15px;
                height: 15px;
                border: 1px solid #5BC0BE;
                border-radius: 3px;
                background-color: #3A506B;
                margin: 0;
            }
            QCheckBox::indicator:checked {
                background-color: #5BC0BE;
                image: url(:/images/checkmark.png);
            }
        """)
        check_layout.addWidget(check_box)
        check_layout.setAlignment(Qt.AlignCenter)
        item_layout.addWidget(check_widget, 1)  # 1/7宽度
        
        # 删除按钮容器 (占1/7宽度)
        delete_widget = QWidget()
        delete_layout = QVBoxLayout()
        delete_layout.setSpacing(0)
        delete_layout.setContentsMargins(0, 0, 0, 0)
        delete_widget.setLayout(delete_layout)
        delete_btn = QPushButton("×")
        delete_btn.setFixedSize(15, 15)
        delete_btn.setStyleSheet("""
            QPushButton {
                font-size: 16px;
                color: white;
                background-color: #3A506B;
                border: 1px solid #5BC0BE;
                border-radius: 10px;
                margin: 0;
                padding: 0;
            }
            QPushButton:hover {
                background-color: #FF6B6B;
            }
        """)
        delete_layout.addWidget(delete_btn)
        delete_layout.setAlignment(Qt.AlignCenter)
        item_layout.addWidget(delete_widget, 1)  # 1/7宽度
        
        # 删除确认逻辑
        def confirm_delete():
            # 找到当前点击的条目
            current_item = None
            for item in self.pre_input_items:
                if item['widget'] == item_widget:
                    current_item = item
                    break
            
            if not current_item:
                return
                
            msg_box = QMessageBox()
            msg_box.setWindowTitle('确认删除')
            msg_box.setText('您希望删除配置文件下的同名文件吗？')
            msg_box.setInformativeText('确定要删除这个预输入条目吗？')
            
            # 修改原有按钮
            msg_box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
            msg_box.button(QMessageBox.Yes).setText('是(但不删除文件)')
            msg_box.button(QMessageBox.No).setText('否')
            
            # 添加新按钮
            delete_file_btn = msg_box.addButton('是且删除文件', QMessageBox.YesRole)
            
            # 应用统一对话框样式
            msg_box.setStyleSheet(self.dialog_style)
            # 设置对话框标题和图标
            msg_box.setWindowIcon(self.window.windowIcon())
            
            reply = msg_box.exec_()
            
            if reply == QMessageBox.Yes:
                # 仅删除条目
                self.pre_input_container_layout.removeWidget(item_widget)
                item_widget.deleteLater()
                self.pre_input_items = [item for item in self.pre_input_items 
                                       if item['widget'] != item_widget]
                self._clean_zero_kb_files()
            elif msg_box.clickedButton() == delete_file_btn:
                # 删除条目和文件
                file_name = f"config/pre_input_preset/{current_item['name']}.txt"
                try:
                    self.file_manager.delete_file(file_name)
                except Exception as e:
                    print(f"删除文件失败: {str(e)}")
                
                self.pre_input_container_layout.removeWidget(item_widget)
                item_widget.deleteLater()
                self.pre_input_items = [item for item in self.pre_input_items 
                                       if item['widget'] != item_widget]
                self._clean_zero_kb_files()
        
        delete_btn.clicked.connect(confirm_delete)
        
        # 添加点击事件 - 编辑内容
        def on_label_clicked(label):
            from PyQt5.QtWidgets import QInputDialog, QDialog, QVBoxLayout, QTextEdit
            # 找到当前点击的条目
            current_item = None
            for item in self.pre_input_items:
                if item['label'] == label:
                    current_item = item
                    break
            
            if not current_item:
                return
                
            dialog = QDialog(self.window)
            dialog.setWindowTitle("编辑预输入内容")
            dialog.setFixedSize(400, 300)
            
            layout = QVBoxLayout()
            text_edit = QTextEdit()
            text_edit.setPlainText(current_item['content'])
            layout.addWidget(text_edit)
            
            save_btn = QPushButton("保存")
            save_btn.clicked.connect(lambda: (
                setattr(dialog, 'content', text_edit.toPlainText()),
                dialog.accept()
            ))
            layout.addWidget(save_btn)

            dialog.setLayout(layout)
            if dialog.exec_() == QDialog.Accepted:
                current_item['content'] = dialog.content
                # 保存到文件
                self.pre_input_manager.update_preset(current_item['name'], dialog.content)
                # 保持标签显示名称不变
        
        def handle_label_click(event):
            if event.button() == Qt.LeftButton:
                on_label_clicked(label)  # 左键修改内容
            elif event.button() == Qt.RightButton:
                self._rename_pre_input_item(label)  # 右键修改名称
        
        label.mousePressEvent = handle_label_click
        label.setContextMenuPolicy(Qt.CustomContextMenu)
        
        # 添加到容器 (垂直排列)
        self.pre_input_container_layout.addWidget(item_widget)
        self.pre_input_container_layout.setAlignment(Qt.AlignTop)  # 顶部对齐
        self.pre_input_items.append({
            'widget': item_widget,
            'label': label,
            'check_box': check_box,
            'name': f"预输入 {self.pre_input_count + 1}",
            'content': ""
        })
        self.pre_input_count += 1
        
        # 确保条目之间有空隙
        self.pre_input_container_layout.setSpacing(5)
        
    def _rename_pre_input_item(self, label):
        """重命名预输入条目"""
        from PyQt5.QtWidgets import QInputDialog
        
        # 找到对应的条目
        item = next((item for item in self.pre_input_items if item['label'] == label), None)
        if item:
            new_name, ok = QInputDialog.getText(
                self.window, 
                "重命名预输入条目",
                "输入新名称:",
                text=item['name']
            )
            if ok and new_name:
                item['name'] = new_name
                label.setText(new_name)
            
    def _clean_zero_kb_files(self):
        """删除所有0KB的历史文件"""
        import os
        history_dir = "history"
        for root, dirs, files in os.walk(history_dir):
            for filename in files:
                filepath = os.path.join(root, filename)
                if os.path.isfile(filepath) and os.path.getsize(filepath) == 0:
                    os.remove(filepath)
                    self.logger.info(f"已删除0KB文件: {filepath}")
                    
    def _show_fill_mode_menu(self, pos):
        """显示填充模式菜单(转发到ui_setting)"""
        self.ui_setting._show_fill_mode_menu(pos)
        
    def _set_fill_mode(self, mode):
        """设置填充模式(转发到ui_setting)"""
        self.ui_setting._set_fill_mode(mode)
        
    def _toggle_long_text_mode(self, state):
        """切换长文本模式(转发到ui_setting)"""
        self.ui_setting._toggle_long_text_mode(state)
        
    def _save_segments_setting(self):
        """保存文本长度倍数设置"""
        try:
            segments = int(self.segments_input.text())
            if 1 <= segments <= 10:
                # 确保api_manager实例存在
                if not hasattr(self, 'api_manager'):
                    self.api_manager = APIManager()
                
                # 设置并获取当前值验证
                self.api_manager.set_max_segments(segments)
                current_segments = self.api_manager.get_max_segments()
                
                # 更新UI显示
                self.segments_input.setText(str(current_segments))
                self.show_info_message(f"文本长度倍数已更新为: {current_segments}")
                
                # 打印调试信息
                print(f"设置max_segments: {segments}, 当前值: {current_segments}")
            else:
                self.show_error_dialog("文本长度倍数必须在1-10之间")
        except ValueError:
            self.show_error_dialog("请输入有效的数字(1-10)")
        except Exception as e:
            self.show_error_dialog(f"保存设置失败: {str(e)}")
            print(f"保存设置错误: {str(e)}")

    def _new_session(self):
        """处理新建对话请求"""
        return self.ui_setting._new_session()

    def _set_output_font(self):
        """设置AI输出字体并保存配置"""
        from PyQt5.QtWidgets import QFontDialog
        font, ok = QFontDialog.getFont(self.history_display.font(), self.window)
        if ok:
            self.history_display.setFont(font)
            # 保存字体配置
            self._save_ui_config('output_font', font.toString())
            # 同时保存字号配置，确保两者同步
            self._save_ui_config('output_font_size', font.pointSize())
            self.ui_setting._update_display()  # 立即更新UI显示
            
    def _set_output_font_size(self):
        """设置AI输出字号并保存配置"""
        from PyQt5.QtWidgets import QInputDialog
        size, ok = QInputDialog.getInt(
            self.window, 
            "字号设置",
            "请输入字号大小:",
            value=self.history_display.font().pointSize(),
            min=8, max=36, step=1
        )
        if ok:
            font = self.history_display.font()
            font.setPointSize(size)
            self.history_display.setFont(font)
            # 保存字号配置
            self._save_ui_config('output_font_size', size)
            # 同时保存字体配置，确保两者同步
            self._save_ui_config('output_font', font.toString())
            self.ui_setting._update_display()  # 立即更新UI显示
            
    def _set_theme(self, theme):
        """设置UI主题"""
        from PyQt5.QtWidgets import QApplication
        app = QApplication.instance()
        if not app:
            return
            
        style = DARK_STYLE if theme == 'dark' else WHITE_STYLE
        
        # 设置调色板
        palette = self.window.palette()
        palette.setColor(QPalette.Window, QColor(style['window_bg']))
        palette.setColor(QPalette.WindowText, QColor(style['text_color']))
        palette.setColor(QPalette.Base, QColor(style['input_bg']))
        palette.setColor(QPalette.Text, QColor(style['text_color']))
        app.setPalette(palette)
        
        # 更新UI组件样式
        self._update_ui_styles(style)
            
        self._save_ui_config('theme', theme)
        
    def _update_ui_styles(self, style):
        """更新所有UI组件样式"""
        # 输入框样式
        input_style = f"""
            color: {style['text_color']};
            background-color: {style['input_bg']};
            border: 1px solid {style['input_border']};
            padding: 5px;
            border-radius: 4px;
        """
        self.input_field.setStyleSheet(input_style)
        self.temperature_input.setStyleSheet(input_style)
        
        # 按钮样式
        button_style = f"""
            QPushButton {{
                color: {style['text_color']};
                background-color: {style['button_bg']};
                padding: 8px 20px;
                border-radius: 4px;
                min-width: 80px;
                margin: 0 10px;
            }}
            QPushButton:hover {{
                background-color: {style['button_hover']};
            }}
        """
        self.send_btn.setStyleSheet(button_style)
        self.add_pre_input_btn.setStyleSheet(button_style)
        
        # 状态标签样式
        self.status_colors = {
            "就绪": style['status_ready'],
            "合并消息中": style['status_merging'], 
            "等待回复中": style['status_waiting'],
            "处理中": style['status_processing']
        }
        self.update_status(self.current_status)
        
        # 组合框样式
        combo_style = f"""
            color: {style['text_color']};
            background-color: {style['input_bg']};
            border: 1px solid {style['input_border']};
            padding: 5px;
            border-radius: 4px;
        """
        self.model_combo.setStyleSheet(combo_style)
        
        # 预输入条目样式
        pre_input_style = f"""
            QLabel {{
                color: {style['text_color']};
                background-color: transparent;
                padding: 2px;
                border: 1px solid {style['status_ready']};
                border-radius: 5px;
                min-width: 100px;
                margin: 0;
            }}
        """
        for item in self.pre_input_items:
            item['label'].setStyleSheet(pre_input_style)
        
    def _save_ui_config(self, key, value):
        """保存UI配置项"""
        from utils.config_loader import ConfigLoader
        config_loader = ConfigLoader()
        config = config_loader.load('ui_settings') or {}
        config[key] = value
        config_loader.save('ui_settings', config)

    def _toggle_other_model_inputs(self, model_name):
        """根据选择的模型显示/隐藏“其他模型”的输入字段"""
        if model_name == "其他模型":
            self.other_model_group.setVisible(True)
        else:
            self.other_model_group.setVisible(False)

    def save_config(self):
        """保存UI和API配置"""
        from utils.config_loader import ConfigLoader
        
        # 同时处理UI配置和API配置
        ui_config_loader = ConfigLoader()
        ui_config = ui_config_loader.load('ui_settings') or {}
        
        api_config_loader = ConfigLoader()
        api_config = api_config_loader.load('api_config') or {}

        # 更新UI配置
        pre_input_names = [item['name'] for item in self.pre_input_items]
        enabled_states = [item['check_box'].isChecked() for item in self.pre_input_items]
        
        ui_config.update({
            'model': self.model_combo.currentText(),
            'temperature': float(self.temperature_input.text() or "0.7"),
            'pre_input_names': pre_input_names,
            'pre_inputs_enabled': enabled_states
        })
        
        # 如果是“其他模型”，则更新API配置
        if self.model_combo.currentText() == "其他模型":
            if 'other_model' not in api_config:
                api_config['other_model'] = {}
            
            api_config['other_model']['base_url'] = self.other_model_base_url_input.text()
            api_config['other_model']['model_name'] = self.other_model_name_input.text()
            api_config['other_model']['api_key'] = self.other_model_api_key_input.text()
            
            api_config_loader.save('api_config', api_config)

        ui_config_loader.save('ui_settings', ui_config)
        
        return True
