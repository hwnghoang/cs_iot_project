"""Record one labelled session from the real node, via the local MQTT broker.

    python -m ai.collect heating --minutes 4 --host 192.168.1.50
    python -m ai.collect humid --minutes 2 --wait   # starts recording when you press Enter
"""
import argparse
import csv
import json
import time
from pathlib import Path

import paho.mqtt.client as mqtt

from ai.features import LABELS

DATA = Path(__file__).parent / "data"


def main():
    p = argparse.ArgumentParser()
    p.add_argument("label", choices=LABELS)
    p.add_argument("--minutes", type=float, default=4)
    p.add_argument("--host", default="localhost")
    p.add_argument("--node", default="cabinet-01")
    p.add_argument("--wait", action="store_true", help="show live readings, start recording on Enter")
    a = p.parse_args()

    DATA.mkdir(exist_ok=True)
    session = f"{a.label}_{time.strftime('%Y%m%d_%H%M%S')}"
    path = DATA / f"{session}.csv"
    count = 0
    f = w = None  # opened only when recording starts

    def on_connect(c, *_):
        c.subscribe(f"cabinet/{a.node}/telemetry")

    def on_message(_c, _u, m):
        nonlocal count
        d = json.loads(m.payload)
        if not d.get("sensor_ok"):
            print("sensor error, sample skipped")
            return
        if w is None:
            print(f"      {d['temperature']:.2f} C  {d['humidity']:.2f} %  (not recorded)")
            return
        w.writerow([f"{time.time():.3f}", session, a.label, d["temperature"], d["humidity"]])
        f.flush()
        count += 1
        print(f"{count:4d}  {d['temperature']:.2f} C  {d['humidity']:.2f} %")

    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    c.on_connect, c.on_message = on_connect, on_message
    c.connect(a.host)
    c.loop_start()
    try:
        if a.wait:
            input("Live readings are shown but not recorded. Press Enter to start recording...\n")
        f = path.open("w", newline="")
        writer = csv.writer(f)
        writer.writerow(["ts", "session", "label", "temperature", "humidity"])
        w = writer  # only now, so on_message cannot write a row before the header
        print(f"Recording {a.label} for {a.minutes} min (Ctrl+C stops early)")
        time.sleep(a.minutes * 60)
    except KeyboardInterrupt:
        pass
    c.loop_stop()
    if f is None:
        print("Nothing recorded.")
        return
    f.close()
    print(f"{count} samples -> {path}")


if __name__ == "__main__":
    main()
