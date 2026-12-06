@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo [QMailDesk] 未找到 Python，请先安装 Python 3.11+。
    pause
    exit /b 1
)

python -c "import PySide6, cryptography" >nul 2>nul
if errorlevel 1 (
    echo [QMailDesk] 正在安装运行依赖...
    python -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [QMailDesk] 依赖安装失败，请检查网络。
        pause
        exit /b 1
    )
)

python -c "import PyInstaller" >nul 2>nul
if errorlevel 1 (
    echo [QMailDesk] 正在安装 PyInstaller...
    python -m pip install pyinstaller
    if errorlevel 1 (
        echo [QMailDesk] PyInstaller 安装失败，请检查网络。
        pause
        exit /b 1
    )
)

for /f "delims=" %%v in ('python -c "import qmaildesk;print(qmaildesk.__version__)"') do set VERSION=%%v

echo [QMailDesk] 正在生成单文件 Windows 客户端（版本 %VERSION%）...
python -m PyInstaller ^
    --noconfirm ^
    --clean ^
    --onefile ^
    --windowed ^
    --name QMailDesk ^
    --icon "%CD%\assets\app.ico" ^
    --version-file "%CD%\packaging\version_info.txt" ^
    app.py
if errorlevel 1 (
    echo [QMailDesk] 打包失败，请查看上方 PyInstaller 输出。
    pause
    exit /b 1
)

rem 部分受管工作区带有 Low 完整性标签，PyInstaller onefile 在普通权限下
rem 可能无法创建临时目录。标记为 Medium 后可直接双击运行。
icacls "%CD%\dist\QMailDesk.exe" /setintegritylevel Medium >nul 2>nul
if errorlevel 1 (
    echo [QMailDesk] 提示：未能调整 EXE 完整性级别，普通用户目录下无需该步骤。
)

echo [QMailDesk] 正在生成 U 盘便携包...
set PORTABLE=%CD%\dist\QMailDesk-Portable
if exist "%PORTABLE%" rmdir /s /q "%PORTABLE%"
mkdir "%PORTABLE%"
copy /y "%CD%\dist\QMailDesk.exe" "%PORTABLE%\QMailDesk.exe" >nul
copy /y "%CD%\LICENSE" "%PORTABLE%\LICENSE" >nul
copy /y "%CD%\packaging\README-PORTABLE.txt" "%PORTABLE%\README-PORTABLE.txt" >nul
type nul > "%PORTABLE%\portable.flag"

set ZIP=%CD%\dist\QMailDesk-%VERSION%-portable.zip
if exist "%ZIP%" del /q "%ZIP%"
powershell -NoProfile -Command "Compress-Archive -Path '%PORTABLE%\*' -DestinationPath '%ZIP%' -Force"
if errorlevel 1 (
    echo [QMailDesk] 警告：便携包压缩失败，但 dist\QMailDesk-Portable 已生成。
)

echo [QMailDesk] 正在生成 SHA256 校验文件...
powershell -NoProfile -Command ^
    "$lines = @(); foreach ($f in @('dist\QMailDesk.exe','dist\QMailDesk-%VERSION%-portable.zip')) { if (Test-Path $f) { $h = (Get-FileHash $f -Algorithm SHA256).Hash.ToLower(); $n = Split-Path $f -Leaf; $lines += ($h + '  ' + $n) } }; if ($lines.Count -gt 0) { $lines | Set-Content -Path 'dist\SHA256SUMS.txt' -Encoding ascii }"

echo.
echo [QMailDesk] 构建完成：
echo     %CD%\dist\QMailDesk.exe
echo     %PORTABLE%
echo     %ZIP%
echo     %CD%\dist\SHA256SUMS.txt
echo.
echo 这是未签名的单文件程序，部分 Windows 设备首次运行时可能显示 SmartScreen 提示。
pause
endlocal
