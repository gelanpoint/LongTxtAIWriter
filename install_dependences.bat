@echo off
:: AI项目依赖安装脚本 (v1_reborn 现代化版)
:: 修复: 不再覆盖已有配置文件

echo 正在安装 AI 项目依赖...
echo.

:: 检查 Python 3.10+ 是否安装
python --version 2>nul | findstr /r /c:"Python 3\.1[0-9]\." >nul
if %errorlevel% neq 0 (
    echo 错误: 需要 Python 3.10+ 版本，当前安装的版本不符合要求
    pause
    exit /b 1
)

:: 询问是否创建虚拟环境
set /p create_venv="是否要创建虚拟环境? [y/n]: "
if /i "%create_venv%"=="y" (
    if not exist venv (
        echo 正在创建虚拟环境...
        python -m venv venv
        echo 虚拟环境已创建，请使用以下命令激活:
        echo venv\Scripts\activate
    ) else (
        echo 虚拟环境 venv 已存在，跳过创建。
    )
    echo.
)

:: 检查 pip 是否可用
python -m pip --version >nul 2>nul
if %errorlevel% neq 0 (
    echo 错误: pip 不可用，请确保 Python 安装正确
    pause
    exit /b 1
)

:: 安装核心依赖
echo 正在安装项目依赖...
type requirements.txt
echo.
python -m pip install -r requirements.txt
if %errorlevel% neq 0 (
    echo 错误: 依赖安装失败
    pause
    exit /b 1
)

:: 创建必要目录结构（幂等，不覆盖已有目录）
echo 正在检查项目目录结构...
if not exist config mkdir config
if not exist history mkdir history
if not exist history\current mkdir history\current
if not exist logs mkdir logs
if not exist tests mkdir tests
if not exist workspace\blocks mkdir workspace\blocks
if not exist output mkdir output

:: 仅在配置文件不存在时初始化模板，严禁覆盖已有配置
echo 正在检查配置文件（不会覆盖已有配置）...
if not exist config\api_config.yaml (
    (
        echo api_keys:
        echo   openai:
        echo     base_url: "https://api.openai.com/v1"
        echo     key: ""
        echo default_params:
        echo   max_tokens: 4096
        echo   temperature: 0.7
    ) > config\api_config.yaml
    echo 已创建模板: config\api_config.yaml
) else (
    echo 保留已有配置: config\api_config.yaml
)

if not exist config\base_config.yaml (
    (
        echo app_name: "NovelWriter V1 Reborn"
        echo version: "2.0.0"
        echo debug: false
        echo log_level: "INFO"
        echo load_history: true
        echo ui_mode: "cli"
    ) > config\base_config.yaml
    echo 已创建模板: config\base_config.yaml
) else (
    echo 保留已有配置: config\base_config.yaml
)

if not exist config\ui_settings.yaml (
    echo theme: "dark" > config\ui_settings.yaml
    echo 已创建模板: config\ui_settings.yaml
) else (
    echo 保留已有配置: config\ui_settings.yaml
)

echo.
echo 依赖安装完成！
echo 提示: 核心 CLI (run_v1.py) 无需 PyQt5；如需启动旧版 GUI，请另行安装 PyQt5==5.15.9。
pause
