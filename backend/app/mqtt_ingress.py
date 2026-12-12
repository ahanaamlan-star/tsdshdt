"""MQTT subscriber (paho-mqtt, QoS 1, persistent session) feeding the durable ingress."""
import json, threading, time
import paho.mqtt.client as mqtt


class MqttIngress:
    def __init__(self, system, host="127.0.0.1", port=1883, client_id="tsd-ingress"):
        self.sys, self.host, self.port = system, host, port
        self.c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id, clean_session=False)
        self.c.on_connect = self._on_connect; self.c.on_message = self._on_message
        self.connected = threading.Event(); self.paused = False

    def _on_connect(self, c, u, flags, rc, props=None):
        c.subscribe([("tsd/telemetry/#", 1), ("tsd/rec/#", 1)]); self.connected.set()

    def _on_message(self, c, u, msg):
        try: d = json.loads(msg.payload)
        except Exception: self.sys.counts["rejected_malformed"] += 1; return
        if msg.topic.startswith("tsd/rec/"): self.sys.on_rec(msg.topic.split("/")[-1], d)
        else: self.sys.on_event(d)

    def start(self, wait=10.0):
        self.c.connect_async(self.host, self.port, 30); self.c.loop_start(); self.sys.mqtt = self
        return self.connected.wait(wait)

    def set_paused(self, paused: bool):
        """Partition simulation: disconnect the ingress from the broker (documented mechanism). With a persistent session on the
        broker (Mosquitto: persistence true), QoS1 messages queue while disconnected and are redelivered on reconnect."""
        self.paused = paused
        if paused:
            self.c.disconnect(); self.c.loop_stop()          # paho's network thread ends after a clean disconnect
        else:
            self.connected.clear(); self.c.reconnect(); self.c.loop_start()

    def stop(self):
        self.c.loop_stop(); self.c.disconnect()
