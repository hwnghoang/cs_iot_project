"""Cabinet IoT gateway (Raspberry Pi 5).

nodes <-> local Mosquitto <-> this program <-> CoreIOT (ThingsBoard gateway API)

- stores every reading in SQLite, and sends what was missed after an outage
- runs k-means anomaly detection, detects and records events
- forwards CoreIOT RPC commands and shared attributes down to the nodes
- serves the local dashboard

    python -m gateway.main --config gateway/config.yaml
"""
import argparse
import csv
import io
import itertools
import json
import logging
import sqlite3
import threading
import time
from collections import defaultdict, deque
from pathlib import Path

import numpy as np
import paho.mqtt.client as mqtt
import yaml
from flask import Flask, Response, jsonify, request, send_file

from ai.features import WINDOW, extract

log = logging.getLogger("gateway")
HERE = Path(__file__).parent
CONFIG_KEYS = ("temp_high", "hum_high")
METHODS = ("setFan", "setMode", "setConfig")
RPC_TIMEOUT_S = 5
BATCH = 50


class Store:
    def __init__(self, path):
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS telemetry(
                id INTEGER PRIMARY KEY, ts INTEGER, node TEXT, data TEXT, sent INTEGER DEFAULT 0);
            CREATE INDEX IF NOT EXISTS unsent ON telemetry(sent, id);
            CREATE TABLE IF NOT EXISTS events(
                id INTEGER PRIMARY KEY, ts INTEGER, node TEXT, kind TEXT, detail TEXT);
        """)

    def run(self, sql, args=()):
        with self.lock, self.db:
            return self.db.execute(sql, args).fetchall()

    def mark_sent(self, ids):
        with self.lock, self.db:
            self.db.executemany("UPDATE telemetry SET sent=1 WHERE id=?", [(i,) for i in ids])


class Detector:
    """Distance from the nearest cluster of normal windows."""

    def __init__(self, path):
        self.model = json.loads(path.read_text()) if path.exists() else None
        if not self.model:
            log.warning("no %s: anomaly detection is off until ai.train has been run", path.name)
        self.buf = defaultdict(lambda: deque(maxlen=WINDOW))

    def reset(self, node):
        self.buf.pop(node, None)

    def score(self, node, t, h):
        """Returns distance / threshold (above 1 is an anomaly), or None if not ready."""
        b = self.buf[node]
        b.append((t, h))
        if not self.model or len(b) < WINDOW:
            return None
        m = self.model
        z = (extract(*zip(*b)) - np.array(m["mean"])) / np.array(m["std"])
        return float(np.sqrt(((np.array(m["centers"]) - z) ** 2).sum(1)).min() / m["threshold"])


class Gateway:
    def __init__(self, cfg):
        self.cfg = cfg
        self.store = Store(cfg["db"])
        self.detector = Detector(Path(cfg.get("kmeans", HERE / "kmeans.json")))
        self.state = {}       # node -> latest values
        self.active = set()   # (node, kind) conditions currently true
        self.streak = defaultdict(int)
        self.pending = {}     # command id -> callback waiting for the node's ack
        self.ids = itertools.count(1)
        self.lock = threading.RLock()

        self.local = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="cabinet-gateway")
        self.local.on_connect = self.on_local_connect
        self.local.on_message = self.safe(self.on_local)
        self.cloud = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        self.cloud.username_pw_set(cfg["coreiot"]["token"])
        self.cloud.on_connect = self.on_cloud_connect
        self.cloud.on_disconnect = lambda _c, _u, _f, reason, _p: log.warning("CoreIOT disconnected: %s", reason)
        self.cloud.on_message = self.safe(self.on_cloud)

    @staticmethod
    def safe(fn):
        def wrapped(_c, _u, msg):
            try:
                fn(msg.topic, msg.payload)
            except Exception:
                log.exception("bad message on %s", msg.topic)
        return wrapped

    def start(self):
        for client, c in ((self.local, self.cfg["local"]), (self.cloud, self.cfg["coreiot"])):
            client.reconnect_delay_set(1, 10)
            client.connect_async(c["host"], c["port"], keepalive=20)
            client.loop_start()
        threading.Thread(target=self.uploader, daemon=True).start()
        threading.Thread(target=self.watchdog, daemon=True).start()

    # ---- nodes -> gateway ----
    def on_local_connect(self, c, _u, _f, reason, _p):
        log.info("local broker: %s", reason)
        c.subscribe([("cabinet/+/telemetry", 0), ("cabinet/+/ack", 1), ("cabinet/+/status", 1)])

    def on_local(self, topic, payload):
        _, node, kind = topic.split("/")
        if kind == "telemetry":
            self.on_telemetry(node, json.loads(payload))
        elif kind == "ack":
            self.on_ack(json.loads(payload))
        elif kind == "status" and payload == b"offline":
            self.node_offline(node)

    def on_telemetry(self, node, d):
        ts = int(time.time() * 1000)
        ok = bool(d.get("sensor_ok"))
        score = None
        if ok:
            score = self.detector.score(node, d["temperature"], d["humidity"])
        else:
            self.detector.reset(node)
        if score is not None:
            d["anomaly_score"] = round(score, 3)
            d["anomaly"] = score > 1
        with self.lock:
            came_online = not self.state.get(node, {}).get("online")
            self.state[node] = {**d, "ts": ts, "online": True}
        if came_online:
            self.event(node, "online", "node online")
            self.cloud_connect_node(node)
        self.store.run("INSERT INTO telemetry(ts,node,data) VALUES(?,?,?)", (ts, node, json.dumps(d)))

        self.condition(node, "sensor_error", not ok, "DHT20 does not answer")
        if not ok:
            return
        t, h, conf = d["temperature"], d["humidity"], d.get("ai_conf", 0)
        self.condition(node, "temp_high", t >= d.get("temp_high", 35), f"temperature {t:.1f} C")
        self.condition(node, "hum_high", h >= d.get("hum_high", 80), f"humidity {h:.1f} %")
        for k in ("heating", "cooling", "humid"):
            self.condition(node, f"ai_{k}", d.get("ai_label") == k and conf >= 0.8,
                           f"on-device AI: {d.get('ai_label')} ({conf:.0%})")
        if score is not None:
            self.condition(node, "anomaly", score > 1, f"gateway AI: score {score:.2f}")

    def condition(self, node, kind, now, detail):
        """Record an event when a condition starts or ends, after 3 readings in a row."""
        key = (node, kind)
        if now == (key in self.active):
            self.streak[key] = 0
            return
        self.streak[key] += 1
        if self.streak[key] < 3:
            return
        self.streak[key] = 0
        with self.lock:
            (self.active.add if now else self.active.discard)(key)
        self.event(node, kind if now else kind + "_cleared", detail)

    def event(self, node, kind, detail):
        log.info("EVENT %s %s: %s", node, kind, detail)
        ts = int(time.time() * 1000)
        self.store.run("INSERT INTO events(ts,node,kind,detail) VALUES(?,?,?,?)", (ts, node, kind, detail))
        self.store.run("INSERT INTO telemetry(ts,node,data) VALUES(?,?,?)",
                       (ts, node, json.dumps({"event": kind, "event_detail": detail})))

    def node_offline(self, node):
        with self.lock:
            if not self.state.get(node, {}).get("online"):
                return
            self.state[node]["online"] = False
        self.detector.reset(node)
        self.event(node, "offline", "node stopped responding")

    def watchdog(self):
        while True:
            time.sleep(1)
            now = time.time() * 1000
            with self.lock:
                late = [n for n, s in self.state.items()
                        if s["online"] and now - s["ts"] > self.cfg["offline_after_s"] * 1000]
                expired = [i for i, p in self.pending.items() if now - p["sent"] > RPC_TIMEOUT_S * 1000]
                dead = [self.pending.pop(i) for i in expired]
            for n in late:
                self.node_offline(n)
            for p in dead:
                p["done"]({"ok": False, "error": "node did not answer"})

    # ---- commands: gateway -> node ----
    def command(self, node, method, params, done=lambda r: None):
        if method not in METHODS:
            return done({"ok": False, "error": "unknown method"})
        if not self.state.get(node, {}).get("online"):
            return done({"ok": False, "error": "node is offline"})
        cid = next(self.ids)
        with self.lock:
            self.pending[cid] = {"sent": time.time() * 1000, "done": done}
        self.local.publish(f"cabinet/{node}/cmd", json.dumps({"id": cid, "method": method, "params": params}), qos=1)
        self.event(node, "command", f"{method} {json.dumps(params)}")

    def on_ack(self, d):
        with self.lock:
            p = self.pending.pop(d.get("id"), None)
        if p:
            d["latency_ms"] = round(time.time() * 1000 - p["sent"], 1)
            p["done"](d)

    # ---- CoreIOT ----
    def on_cloud_connect(self, c, _u, _f, reason, _p):
        log.info("CoreIOT: %s", reason)
        if reason.is_failure:
            return
        c.subscribe([("v1/gateway/rpc", 1), ("v1/gateway/attributes", 1), ("v1/gateway/attributes/response", 1)])
        for node, s in list(self.state.items()):
            if s["online"]:
                self.cloud_connect_node(node)

    def cloud_connect_node(self, node):
        if not self.cloud.is_connected():
            return
        self.cloud.publish("v1/gateway/connect", json.dumps({"device": node, "type": self.cfg["device_type"]}), qos=1)
        # Pull current thresholds so the node matches CoreIOT after a reconnect.
        self.cloud.publish("v1/gateway/attributes/request", json.dumps(
            {"id": next(self.ids), "device": node, "client": False, "keys": list(CONFIG_KEYS)}), qos=1)

    def on_cloud(self, topic, payload):
        d = json.loads(payload)
        node = d["device"]
        if topic == "v1/gateway/rpc":
            rpc = d["data"]

            def reply(result):
                self.cloud.publish("v1/gateway/rpc",
                                   json.dumps({"device": node, "id": rpc["id"], "data": result}), qos=1)
            self.command(node, rpc["method"], rpc.get("params"), reply)
            return
        values = d.get("data") or d.get("values") or {}
        config = {k: values[k] for k in CONFIG_KEYS if isinstance(values.get(k), (int, float))}
        if config:
            self.command(node, "setConfig", config)

    def uploader(self):
        """Send stored rows in order; mark them sent only after the broker confirms."""
        while True:
            time.sleep(0.2)
            try:
                if not self.cloud.is_connected():
                    continue
                rows = self.store.run(
                    "SELECT id,ts,node,data FROM telemetry WHERE sent=0 ORDER BY id LIMIT ?", (BATCH,))
                if not rows:
                    continue
                msg = defaultdict(list)
                for _, ts, node, data in rows:
                    msg[node].append({"ts": ts, "values": json.loads(data)})
                info = self.cloud.publish("v1/gateway/telemetry", json.dumps(msg), qos=1)
                info.wait_for_publish(10)
                if info.is_published():
                    self.store.mark_sent([r[0] for r in rows])
            except Exception:
                log.exception("upload failed, will retry")
                time.sleep(2)


def make_app(gw):
    app = Flask(__name__)

    @app.get("/")
    def index():
        return send_file(HERE.resolve() / "dashboard.html")

    @app.get("/api/state")
    def state():
        unsent = gw.store.run("SELECT COUNT(*) FROM telemetry WHERE sent=0")[0][0]
        with gw.lock:
            return jsonify(nodes=gw.state, active=sorted(map(list, gw.active)),
                           cloud=gw.cloud.is_connected(), unsent=unsent)

    @app.get("/api/history/<node>")
    def history(node):
        rows = gw.store.run("SELECT ts,data FROM telemetry WHERE node=? ORDER BY id DESC LIMIT 400", (node,))
        points = []
        for ts, data in reversed(rows):
            d = json.loads(data)
            if "temperature" in d:
                points.append([ts, d["temperature"], d["humidity"]])
        return jsonify(points)

    @app.get("/api/events")
    def events():
        return jsonify(gw.store.run("SELECT ts,node,kind,detail FROM events ORDER BY id DESC LIMIT 50"))

    @app.get("/api/events.csv")
    def events_csv():
        f = io.StringIO()
        w = csv.writer(f)
        w.writerow(["ts_ms", "node", "event", "detail"])
        w.writerows(gw.store.run("SELECT ts,node,kind,detail FROM events ORDER BY id"))
        return Response(f.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": "attachment; filename=events.csv"})

    @app.post("/api/command")
    def command():
        d = request.get_json()
        done, result = threading.Event(), {}

        def finish(r):
            result.update(r)
            done.set()
        gw.command(d["node"], d["method"], d["params"], finish)
        done.wait(RPC_TIMEOUT_S + 2)
        return jsonify(result or {"ok": False, "error": "timeout"})

    return app


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--config", default=str(HERE / "config.yaml"))
    cfg = yaml.safe_load(Path(p.parse_args().config).read_text())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    gw = Gateway(cfg)
    gw.start()
    log.info("dashboard on http://%s:%s", cfg["ui"]["host"], cfg["ui"]["port"])
    make_app(gw).run(cfg["ui"]["host"], cfg["ui"]["port"], threaded=True)


if __name__ == "__main__":
    main()
