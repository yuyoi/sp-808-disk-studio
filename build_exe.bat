@echo off
rem Build SP808DiskStudio.exe in a clean venv (a big global Python makes a multi-GB exe)
cd /d "%~dp0"
python -m venv .buildenv
.buildenv\Scripts\python -m pip install -q numpy pyinstaller
.buildenv\Scripts\python -m PyInstaller --noconfirm --onefile --windowed --name SP808DiskStudio ^
  --add-data "sp808studio\rdac_modes.json;sp808studio" ^
  --exclude-module matplotlib --exclude-module pandas --exclude-module IPython --exclude-module pytest sp808_disk_studio.py
echo.
echo dist\SP808DiskStudio.exe  (double-click = GUI, or run it with the CLI commands)
