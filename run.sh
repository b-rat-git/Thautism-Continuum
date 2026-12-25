#!/bin/sh
# Sets up what is missing, then starts the bot.
set -e
cd "$(dirname "$0")"
python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' || { echo "Install Python 3.10 or newer from python.org."; exit 1; }
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q -r requirements.txt
if [ ! -f .env ]; then
  cp .env.example .env
  echo "Created .env. Add your bot token to it, then run ./run.sh again."
  exit 0
fi
exec .venv/bin/python -m thautism
