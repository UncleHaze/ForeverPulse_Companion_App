@echo off
cd /d "%~dp0"
python -m pip install -r requirements.txt pyinstaller
if not exist "..\..\Media\icon.tga" (
  echo Media\icon.tga is missing. Run this from Companion\app inside the addon folder.
  exit /b 1
)
python -c "from PIL import Image; im=Image.open(r'..\..\Media\icon.tga').convert('RGBA'); im.save('foreverpulse.ico', sizes=[(16,16),(32,32),(48,48),(64,64),(128,128),(256,256)]); im.resize((64,64), Image.Resampling.LANCZOS).save('foreverpulse.png')"
if errorlevel 1 exit /b 1
pyinstaller --noconfirm ForeverPulseSync.spec
if errorlevel 1 exit /b 1
echo.
echo Built dist\ForeverPulseSync.exe
