"""NovelWriter V1 Reborn 入口（兼容轻量 CLI 与可选 PyQt5 GUI）。

改造要点：
1. 移除 v1 遗留的 othermode=1 绘画劫持与 winsound.Beep 强绑定；
2. 修复 PyQt5 send_btn.clicked(bool) 误把 bool 传给 process_input(input_text) 的 Bug；
3. 延迟导入 PyQt5 / ui_manager，使核心 CLI 流程完全解耦，无 PyQt5 环境可直接运行。
"""

from __future__ import annotations

import argparse
import html
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

from utils.config_loader import ConfigLoader
from utils.logger import Logger


DEFAULT_SYSTEM_PROMPT = (
    "你是一名专业的中文网络轻小说作家。请直接输出干净、有画面感、节奏紧凑的纯中文小说正文，"
    "人物对话与动作贴合设定，严禁输出 HTML/Markdown 标记、备忘录、段落总结或说教。"
)


class _HTMLStripper(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.reset()
        self.strict = False
        self.convert_charrefs = True
        self.text: list[str] = []
        self.current_data = ""

    def handle_data(self, d: str) -> None:
        self.current_data += d

    def handle_endtag(self, tag: str) -> None:
        if tag in ("p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6"):
            self.text.append(self.current_data.strip() + "\n")
            self.current_data = ""
        else:
            self.text.append(self.current_data)
            self.current_data = ""

    def get_data(self) -> str:
        if self.current_data:
            self.text.append(self.current_data)
        return "".join(self.text)


class AIChatApplication:
    """兼容旧版 GUI 的轻量应用壳（无 PyQt5 时可自动切 CLI）。"""

    def __init__(self, ui_mode: str | None = None):
        self.logger = Logger(__name__)
        self.config = ConfigLoader().load("base_config") or {}
        self.mode = ui_mode or self.config.get("ui_mode", "cli")

        from function.ai_output_manager import AIOutputManager
        from function.history_input_manager import HistoryInputManager
        from function.user_input_manager import UserInputManager

        self.history_manager = HistoryInputManager()
        self.input_manager = UserInputManager()
        self.output_manager = AIOutputManager()
        self.model_manager = None
        self.ui = None

        if self.mode == "gui":
            from api.model_manager import ModelManager
            from ui.ui_manager import UIManager

            self.model_manager = ModelManager()
            self.ui = UIManager(mode="gui")
            self.ui.app = self
            self.model_manager.api_manager.set_app(self)
            self.ui.api_manager = self.model_manager.api_manager
            self.logger.set_error_display_callback(self.ui.show_error_dialog)
            self.ui.set_logger_callback(self.logger)

    def run(self) -> None:
        """运行主应用（GUI 或 CLI）。"""
        self.logger.info("启动 NovelWriter V1 Reborn")
        if self.mode == "cli":
            from run_v1 import main as run_cli_main

            run_cli_main()
            return

        try:
            from PyQt5.QtWidgets import QApplication

            deleted_count = self.history_manager.clean_empty_history_files()
            if deleted_count > 0:
                self.logger.info(f"启动时清理了{deleted_count}个空历史文件")

            app = QApplication.instance() or QApplication(sys.argv)
            self.ui.start_ui()

            # 修复 PyQt5 clicked(bool) 传参 Bug：显式丢弃 checked 布尔参数
            self.ui.send_btn.clicked.connect(lambda _checked=False: self.process_input())
            self.ui.import_btn.clicked.connect(lambda _checked=False: self.ui.ui_setting._import_history())

            if self.config.get("load_history", True):
                self._load_history()

            app.aboutToQuit.connect(self._on_exit)
            app.exec_()
        except ImportError as exc:
            self.logger.error(f"未检测到 PyQt5，请使用 CLI 模式运行 (python run_v1.py): {exc}")
            sys.exit(1)
        except Exception as exc:
            self.logger.error(f"应用运行错误: {exc}")
            sys.exit(1)

    def _on_exit(self) -> None:
        self.logger.info("正在退出应用...")
        try:
            self.history_manager.clean_empty_history_files()
            self.history_manager.archive_current_session()
        except Exception as exc:
            self.logger.error(f"退出处理失败: {exc}", exc_info=True)

    def _load_history(self) -> None:
        history = self.history_manager.load_history()
        if history and self.ui is not None:
            self.ui.history_display.append("\n".join(history))

    def _get_pre_input_text(self) -> str:
        if self.ui is None:
            return ""
        enabled_pre_inputs = [
            item["content"]
            for item in self.ui.pre_input_items
            if item["check_box"].isChecked() and item["content"].strip()
        ]
        return "\n".join(enabled_pre_inputs) if enabled_pre_inputs else ""

    def _get_history_content(self, history: list[dict]) -> str:
        if not history:
            return ""
        rounds: list[str] = []
        user_messages = [msg for msg in history if msg["sender"] == "用户"]
        ai_messages = [msg for msg in history if msg["sender"] == "AI"]
        for i in range(min(len(user_messages), len(ai_messages))):
            rounds.append(f"(用户: {user_messages[i]['content']}\nAI: {ai_messages[i]['content']})\n")
        if len(user_messages) > len(ai_messages):
            rounds.append(f"用户: {user_messages[-1]['content']}")
        return "".join(f"第{i + 1}轮对话：{r}\n" for i, r in enumerate(rounds))

    def _build_final_input(
        self, pre_input_text: str, history_content: str, input_text: str, next_turn: int
    ) -> str:
        parts: list[str] = []
        if pre_input_text:
            parts.append(f"(PreInfo:{pre_input_text})")
        if history_content:
            parts.append(f"(history:\n{history_content})")
        parts.append(f"第{next_turn}轮对话开始：\nuser:{input_text}")
        return "\n".join(parts)

    def process_input(self, input_text: str | None = None) -> None:
        """处理 GUI 用户输入并获取 AI 响应。"""
        # 防御性兜底：避免 Qt 信号传入 bool 等非字符串对象
        if not isinstance(input_text, str):
            input_text = self.ui.input_field.text()

        validation = self.input_manager.validate_input(input_text)
        if not validation["is_valid"]:
            self.ui._display_output(validation["message"])
            return

        history = self.history_manager.get_current_session_history()
        next_turn = len([msg for msg in history if msg["sender"] == "用户"]) + 1
        model_name = self.ui.model_combo.currentText()
        try:
            temperature = float(self.ui.temperature_input.text())
        except ValueError:
            temperature = 0.7

        original_input = self.ui.origin_input
        pre_input_text = self._get_pre_input_text()
        history_content = self._get_history_content(history)
        final_input = self._build_final_input(pre_input_text, history_content, input_text, next_turn)

        messages = [
            {"role": "system", "content": DEFAULT_SYSTEM_PROMPT},
            {"role": "user", "content": final_input},
        ]

        self.ui.update_status("处理中", "正在处理用户请求...")
        self.ui._display_output(original_input, role="用户")
        self.history_manager.append_message("用户", original_input)

        from PyQt5.QtCore import QObject, QRunnable, QThreadPool, pyqtSignal, pyqtSlot

        class AIWorkerSignals(QObject):
            status_update = pyqtSignal(str, str)
            result_ready = pyqtSignal(str, object)
            error_occurred = pyqtSignal(str, str, object)

        class AIWorker(QRunnable):
            def __init__(self, model_manager, model_name, messages, temperature):
                super().__init__()
                self.model_manager = model_manager
                self.model_name = model_name
                self.messages = messages
                self.temperature = temperature
                self.signals = AIWorkerSignals()

            @pyqtSlot()
            def run(self):
                try:
                    self.signals.status_update.emit("等待回复中", "已发送请求，等待AI回复")
                    import asyncio

                    response = asyncio.run(
                        self.model_manager.generate_response(
                            model_name=self.model_name,
                            messages=self.messages,
                            temperature=self.temperature,
                        )
                    )
                    self.signals.result_ready.emit("success", response)
                except Exception as exc:
                    self.signals.error_occurred.emit("error", str(exc), exc)

        worker = AIWorker(self.model_manager, model_name, messages, temperature)
        worker.signals.status_update.connect(self.ui.update_status)
        worker.signals.result_ready.connect(self._handle_ai_response)
        worker.signals.error_occurred.connect(self._handle_ai_error)
        QThreadPool.globalInstance().start(worker)

    def _handle_ai_response(self, status: str, response: dict) -> None:
        if "error" in response:
            error_msg = f"模型返回错误: {response['error']}"
            self.logger.error(error_msg)
            self.ui._display_output(error_msg)
            self.ui.update_status("就绪", "请求处理完成")
            return

        self.ui._display_output(response["content"], role="AI")
        stripper = _HTMLStripper()
        stripper.feed(response["content"])
        ai_text_content = stripper.get_data().strip() or re.sub(r"<[^>]+>", "", response["content"])
        ai_text_content = html.unescape(ai_text_content)
        ai_text_content = re.sub(r"\s*[\n\r]+\s*", "\n", ai_text_content)

        self.history_manager.append_message("AI", ai_text_content)
        self.ui.update_status("就绪", "请求处理完成")

    def _handle_ai_error(self, status: str, error_msg: str, exception=None) -> None:
        self.logger.error(error_msg)
        if exception:
            self.logger.error(f"异常详情: {exception}")
        self.ui._display_output(error_msg)
        self.ui.show_error_dialog(error_msg)
        self.ui.update_status("就绪", "请求处理完成")


def _parse_entry_args(argv: list[str] | None = None) -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--gui", action="store_true", help="启动可选 PyQt5 GUI 模式")
    parser.add_argument("--cli", action="store_true", help="使用现代化 CLI 流水线模式")
    return parser.parse_known_args(argv)


if __name__ == "__main__":
    # 确保根目录在 sys.path 中
    root_dir = str(Path(__file__).resolve().parent)
    if root_dir not in sys.path:
        sys.path.insert(0, root_dir)

    known, remaining = _parse_entry_args()
    if known.gui and not known.cli:
        app = AIChatApplication(ui_mode="gui")
        app.run()
    else:
        from run_v1 import main as run_cli_main

        sys.exit(run_cli_main(remaining))
