# Hướng dẫn chạy toàn bộ hệ thống

Hệ thống gồm 3 phần, nối với nhau qua Wi-Fi:

```
YoloUNO + DHT20  <-- Wi-Fi / MQTT -->  Raspberry Pi 5 (gateway)  <-- Internet / MQTT -->  CoreIOT
```

Dây USB giữa YoloUNO và Pi chỉ dùng để **nạp code và xem log**. Khi chạy thật, hai thiết bị nói chuyện qua Wi-Fi.

**Cần chuẩn bị**

- Raspberry Pi 5, nguồn USB-C (nên dùng loại 5V/5A chính hãng), thẻ microSD từ 16 GB, đầu đọc thẻ
- YoloUNO, DHT20, cáp USB **có truyền dữ liệu** (không phải cáp chỉ sạc)
- Một mạng Wi-Fi **2.4 GHz** có mật khẩu thường. ESP32-S3 không bắt được 5 GHz, và code hiện tại không hỗ trợ
  Wi-Fi trường loại đăng nhập bằng tài khoản. Cách dễ nhất là phát hotspot từ điện thoại
  (iPhone: bật *Maximize Compatibility*; Android: chọn băng tần 2.4 GHz).
- Laptop, Pi và YoloUNO phải ở **cùng một mạng**.

---

## Bước 1. Kết nối Raspberry Pi 5

### 1.1. Cài hệ điều hành lên thẻ nhớ

1. Trên laptop, tải **Raspberry Pi Imager** tại https://www.raspberrypi.com/software/
2. Cắm thẻ microSD. **Thẻ sẽ bị xoá sạch**, hãy kiểm tra đúng ổ trước khi ghi.
3. Trong Imager, chọn: thiết bị **Raspberry Pi 5**, hệ điều hành **Raspberry Pi OS (64-bit)**, rồi chọn thẻ nhớ.
4. Ở phần tuỳ chỉnh (Customisation / Edit settings), điền:
   - Hostname: `cabinet-pi`
   - Username: `iot`, và mật khẩu tự đặt
   - Wi-Fi: đúng tên và mật khẩu mạng sẽ dùng; quốc gia `VN`
   - Services: bật **SSH**, chọn đăng nhập bằng mật khẩu
5. Ghi thẻ, gắn vào Pi, cắm nguồn, chờ khoảng 2 phút.

### 1.2. Đăng nhập từ laptop

Mở PowerShell trên laptop:

```powershell
ssh iot@cabinet-pi.local
```

Lần đầu gõ `yes`, sau đó nhập mật khẩu (không hiện ký tự khi gõ là bình thường).

**Nếu không tìm thấy `cabinet-pi.local`:** xem IP của Pi trong danh sách thiết bị của hotspot/router, rồi dùng
`ssh iot@<IP>`. Nếu vẫn không được, cắm màn hình (cổng **micro-HDMI**) và bàn phím vào Pi để thao tác trực tiếp.

### 1.3. Ghi lại IP của Pi

```bash
hostname -I
```

Lấy địa chỉ đầu tiên, ví dụ `192.168.1.50`. Các bước sau gọi là `<IP_PI>`. IP có thể đổi khi đổi mạng.

---

## Bước 2. Đưa code lên Pi

Chọn **một** trong hai cách.

**Cách A: qua GitHub (nên dùng).** Code phải được commit và push từ laptop trước, nếu không Pi sẽ clone về repo rỗng.

```bash
# trên Pi
sudo apt update && sudo apt install -y git
git clone https://github.com/hwnghoang/cs_iot_project.git
```

**Cách B: chép trực tiếp.** Chạy trong PowerShell, tại thư mục dự án trên laptop:

```powershell
ssh iot@cabinet-pi.local "mkdir -p cs_iot_project"
scp -r README.md requirements.txt tests.py ai gateway firmware coreiot iot@cabinet-pi.local:cs_iot_project/
```

---

## Bước 3. Cài phần mềm trên Pi

Tất cả lệnh từ đây chạy **trên Pi** (trong cửa sổ SSH), trừ khi có ghi chú khác.

```bash
sudo apt update
sudo apt install -y mosquitto mosquitto-clients g++ python3-venv

# cho phép YoloUNO kết nối tới broker MQTT
printf 'listener 1883\nallow_anonymous true\n' | sudo tee /etc/mosquitto/conf.d/lan.conf
sudo systemctl restart mosquitto
systemctl is-active mosquitto        # phải in ra: active

# môi trường Python cho gateway và AI
cd ~/cs_iot_project
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python -m pytest tests.py -q         # phải in ra: 3 passed

# PlatformIO, để riêng tránh xung đột thư viện
python3 -m venv ~/pio-venv
~/pio-venv/bin/pip install platformio
sudo usermod -aG dialout $USER       # quyền dùng cổng USB
```

Gõ `exit` rồi SSH lại để quyền USB có hiệu lực.

> Broker không có mật khẩu, nên chỉ dùng trong mạng riêng hoặc hotspot của nhóm.

---

## Bước 4. Tạo thiết bị trên CoreIOT

Đăng nhập https://app.coreiot.io rồi làm mục 1 trong [coreiot/README.md](../coreiot/README.md). Tóm tắt:

1. Tạo device profile `cabinet-node`.
2. Tạo device `cabinet-gateway`, tick **Is gateway**, copy token. Đây là **token gateway**.
3. Tạo device `cabinet-01`, profile `cabinet-node`, copy token. Đây là **token node**.
4. Ở `cabinet-01`, thêm shared attributes: `temp_high` = 35, `hum_high` = 80.

Đừng nhầm hai token: token gateway dùng cho Pi, token node dùng cho YoloUNO.

---

## Bước 5. Chạy gateway

```bash
cd ~/cs_iot_project && . .venv/bin/activate
cp gateway/config.example.yaml gateway/config.yaml
nano gateway/config.yaml             # thay GATEWAY_ACCESS_TOKEN bằng token gateway
python -m gateway.main
```

(Trong nano: `Ctrl+O`, `Enter` để lưu; `Ctrl+X` để thoát.)

Log đúng sẽ có `local broker: Success` và `CoreIOT: Success`. Dòng cảnh báo thiếu `kmeans.json` là bình thường khi
chưa train.

Mở trên laptop: `http://<IP_PI>:8080`. **Giữ cửa sổ này chạy**; các bước sau mở thêm cửa sổ SSH mới.

---

## Bước 6. Nạp code cho YoloUNO

### 6.1. Nối DHT20

| DHT20 | YoloUNO |
|---|---|
| VDD | 3.3V |
| SDA | SDA (trong code đang là GPIO 11) |
| GND | GND |
| SCL | SCL (trong code đang là GPIO 12) |

**Kiểm tra số chân trên mạch hoặc tài liệu YoloUNO.** Nếu khác, sửa `PIN_SDA`, `PIN_SCL`, `PIN_FAN` ở bước dưới.
Rút USB trước khi nối dây.

### 6.2. Cấu hình

```bash
cd ~/cs_iot_project/firmware
cp include/config.example.h include/config.h
nano include/config.h
```

| Dòng | Điền gì |
|---|---|
| `WIFI_SSID`, `WIFI_PASS` | Wi-Fi 2.4 GHz |
| `GATEWAY_HOST` | `<IP_PI>` |
| `COREIOT_TOKEN` | token **node** |

### 6.3. Nạp

Cắm YoloUNO vào cổng USB của Pi:

```bash
ls /dev/ttyACM* /dev/ttyUSB*              # phải thấy một cổng, thường là /dev/ttyACM0
~/pio-venv/bin/pio run -t upload          # lần đầu tải công cụ, khá lâu
~/pio-venv/bin/pio device monitor         # Ctrl+C để thoát
```

Nếu không nạp được: giữ nút **BOOT**, bấm rồi thả **RESET**, thả BOOT, và nạp lại.

Log đúng sẽ có `[wifi] http://...`, `[mqtt] connected`, và mỗi 2 giây một dòng JSON có `"sensor_ok":true`.

### 6.4. Kiểm tra

- Dashboard trên Pi (`http://<IP_PI>:8080`) hiện `cabinet-01 online`
- Trang web trên YoloUNO: mở địa chỉ ở dòng `[wifi]`
- CoreIOT: device `cabinet-01`, tab *Latest telemetry* có dữ liệu mới
- Bấm **Fan on** trên dashboard: LED trên mạch sáng. Sau đó bấm **Auto** để trả về chế độ tự động.

Khi chưa train, trạng thái AI hiện `untrained` là đúng.

---

## Bước 7. Thu dữ liệu và train AI

Gateway và YoloUNO phải đang chạy. Mở cửa sổ SSH mới:

```bash
cd ~/cs_iot_project && . .venv/bin/activate
python -m ai.collect normal  --minutes 4     # để yên, điều kiện bình thường
python -m ai.collect heating --minutes 3     # thổi khí ấm từ khoảng cách an toàn
python -m ai.collect cooling --minutes 3     # máy lạnh, hoặc túi đá bọc khăn đặt gần
python -m ai.collect humid   --minutes 3     # hơi ẩm ở gần, không để nước dính cảm biến
```

- Mỗi loại ghi **ít nhất 5 lần**. Tổng cộng khoảng 1,5–2 giờ.
- Bắt đầu tác động (nóng/lạnh/ẩm) **trước**, rồi mới chạy lệnh. Giữa các lần, chờ cảm biến trở về bình thường.
- Mỗi lần đổi khoảng cách hoặc vị trí một chút để dữ liệu đa dạng.
- Ghi sai thì xoá file CSV tương ứng trong `ai/data/`.

Train:

```bash
python -m ai.train
python -m ai.check_parity                    # phải in ra: 500/500 windows match
```

Kết quả nằm trong `ai/results/` (độ chính xác và ma trận nhầm lẫn, dùng cho báo cáo).

Đưa model vào hệ thống:

1. Cửa sổ gateway: `Ctrl+C`, rồi chạy lại `python -m gateway.main`.
2. Nạp lại YoloUNO: `cd ~/cs_iot_project/firmware && ~/pio-venv/bin/pio run -t upload`

Sau khoảng 20 giây, dashboard hiện `normal`, `heating`... và có điểm *Gateway AI score*.

---

## Bước 8. Dashboard, RuleChain, cảnh báo, OTA trên CoreIOT

Làm theo mục 2 đến 5 trong [coreiot/README.md](../coreiot/README.md).

Với OTA, sau khi đổi `FW_VERSION` thành `1.1.0` và chạy `~/pio-venv/bin/pio run`, chép file về laptop để tải lên CoreIOT:

```powershell
scp iot@cabinet-pi.local:cs_iot_project/firmware/.pio/build/yolo_uno/firmware.bin .
```

Không đăng file `.bin` công khai vì bên trong có mật khẩu Wi-Fi và token.

---

## Chạy lại những lần sau

1. Bật Wi-Fi/hotspot, cắm nguồn Pi, chờ khoảng 1 phút (Mosquitto tự chạy).
2. SSH vào Pi, rồi:
   ```bash
   cd ~/cs_iot_project && . .venv/bin/activate && python -m gateway.main
   ```
3. Cắm nguồn YoloUNO.
4. Nếu IP của Pi đã đổi, sửa `GATEWAY_HOST` trong `config.h` và nạp lại.

Tắt Pi đúng cách: `sudo shutdown -h now`, chờ đèn báo dừng rồi mới rút nguồn.

---

## Lỗi thường gặp

| Hiện tượng | Cách xử lý |
|---|---|
| Không SSH được | Kiểm tra cùng mạng, dùng IP thay cho `.local`; sai Wi-Fi thì ghi lại thẻ |
| YoloUNO không có dòng `[wifi]` | Wi-Fi phải là 2.4 GHz; kiểm tra tên và mật khẩu |
| `[mqtt] failed` | Sai `GATEWAY_HOST`, hoặc Mosquitto chưa chạy: `systemctl status mosquitto` |
| `sensor_ok: false` | Kiểm tra dây, 3.3V, và số chân SDA/SCL |
| `CoreIOT: Not authorized` | Sai token gateway trong `config.yaml` |
| `[ota] check failed, HTTP 401` | Sai token node trong `config.h` |
| Không thấy `/dev/ttyACM0` | Đổi cáp USB có dữ liệu; thử giữ BOOT rồi bấm RESET |
| `Permission denied` ở cổng USB | Đăng xuất và SSH lại sau lệnh `usermod` |
| Nghi ngờ dữ liệu không tới Pi | `mosquitto_sub -t 'cabinet/#' -v` để xem trực tiếp |
