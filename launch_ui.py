"""NovelWriter V1 Studio 独立桌面应用启动器。

功能：
1. 若 0.0.0.0:10086 尚未监听，自动在后台拉起局域网 Web 服务；
2. 等待服务健康就绪后，优先用 Edge / Chrome 的 `--app=` 独立桌面窗口模式打开（无标签栏、独立任务栏图标），
   若系统未安装则回退至默认浏览器；
3. 同时局域网内其他设备可直接通过 http://<局域网IP>:10086 访问同一工坊。
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent


def is_server_alive(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1.5) as r:
            return r.status == 200
    except Exception:
        return False


def find_app_browser() -> str | None:
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for path in candidates:
        if os.path.exists(path):
            return path
    for name in ("msedge", "chrome", "chromium"):
        found = shutil.which(name)
        if found:
            return found
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description="启动 NovelWriter V1 Studio 独立桌面窗口 + 局域网服务")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=10086)
    parser.add_argument("--no-window", action="store_true", help="仅启动局域网服务，不弹出独立窗口")
    args = parser.parse_args()

    server_proc = None
    if not is_server_alive(args.port):
        server_proc = subprocess.Popen(
            [sys.executable, str(ROOT_DIR / "web_server.py"), "--host", args.host, "--port", str(args.port)],
            cwd=str(ROOT_DIR),
        )
        for _ in range(40):
            if is_server_alive(args.port):
                break
            time.sleep(0.25)

    url = f"http://127.0.0.1:{args.port}"
    if not args.no_window:
        browser = find_app_browser()
        if browser:
            subprocess.Popen([browser, f"--app={url}", "--window-size=1440,920"])
        else:
            webbrowser.open(url)

    if server_proc is not None:
        try:
            server_proc.wait()
        except KeyboardInterrupt:
            server_proc.terminate()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
