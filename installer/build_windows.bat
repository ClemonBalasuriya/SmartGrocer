@echo off
rem Build the SmartGrocer Windows installer.
rem Needs: the project's venv with requirements.txt installed, PyInstaller, and Inno Setup 6
rem (https://jrsoftware.org/isinfo.php). Run from the SmartGrocer folder:  installer\build_windows.bat
setlocal
if not exist venv\Scripts\python.exe (
  echo Create the venv first:  python -m venv venv  ^&^&  venv\Scripts\pip install -r requirements.txt
  exit /b 1
)
venv\Scripts\python -m pip install pyinstaller || exit /b 1
venv\Scripts\python -m pytest -q tests || (echo Tests failed - not building. & exit /b 1)
venv\Scripts\pyinstaller --noconfirm --clean installer\smartgrocer.spec || exit /b 1
set ISCC="%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not exist %ISCC% (
  echo Built dist\SmartGrocer\SmartGrocer.exe. Install Inno Setup 6 to also make the installer.
  exit /b 0
)
%ISCC% installer\smartgrocer.iss || exit /b 1
echo Installer written to installer\Output\
