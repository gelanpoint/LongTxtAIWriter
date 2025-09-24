import asyncio
from PyQt5.QtCore import QObject, pyqtSignal, QRunnable, pyqtSlot

class AIWorkerSignals(QObject):
    """
    定义 AIWorker 的信号
    """
    status_update = pyqtSignal(str, str)
    result_ready = pyqtSignal(str, object)  # 用于非流式模式
    chunk_received = pyqtSignal(str)      # 用于流式模式，发送数据块
    stream_finished = pyqtSignal(str, object) # 用于流式模式结束
    error_occurred = pyqtSignal(str, str, object)

class AIWorker(QRunnable):
    """
    异步执行 AI 模型调用的工作线程
    """
    def __init__(self, model_manager, model_name, messages, temperature, stream=False, is_regenerate=False):
        super().__init__()
        self.model_manager = model_manager
        self.model_name = model_name
        self.messages = messages
        self.temperature = temperature
        self.stream = stream
        self.is_regenerate = is_regenerate
        self.signals = AIWorkerSignals()

    @pyqtSlot()
    def run(self):
        """
        执行 AI 调用
        """
        try:
            # 发送状态更新信号
            status_msg = "重新生成中" if self.is_regenerate else "等待回复中"
            status_desc = "正在重新生成AI回复..." if self.is_regenerate else "已发送请求，等待AI回复"
            self.signals.status_update.emit(status_msg, status_desc)

            # 创建并运行事件循环
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            
            if self.stream:
                loop.run_until_complete(self.run_streaming())
            else:
                loop.run_until_complete(self.run_non_streaming())
                
            loop.close()

        except Exception as e:
            # 在这里捕获所有异常，包括事件循环中的
            import traceback
            print(f"AIWorker run error: {e}\n{traceback.format_exc()}")
            self.signals.error_occurred.emit("error", str(e), e)

    async def run_streaming(self):
        """执行流式AI调用"""
        full_response_content = ""
        final_response_obj = {}
        try:
            async for chunk in self.model_manager.generate_response_stream(
                model_name=self.model_name,
                messages=self.messages,
                temperature=self.temperature
            ):
                if isinstance(chunk, dict) and 'content' in chunk:
                    content_piece = chunk.get('content', '')
                    if content_piece:
                        full_response_content += content_piece
                        self.signals.chunk_received.emit(content_piece)
                elif isinstance(chunk, dict) and 'usage' in chunk:
                    # 这是最后一个块，包含元数据
                    final_response_obj = chunk
                    break # 结束循环
            
            # 确保最终对象包含完整内容
            if 'content' not in final_response_obj:
                 final_response_obj['content'] = full_response_content
            
            self.signals.stream_finished.emit("success", final_response_obj)

        except Exception as e:
            import traceback
            print(f"AIWorker streaming error: {e}\n{traceback.format_exc()}")
            self.signals.error_occurred.emit("error", str(e), e)

    async def run_non_streaming(self):
        """执行非流式AI调用"""
        try:
            response = await self.model_manager.generate_response(
                model_name=self.model_name,
                messages=self.messages,
                temperature=self.temperature
            )
            self.signals.result_ready.emit("success", response)
        except Exception as e:
            import traceback
            print(f"AIWorker non-streaming error: {e}\n{traceback.format_exc()}")
            self.signals.error_occurred.emit("error", str(e), e)
