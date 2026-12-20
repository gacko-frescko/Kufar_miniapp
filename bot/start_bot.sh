#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
if [ ! -f .env ]; then cp .env.example .env; echo 'Заполни bot/.env и запусти скрипт повторно.'; exit 1; fi
set -a
. ./.env
set +a
exec python -u kuf_bot.py
