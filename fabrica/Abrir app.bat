@echo off
title Fabrica de Videos
cd /d "%~dp0"
echo.
echo   Abrindo a Fabrica de Videos no navegador...
echo   Deixe esta janela aberta enquanto usa o aplicativo.
echo   (Para fechar o aplicativo, feche esta janela.)
echo.
set PYTHONUTF8=1
if not exist ".venv\Scripts\python.exe" (
  echo   ERRO: ambiente Python nao encontrado. Rode o instalar.ps1 na pasta principal do projeto.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m streamlit run "src\kids_story_factory\app\streamlit_app.py"
if errorlevel 1 pause
