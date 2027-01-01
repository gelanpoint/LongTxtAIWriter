@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 启动 NovelWriter V1 Studio (独立桌面窗口 + 局域网 0.0.0.0:10086)...
python launch_ui.py --host 0.0.0.0 --port 10086
pause
