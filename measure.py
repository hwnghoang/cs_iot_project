"""Measurements for the report. Run on the Pi while the gateway is running.

    python measure.py control --count 30   # send fan commands, time each reply
    python measure.py report               # everything recorded in gateway.db

All numbers come from real recordings; a metric with no data is reported as such.
"""
import argparse
import json
import sqlite3
import statistics
import sys
import time
import urllib.request
from pathlib import Path

GAP_S = 30  # a longer silence is an outage (node or gateway off), not packet loss


def line(name, values, unit, digits=1):
    if not values:
        return f"{name:<44} no data"
    return (f"{name:<44} n={len(values):<6} mean={statistics.mean(values):.{digits}f}  "
            f"min={min(values):.{digits}f}  max={max(values):.{digits}f} {unit}")


def is_danger(d):
    """Same rule as the CoreIOT RuleChain."""
    ai = d.get("ai_label") in ("heating", "humid") and d.get("ai_conf", 0) >= 0.8
    return bool((ai and d.get("anomaly")) or d["temperature"] >= d["temp_high"] or d["humidity"] >= d["hum_high"])


def packet_loss(rows):
    """Returns received, lost, outages [(start_ms, seconds)], reboots."""
    received, lost, outages, reboots = len(rows), 0, [], 0
    for (t0, a), (t1, b) in zip(rows, rows[1:]):
        if b["seq"] < a["seq"]:
            reboots += 1
        elif t1 - t0 > GAP_S * 1000:
            outages.append((t0, (t1 - t0) / 1000))
        else:
            lost += max(0, b["seq"] - a["seq"] - 1)
    return received, lost, outages, reboots


def rulechain_delays(rows, commands):
    """First dangerous reading -> 'setFan true' coming back from CoreIOT, in ms."""
    starts = [t for i, (t, d) in enumerate(rows) if is_danger(d) and (i == 0 or not is_danger(rows[i - 1][1]))]
    out = []
    for s in starts:
        reply = next((c for c in commands if 0 <= c - s <= 10000), None)
        if reply is not None:
            out.append(reply - s)
    return out


def ota_downtimes(rows):
    """Last packet of the old version -> first packet of the new version."""
    return [(a["fw_version"], b["fw_version"], (t1 - t0) / 1000)
            for (t0, a), (t1, b) in zip(rows, rows[1:]) if a.get("fw_version") != b.get("fw_version")]


def report(a):
    db = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    since = (time.time() - a.hours * 3600) * 1000
    rows = [(t, json.loads(d)) for t, d in db.execute(
        "SELECT ts,data FROM telemetry WHERE node=? AND ts>=? ORDER BY id", (a.node, since))]
    rows = [(t, d) for t, d in rows if "seq" in d]
    good = [(t, d) for t, d in rows if d.get("sensor_ok")]
    commands = [t for (t,) in db.execute(
        "SELECT ts FROM events WHERE node=? AND ts>=? AND kind='command' AND detail='setFan true' ORDER BY id",
        (a.node, since))]
    unsent = db.execute("SELECT COUNT(*) FROM telemetry WHERE sent=0").fetchone()[0]
    if not rows:
        raise SystemExit(f"no data for {a.node} in the last {a.hours} h")

    def clock(ms):
        return time.strftime("%d/%m %H:%M:%S", time.localtime(ms / 1000))

    received, lost, outages, reboots = packet_loss(rows)
    print(f"Period: {clock(rows[0][0])} - {clock(rows[-1][0])}")
    print(line("AI inference time on node", [d["infer_us"] for _, d in good if d.get("infer_us")], "us", 0))
    print(line("Wi-Fi signal", [d["rssi"] for _, d in rows if "rssi" in d], "dBm", 0))
    print(f"{'Node -> gateway packet loss':<44} {lost} of {received + lost} = {100 * lost / (received + lost):.3f} %")
    print(f"{'Sensor read errors':<44} {len(rows) - len(good)} of {len(rows)}")
    print(line("Danger reading -> CoreIOT -> fan command", rulechain_delays(good, commands), "ms", 0))
    print(f"{'Node reboots':<44} {reboots}")
    print(f"{'Readings not yet on CoreIOT':<44} {unsent}")
    for t, s in outages:
        print(f"  silence from {clock(t)} for {s:.0f} s (node or gateway was off)")
    for old, new, s in ota_downtimes(rows):
        print(f"  firmware {old} -> {new}: {s:.1f} s without data")


def control(a):
    def send(method, params):
        body = json.dumps({"node": a.node, "method": method, "params": params}).encode()
        req = urllib.request.Request(a.url + "/api/command", body, {"Content-Type": "application/json"})
        return json.load(urllib.request.urlopen(req, timeout=10))

    try:
        urllib.request.urlopen(a.url + "/", timeout=5).close()
    except OSError:
        sys.exit(f"Cannot reach the gateway at {a.url}. Run this on the Raspberry Pi, "
                 "or pass --url http://<pi-ip>:8080, and check that the gateway service is running.")
    times, failed = [], 0
    try:
        for i in range(a.count):
            r = send("setFan", i % 2 == 0)
            if r.get("ok"):
                times.append(r["latency_ms"])
            else:
                failed += 1
                print("failed:", r.get("error"))
            time.sleep(1)
    finally:
        send("setMode", "auto")
    print(line("Gateway -> node -> gateway command time", times, "ms"))
    print(f"{'Failed commands':<44} {failed} of {a.count}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--node", default="cabinet-01")
    s = p.add_subparsers(dest="cmd", required=True)
    r = s.add_parser("report")
    r.add_argument("--db", default=str(Path(__file__).parent / "gateway.db"))
    r.add_argument("--hours", type=float, default=24)
    r.set_defaults(run=report)
    c = s.add_parser("control")
    c.add_argument("--url", default="http://localhost:8080")
    c.add_argument("--count", type=int, default=30)
    c.set_defaults(run=control)
    a = p.parse_args()
    a.run(a)


if __name__ == "__main__":
    main()
