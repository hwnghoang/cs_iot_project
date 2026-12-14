"""Software tests with a fake node and a fake CoreIOT broker. Synthetic data only:
nothing here is a measurement, so do not quote these numbers in the report.

    python -m pytest tests.py -q
"""
import asyncio
import json
import random
import socket
import threading
import time

import paho.mqtt.client as mqtt
import pytest
from amqtt.broker import Broker

from ai import train
from ai.check_parity import predict, read_header
from gateway.main import Gateway, make_app
from measure import ota_downtimes, packet_loss, rulechain_delays


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class LocalBroker:
    def __init__(self, port):
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()
        self.port = port

    def call(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(15)

    def start(self):
        async def go():
            self.broker = Broker({
                "listeners": {"default": {"type": "tcp", "bind": f"127.0.0.1:{self.port}"}},
                "plugins": {"amqtt.plugins.authentication.AnonymousAuthPlugin": {"allow_anonymous": True}}})
            await self.broker.start()
        self.call(go())
        return self

    def stop(self):
        self.call(self.broker.shutdown())


def client(port, topics, on_msg):
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    c.on_connect = lambda c, *_: c.subscribe([(t, 1) for t in topics])
    c.on_message = on_msg
    c.reconnect_delay_set(1, 1)
    c.connect("127.0.0.1", port)
    c.loop_start()
    return c


def until(f, t=20):
    end = time.time() + t
    while time.time() < end:
        if f():
            return True
        time.sleep(0.05)
    return False


@pytest.fixture
def rig(tmp_path):
    lp, cp = free_port(), free_port()
    lb, cb = LocalBroker(lp).start(), LocalBroker(cp).start()
    up, replies, cmds = [], [], []

    def cloud_msg(_c, _u, m):
        (up if m.topic.endswith("telemetry") else replies).append(json.loads(m.payload))
    cloud = client(cp, ["v1/gateway/telemetry", "v1/gateway/rpc"], cloud_msg)

    def node_msg(c, _u, m):
        d = json.loads(m.payload)
        cmds.append(d)
        c.publish("cabinet/n1/ack", json.dumps({"id": d["id"], "ok": True, "fan": True}))
    node = client(lp, ["cabinet/n1/cmd"], node_msg)

    gw = Gateway({"coreiot": {"host": "127.0.0.1", "port": cp, "token": "x"},
                  "local": {"host": "127.0.0.1", "port": lp}, "device_type": "t",
                  "db": str(tmp_path / "g.db"), "offline_after_s": 3, "kmeans": str(tmp_path / "none")})
    gw.start()
    assert until(lambda: gw.local.is_connected() and gw.cloud.is_connected() and node.is_connected())
    time.sleep(0.5)

    def send(**kw):
        node.publish("cabinet/n1/telemetry",
                     json.dumps({"sensor_ok": True, "temperature": 25.0, "humidity": 50.0, **kw}))
    yield dict(gw=gw, cb=cb, cloud=cloud, send=send, up=up, replies=replies, cmds=cmds,
               app=make_app(gw).test_client())
    for c in (gw.local, gw.cloud, cloud, node):
        c.disconnect()
        c.loop_stop()
    lb.stop()
    cb.stop()


def values(up):
    return [p["values"] for m in up for p in m.get("n1", [])]


def test_up_rpc_attributes_events_offline(rig):
    rig["send"]()
    assert until(lambda: any(v.get("temperature") == 25 for v in values(rig["up"])))

    def rpc(i, method, params=None):
        rig["cloud"].publish("v1/gateway/rpc", json.dumps(
            {"device": "n1", "data": {"id": i, "method": method, "params": params}}))

    def reply(i):
        return next((r["data"] for r in rig["replies"] if r.get("id") == i), None)

    rpc(7, "setFan", True)
    assert until(lambda: reply(7)) and reply(7)["ok"]
    assert rig["cmds"][-1]["method"] == "setFan"

    rig["cloud"].publish("v1/gateway/attributes", json.dumps({"device": "n1", "data": {"temp_high": 30}}))
    assert until(lambda: rig["cmds"][-1]["params"] == {"temp_high": 30})

    rpc(8, "reboot")
    assert until(lambda: reply(8)) and reply(8)["ok"] is False

    def kinds():
        return [e[2] for e in rig["app"].get("/api/events").json]

    for _ in range(4):
        rig["send"](temperature=40.0)
    assert until(lambda: "temp_high" in kinds())
    assert kinds().count("temp_high") == 1
    assert until(lambda: "offline" in kinds(), 10)
    r = rig["app"].post("/api/command", json={"node": "n1", "method": "setFan", "params": True}).json
    assert r == {"ok": False, "error": "node is offline"}
    assert rig["app"].get("/").status_code == 200
    assert b"temp_high" in rig["app"].get("/api/events.csv").data


def test_outage_backfill(rig):
    def unsent():
        return rig["app"].get("/api/state").json["unsent"]

    rig["send"](seq=1)
    assert until(lambda: any(v.get("seq") == 1 for v in values(rig["up"])) and unsent() == 0)
    rig["cb"].stop()
    assert until(lambda: not rig["gw"].cloud.is_connected())
    for i in range(2, 12):
        rig["send"](seq=i)
        time.sleep(0.05)
    assert until(lambda: unsent() >= 10)
    rig["cb"].start()
    assert until(lambda: unsent() == 0, 40)


def test_training_pipeline(tmp_path):
    random.seed(0)
    data = tmp_path / "data"
    data.mkdir()
    slope = {"normal": (0, 0), "heating": (.15, -.2), "cooling": (-.12, .05), "humid": (.02, .8)}
    for label, (dt, dh) in slope.items():
        for s in range(4):
            t, h = random.uniform(26, 30), random.uniform(50, 60)
            rows = ["ts,session,label,temperature,humidity"]
            for i in range(60):
                rows.append(f"{i * 2},{label}{s},{label},"
                            f"{t + dt * i + random.gauss(0, .03)},{h + dh * i + random.gauss(0, .1)}")
            (data / f"{label}{s}.csv").write_text("\n".join(rows))
    res = train.main(["--data", str(data), "--out", str(tmp_path)])
    assert not set(res["sessions_train"]) & set(res["sessions_test"])
    assert res["nn_accuracy_test_int8"] > 0.9

    # the generated header must parse and classify a clear case correctly
    model = read_header(tmp_path / "firmware/include/model.h")
    k, _ = predict(model, [28 + .15 * i for i in range(10)], [55 - .2 * i for i in range(10)])
    assert k == 1


def test_measure_calculations():
    def row(t, seq, temp=30.0, fw="1"):
        return t * 1000, {"seq": seq, "temperature": temp, "humidity": 50, "temp_high": 35, "hum_high": 80, "fw_version": fw}

    rows = [row(0, 1), row(2, 2), row(6, 4), row(100, 50), row(102, 51, 36), row(104, 52, 36),
            row(106, 53), row(120, 1, fw="2"), row(122, 2, fw="2")]
    assert packet_loss(rows) == (9, 1, [(6000, 94.0)], 1)
    assert rulechain_delays(rows, [1000, 102400, 104100]) == [400]
    assert ota_downtimes(rows) == [("1", "2", 14.0)]
