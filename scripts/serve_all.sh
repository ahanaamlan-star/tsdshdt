#!/usr/bin/env bash
# All-in-one live server: MQTT broker + sensor simulator + backend (which spawns the DT worker process) in ONE container.
# Used by deploy/Dockerfile.allinone (Render / Fly / any Docker host). Honest scope: the worker is an OS process, not a separate container.
set -e
export PYTHONPATH=${PYTHONPATH:-/app/backend:/app}
cd /app/backend
python3 -m app.broker --host 127.0.0.1 --port 1883 & BROKER=$!
sleep 2
python3 -m app.simulator --port 9300 --seed 1 --mqtt-host 127.0.0.1 & SIM=$!
export TSD_RUNTIME=process TSD_MQTT_HOST=127.0.0.1 TSD_SIM_HOST=127.0.0.1 TSD_SIM_PORT=9300 TSD_WORKER_PORT=9100
trap 'kill $BROKER $SIM 2>/dev/null' EXIT
exec python3 -m uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}"
