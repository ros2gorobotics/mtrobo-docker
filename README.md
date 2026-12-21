# MTRobo Docker (ROS 2 Jazzy)

คู่มือติดตั้งและใช้งานหุ่น MTRobo บน **Windows** ด้วย **Docker Desktop**

ภายใน container มีทุกอย่างที่ต้องใช้ ไม่ต้องติดตั้ง ROS เอง:

- **bringup**: micro-ROS agent, EKF, rf2o laser odometry, UDP lidar receiver
- **rosbridge**: ให้หน้าเว็บ MTRobo เชื่อมต่อ
- **mtrobo_manager**: เปิด/ปิด SLAM (สร้างแผนที่) และ Nav2 (นำทาง) ตามคำสั่งจากหน้าเว็บ

Image: `ghcr.io/ros2gorobotics/mtrobo-docker:jazzy`

---

## สิ่งที่ต้องมี

- Windows 10 (22H2) หรือ Windows 11
- CPU แบบ x86-64 (Intel/AMD) ใช้กับเครื่อง ARM ไม่ได้
- RAM 8 GB ขึ้นไป
- พื้นที่ว่างประมาณ 10 GB
- เครื่องคอมพิวเตอร์กับหุ่นต้องอยู่ Wi-Fi วงเดียวกัน

---

## ขั้นที่ 1: ติดตั้ง WSL2 (ทำครั้งเดียว)

1. กด **Start** แล้วพิมพ์ `powershell`
2. **คลิกขวา** ที่ Windows PowerShell → **Run as administrator** → กด **Yes**
3. รันคำสั่ง:
   ```powershell
   wsl --install
   ```
4. **รีสตาร์ทเครื่อง**

ถ้าเครื่องเคยติดตั้ง WSL ไว้แล้ว ให้รัน `wsl --update` แทน

---

## ขั้นที่ 2: ติดตั้ง Docker Desktop (ทำครั้งเดียว)

1. ดาวน์โหลดจาก https://www.docker.com/products/docker-desktop/ แล้วติดตั้ง ใช้ค่าเริ่มต้นได้เลย
2. เปิด Docker Desktop แล้วไปที่ **Settings (รูปเฟือง) → General** ติ๊ก:
   - ✅ **Use the WSL 2 based engine**
   - ✅ **Start Docker Desktop when you sign in to your computer**
3. กด **Apply & restart**
4. รอจนมุมล่างซ้ายขึ้น **Engine running** (สีเขียว)

---

## ขั้นที่ 3: ดาวน์โหลดไฟล์ MTRobo

**แบบที่ 1: ใช้ Git** (ถ้ายังไม่มี ติดตั้งได้จาก https://git-scm.com/download/win)

เปิด PowerShell ปกติ (ไม่ต้องใช้ admin):
```powershell
cd D:\
git clone https://github.com/ros2gorobotics/mtrobo-docker.git
cd mtrobo-docker
mkdir maps
git clone https://github.com/jamorn1976/ros2ready.git
```

`ros2ready` คือหน้าเว็บ MTRobo ต้องอยู่ในโฟลเดอร์ `mtrobo-docker` ข้างไฟล์ `docker-compose.yml`

> ⚠️ repo `ros2ready` เป็น private ต้องล็อกอิน GitHub ด้วยบัญชีที่มีสิทธิ์อ่าน repo นี้ git จะใช้ credential ที่เครื่องจำไว้ ถ้ายังไม่เคยล็อกอิน git จะเปิดหน้าต่างให้ล็อกอินตอน `git clone`

**แบบที่ 2: ไม่ใช้ Git**

1. เข้า https://github.com/ros2gorobotics/mtrobo-docker
2. กด **Code → Download ZIP**
3. แตกไฟล์ไว้ที่ `D:\mtrobo-docker`
4. สร้างโฟลเดอร์ชื่อ `maps` ข้างใน
5. ล็อกอิน GitHub ด้วยบัญชีที่มีสิทธิ์อ่าน แล้วเข้า https://github.com/jamorn1976/ros2ready กด **Code → Download ZIP** แตกไฟล์ไว้ใน `D:\mtrobo-docker` แล้วเปลี่ยนชื่อโฟลเดอร์ `ros2ready-main` เป็น **`ros2ready`**
6. เปิด PowerShell แล้วรัน `cd D:\mtrobo-docker`

> จะเก็บไว้ที่ไดรฟ์หรือโฟลเดอร์ไหนก็ได้ ตัวอย่างนี้ใช้ `D:\` (ใน WSL โฟลเดอร์เดียวกันคือ `/mnt/d/mtrobo-docker`)

---

## ขั้นที่ 4: เปิด Firewall (ทำครั้งเดียว)

> ⚠️ **ต้องใช้ PowerShell แบบ Administrator** ไม่อย่างนั้นจะขึ้น `Access is denied`
>
> Start → พิมพ์ `powershell` → **คลิกขวา → Run as administrator** (แถบชื่อหน้าต่างต้องมีคำว่า *Administrator*)

```powershell
New-NetFirewallRule -DisplayName "MTRobo TCP" -Direction Inbound -Protocol TCP -LocalPort 3000,9090 -Action Allow -Profile Private,Domain
New-NetFirewallRule -DisplayName "MTRobo UDP" -Direction Inbound -Protocol UDP -LocalPort 8888,9999 -Action Allow -Profile Private,Domain
```

ตรวจสอบ ต้องเห็นกฎ MTRobo 2 รายการ และช่อง Enabled เป็น `True`:
```powershell
Get-NetFirewallRule -DisplayName "MTRobo*" | Format-Table DisplayName, Enabled, Profile
```

**Wi-Fi ต้องเป็นเครือข่ายแบบ Private** (กฎด้านบนเปิดเฉพาะ Private / Domain) ถ้าเป็น **Public network** ให้เปลี่ยน:
Settings → Network & internet → Wi-Fi → คลิกชื่อ Wi-Fi → **Network profile type → Private**

| Port | ใช้ทำอะไร |
|---|---|
| UDP 8888 | micro-ROS (หุ่น ↔ คอมพิวเตอร์) |
| UDP 9999 | ข้อมูล lidar จากหุ่น |
| TCP 9090 | rosbridge สำหรับหน้าเว็บ MTRobo |
| TCP 3000 | หน้าเว็บ MTRobo (เปิดจากมือถือ) |
| TCP 18789 | WebChat ของ OpenClaw (เฉพาะเมื่อเปิด profile `llm` และให้เครื่องอื่นใน LAN ใช้ ดูหัวข้อ "OpenClaw ใน Docker") |

---

## ขั้นที่ 5: ตั้ง IP ให้หุ่น (ESP32)

1. ดู IP ของเครื่อง Windows:
   ```powershell
   ipconfig
   ```
   ดูบรรทัด **IPv4 Address** ของ Wi-Fi เช่น `192.168.1.50`
2. ใน firmware ของ ESP32 ตั้ง `AGENT_IP` เป็น IP นี้ แล้ว upload ใหม่ หุ่นจะส่งทั้ง micro-ROS (port 8888) และ lidar (port 9999) ไปที่ IP นี้

> 💡 ควรตั้ง IP ของเครื่อง Windows ให้คงที่ (DHCP reservation ที่ router) ไม่อย่างนั้นถ้า IP เปลี่ยน ต้องแก้ firmware ใหม่

---

## ขั้นที่ 6: ตั้งค่าหุ่น (ไม่บังคับ)

คัดลอก `.env.example` เป็น `.env` แล้วแก้ค่าตามหุ่น ถ้าไม่มีไฟล์นี้จะใช้ค่าเริ่มต้น:

```
MTROBO_BASE=2wd
MTROBO_LASER_SENSOR=udp_lidar
ROS_DOMAIN_ID=0
```

---

## ขั้นที่ 7: เริ่มใช้งาน

ใน PowerShell ที่โฟลเดอร์ `mtrobo-docker` (ต้องมีโฟลเดอร์ `ros2ready` จากขั้นที่ 3 แล้ว):
```powershell
docker compose up -d --build
```
ครั้งแรกจะดาวน์โหลด image ประมาณ 1–2 GB และ build หน้าเว็บจากโฟลเดอร์ `ros2ready` (ประมาณ 3–5 นาที ทำครั้งเดียว) เมื่อเสร็จจะขึ้น `Container mtrobo Started` และ `Container mtrobo_web Started` ครั้งต่อไปใช้ `docker compose up -d` ได้เลย

เปิดหุ่น (หรือกดรีเซ็ต ESP32) แล้วดู log:
```powershell
docker compose logs -f
```
กด `Ctrl+C` เพื่อออกจาก log ได้ container ยังทำงานต่อ

**สิ่งที่ต้องเห็นใน log:**

| ข้อความ | ความหมาย |
|---|---|
| `running... \| port: 8888` | micro-ROS agent พร้อม |
| `Listening for Lidar UDP on port 9999...` | ตัวรับ lidar พร้อม |
| `session established \| address: 192.168.x.x` | ✅ หุ่นเชื่อมต่อแล้ว |
| `Packet format: ...` | ✅ ได้รับข้อมูล lidar แล้ว |

---

## ขั้นที่ 8: เชื่อมหน้าเว็บ MTRobo

หน้าเว็บรันอยู่ใน container `mtrobo_web` เปิดพร้อมกับ `docker compose up -d`

เปิดหน้าเว็บที่:

- `http://localhost:3000` บนเครื่อง Windows เครื่องเดียวกัน
- `http://<IP Wi-Fi ของ Windows>:3000` จากมือถือหรือเครื่องอื่นที่ต่อ Wi-Fi วงเดียวกัน (ห้ามใช้ `localhost` บนมือถือ) มือถือจะถูกพาไปหน้า `/go` สำหรับเลือกจุดหมายเอง

หน้าเว็บต่อ rosbridge ที่ `ws://<IP เดียวกัน>:9090` ให้อัตโนมัติ จากนั้นสั่งสร้างแผนที่และนำทางจากหน้าเว็บได้เลย แผนที่ที่บันทึกจะอยู่ในโฟลเดอร์ **`maps`**

> ถ้าเคยตั้ง URL rosbridge เองไว้ในหน้าเว็บ (ปุ่ม ⚙) ค่านั้นจะถูกจำไว้ในเบราว์เซอร์ ถ้า IP ของ Windows เปลี่ยน ต้องแก้ URL ในหน้าเว็บด้วย

**อัปเดตหน้าเว็บ:**
```powershell
cd ros2ready; git pull; cd ..
docker compose up -d --build web
```

---

## ปรับตัวกรอง lidar (ไม่บังคับ)

bringup ตัดแสงสะท้อนจากเสาด้านหลัง lidar ด้วย laser_filters เฉพาะฝั่งหลัง x -12..0 cm และ y ±15 cm จาก lidar ด้านหน้าและด้านข้างไม่ถูกตัด ข้อมูลดิบอยู่ที่ `/scan_raw` ส่วนข้อมูลที่กรองแล้วอยู่ที่ `/scan` ทั้งสอง topic เป็น best effort ถ้าหุ่นของคุณต่างออกไป ให้สร้างไฟล์ `maps\laser_range_filter.yaml` แล้วแก้ค่า (หน่วยเมตร):
```yaml
scan_to_scan_filter_chain:
  ros__parameters:
    filter1:
      name: rear_box
      type: laser_filters/LaserScanBoxFilter
      params:
        box_frame: laser_frame
        min_x: -0.12
        max_x: 0.0
        min_y: -0.15
        max_y: 0.15
        min_z: -0.1
        max_z: 0.1
```
จากนั้นรัน `docker compose restart mtrobo` ไม่ควรตั้งกล่องกว้างเกินตัวหุ่น เพราะสิ่งกีดขวางจริงจะหายไปด้วย

---

## ดูแผนที่ที่บันทึกไว้จากหน้าเว็บ

ในเมนู "นำทางด้วยแผนที่" ของ mtrobo.com ให้กดรูปตาหลังชื่อแผนที่ หน้าเว็บจะแสดงภาพแผนที่ก่อนเริ่มนำทาง
งานนี้ทำโดย container `mtrobo_mapread` ซึ่งเริ่มพร้อม `docker compose up -d` และอ่านไฟล์ในโฟลเดอร์ `maps` ได้อย่างเดียว

ถ้าหน้าเว็บขึ้นว่า "หุ่นยังไม่รองรับการดูแผนที่" ให้ตรวจดังนี้:
```powershell
docker ps --filter name=mtrobo_mapread     # ต้องขึ้น Up
docker logs --tail 20 mtrobo_mapread       # ทุกครั้งที่กดรูปตาจะมีบรรทัด read '<ชื่อแผนที่>'
```

---

## ตรวจสอบข้อมูล / เปิด RViz

เข้าไปใน container:
```powershell
docker exec -it mtrobo bash
```

```bash
ros2 topic list            # ดู topic ทั้งหมด
ros2 topic hz /scan        # lidar ควรได้ประมาณ 10 Hz
ros2 topic hz /odom        # odometry
rviz2 -d /opt/mtrobo/share/mtrobo_navigation/rviz/mtrobo_navigation.rviz
exit                       # ออกจาก container
```

---

## กล้องมือถือบนหุ่น (ไม่บังคับ)

ติดมือถือไว้บนหุ่น แล้วภาพจากกล้องมือถือจะขึ้นในหน้าต่าง "กล้องหุ่นยนต์" ของหน้าเว็บ MTRobo (topic `/camera/image/compressed`)
ใช้ได้ทั้งดูภาพสด ถ่ายรูป และบล็อก AI

**ตั้งมือถือ**
- **Android:** ติดตั้งแอป **IP Webcam** → Video preferences → ตั้ง Video resolution เป็น **640×480** และ Quality ประมาณ **60–70** → กด **Start server**
  แอปจะแสดง IP เช่น `http://192.168.1.50:8080` ภาพเดียวอยู่ที่ `/shot.jpg` ส่วน `/video` เป็น MJPEG
- **iPhone:** ใช้แอป IP camera ที่ให้ URL ภาพ JPEG หรือ MJPEG ได้ (ยังไม่ได้ทดสอบว่าแอปไหนใช้ได้)
- มือถือต้องต่อ Wi-Fi วงเดียวกับเครื่องนี้ และควรจอง IP มือถือให้คงที่ที่ router (DHCP reservation)
- ปิดล็อกจอและโหมดประหยัดแบต ไม่อย่างนั้นแอปจะหยุดส่งภาพ ถ้าทำได้ให้เสียบชาร์จไว้
- ยึดมือถือให้แน่น กล้องหันไปทางหน้าหุ่น

**ตั้งเครื่องนี้:** เพิ่มใน `.env` (ตัวอย่างอยู่ใน `.env.example`)
```
PHONE_CAMERA_URL=http://192.168.1.50:8080/shot.jpg
PHONE_CAMERA_MODE=snapshot        # หรือ mjpeg กับ URL /video
PHONE_CAMERA_RATE=5.0
CAM_X=0.10                        # มือถือยื่นไปหน้าจากกลางหุ่น (m)
CAM_Z=0.35                        # สูงจาก base_link (m) = ความสูงจากพื้น - 0.075
CAM_PITCH=10                      # ก้มลงกี่องศา
```
แล้วรัน `docker compose up -d` (ถ้าไม่ตั้ง `PHONE_CAMERA_URL` กล้องจะปิด ส่วนอื่นทำงานเหมือนเดิม)

**ตรวจ**
```powershell
docker logs mtrobo_camera                       # ต้องมี "phone camera connected"
docker exec -it mtrobo bash
ros2 topic hz /camera/image/compressed          # ประมาณ 5 Hz
ros2 run tf2_ros tf2_echo base_link camera_link
```
ถ้า log ขึ้น `phone camera unreachable` ให้เปิด URL เดียวกันในเบราว์เซอร์ของเครื่องนี้ดูก่อน ถ้าเปิดไม่ได้แปลว่ามือถือกับเครื่องนี้อยู่คนละวง
หรือแอปหยุดทำงาน พอมือถือกลับมา ภาพจะกลับมาเองโดยไม่ต้องรีสตาร์ท

## LLM agent (MCP) (ไม่บังคับ, ทดลอง)

ให้ LLM agent ที่รองรับ MCP (เช่น OpenClaw) สั่งหุ่นได้ผ่าน **http://&lt;IP&gt;:8000/mcp** (MCP streamable-http)
เครื่องมือตอนนี้มี `move`, `turn`, `stop`, `get_status` (ใบงาน 2026-12-20 ข้อ ①) `capture_image` (ข้อ ④ ส่วนแรก) `find_object` / `follow_object` (ติดตามวัตถุตามสี) `list_places` / `go_to` / `return_to_start` (ข้อ ② นำทางไปจุดที่ตั้งชื่อ ดูป้ายระหว่างทาง และกลับจุดเริ่มต้น) และ `wait_for_change` (รอสัญญาณหน้ากล้อง) รูปแบบผลลัพธ์ยังเป็นร่าง

| เครื่องมือ | พารามิเตอร์ | ทำอะไร |
|---|---|---|
| `move` | `distance_m` −2..2 | เดินหน้า (+) / ถอยหลัง (−) วัดระยะจาก `/odom` และรักษาทิศทางตอนเริ่มด้วย yaw จาก `/odom` (EKF + IMU) หมดเวลา 30 วินาที ผลลัพธ์บอกมุมที่เปลี่ยน (`heading_change_deg`) และระยะเบี้ยวด้านข้าง (`lateral_m`, + = ซ้าย) |
| `turn` | `angle_deg` −360..360 | หมุนอยู่กับที่ + = ซ้าย วัดจาก `/odom` หมดเวลา 30 วินาที |
| `stop` | – | หยุดทันที ยกเลิกคำสั่งที่ทำอยู่ และยกเลิก goal ของ Nav2 ทุกตัว ใช้ได้ตลอดเวลา |
| `get_status` | – | แบตเตอรี่, agent, ESP32, ไลดาร์, `/odom`, โหมด Nav2, แผนที่ที่ใช้อยู่ |
| `capture_image` | – | ภาพล่าสุดจากกล้องมือถือ (`/camera/image/compressed`) ส่งกลับเป็นภาพ JPEG ให้ LLM ดูได้ทันที ด้านยาวไม่เกิน 1024 px พร้อม `image_time` (UTC), `width`, `height` ภาพต้องใหม่กว่า 2 วินาที ถ้าไม่มีภาพตอบ `ok:false "ไม่มีภาพจากกล้อง"` |
| `find_object` | `color` | หาวัตถุสี `red` / `orange` / `yellow` / `green` / `blue` ในภาพล่าสุด บอกว่าเห็นไหม อยู่ซ้าย ขวา หรือตรงหน้า (`x` −0.5..0.5) และขนาด (`width` ยิ่งมากยิ่งใกล้) ไม่ขยับหุ่น |
| `follow_object` | `color`, `duration_s` 5..120 (ค่าเริ่มต้น 30) | ติดตามวัตถุสีนั้น: เลี้ยวซ้าย/ขวาให้วัตถุอยู่กลางภาพ เดินหน้าเมื่อวัตถุไกล ถอยหลังเมื่อใกล้เกิน (รักษาให้วัตถุกว้างประมาณ 25% ของภาพ) จบ `ok:true` เมื่อครบเวลา จบ `ok:false` เมื่อมองไม่เห็นวัตถุ 1.5 วินาที กล้องหรือ odometry หยุด หรือสั่ง `stop` |
| `list_places` | – | รายชื่อจุดของแผนที่ที่ Nav2 ใช้อยู่ `[{name, label, x, y, yaw_deg}]` มาจาก **จุดหมาย (stations)** ที่ตั้งในหน้าเว็บ MTRobo (`name` = id ของจุด, `label` = ชื่อภาษาไทย) |
| `go_to` | `place` (name หรือ label จาก `list_places`), `watch_signs` (ไม่บังคับ: คำบนป้ายที่ต้องเฝ้าดู ไม่เกิน 5 คำ) | นำทางด้วย Nav2 (NavigateToPose) ไปยังจุดนั้นและหันหน้าตาม yaw ที่บันทึกไว้ หมดเวลา 180 วินาที ถ้าไม่มีจุดชื่อนั้น ตอบ `ok:false` พร้อมรายชื่อจุดที่มี ผลลัพธ์บอกระยะที่ห่างจากจุด (`distance_m`) และมุมที่หันผิด (`yaw_error_deg`) ถ้าส่ง `watch_signs` หุ่นจะอ่านป้ายจากกล้องระหว่างทาง (หาแผ่นป้ายสีแดง เหลือง น้ำเงิน เขียว ขาว แล้วอ่านด้วย Tesseract ภาษาไทย + อังกฤษ ไม่ต้องตรงทุกสระวรรณยุกต์) อ่านเจอคำเดียวกัน 2 ครั้งติด หุ่นหยุดทันทีและตอบ `ok:false`, `sign_seen:true`, `sign_word`, `sign_text` พร้อมภาพ ให้ LLM ตรวจภาพและทำตามที่ครูสั่งไว้สำหรับป้ายนั้น |
| `return_to_start` | ไม่มี | นำทางด้วย Nav2 กลับไปจุดที่ `go_to` ครั้งล่าสุดเริ่มออกเดิน (กลับรถเองถ้าจำเป็น) และหันหน้าตามตอนเริ่ม ความเร็ว 0.2 m/s ใช้หลังเจอป้ายที่ครูสั่งให้กลับ |
| `wait_for_change` | `timeout_s` 5..180 (ค่าเริ่มต้น 60) | หุ่นยืนนิ่งแล้วเฝ้ากล้องเอง (ประมาณ 5 ภาพต่อวินาที) จนมีอะไรใหม่โผล่หน้ากล้อง เช่น คนชูมือหรือชูป้าย แล้วส่งภาพนั้นกลับให้ LLM ตรวจว่าใช่สัญญาณที่รอหรือไม่ (ถ้าไม่ใช่ LLM เรียกซ้ำได้) ครบเวลาแล้วไม่มีอะไรเปลี่ยน ตอบ `changed:false` ระหว่างรอสั่งหุ่นเคลื่อนที่ไม่ได้ `stop` ใช้ได้ตลอด |

ทุกเครื่องมือตอบ `{"ok": true/false, "result": {...}, "reason": "ข้อความภาษาไทย"}`

**ความปลอดภัย** (จนกว่า hub ของห้องเรียนจะพร้อม)
- ความเร็วไม่เกิน 0.2 m/s และ 0.8 rad/s
- ทำได้ทีละคำสั่ง ถ้ามีคำสั่งเคลื่อนที่ค้างอยู่ คำสั่งใหม่จะได้ `ok:false` ยกเว้น `stop`
- ไม่ขยับถ้า Nav2 กำลังนำทาง, micro-ROS agent ไม่ทำงาน หรือไม่มีข้อมูลจาก ESP32 (`/odom/unfiltered`) ถ้าข้อมูลจาก ESP32 หายระหว่างเคลื่อนที่
  จะสั่งหยุดและตอบ `ok:false` (ดู `/odom` อย่างเดียวไม่พอ เพราะ EKF ยังส่ง `/odom` ต่อแม้ agent หยุดแล้ว)
- `get_status` ตอบ `ready: false` เมื่อแบตเตอรี่ต่ำกว่า 20%
- ไม่มีเครื่องมือสั่ง shell แก้ไฟล์ หรือแก้พารามิเตอร์ และไม่ใช้ `docker.sock`
- `follow_object` ช้ากว่าปกติ (เดินหน้าไม่เกิน 0.15 m/s ถอยไม่เกิน 0.1 m/s หมุนไม่เกิน 0.6 rad/s) และ**ไม่เดินหน้าหรือถอยเข้าหาสิ่งที่ไลดาร์เห็น**
  ใกล้กว่า 0.35 m ด้านหน้า / 0.40 m ด้านหลัง (วัดจากไลดาร์ ±30°) แต่ยังหมุนตามได้ ถ้าไม่มีข้อมูลไลดาร์จะหมุนตามได้อย่างเดียว
  ภาพจากกล้องค้างเกิน 0.6 วินาทีจะหยุดรอ ไม่วิ่งต่อด้วยคำสั่งเก่า ปรับระยะได้ด้วย env `MTROBO_MCP_FOLLOW_FRONT_STOP`, `MTROBO_MCP_FOLLOW_REAR_STOP`, `MTROBO_MCP_FOLLOW_WIDTH`
  (และ `MTROBO_MCP_SCAN_YAW_DEG` ถ้าไลดาร์ติดหมุนไปจากด้านหน้าหุ่น)
- การอ่านป้ายของ `go_to` ทำในหน่วยความจำ (ส่งภาพเข้า Tesseract ทาง stdin) ไม่บันทึกภาพลงดิสก์ หุ่นหยุดหลังเห็นป้ายประมาณ 1–4 วินาที (เดินต่อได้ราว 0.2–0.8 m ที่ 0.2 m/s) ป้ายต้องมีตัวหนังสือใหญ่พอ (ในการทดสอบ ป้ายกว้างอย่างน้อยราว 1/10 ของภาพ) และ LLM ต้องตรวจภาพก่อนทำตามป้ายทุกครั้ง ถ้ากล้องหยุดส่งภาพระหว่างเฝ้าดูป้าย หุ่นหยุด
- `go_to` จำกัดความเร็วของ Nav2 ไว้ที่ 0.2 m/s (ส่ง `/speed_limit` ระหว่างนำทาง แล้วคืนค่าเดิมเมื่อจบ ระหว่างนั้นจะทับ Speed zone ของแผนที่ แต่ Keepout zone ยังใช้ได้)
  และยกเลิกการนำทางเมื่อสั่ง `stop`, หมดเวลา หรือข้อมูลจาก ESP32 หาย ใช้ได้เฉพาะเมื่อเปิดโหมดนำทาง (nav) พร้อมแผนที่จากเว็บ และตั้งตำแหน่งเริ่มต้นของหุ่นแล้ว
- `capture_image` เก็บแค่ภาพล่าสุดไว้ในหน่วยความจำ **ไม่บันทึกภาพลงดิสก์** (อาจมีนักเรียนในภาพ) และ log บันทึกแค่เวลาและขนาดภาพ ไม่บันทึกตัวภาพ

**เปิดใช้งาน:** เพิ่มใน `.env`
```
COMPOSE_PROFILES=mcp
MTROBO_MCP_BIND=127.0.0.1         # agent อยู่บนเครื่องนี้ หรือใส่ IP ของเครื่องนี้ใน LAN เช่น 192.168.1.20
```
แล้วรัน `docker compose up -d --build` (ครั้งแรกจะ build image `mtrobo-mcp` ประมาณ 1–2 นาที)
ถ้าไม่ใส่ `COMPOSE_PROFILES=mcp` จะไม่มีการ build หรือรันอะไรเพิ่ม ส่วนอื่นทำงานเหมือนเดิม

> ⚠️ **ห้ามเปิดพอร์ต 8000 ออกอินเทอร์เน็ต** (ห้าม port forward ที่ router และห้ามใช้ tunnel สาธารณะ) ใครต่อพอร์ตนี้ได้ก็สั่งหุ่นได้
> ถ้า agent อยู่เครื่องอื่นใน LAN (เช่น VMware) ให้ตั้ง `MTROBO_MCP_BIND` เป็น IP ของเครื่องนี้ แล้วเปิด Firewall พอร์ต 8000 เฉพาะเครือข่าย Private

> ⚠️ **`MTROBO_MCP_BIND` ต้องเป็น IP ที่เครื่องนี้มีอยู่จริง** (ดูด้วย `ipconfig`) ถ้าตั้งเป็น IP ที่เครื่องไม่มี
> container **`mtrobo` ทั้งตัวจะเปิดไม่ขึ้น** (พอร์ต 8000 ประกาศไว้ที่ `mtrobo`) แม้จะไม่ได้เปิด MCP ก็ตาม
> `docker compose up` จะขึ้น error ประมาณ `cannot assign requested address` ให้แก้ IP ใน `.env` หรือลบบรรทัดนี้ออก (กลับไปใช้ 127.0.0.1)
> แล้วรัน `docker compose up -d` ใหม่ ควรจอง IP ของเครื่องนี้ที่ router (DHCP reservation) ไม่อย่างนั้น IP เปลี่ยนเมื่อไรก็จะเกิดปัญหานี้

> ⚠️ **รีสตาร์ท `mtrobo` แล้วต้องรีสตาร์ท `mtrobo_mcp` ด้วย** เพราะ `mtrobo_mcp` ใช้เครือข่ายของ container `mtrobo`
> พอ `mtrobo` เริ่มใหม่ `mtrobo_mcp` จะหลุดจากเครือข่ายและ agent จะต่อพอร์ต 8000 ไม่ได้
> ```powershell
> docker restart mtrobo
> docker restart mtrobo_mcp
> ```
> หรือใช้ `docker compose up -d` (ถ้ามีการสร้าง `mtrobo` ใหม่ compose จะสร้าง `mtrobo_mcp` ใหม่ให้ด้วย)

**ตรวจ**
```powershell
docker logs mtrobo_mcp                           # ต้องมี "MCP on :8000/mcp"
npx @modelcontextprotocol/inspector              # Transport: Streamable HTTP, URL: http://127.0.0.1:8000/mcp
```
ใน Inspector ต้องเห็นเครื่องมือครบ 11 ตัว ลอง `get_status` ก่อน แล้วค่อยลอง `move` ระยะสั้นๆ โดยยกล้อหรือวางหุ่นในที่โล่ง
log ของทุกคำสั่ง (เวลา, เครื่องมือ, พารามิเตอร์, ผลลัพธ์) อยู่ใน `docker logs mtrobo_mcp`

ทดสอบโดยไม่ใช้หุ่นได้ด้วย `mtrobo_mcp/dev/fake_base.py` (จำลอง `/cmd_vel` → `/odom`) และ `mtrobo_mcp/dev/fake_camera.py`
(ส่งภาพทดสอบเข้า `/camera/image/compressed` ใช้ทดสอบเท่านั้น ไม่ได้อยู่ใน image ใช้ `--world` จำลองลูกบอลสีแดงกับไลดาร์ให้ทดสอบ `follow_object`) และ `mtrobo_mcp/dev/fake_nav.py` (จำลอง Nav2 + จุดหมาย ให้ทดสอบ `go_to` ส่วนป้ายระหว่างทางใช้ไฟล์ `/tmp/fake_sign` ของ fake_camera) ดูวิธีใช้ในหัวไฟล์

> 💡 **OpenClaw:** ต้องปิด Code Mode (`openclaw config set tools.codeMode false --json`) ไม่อย่างนั้นบางโมเดล (เช่น Gemini flash-lite)
> จะเรียกเครื่องมือผ่าน `exec` ซึ่งส่งต่อได้แค่ JSON ภาพจาก `capture_image` จะหายไป และโมเดลจะ**เดาภาพเอง**โดยไม่ได้เห็นภาพจริง

### OpenClaw ใน Docker (แนะนำ: ไม่ต้องเปิด VM)

รัน OpenClaw Gateway + WebChat (Gemini) เป็น container `mtrobo_openclaw` บนเครื่อง Windows เครื่องเดียวกับหุ่น
ใช้ image ทางการ `ghcr.io/openclaw/openclaw:2026.12.16` (ล็อกเวอร์ชันไว้) และใช้เครือข่ายเดียวกับ container `mtrobo`
จึงคุยกับ MCP ที่ `127.0.0.1:8000` ได้เลย **ไม่ต้องเปิดพอร์ต 8000 ให้ LAN** (`MTROBO_MCP_BIND=127.0.0.1` ได้)

- ค่าที่ใช้ (โมเดล `google/gemini-3.5-flash-lite`, Code Mode ปิด, ใช้ได้แค่เครื่องมือของหุ่น ไม่มี shell / ไฟล์ / เว็บ, MCP รอได้ 200 วินาที)
  อยู่ในไฟล์ [`openclaw/mtrobo.json5`](openclaw/mtrobo.json5) ใส่ทับทุกครั้งที่ container เริ่ม
- คำสั่งเรื่องหุ่น ([`mtrobo_mcp/openclaw/AGENTS-mtrobo.md`](mtrobo_mcp/openclaw/AGENTS-mtrobo.md)) ถูกคัดลอกลง `AGENTS.md` ของ OpenClaw ทุกครั้งที่เริ่ม
- Gemini API key, token ของ Gateway และประวัติแชท อยู่ใน Docker volume `openclaw_state` เท่านั้น **ไม่อยู่ใน git และไม่อยู่ในโฟลเดอร์นี้**
- ไม่ mount `docker.sock` และไม่เปิด sandbox

**1. เปิดใน `.env`**
```
COMPOSE_PROFILES=mcp,llm
MTROBO_MCP_BIND=127.0.0.1
OPENCLAW_BIND=0.0.0.0         # 0.0.0.0 = เครื่องนี้ + LAN, 127.0.0.1 = เครื่องนี้เท่านั้น
```

**2. ดาวน์โหลด image แล้วเปิด** (ครั้งแรกโหลดประมาณ 700 MB)
```powershell
git pull
docker compose pull openclaw
docker compose up -d
```
`mtrobo` จะถูกสร้างใหม่หนึ่งครั้ง (เพิ่มพอร์ต 18789) container อื่นที่ใช้เครือข่ายของ `mtrobo` จะถูกสร้างใหม่ตามไปด้วย

**3. onboard ครั้งเดียว: ใส่ Gemini API key เอง**
```powershell
docker compose run --rm -it openclaw openclaw onboard --auth-choice gemini-api-key --mode local --gateway-bind lan --gateway-port 18789 --gateway-auth token --skip-daemon --skip-channels --skip-search --skip-skills --skip-health --skip-ui --tui
docker compose up -d openclaw
```
ตอบคำถามความปลอดภัยแล้ววาง key ตอนที่ถามเท่านั้น (ห้ามใส่ key ในคำสั่ง, `.env`, git, README หรือแชท)
ก่อน onboard `docker logs mtrobo_openclaw` จะขึ้น "OpenClaw ยังไม่ได้ onboard" ทุก 1 นาที เป็นเรื่องปกติ

**4. เปิด WebChat**
- บนเครื่อง Windows: `http://localhost:18789` ใส่ token จากคำสั่งนี้ (token เป็นความลับ ห้ามส่งในแชท)
  ```powershell
  docker exec mtrobo_openclaw openclaw gateway auth-token --show
  ```
- เครื่องอื่น / มือถือใน LAN: `http://<IP เครื่อง Windows>:18789` กด **Pair this browser** หน้าเว็บจะแสดงรหัส เช่น `ABCD-EFGH`
  แล้วอนุมัติบนเครื่อง Windows (อนุมัติเฉพาะรหัสที่ตัวเองขอและเห็นบนหน้าจอเท่านั้น)
  ```powershell
  docker exec -it mtrobo_openclaw openclaw pair ABCD-EFGH
  ```
  เปิด Firewall พอร์ต 18789 เฉพาะเครือข่าย Private (PowerShell แบบ Administrator):
  ```powershell
  New-NetFirewallRule -DisplayName "MTRobo WebChat" -Direction Inbound -Protocol TCP -LocalPort 18789 -Action Allow -Profile Private,Domain
  ```

> ⚠️ **ห้ามเปิดพอร์ต 18789 ออกอินเทอร์เน็ต** (ห้าม port forward ที่ router, ห้ามทำ tunnel) ใครเข้า WebChat ได้ก็สั่งหุ่นได้

**5. ทดสอบ** (ไม่ขยับหุ่น)
```powershell
docker exec mtrobo_openclaw openclaw agent --agent main -m "สถานะหุ่นตอนนี้เป็นอย่างไร (ยังไม่ต้องเคลื่อนที่)"
```

แล้วลองใน WebChat ส่วนการสั่งให้หุ่นเคลื่อนที่ ให้ลองเมื่อวางหุ่นในที่โล่งแล้วเท่านั้น
(`openclaw mcp probe` ใช้ไม่ได้ขณะ Gateway ทำงาน ให้ทดสอบด้วยคำสั่ง agent ข้างบนแทน)

เมื่อใช้ใน Docker ได้แล้ว ปิด VM ได้เลย ถ้ายังเปิด OpenClaw บน VM ไว้ด้วย ทั้งสองตัวจะสั่งหุ่นตัวเดียวกันได้ (คำสั่งเคลื่อนที่ทำได้ทีละคำสั่ง)

**อัปเดต / ดูแล**
| ทำอะไร | คำสั่ง |
|---|---|
| อัปเดตคำสั่งหุ่นหรือค่าใน `openclaw/` หลัง `git pull` | `docker compose up -d --force-recreate openclaw` |
| เพิ่มหรือแก้เครื่องมือใน MCP (build `mcp` ใหม่) | `docker compose up -d --build mcp` แล้ว `docker restart mtrobo_openclaw` (แค่ `openclaw mcp reload` ไม่พอ Gemini จะยังเห็นรายการเครื่องมือเก่า) |
| ดู log | `docker logs --since 30m mtrobo_openclaw` |
| เปลี่ยน key | รันคำสั่ง onboard ในข้อ 3 ใหม่ จะขึ้น `Replacement credential saved but inactive` ให้รันคำสั่ง `openclaw models auth activate ...` ที่มันพิมพ์ออกมา โดยใส่ `docker exec -it mtrobo_openclaw` ข้างหน้า (ไม่ activate = ยังใช้ key เก่า) |
| รีสตาร์ท `mtrobo` | `docker compose up -d` (สร้าง `mtrobo_mcp` และ `mtrobo_openclaw` ใหม่ให้ด้วย) |

> 🗑️ `docker compose down -v` **ลบ volume `openclaw_state`** (key, token, ประวัติแชท) ต้อง onboard ใหม่ ใช้ `docker compose down` (ไม่มี `-v`) ตามปกติ

### ติดตั้ง OpenClaw + WebChat บน VM / เครื่อง Linux แยก (แบบเดิม, ใบงานข้อ ③ ขั้นแรก, ยังไม่ต่อ LINE)

ใช้เมื่อไม่อยากรัน OpenClaw ใน Docker ถ้าใช้หัวข้อ "OpenClaw ใน Docker" ข้างบนแล้ว ข้ามหัวข้อนี้ได้


ทดสอบแล้วกับ OpenClaw 2026.12.16 บน Linux (VM `robot1` ใน VMware) ที่อยู่ LAN เดียวกับเครื่องที่รัน container `mtrobo`
ใช้ Gemini ผ่าน API key

> 🔑 **API key ให้ใส่ในตัวช่วยตั้งค่าของ OpenClaw เท่านั้น** ห้ามใส่ใน git, `.env`, README หรือแชท และห้ามส่งภาพหน้าจอที่เห็น key
> ถ้า key หลุด ให้ลบทิ้งที่ https://aistudio.google.com/apikey แล้วสร้างใหม่ (key แบบใหม่ขึ้นต้นด้วย `AQ.` ถือว่าปกติ)

**1. ติดตั้ง** (ต้องใช้ Node 24.16 ขึ้นไป)
```bash
curl -o- https://raw.githubusercontent.com/nvm-sh/nvm/master/install.sh | bash   # ถ้ายังไม่มี nvm
source ~/.nvm/nvm.sh && nvm install 24 && nvm alias default 24
npm install -g --allow-scripts=@google/genai,esbuild,protobufjs,openclaw openclaw@2026.12.16
```

**2. ตั้งค่าครั้งแรก** (Gateway เปิดเฉพาะเครื่องนี้ ยังไม่ต่อช่องแชท)
```bash
openclaw onboard --auth-choice gemini-api-key --gateway-bind loopback --skip-channels
```
- ที่ **Google auth method** ให้เลือก **Gemini API key** แล้ววาง key (อย่าเลือก Keep current config ถ้าเคยตั้งไว้แล้วใช้ไม่ได้)
- ที่ **Default model** ให้เลือก **`google/gemini-3.5-flash-lite`** (ดูตารางปัญหาด้านล่าง)
- ถ้าขั้น AI access test ไม่ผ่านซ้ำๆ ให้เลือก **Continue anyway** แล้วตั้งโมเดลทีหลังด้วย `openclaw models set google/gemini-3.5-flash-lite`

**3. จำกัดเครื่องมือของ agent ให้เหลือแค่หุ่น** (ค่าเริ่มต้นของ OpenClaw ให้สั่ง shell, อ่านเขียนไฟล์ และเปิดเว็บได้)
```bash
openclaw config set tools.profile minimal
openclaw config set tools.alsoAllow '["bundle-mcp"]' --json
openclaw config set tools.deny '["group:runtime","group:fs","group:ui","group:web","gateway"]' --json
openclaw config set tools.web.search.enabled false --json
openclaw config set tools.codeMode false --json     # ถ้าไม่ปิด ภาพจาก capture_image จะไม่ถึงโมเดล
openclaw config validate
```

**4. ต่อ `mtrobo_mcp`** ใส่ IP ของเครื่องที่รัน container `mtrobo` (ถ้าเป็นเครื่องเดียวกันใช้ `127.0.0.1`)
เครื่องนั้นต้องตั้ง `MTROBO_MCP_BIND` เป็น IP ของตัวเองใน LAN และเปิด Firewall พอร์ต 8000 เฉพาะเครือข่าย Private (ดูหัวข้อด้านบน)
```bash
systemctl --user stop openclaw-gateway             # คำสั่ง add / probe ต้องหยุด Gateway ก่อน
openclaw mcp add mtrobo --url http://192.168.1.175:8000/mcp --transport streamable-http --timeout 200
openclaw mcp doctor mtrobo --probe                 # ต้องได้ "mtrobo: ok"
openclaw mcp probe mtrobo                          # ต้องเห็น "11 tools"
openclaw mcp configure mtrobo --approval prompt
systemctl --user start openclaw-gateway
```
> ⚠️ `--approval prompt` มีผลเฉพาะ runner ของ Codex **กับ Gemini จะไม่ถามก่อนเรียก move / turn**
> สิ่งที่กันไว้ตอนนี้มีแค่ system prompt (ข้อ 5) กับข้อจำกัดใน `mtrobo_mcp` เอง (ความเร็ว ระยะ และไม่ขยับถ้าไม่พร้อม)

**5. system prompt** อยู่ใน [mtrobo_mcp/openclaw/AGENTS-mtrobo.md](mtrobo_mcp/openclaw/AGENTS-mtrobo.md)
(ตอบไทย เรียก `get_status` ก่อนเคลื่อนที่ คำสั่งไม่ชัดให้ถามกลับ "หยุด" ให้เรียก `stop` ทันที ห้ามเดาภาพ ห้ามระบุตัวคนในภาพ)
```bash
cat mtrobo_mcp/openclaw/AGENTS-mtrobo.md >> ~/.openclaw/workspace/AGENTS.md
openclaw mcp reload
```
เมื่อแก้ system prompt หรือเพิ่มเครื่องมือใน `mtrobo_mcp` ให้รัน `openclaw mcp reload` ทุกครั้ง ไม่อย่างนั้นโมเดลจะยังเห็นรายการเครื่องมือเดิม

**6. เปิด WebChat:** **http://127.0.0.1:18789/** (เปิดในเบราว์เซอร์บนเครื่องที่ติดตั้ง OpenClaw)
ถ้าหน้าเว็บถาม token ให้รัน `openclaw dashboard` ซึ่งจะเปิดหน้าเว็บพร้อม token ให้
```bash
openclaw gateway status        # ต้องเห็น bind=loopback (127.0.0.1) และ Connectivity check: ok
```
> ⚠️ **ห้ามเปิด Gateway ออกอินเทอร์เน็ต** ห้าม port forward พอร์ต 18789 และห้ามใช้ tunnel สาธารณะ (Tailscale Funnel, ngrok ฯลฯ)
> ถ้าจำเป็นต้องให้เครื่องอื่นใน LAN เปิด WebChat ได้ ให้ใช้ `--gateway-bind lan` ซึ่งต้องใช้ token (`openclaw gateway auth-token --show`)
> และเบราว์เซอร์ใหม่ต้องขออนุมัติ (device pairing) ก่อนทุกครั้ง

**7. ทดสอบ** (ไม่ขยับหุ่น)
```bash
openclaw agent --agent main -m "สถานะหุ่นตอนนี้เป็นอย่างไร (ยังไม่ต้องเคลื่อนที่)"
openclaw agent --agent main -m "ถ่ายภาพจากกล้องหุ่นด้วย capture_image แล้วบรรยายว่าเห็นอะไรบ้าง ไม่ต้องเคลื่อนที่"
```
แล้วลองใน WebChat ส่วนการสั่งให้หุ่นเคลื่อนที่ ให้ลองเมื่อวางหุ่นในที่โล่งแล้วเท่านั้น

**ปัญหาที่เจอบ่อย**

| อาการ | สาเหตุ | แก้ |
|---|---|---|
| `This model was not found` | โมเดลนี้ใช้กับ key นี้ไม่ได้ (เช่น `gemini-4-argon`, `gemini-2.5-flash`) | `openclaw models set google/gemini-3.5-flash-lite` |
| `Couldn't sign in to the AI service` | key ผิด, ถูกลบไปแล้ว หรือคัดลอกมาไม่ครบ | รัน onboard ใหม่ เลือก **Gemini API key** แล้วใช้ปุ่ม **Copy key** ใน AI Studio |
| `Couldn't connect to the AI service` / 503 | โมเดลมีคนใช้มาก (`gemini-3.5-flash`, `flash-latest` เป็นบ่อย) | ใช้ `gemini-3.5-flash-lite` หรือรอแล้วลองใหม่ |
| `Cannot admit ... exclusive offline state ownership` | คำสั่งนี้ต้องหยุด Gateway ก่อน | `systemctl --user stop openclaw-gateway` ทำเสร็จแล้ว `start` |
| agent ตอบว่าต่อหุ่นไม่ได้ `EHOSTUNREACH` | เครื่อง OpenClaw ไม่ได้อยู่ LAN เดียวกับหุ่น (VM ได้ IP คนละวง เช่น 10.x) | ตั้ง Network Adapter ของ VM เป็น **Bridged** |
| agent บอกว่าไม่มีเครื่องมือ `capture_image` | OpenClaw ยังใช้รายการเครื่องมือเก่า หรือ system prompt ยังไม่ได้เพิ่ม | ทำข้อ 5 ใหม่ แล้ว `openclaw mcp reload` |
| agent บรรยายภาพที่ไม่ตรงกับของจริง | Code Mode เปิดอยู่ ภาพไม่ถึงโมเดล โมเดลจึงเดาภาพเอง | `openclaw config set tools.codeMode false --json` |

## คำสั่งที่ใช้ประจำ

| ต้องการ | คำสั่ง |
|---|---|
| เริ่ม | `docker compose up -d` |
| หยุด | `docker compose down` |
| ดู log | `docker compose logs -f` |
| ดู log เฉพาะ lidar | `docker compose logs --tail 200 \| Select-String "udp_lidar"` |
| เข้า shell | `docker exec -it mtrobo bash` |
| **อัปเดตเป็นเวอร์ชันล่าสุด** | `git pull` และ `cd ros2ready; git pull; cd ..` แล้วรัน `docker compose pull --ignore-buildable` ตามด้วย `docker compose up -d --build --force-recreate` |

หลังติดตั้งครั้งแรกเสร็จ MTRobo จะเริ่มทำงานเองทุกครั้งที่เปิดเครื่อง หากไม่ต้องการให้เริ่มเอง ให้สั่ง `docker compose down`

---

## สถานะเครื่องหุ่น (พอร์ต 9092)

container `mtrobo` มีหน้าสถานะแบบอ่านอย่างเดียวที่ **http://localhost:9092/status** หน้าเว็บ MTRobo ใช้หน้านี้บอกว่าติดตรงไหน
เมื่อต่อหุ่นไม่ได้ หรือต่อได้แต่หุ่นไม่ขยับ เปิดในเบราว์เซอร์เครื่องนี้เพื่อดูเองก็ได้ รายการเรียงตามลำดับที่ควรแก้:

| ข้อ | ผ่านเมื่อ |
|---|---|
| rosbridge (9090) | พอร์ต 9090 เปิดอยู่ |
| micro-ROS agent (8888/udp) | โปรแกรม agent ทำงาน |
| ESP32 (/robot_status) | ได้ข้อมูลจากหุ่นภายใน 5 วินาที (ถ้าไม่ผ่าน: ดูจอ OLED หรือกดรีเซ็ต ESP32) |
| lidar (/scan) | ได้ข้อมูล lidar ภายใน 3 วินาที |
| mtrobo_manager | ตัวจัดการแผนที่ / นำทางทำงาน |

ถ้าเปิดหน้านี้ไม่ได้ แปลว่า Docker Desktop หรือ container `mtrobo` ไม่ทำงาน ให้ดู `docker ps` และ `docker logs --tail 30 mtrobo`
หน้านี้ไม่ใช้ `docker.sock` และสั่งงานใดๆ ไม่ได้

## แก้ปัญหา

| อาการ / ข้อความ | สาเหตุ | วิธีแก้ |
|---|---|---|
| `New-NetFirewallRule : Access is denied` | PowerShell ไม่ได้เปิดแบบ admin | เปิด PowerShell ด้วย **Run as administrator** แล้วรันใหม่ |
| `Bind for :::8888 failed: port is already allocated` | มี container อื่นใช้ port 8888 อยู่ เช่น `ros2_jazzy_rviz` ของคอร์ส ROS2 | ดูว่าตัวไหนใช้ด้วย `docker ps --format "table {{.Names}}\t{{.Ports}}"` แล้วหยุดด้วย `docker stop <ชื่อ>` และ `docker update --restart=no <ชื่อ>` จากนั้นรัน `docker compose up -d` ใหม่ |
| ไม่มี `session established` (หุ่นไม่เชื่อมต่อ) | IP หรือ firewall ไม่ถูกต้อง | เช็กว่า `AGENT_IP` ใน ESP32 ตรงกับ `ipconfig`, เปิด firewall port 8888 แล้ว, อยู่ Wi-Fi วงเดียวกัน แล้วกดรีเซ็ต ESP32 |
| หุ่นเชื่อมต่อได้ แต่ `ros2 topic echo /scan` ไม่มีข้อมูล | ยังไม่ได้เปิด firewall port **9999** | เปิด firewall UDP 9999 (ขั้นที่ 4) แล้วรีเซ็ต ESP32 |
| log ขึ้น `No LiDAR data from ESP32` | ข้อมูล lidar มาไม่ถึง | firewall 9999, หุ่นเปิดอยู่ไหม, แบตเตอรี่, Wi-Fi |
| log ขึ้น `Ignored UDP packet of ... bytes` | firmware lidar เป็นคนละเวอร์ชันกับตัวรับ | อัปเดต firmware ของ ESP32 |
| หน้าเว็บเชื่อมต่อไม่ได้ | firewall หรือ IP ไม่ถูกต้อง | เปิด firewall TCP 9090 ถ้าเปิดหน้าเว็บจากเครื่องอื่นให้ใช้ IP ของเครื่อง Windows ไม่ใช่ `localhost` |
| มือถือเปิด `:3000` ไม่ได้ | container หน้าเว็บไม่ทำงาน, firewall หรือ Wi-Fi เป็น Public | `docker compose ps` ต้องเห็น `mtrobo_web` เป็น `Up`, เปิด firewall (ขั้นที่ 4) และตั้ง Wi-Fi เป็น Private ถ้ารัน `npm run dev` อยู่ให้ปิดก่อน เพราะชนพอร์ต 3000 |
| มือถือเปิด `http://<IP>:3000` ไม่ได้ แต่บนเครื่อง Windows เปิด `localhost:3000` ได้ | ติดตั้ง Docker ซ้ำใน WSL Ubuntu (`docker.io` / `docker-ce`) ทำให้ `docker-proxy` ใน WSL เปิดพอร์ตไว้แค่ `127.0.0.1` | ใช้ Docker Desktop ชุดเดียว ปิด Docker ใน WSL ด้วย `sudo systemctl disable --now docker docker.socket containerd` แล้วรัน `docker compose up -d` ใหม่ |
| `docker compose up` ขึ้น `unable to prepare context: path "...ros2ready" not found` | ยังไม่ได้ดาวน์โหลด `ros2ready` | ทำขั้นที่ 3 ให้มีโฟลเดอร์ `ros2ready` ข้าง `docker-compose.yml` แล้วรัน `docker compose up -d --build` |
| `git clone` ros2ready ขึ้น `Repository not found` หรือขอ Username | บัญชี GitHub ไม่มีสิทธิ์อ่าน repo | ล็อกอิน GitHub ด้วยบัญชีที่ได้รับสิทธิ์ แล้ว clone ใหม่ |
| build หน้าเว็บขึ้น `SIGBUS` / `Bus error` | รัน `npm run build` ในโฟลเดอร์ที่ mount มาจาก `/mnt/d` | ใช้ `docker compose up -d --build web` ซึ่ง build ใน Dockerfile ไม่เจอปัญหานี้ ไม่ต้อง mount โฟลเดอร์ `ros2ready` เข้า container |
| `docker: command not found` หรือ `cannot connect to the Docker daemon` | Docker Desktop ยังไม่เปิด | เปิด Docker Desktop แล้วรอจนขึ้น **Engine running** |
| RViz ไม่เปิดหน้าต่าง | WSLg ยังไม่พร้อม | รัน `wsl --update` ใน PowerShell แบบ admin แล้วรีสตาร์ทเครื่อง |

ถ้ายังแก้ไม่ได้ ให้แนบผลของ `docker compose logs --tail 200` มาเมื่อขอความช่วยเหลือ
