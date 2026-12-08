@echo off
rem Сборка CatNesting.exe (Windows 10/11, 64-bit). Запускать из папки проекта.
python -m venv .venv
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt
python -m pytest -q tests || goto :error
python tools\make_samples.py
pyinstaller --noconfirm --windowed --name CatNesting --icon assets\CatNesting.ico main.py
echo.
echo Готово: dist\CatNesting\CatNesting.exe
goto :eof
:error
echo Тесты не прошли, сборка остановлена.
exit /b 1
