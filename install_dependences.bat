@echo off
:: AI项目依赖安装脚本
:: 版本: 2.0
:: 日期: 2025-06-23

echo 正在安装AI项目依赖...
echo.

:: 检查Python 3.8+是否安装
python --version 2>nul | findstr /r /c:"Python 3\.[8-9]\." /c:"Python 3\.1[0-9]\." >nul
if %errorlevel% neq 0 (
    echo 错误: 需要Python 3.8+版本，当前安装的版本不符合要求
    pause
    exit /b 1
)

:: 询问是否创建虚拟环境
set /p create_venv="是否要创建虚拟环境? [y/n]: "
if /i "%create_venv%"=="y" (
    echo 正在创建虚拟环境...
    python -m venv venv
    echo 虚拟环境已创建，请使用以下命令激活:
    echo venv\Scripts\activate
    echo.
)

:: 检查pip是否可用并升级
python -m pip --version >nul 2>nul
if %errorlevel% neq 0 (
    echo 错误: pip不可用,请确保Python安装正确
    pause
    exit /b 1
)

:: 升级pip
echo 正在升级pip...
python -m pip install --upgrade pip
if %errorlevel% neq 0 (
    echo 警告: pip升级失败,继续安装依赖...
)

:: 安装Python依赖
echo 正在安装项目依赖...
echo 将安装以下依赖:
type requirements.txt
echo.
python -m pip install -r requirements.txt
if %errorlevel% neq 0 (
    echo 错误: 依赖安装失败
    pause
    exit /b 1
)

:: 创建必要目录结构
echo 正在创建项目目录结构...
mkdir config 2>nul
mkdir history 2>nul
mkdir history\current 2>nul
mkdir logs 2>nul
mkdir tests 2>nul

:: 创建空配置文件模板
echo 正在初始化配置文件...
echo api_key: "" > config\api_config.yaml
echo model: "GPT-4" > config\base_config.yaml
echo theme: "dark" > config\ui_settings.yaml

echo.
echo 依赖安装完成!
echo 项目目录结构已初始化
pause
