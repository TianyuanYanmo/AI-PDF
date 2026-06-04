@echo off
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0"

set APP_NAME=AIPDFReader
set ENTRY=main.py
set ICON=resources\app.ico

echo ================================================
echo Building AI-PDF Reader
echo ================================================

where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python was not found. Please install Python 3.9+ and check Add Python to PATH.
    pause
    exit /b 1
)

python -m pip install --upgrade pip
if errorlevel 1 goto failed

python -m pip install -r requirements.txt
if errorlevel 1 goto failed

if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
if exist "%APP_NAME%.spec" del /f /q "%APP_NAME%.spec"
if exist "%APP_NAME%.exe" del /f /q "%APP_NAME%.exe"

set ICON_ARG=
if exist "%ICON%" set ICON_ARG=--icon "%ICON%"

python -m PyInstaller --noconfirm --clean --onefile --windowed --name "%APP_NAME%" %ICON_ARG% --collect-all PyQt5 --hidden-import=fitz --hidden-import=docx --hidden-import=ebooklib --hidden-import=bs4 "%ENTRY%"
if errorlevel 1 goto failed

if not exist "dist\%APP_NAME%.exe" (
    echo [ERROR] dist\%APP_NAME%.exe was not generated.
    pause
    exit /b 1
)

copy /y "dist\%APP_NAME%.exe" "%APP_NAME%.exe" >nul

echo.
echo [OK] Build finished.
echo [OK] Main exe: %APP_NAME%.exe
echo.
echo You can double-click the exe in this folder.
pause
exit /b 0

:failed
echo.
echo [ERROR] Build failed. Please check the error messages above.
echo Common fixes:
echo 1. Move the project to an English path such as D:\doc_reader.
echo 2. Run: python -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
echo 3. Then run build.bat again.
pause
exit /b 1
