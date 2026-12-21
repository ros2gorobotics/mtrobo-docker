#!/bin/sh
# เริ่ม OpenClaw Gateway (WebChat + Gemini) ใน container: ใส่ค่าจาก mtrobo.json5, คัดลอกคำสั่งหุ่นลง AGENTS.md แล้วเปิด Gateway
# ไม่แตะ API key / token: สองอย่างนี้มาจากขั้นตอน onboard (ดู README หัวข้อ "OpenClaw ใน Docker")
set -e
HERE=/mtrobo-openclaw
CFG="$HOME/.openclaw/openclaw.json"

# ยังไม่ onboard (ยังไม่มี token ของ Gateway หรือยังไม่มี key ของ Gemini): ไม่เปิด Gateway บอกวิธีแล้วรอ
# - token อยู่ใน openclaw.json
# - key ของ Gemini: OpenClaw 2026.12.16 เก็บใน ~/.openclaw/state/openclaw.sqlite ไม่อยู่ใน openclaw.json แล้ว
#   จึงถามจาก `openclaw models auth list` (แสดงแค่ชื่อโปรไฟล์ เช่น "[google/api_key]" ไม่แสดง key)
#   และยังรับ auth.profiles ใน openclaw.json แบบรุ่นเก่า (VM robot1) ด้วย
has_token() {
    python3 - "$CFG" <<'EOF'
import json, sys
try:
    c = json.load(open(sys.argv[1]))
except Exception:
    sys.exit(1)
sys.exit(0 if c.get("gateway", {}).get("auth", {}).get("token") else 1)
EOF
}
has_gemini() {
    if openclaw models auth list 2>/dev/null | grep -q '\[google/'; then
        return 0
    fi
    python3 - "$CFG" <<'EOF'
import json, sys
try:
    c = json.load(open(sys.argv[1]))
except Exception:
    sys.exit(1)
profiles = c.get("auth", {}).get("profiles", {}).values()
sys.exit(0 if any(p.get("provider") == "google" for p in profiles) else 1)
EOF
}
if ! { has_token && has_gemini; }
then
    echo "OpenClaw ยังไม่ได้ onboard (ยังไม่มี token ของ Gateway หรือ Gemini API key)"
    echo "รันบนเครื่องนี้ครั้งเดียว แล้วใส่ key เอง:"
    echo "  docker compose run --rm -it openclaw openclaw onboard --auth-choice gemini-api-key --mode local --gateway-bind lan --gateway-port 18789 --gateway-auth token --skip-daemon --skip-channels --skip-search --skip-skills --skip-health --skip-ui --tui"
    sleep 60
    exit 1
fi

openclaw config patch --file "$HERE/mtrobo.json5"

# คำสั่งเรื่องหุ่นใน AGENTS.md ของ workspace: แทนส่วนตั้งแต่ "## หุ่นยนต์ MTRobo" ถึงท้ายไฟล์ด้วยไฟล์จาก repo
python3 - "$CFG" /mtrobo-agents/AGENTS-mtrobo.md <<'EOF'
import json, os, sys
c = json.load(open(sys.argv[1]))
ws = c.get("agents", {}).get("entries", {}).get("main", {}).get("workspace") or os.path.expanduser("~/.openclaw/workspace")
os.makedirs(ws, exist_ok=True)
path = os.path.join(ws, "AGENTS.md")
mine = open(sys.argv[2], encoding="utf-8").read()
old = open(path, encoding="utf-8").read() if os.path.exists(path) else ""
head = old.split("## หุ่นยนต์ MTRobo")[0].rstrip()
new = (head + "\n\n" if head else "") + mine
if new != old:
    open(path, "w", encoding="utf-8").write(new)
    print(f"อัปเดตคำสั่งหุ่นใน {path}")
EOF

exec openclaw gateway
