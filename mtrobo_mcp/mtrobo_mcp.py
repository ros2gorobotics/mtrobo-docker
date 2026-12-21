#!/usr/bin/env python3
"""mtrobo_mcp: MCP server that lets an LLM agent drive MTRobo (work order 2026-12-20, item 1).

docs/requests/2026-12-20-llm-agent.md. Contract (result shape, tool names) is a DRAFT until the owner approves it.

Tools: move, turn, stop, get_status (item 1), capture_image (item 4, first part).
Every tool returns {"ok": bool, "result": {...}, "reason": "<Thai>"}; capture_image also returns the picture as MCP
image content (JPEG) so the LLM sees it. Pictures stay in memory only, never on disk (students may be in them).
Transport: MCP streamable-http on http://<host>:8000/mcp. The port is published by docker-compose on
MTROBO_MCP_BIND only (default 127.0.0.1): LAN at most, never the internet.

Safety, until the classroom hub (item 5) is in place:
  - speed clamped to 0.2 m/s and 0.8 rad/s (env can only lower it)
  - one motion at a time: a new move / turn while one runs gets ok:false; stop always works
  - no motion while a Nav2 goal runs, or when the ESP32's raw odometry (/odom/unfiltered) is stale: the EKF keeps
    publishing /odom after the micro-ROS agent stops, so /odom alone cannot tell that the robot link is gone
  - a motion stops and answers ok:false when either odometry goes stale, on timeout, or on stop
  - get_status: ready is false below 20 % battery
"""
import asyncio
import base64
import datetime
import io
import json
import logging
import math
import os
import time

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, ImageContent, TextContent, ToolAnnotations
from PIL import Image, UnidentifiedImageError

import robot as rb

log = logging.getLogger("mtrobo_mcp")
env = os.environ.get

HARD_MAX_LIN, HARD_MAX_ANG = 0.2, 0.8                          # m/s, rad/s: the work order's ceiling
MAX_LIN = min(HARD_MAX_LIN, float(env("MTROBO_MCP_MAX_LIN", HARD_MAX_LIN)))
MAX_ANG = min(HARD_MAX_ANG, float(env("MTROBO_MCP_MAX_ANG", HARD_MAX_ANG)))
MIN_LIN, MIN_ANG = 0.05, 0.3                                    # below this the wheels stall on the floor
DIST_TOL, ANG_TOL = 0.01, math.radians(1.5)
MOVE_TIMEOUT, TURN_TIMEOUT = 30.0, 30.0
ODOM_MAX_AGE = 0.5                                              # s: /odom (EKF) older = EKF stopped
RAW_MAX_AGE = 0.5                                               # s: /odom/unfiltered older = agent / ESP32 down
LOW_BATTERY = 20                                                # %: get_status ready false below this
RATE = 20.0                                                     # Hz control loop
HEADING_K = 2.5                                                 # move: rad/s of correction per rad of heading error
HEADING_MAX_W = 0.4                                             # move: rad/s cap on that correction
IMAGE_MAX_AGE = 2.0                                             # s: capture_image refuses an older picture
IMAGE_MAX_SIDE = 1024                                           # px: capture_image shrinks the long side to this
IMAGE_QUALITY = 80                                              # JPEG quality of the picture sent to the LLM

R: rb.Robot = None                                              # set in main()
busy = None                                                     # name of the running motion, or None
stop_seq = 0                                                    # bumped by stop; a motion ends when it changes


def res(ok: bool, reason: str, **result) -> dict:
    return {"ok": ok, "result": result, "reason": reason}


def logged(name, params, out):
    log.info(json.dumps({"tool": name, "params": params, "ok": out["ok"], "result": out["result"],
                         "reason": out["reason"]}, ensure_ascii=False))
    return out


def claim(name: str):
    """take the motion slot (synchronous: no await between the check and the set). reason (Thai) if taken"""
    global busy
    if busy is not None:
        return f"หุ่นกำลังทำคำสั่ง {busy} อยู่ ต้องรอให้เสร็จหรือสั่ง stop ก่อน"
    busy = name
    return None


async def preflight():
    """reason (Thai) why a motion cannot start now, or None. The caller holds the motion slot."""
    st = await asyncio.to_thread(R.machine_status)
    if st is not None:
        for cid, word in (("agent", "micro-ROS agent ไม่ทำงาน"), ("esp32", "ไม่มีข้อมูลจาก ESP32")):
            c = st.get(cid)
            if c is not None and not c.get("ok"):
                return f"{word}: {c.get('detail', '')}".rstrip(": ")
    raw = R.raw_age()
    if raw is None:
        return "ยังไม่มีข้อมูล /odom/unfiltered จาก ESP32 (micro-ROS agent หรือ ESP32 อาจหลุด)"
    if raw > RAW_MAX_AGE:
        return f"ไม่มีข้อมูลจาก ESP32 มา {raw:.1f} วินาที (micro-ROS agent หรือ ESP32 อาจหลุด)"
    o = R.odom_now()
    if o is None:
        return "ยังไม่มีข้อมูล /odom (EKF อาจไม่ทำงาน)"
    if o[0] > ODOM_MAX_AGE:
        return f"ข้อมูล /odom ค้างมา {o[0]:.1f} วินาที (EKF อาจไม่ทำงาน)"
    if R.nav_goal_active():
        return "Nav2 กำลังนำทางอยู่ สั่ง stop ก่อนถ้าต้องการขยับเอง"
    return None


async def settle():
    """zero velocity a few times so a lost message cannot leave the robot rolling"""
    for _ in range(3):
        R.halt()
        await asyncio.sleep(0.05)


async def run_motion(name: str, target: float, timeout: float, progress, command):
    """shared loop: progress(start, now) -> done so far (signed); command(remaining, start, now) -> (v, w).
    Returns (ok, reason, done, start pose, last pose). The caller holds the motion slot; it is released here."""
    global busy
    my_stop = stop_seq
    t0 = time.monotonic()
    start = R.odom_now()
    o = start
    done = 0.0
    try:
        while True:
            await asyncio.sleep(1.0 / RATE)
            if stop_seq != my_stop:
                return False, "ถูกสั่งหยุด (stop)", done, start, o
            raw = R.raw_age()
            if raw is None or raw > RAW_MAX_AGE:
                R.halt()
                return False, "ขาดข้อมูลจาก ESP32 ระหว่างเคลื่อนที่ (micro-ROS agent หรือ ESP32 อาจหลุด) สั่งหยุดแล้ว", done, start, o
            now = R.odom_now()
            if now is None or now[0] > ODOM_MAX_AGE:
                R.halt()
                return False, "ขาดข้อมูล /odom ระหว่างเคลื่อนที่ (EKF อาจไม่ทำงาน) หยุดหุ่นแล้ว", done, start, o
            o = now
            done = progress(start, o)
            remaining = target - done
            if abs(remaining) <= (DIST_TOL if name == "move" else ANG_TOL) or remaining * target < 0:
                return True, "", done, start, o
            if time.monotonic() - t0 > timeout:
                R.halt()
                return False, f"หมดเวลา {timeout:.0f} วินาที ยังไปไม่ถึง หยุดหุ่นแล้ว", done, start, o
            R.drive(*command(remaining, start, o))
    finally:
        R.halt()          # before any await: also runs when the client disconnects and the call is cancelled
        await settle()
        busy = None


def release():
    global busy
    busy = None


def check_number(x, lo, hi, what):
    if not isinstance(x, (int, float)) or not math.isfinite(x):
        return f"{what} ต้องเป็นตัวเลข"
    if not lo <= x <= hi:
        return f"{what} ต้องอยู่ระหว่าง {lo:g} ถึง {hi:g}"
    return None


server = MCPServer(
    name="mtrobo",
    instructions=("Tools to drive the MTRobo classroom robot. Call get_status before moving. Motions run one at a "
                  "time; stop works at any time. Every tool returns {ok, result, reason}; reason is Thai."),
)


@server.tool(description=(
    "Drive straight forward (positive) or backward (negative) by distance_m metres, -2..2, measured with "
    "wheel/IMU odometry, holding the start heading. Returns when done (ok true) or when stopped, timed out after "
    "30 s, or odometry was lost (ok false). Speed is capped at 0.2 m/s. Fails if another motion or a Nav2 goal is "
    "running. result.heading_change_deg and result.lateral_m report how far the robot turned and drifted sideways "
    "(odometry, + = left)."))
async def move(distance_m: float) -> dict:
    p = {"distance_m": distance_m}
    bad = check_number(distance_m, -2.0, 2.0, "distance_m")
    if bad:
        return logged("move", p, res(False, bad))
    if abs(distance_m) < DIST_TOL:
        return logged("move", p, res(True, "ระยะเท่ากับ 0 ไม่ต้องเคลื่อนที่", distance_m=0.0))
    why = claim("move")
    if why:
        return logged("move", p, res(False, why))
    my_stop = stop_seq
    why = await preflight()
    if not why and stop_seq != my_stop:
        why = "ถูกสั่งหยุด (stop) ก่อนเริ่มเคลื่อนที่"
    if why:
        release()
        return logged("move", p, res(False, why))

    def progress(s, o):   # distance along the start heading (signed)
        return (o[1] - s[1]) * math.cos(s[3]) + (o[2] - s[2]) * math.sin(s[3])

    def command(rem, s, o):
        v = max(MIN_LIN, min(MAX_LIN, 1.2 * abs(rem)))
        # heading hold: turn back toward the start yaw (EKF yaw = wheels + IMU); the yaw rate of a differential
        # drive does not depend on the sign of v, so the same correction works backward
        w = max(-HEADING_MAX_W, min(HEADING_MAX_W, HEADING_K * rb.wrap(s[3] - o[3])))
        return math.copysign(v, rem), w

    ok, why, done, s, o = await run_motion("move", distance_m, MOVE_TIMEOUT, progress, command)
    lateral = -(o[1] - s[1]) * math.sin(s[3]) + (o[2] - s[2]) * math.cos(s[3])   # + = left of the start line
    out = {"distance_m": round(done, 3), "requested_m": distance_m,
           "heading_change_deg": round(math.degrees(rb.wrap(o[3] - s[3])), 1), "lateral_m": round(lateral, 3)}
    return logged("move", p, res(ok, why or f"เคลื่อนที่ {done:.2f} m แล้ว", **out))


@server.tool(description=(
    "Turn in place by angle_deg degrees, -360..360; positive turns left (counter-clockwise), negative right. "
    "Measured with odometry yaw (EKF wheel + IMU). Returns when done (ok true) or when stopped, timed out after "
    "30 s, or odometry was lost (ok false). Turn speed is capped at 0.8 rad/s."))
async def turn(angle_deg: float) -> dict:
    p = {"angle_deg": angle_deg}
    bad = check_number(angle_deg, -360.0, 360.0, "angle_deg")
    if bad:
        return logged("turn", p, res(False, bad))
    target = math.radians(angle_deg)
    if abs(target) < ANG_TOL:
        return logged("turn", p, res(True, "มุมเท่ากับ 0 ไม่ต้องหมุน", angle_deg=0.0))
    why = claim("turn")
    if why:
        return logged("turn", p, res(False, why))
    my_stop = stop_seq
    why = await preflight()
    if not why and stop_seq != my_stop:
        why = "ถูกสั่งหยุด (stop) ก่อนเริ่มเคลื่อนที่"
    if why:
        release()
        return logged("turn", p, res(False, why))
    acc = {"sum": 0.0, "last": None}

    def progress(s, o):   # unwrapped yaw change, so 360 degree turns work
        last = s[3] if acc["last"] is None else acc["last"]
        acc["sum"] += rb.wrap(o[3] - last)
        acc["last"] = o[3]
        return acc["sum"]

    def command(rem, _s, _o):
        w = max(MIN_ANG, min(MAX_ANG, 1.5 * abs(rem)))
        return 0.0, math.copysign(w, rem)

    ok, why, done, _s, _o = await run_motion("turn", target, TURN_TIMEOUT, progress, command)
    deg = math.degrees(done)
    out = {"angle_deg": round(deg, 1), "requested_deg": angle_deg}
    return logged("turn", p, res(ok, why or f"หมุน {deg:.0f} องศาแล้ว", **out))


@server.tool(description=(
    "Stop the robot now: zero velocity, end the running move / turn (it returns ok false), and cancel every Nav2 "
    "goal. Always allowed, safe to call any time."),
    annotations=ToolAnnotations(idempotentHint=True, destructiveHint=False))
async def stop() -> dict:
    global stop_seq
    stop_seq += 1
    was = busy
    R.halt()
    asked = R.cancel_navigation()
    await settle()
    why = f"หยุดแล้ว (ยกเลิก {was})" if was else "หยุดแล้ว"
    return logged("stop", {}, res(True, why, stopped=was, nav_cancel_sent=asked))


@server.tool(description=(
    "Robot readiness: battery, micro-ROS agent, ESP32 link, lidar, odometry, Nav2 mode (idle / slam / nav) and "
    "whether a Nav2 goal runs, the map in use, and the motion running now. result.ready is true when the robot "
    "can move (false below 20 % battery). Read-only."),
    annotations=ToolAnnotations(readOnlyHint=True))
async def get_status() -> dict:
    st = await asyncio.to_thread(R.machine_status)
    snap = R.snapshot()
    o = R.odom_now()
    raw = R.raw_age()
    odom_ok = o is not None and o[0] <= ODOM_MAX_AGE and raw is not None and raw <= RAW_MAX_AGE

    def chk(cid):
        if st is None or cid not in st:
            return None
        return {"ok": bool(st[cid].get("ok")), "detail": st[cid].get("detail", "")}

    out = {
        "battery": snap["battery"],
        "agent": chk("agent"), "esp32": chk("esp32"), "lidar": chk("lidar"),
        "rosbridge": chk("rosbridge"), "manager": chk("manager"),
        "odom": {"ok": odom_ok, "age_s": round(o[0], 1) if o else None,
                 "esp32_age_s": round(raw, 1) if raw is not None else None},
        "nav2": {"mode": snap["mode"], "goal_active": R.nav_goal_active()},
        "map": snap["map"],
        "moving": busy,
    }
    problems = []
    if st is None:
        problems.append("อ่านสถานะเครื่องจาก :9092 ไม่ได้")
    else:
        names = {"agent": "micro-ROS agent", "esp32": "ESP32", "lidar": "ไลดาร์"}
        problems += [f"{n} ไม่พร้อม" for cid, n in names.items() if out[cid] and not out[cid]["ok"]]
    if not odom_ok:
        problems.append("ไม่มีข้อมูล odometry จาก ESP32" if raw is None or raw > RAW_MAX_AGE else "ไม่มีข้อมูล /odom")
    b = snap["battery"]
    low_battery = bool(b and b["percent"] is not None and b["percent"] < LOW_BATTERY)
    if low_battery:
        problems.append(f"แบตเตอรี่ต่ำ {b['percent']}% (ต่ำกว่า {LOW_BATTERY}%)")
    if busy:
        problems.append(f"กำลังทำคำสั่ง {busy} อยู่")
    if out["nav2"]["goal_active"]:
        problems.append("Nav2 กำลังนำทางอยู่")
    agent_ok = out["agent"] is None or out["agent"]["ok"]
    out["ready"] = odom_ok and agent_ok and not low_battery and busy is None and not out["nav2"]["goal_active"]
    why = "; ".join(problems) or "พร้อมใช้งาน"
    return logged("get_status", {}, res(True, why, **out))


def to_jpeg(data: bytes):
    """camera bytes -> (JPEG bytes, width, height) with the long side at most IMAGE_MAX_SIDE; all in memory"""
    with Image.open(io.BytesIO(data)) as im:
        im = im.convert("RGB")
        im.thumbnail((IMAGE_MAX_SIDE, IMAGE_MAX_SIDE))           # only shrinks, keeps the aspect ratio
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=IMAGE_QUALITY)
        return buf.getvalue(), im.width, im.height


def image_reply(out: dict, jpeg: bytes = None) -> CallToolResult:
    content = [TextContent(type="text", text=json.dumps(out, ensure_ascii=False))]
    if jpeg is not None:
        content.append(ImageContent(type="image", data=base64.b64encode(jpeg).decode(), mime_type="image/jpeg"))
    return CallToolResult(content=content, structured_content=out)


@server.tool(description=(
    "Take the latest picture from the robot's camera (/camera/image/compressed) and return it as a JPEG image "
    "you can look at, plus result.image_time (UTC, ISO 8601), width and height. The picture must be newer than "
    "2 s, otherwise ok is false and there is no image. Long side at most 1024 px. Read-only: the robot does not move."),
    annotations=ToolAnnotations(readOnlyHint=True), structured_output=False)
async def capture_image() -> CallToolResult:
    img = R.latest_image()
    if img is None or img[0] > IMAGE_MAX_AGE:
        age = None if img is None else round(img[0], 1)
        why = "ไม่มีภาพจากกล้อง" if img is None else f"ไม่มีภาพจากกล้อง (ภาพล่าสุดเก่า {age} วินาที)"
        return image_reply(logged("capture_image", {}, res(False, why, image_age_s=age)))
    age, stamp, fmt, data = img
    try:
        jpeg, w, h = await asyncio.to_thread(to_jpeg, data)
    except (UnidentifiedImageError, OSError, ValueError):
        return image_reply(logged("capture_image", {}, res(False, "ภาพจากกล้องเปิดไม่ได้ (ไฟล์เสียหาย)",
                                                           format=fmt, bytes=len(data))))
    when = datetime.datetime.fromtimestamp(stamp, datetime.timezone.utc).isoformat(timespec="milliseconds") \
        if stamp > 0 else None
    out = logged("capture_image", {}, res(True, "ถ่ายภาพแล้ว", image_time=when, width=w, height=h,
                                          image_age_s=round(age, 2)))
    return image_reply(out, jpeg)


def main():
    global R
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    R = rb.start()
    # Host headers accepted (DNS rebinding protection): this machine, the published IP, and any extra names
    hosts = ["127.0.0.1:*", "localhost:*"]
    bind = env("MTROBO_MCP_BIND", "").strip()
    if bind and bind not in ("127.0.0.1", "0.0.0.0"):
        hosts.append(f"{bind}:*")
    hosts += [h.strip() for h in env("MTROBO_MCP_ALLOWED_HOSTS", "").split(",") if h.strip()]
    origins = [h.strip() for h in env("MTROBO_MCP_ALLOWED_ORIGINS", "").split(",") if h.strip()]
    port = int(env("MTROBO_MCP_PORT", "8000"))
    log.info(f"MCP on :{port}/mcp, allowed hosts {hosts}, max {MAX_LIN} m/s {MAX_ANG} rad/s")
    server.run("streamable-http", host="0.0.0.0", port=port, streamable_http_path="/mcp",
               transport_security=TransportSecuritySettings(allowed_hosts=hosts, allowed_origins=origins))


if __name__ == "__main__":
    main()
