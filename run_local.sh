#!/bin/sh
# Starts the Data Cleaning Agent in LOCAL mode: you can open a file by its path and save back into it.
cd "$(dirname "$0")"
[ -f .venv/bin/activate ] && . .venv/bin/activate
DCA_LOCAL=1 python -m streamlit run app.py
