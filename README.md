# Cabinet environment monitoring with TinyML and an IoT gateway

Detects overheating and moisture in an equipment cabinet, switches a fan, and raises alerts.

```
YoloUNO (ESP32-S3) + DHT20          Raspberry Pi 5                     CoreIOT
 neural network on the device  MQTT  Mosquitto + gateway (Python)  MQTT  dashboard, RuleChain,
 fan output, local web page  <-----> SQLite, k-means, dashboard  <-----> alarms, shared attributes
          ^------------------------- firmware over HTTP (OTA) -------------------'
```

| Folder | Content |
|---|---|
| `firmware/` | PlatformIO project for the YoloUNO |
| `gateway/` | Gateway service and local dashboard |
| `ai/` | Data collection, training, model export, parity check |
| `coreiot/` | CoreIOT setup, RuleChain and OTA instructions |
| `tests.py` | Software tests with a simulated node and broker |

## 1. Raspberry Pi

```bash
sudo apt update && sudo apt install -y mosquitto g++ git python3-venv
printf 'listener 1883\nallow_anonymous true\n' | sudo tee /etc/mosquitto/conf.d/lan.conf
sudo systemctl restart mosquitto

git clone https://github.com/hwnghoang/cs_iot_project.git && cd cs_iot_project
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python -m pytest tests.py -q

cp gateway/config.example.yaml gateway/config.yaml   # then set the CoreIOT gateway token
python -m gateway.main
```

Dashboard: `http://<pi-address>:8080`. The broker and dashboard have no login, so use them only on a trusted network.

## 2. Firmware

Set up CoreIOT first ([coreiot/README.md](coreiot/README.md)): the node needs its device token for OTA.

```bash
cp firmware/include/config.example.h firmware/include/config.h   # Wi-Fi, Pi address, token, pins
cd firmware
pio run -t upload
pio device monitor
```

Check the pins in `config.h` against your board. Until a model is trained, the node reports `untrained`
and controls the fan by threshold only. The node's own web page is at the address printed on the serial port.

## 3. Collect data and train

Run on the Pi while the gateway and node are running. Record at least 5 sessions of each class.
Let the sensor recover between sessions, and vary distance and starting conditions.

```bash
python -m ai.collect normal  --minutes 4
python -m ai.collect heating --minutes 3   # warm air, at a safe distance
python -m ai.collect cooling --minutes 3   # air conditioner or wrapped ice pack
python -m ai.collect humid   --minutes 3   # steam nearby; never wet the sensor

python -m ai.train          # writes model.h, kmeans.json, ai/results/
python -m ai.check_parity   # C++ and Python must agree
```

Then rebuild the firmware and restart the gateway. Results are in `ai/results/`. Test sessions are never used for training.

## MQTT messages (local broker)

| Topic | Direction | Example |
|---|---|---|
| `cabinet/<node>/telemetry` | node to gateway | `{"temperature":29.1,"humidity":61,"ai_label":"normal","fan":false}` |
| `cabinet/<node>/cmd` | gateway to node | `{"id":1,"method":"setFan","params":true}` |
| `cabinet/<node>/ack` | node to gateway | `{"id":1,"ok":true,"fan":true,"mode":"manual"}` |
| `cabinet/<node>/status` | node to gateway | `online` / `offline` (retained) |

Methods: `setFan` (true/false), `setMode` (`"auto"`/`"manual"`), `setConfig` (`{"temp_high":35,"hum_high":80}`).

## Reference

The combination of a small neural network and k-means anomaly detection follows
S. Arciniegas et al., "IoT device for detecting abnormal vibrations in motors using TinyML,"
*Discover Internet of Things*, 5:41, 2025, https://doi.org/10.1007/s43926-025-00142-4.
This project applies it to temperature and humidity. No code or data from the paper is used.
