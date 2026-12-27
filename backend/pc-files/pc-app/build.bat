@echo off
rem Makes dist\DanaPC.exe. Needs Python 3.11 or newer from python.org (only on the PC that builds it).
cd /d "%~dp0"
py -m pip install --upgrade pyinstaller || exit /b 1
py -m PyInstaller --onefile --windowed --noconfirm --name DanaPC dana_pc.py || exit /b 1
echo.
echo Ready: %~dp0dist\DanaPC.exe
pause
