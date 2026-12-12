"""Local MQTT broker fallback (amqtt) used ONLY when Eclipse Mosquitto is not installed (e.g. CI / this build sandbox).
The Docker Compose deployment uses Mosquitto (deploy/mosquitto/mosquitto.conf)."""
import argparse, asyncio, logging
from amqtt.broker import Broker


async def main(host, port):
    cfg = {"listeners": {"default": {"type": "tcp", "bind": f"{host}:{port}"}}, "sys_interval": 0,
           "auth": {"allow-anonymous": True, "plugins": ["auth_anonymous"]}, "topic-check": {"enabled": False}}
    b = Broker(cfg); await b.start()
    while True: await asyncio.sleep(3600)

if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    ap = argparse.ArgumentParser(); ap.add_argument("--host", default="127.0.0.1"); ap.add_argument("--port", type=int, default=1883)
    a = ap.parse_args(); asyncio.run(main(a.host, a.port))
