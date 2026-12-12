#!/usr/bin/env bash
# Local (no-Docker) demo: amqtt broker + simulator + worker process + backend + built dashboard on http://localhost:8000
set -e; cd "$(dirname "$0")/.."
export PYTHONPATH=$PWD/backend:$PWD TSD_STATIC=$PWD/frontend/dist TSD_RUNTIME=${TSD_RUNTIME:-process}
python3 -m pip install -q --break-system-packages -r backend/requirements-dev.txt 2>/dev/null || python3 -m pip install -q -r backend/requirements-dev.txt
[ -d frontend/dist ] || (cd frontend && npm install --no-audit --no-fund && npm run build)
cd backend && exec python3 -m uvicorn app.main:app --host 127.0.0.1 --port 8000
