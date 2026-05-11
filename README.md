# BTC Price Alert (Binance)

ตัวอย่างโปรแกรม Python สำหรับแจ้งเตือนราคา BTC จาก Binance แบบเรียลไทม์ เมื่อราคาถึงจุดที่กำหนด

## 1) ติดตั้ง

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

## 2) ตั้งค่าไฟล์ .env

ไฟล์ `.env` ถูกสร้างไว้แล้วในโฟลเดอร์โปรเจกต์ ให้แก้ค่าตามต้องการ:

```env
UPPER_PRICE=100000
LOWER_PRICE=
COOLDOWN_SECONDS=30
LINE_ENABLED=0
LINE_CHANNEL_ACCESS_TOKEN=PUT_YOUR_CHANNEL_ACCESS_TOKEN_HERE
LINE_USER_ID=PUT_USER_OR_GROUP_ID_1,PUT_USER_OR_GROUP_ID_2
ALERT_SOUND_FILE=
```

## 3) รันโปรแกรมแบบ CLI

แจ้งเตือนเมื่อราคามากกว่าหรือเท่ากับ 100000 USDT:

```bash
python btc_price_alert.py --upper 100000
```

แจ้งเตือนเมื่อราคาต่ำกว่าหรือเท่ากับ 90000 USDT:

```bash
python btc_price_alert.py --lower 90000
```

ตั้งทั้งขาขึ้นและขาลงพร้อมกัน:

```bash
python btc_price_alert.py --upper 100000 --lower 90000
```

แจ้งเตือนครั้งเดียวแล้วออก:

```bash
python btc_price_alert.py --upper 100000 --once
```

ปิดเสียงแจ้งเตือน:

```bash
python btc_price_alert.py --upper 100000 --no-sound
```

ใช้ไฟล์เสียง `.wav` หรือ `.mp3`:

```bash
python btc_price_alert.py --upper 100000 --sound-file C:\\alert.wav
```

ส่งแจ้งเตือนเข้า LINE Messaging API (Push):

```bash
python btc_price_alert.py --upper 100000 --line-enabled --line-channel-token YOUR_CHANNEL_ACCESS_TOKEN --line-user-id YOUR_USER_ID
```

ส่งหลายปลายทางพร้อมกัน (คั่นด้วย comma):

```bash
python btc_price_alert.py --upper 100000 --line-enabled --line-channel-token YOUR_CHANNEL_ACCESS_TOKEN --line-user-id "USER_ID_1,USER_ID_2"
```

หรือกำหนดผ่าน environment variable:

```bash
set LINE_ENABLED=1
set LINE_CHANNEL_ACCESS_TOKEN=YOUR_CHANNEL_ACCESS_TOKEN
set LINE_USER_ID=USER_ID_1,USER_ID_2
python btc_price_alert.py --upper 100000
```

## 4) รันโปรแกรมแบบ UI

เปิดหน้าต่าง UI เพื่อกด Start/Stop และดูราคาสดพร้อม Log:

```bash
python btc_price_alert_ui.py
```

จากนั้นกรอกค่า:

- `Upper (>=)` แจ้งเตือนเมื่อราคามากกว่าหรือเท่ากับค่านี้
- `Lower (<=)` แจ้งเตือนเมื่อราคาต่ำกว่าหรือเท่ากับค่านี้
- `Cooldown (s)` เวลาหน่วงก่อนแจ้งเตือนซ้ำ
- `Once` แจ้งเตือนครั้งเดียวแล้วหยุด
- `Sound` เปิด/ปิดเสียงแจ้งเตือน
- `Sound file (.wav/.mp3)` ใส่ไฟล์เสียง (เช่น `assets/beep.mp3`, ไม่ใส่จะใช้ Beep)
- `Channel Token` ใส่ LINE Messaging API Channel Access Token
- `User IDs / Group IDs` ใส่ปลายทางสำหรับ Messaging API push (ได้หลายค่า คั่นด้วย comma)
- LINE ใน UI จะเริ่มเป็นปิดเสมอ และใช้ปุ่ม `Enable LINE` / `Disable LINE` แบบ Toggle เพื่อเปิด/ปิดระหว่างรัน

## พารามิเตอร์

- `--upper` ราคาที่ต้องการแจ้งเตือนเมื่อราคา >= ค่านี้
- `--lower` ราคาที่ต้องการแจ้งเตือนเมื่อราคา <= ค่านี้
- `--cooldown` เวลาหน่วง (วินาที) ก่อนแจ้งเตือนซ้ำค่าเดิม (ค่าเริ่มต้น 30)
- `--once` แจ้งเตือนครั้งเดียวแล้วปิดโปรแกรม
- `--line-channel-token` Channel Access Token สำหรับ LINE Messaging API
- `--line-user-id` userId/groupId/roomId สำหรับ LINE Messaging API push (รองรับหลายค่า คั่นด้วย comma)
- `--line-enabled` เปิดการส่ง LINE (ค่าเริ่มต้นปิด หรือกำหนด `LINE_ENABLED=1`)
- `--no-sound` ปิดเสียงแจ้งเตือน
- `--sound-file` ไฟล์เสียง `.wav/.mp3`

## หมายเหตุ

- ใช้สตรีม `btcusdt@trade` จาก Binance WebSocket
- บน Windows จะมีเสียง Beep เมื่อเกิด Alert
- โหมด `--once` ของ CLI จะปิดการเชื่อมต่อแบบนุ่มนวลหลังแจ้งเตือนครั้งแรก
- LINE ใช้ LINE Messaging API Push (ต้องมี Channel Access Token + userId/groupId/roomId)
- โปรแกรมโหลดค่าในไฟล์ `.env` อัตโนมัติ (CLI และ UI)
