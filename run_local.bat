@echo off
rem Starts the Data Cleaning Agent in LOCAL mode: you can open a file by its path and save back into it.
cd /d "%~dp0"
if exist .venv\Scripts\activate.bat call .venv\Scripts\activate.bat
set DCA_LOCAL=1
python -m streamlit run app.py
pause
