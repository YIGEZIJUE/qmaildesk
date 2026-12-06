@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo [QMailDesk] 未找到 Python。请先安装 Python 3.10+ 并加入 PATH。
    echo https://www.python.org/downloads/
    pause
    exit /b 1
)

python -c "import PySide6, cryptography" >nul 2>nul
if errorlevel 1 (
    echo [QMailDesk] 正在安装依赖...
    python -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [QMailDesk] 依赖安装失败，请检查网络或手动执行：
        echo     python -m pip install -r requirements.txt
        pause
        exit /b 1
    )
)

python app.py
if errorlevel 1 (
    echo.
    echo [QMailDesk] 程序退出时报告了错误。日志位于：
    echo     %%APPDATA%%\QMailDesk\logs\app.log
    pause
)
endlocal
