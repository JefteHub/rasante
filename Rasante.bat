@echo off
chcp 65001 > nul
cd /d "%~dp0"
if exist ".venv311\pronto" goto abrir
echo Preparando o Rasante. Só acontece na primeira vez.
py -3.11 -m venv .venv311
if errorlevel 1 (
    echo Falta o Python 3.11. Instale de python.org e abra este arquivo de novo.
    pause
    exit /b 1
)
".venv311\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
    echo A instalação falhou. Confira a internet e abra este arquivo de novo.
    pause
    exit /b 1
)
echo ok> ".venv311\pronto"
:abrir
start "" ".venv311\Scripts\pythonw.exe" -m rasante --solto
