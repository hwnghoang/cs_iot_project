# CoreIOT setup

CoreIOT is based on ThingsBoard; menu names may differ slightly between versions.
After each part works, export the dashboard and RuleChain as JSON into this folder.

## 1. Gateway and node (T08, T15)

1. **Device profiles**: create `cabinet-node`.
2. **Devices**: create `cabinet-gateway` and tick **Is gateway**. Copy its access token into `gateway/config.yaml`.
3. **Devices**: create `cabinet-01` with profile `cabinet-node`. Copy its token into `firmware/include/config.h`.
   The name must equal `NODE_NAME`, so data from the gateway lands on this same device.
4. Start the gateway and node. `cabinet-01` should show live telemetry.
5. On `cabinet-01`, add **shared attributes** `temp_high` = 35 and `hum_high` = 80 (type: double or integer).
   Change one: the node's telemetry should show the new value within seconds.

## 2. Dashboard (T11)

Add alias `node` = single entity, device `cabinet-01`. Widgets:

- Time series: `temperature`, `humidity`
- Cards: `ai_label`, `ai_conf`, `anomaly_score`, `fan`, `mode`, `fw_version`
- Control switch: RPC set method `setFan`, value `true`/`false`; initial state from time series `fan`
- Button: RPC method `setMode`, params `"auto"`
- Update shared attribute: `temp_high`, `hum_high`
- Alarms table

## 3. RuleChain (T12)

1. **Rule chains > + > Import rule chain**: choose `cabinet_alarms.json`, then apply the changes.
2. **Profiles > Device profiles > cabinet-node > edit**: set **Default rule chain** to `Cabinet alarms`.

```
Message type switch
  Post telemetry        -> Save time series -> Danger or safe
  Post attributes       -> Save client attributes
  RPC Request to Device -> RPC to device          (needed by the dashboard controls)

Danger or safe: danger -> Create alarm "Cabinet danger" -Created-> Fan on       -> RPC to device
                safe   -> Clear alarm "Cabinet danger"  -Cleared-> Back to auto -> RPC to device
```

*Danger or safe* returns `danger` when both AIs agree (node: heating or humid at 80% or more, and gateway anomaly)
or a limit is exceeded. It returns `safe` with a margin of 1 °C and 3 %, so the alarm does not flicker:

```js
if (msg.temperature == null || msg.humidity == null) {
  return ['other'];
}
var nodeAi = (msg.ai_label == 'heating' || msg.ai_label == 'humid') && msg.ai_conf >= 0.8;
if ((nodeAi && msg.anomaly == true) || msg.temperature >= msg.temp_high || msg.humidity >= msg.hum_high) {
  return ['danger'];
}
if (msg.temperature < msg.temp_high - 1 && msg.humidity < msg.hum_high - 3 && msg.anomaly != true) {
  return ['safe'];
}
return ['other'];
```

## 4. Notification (T13)

**Notification center > Rules**: trigger **Alarm**, type `Cabinet danger`, on create. Choose a template and
yourself as recipient, by web and email if available. If the notification center is not available to your account,
add a **send email** node after *Create alarm (Created)*.

## 5. OTA (T14)

1. Flash version `1.0.0` by cable.
2. Change `FW_VERSION` to `1.1.0` in `config.h`, plus something visible, such as the web page title. Run `pio run`.
3. **Advanced features > OTA updates**: add a package. Title `cabinet-node`, version `1.1.0`, type Firmware,
   profile `cabinet-node`, checksum SHA-256, file `firmware/.pio/build/yolo_uno/firmware.bin`.
4. **Devices > cabinet-01**: assign the firmware.
5. Within 60 s the serial log shows `DOWNLOADING`, `DOWNLOADED`, `VERIFIED`, `UPDATING`, then a reboot and `UPDATED`.
   `fw_state` on the device shows the same.

The firmware contains the Wi-Fi password and device token, so do not publish the `.bin` file.
