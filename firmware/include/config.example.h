// Copy to config.h and fill in. config.h is git-ignored: never commit it.
#pragma once
#define WIFI_SSID "your-wifi"
#define WIFI_PASS "your-password"

// Local broker = Raspberry Pi 5
#define GATEWAY_HOST "192.168.1.50"
#define GATEWAY_PORT 1883
#define NODE_NAME "cabinet-01"

// Used only for OTA. Token of the CoreIOT device named NODE_NAME.
#define COREIOT_URL "http://app.coreiot.io"
#define COREIOT_TOKEN "device-access-token"

// The firmware title/version must match the OTA package on CoreIOT.
#define FW_TITLE "cabinet-node"
#define FW_VERSION "1.0.0"

// CHECK these against your board's silkscreen / pinout.
#define PIN_SDA 11
#define PIN_SCL 12
#define PIN_FAN 48        // on-board LED stands in for the fan; or a relay pin
#define FAN_ACTIVE_HIGH 1
