#!/usr/bin/env python3
"""mtrobo_mcp: MCP server that lets an LLM agent drive MTRobo (work order 2026-12-20, item 1).

docs/requests/2026-12-20-llm-agent.md. Contract (result shape, tool names) is a DRAFT until the owner approves it.

Tools: move, turn, stop, get_status (item 1), capture_image (item 4, first part),
find_object / follow_object (follow a coloured object with the camera; owner's request 2026-12-21),
list_places / go_to (item 2: the map's "stations" from mtrobo_manager, Nav2 NavigateToPose),
wait_for_change (wait on the robot until something new shows in front of the camera, then return that picture).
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
  - follow_object: slower (0.15 m/s forward, 0.1 m/s back), stops when the object is lost or the camera stops,
    and never drives toward something the lidar sees closer than FOLLOW_FRONT_STOP / FOLLOW_REAR_STOP
  - go_to: Nav2 speed limited to GOTO_MAX_LIN (0.2 m/s) on /speed_limit while it runs; cancelled on stop, timeout,
    or when the ESP32's odometry stops
"""
import asyncio
import base64
import datetime
import difflib
import io
import json
import logging
import math
import os
import re
import subprocess
import time

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from action_msgs.msg import GoalStatus
from mcp.types import CallToolResult, ImageContent, TextContent, ToolAnnotations
import cv2
import numpy as np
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

# follow_object: colour ranges in OpenCV HSV (H 0..179). Red wraps around 0.
COLORS = {
    "red": [((0, 120, 70), (8, 255, 255)), ((170, 120, 70), (179, 255, 255))],
    "orange": [((9, 120, 90), (20, 255, 255))],
    "yellow": [((21, 100, 90), (34, 255, 255))],
    "green": [((40, 80, 50), (85, 255, 255))],
    "blue": [((95, 120, 50), (128, 255, 255))],
}
COLOR_TH = {"red": "แดง", "orange": "ส้ม", "yellow": "เหลือง", "green": "เขียว", "blue": "น้ำเงิน"}
DETECT_WIDTH = 320                  # px: pictures are shrunk to this before looking for the colour
MIN_AREA = 0.002                    # fraction of the picture: smaller blobs are noise
FOLLOW_MAX_LIN, FOLLOW_MAX_BACK = min(MAX_LIN, 0.15), min(MAX_LIN, 0.10)   # m/s
FOLLOW_MAX_ANG = min(MAX_ANG, 0.6)  # rad/s
FOLLOW_K_W = 1.6                    # rad/s per unit of horizontal offset (offset -0.5..0.5)
FOLLOW_K_V = 1.0                    # m/s per unit of width error
FOLLOW_X_DEADBAND = 0.06            # offset this small: no turning
FOLLOW_W_DEADBAND = 0.03            # width error this small: no driving
FOLLOW_TURN_FIRST = 0.3             # offset bigger than this: turn only, do not drive
FOLLOW_LOST_S = 1.5                 # s without seeing the object: stop and end
FOLLOW_FRAME_HOLD_S = 0.6           # s: newest picture older than this -> stand still until a new one comes
FOLLOW_FRONT_STOP = float(env("MTROBO_MCP_FOLLOW_FRONT_STOP", "0.35"))   # m from the lidar, front +-30 deg
FOLLOW_REAR_STOP = float(env("MTROBO_MCP_FOLLOW_REAR_STOP", "0.40"))     # m from the lidar, back +-30 deg
TARGET_WIDTH = float(env("MTROBO_MCP_FOLLOW_WIDTH", "0.25"))   # keep the object this wide in the picture
GOTO_TIMEOUT = 180.0                # s
GOTO_MAX_LIN = min(MAX_LIN, 0.2)    # m/s: Nav2 speed limit while go_to runs (Nav2 is configured for 0.25)
SCAN_MAX_AGE = 1.0                  # s: older lidar data -> no driving forward or back (turning still allowed)
# wait_for_change: a picture counts as changed when this share of its pixels differs from the first picture by
# more than CHANGE_PIXEL (0..255, grey, after blur) on CHANGE_FRAMES pictures in a row; then it waits for the
# scene to hold still (two pictures in a row nearly the same) for at most SETTLE_S, so a hand sign is fully up
CHANGE_WIDTH = 160
CHANGE_PIXEL = 30
CHANGE_FRAC = float(env("MTROBO_MCP_CHANGE_FRAC", "0.03"))
CHANGE_FRAMES = 2
STILL_FRAC = 0.01
SETTLE_S = 1.5
WAIT_MAX_S = 180.0                  # s
# go_to watch_signs: places with writing = lines of text found from their edges (any background) plus flat blobs
# of a board colour (SIGN_BOARDS, HSV, at least SIGN_MIN_AREA of the picture); the biggest SIGN_MAX_BOXES are cut
# out, enlarged (never shrunk), made black on white and read with Tesseract
# (Thai + English, in memory through stdin). A sign counts when the same word is read on SIGN_FRAMES reads in a
# row. Tone and vowel marks are ignored and a near match (SIGN_MATCH) is enough, because OCR often misses them.
SIGN_BOARDS = [
    [((0, 100, 60), (10, 255, 255)), ((165, 100, 60), (179, 255, 255))],    # red
    [((18, 100, 100), (35, 255, 255))],                                      # yellow
    [((95, 120, 50), (128, 255, 255))],                                      # blue
    [((40, 80, 50), (85, 255, 255))],                                        # green
    [((0, 0, 200), (179, 40, 255))],                                         # white
]
SIGN_MIN_AREA = float(env("MTROBO_MCP_SIGN_AREA", "0.004"))
SIGN_TEXT_MIN_H = 0.025             # lines of writing lower than this share of the picture height are not read
SIGN_OCR_H = 120                    # px: smaller lines of writing are enlarged to about this height before OCR
SIGN_BOARD_H = 200                  # px: whole boards are scaled to this height before OCR
SIGN_MAX_WIDTH = 1280               # px: bigger pictures are shrunk to this first
SIGN_MAX_BOXES = 6                  # at most this many places read per picture (~0.1-0.3 s each)
SIGN_FRAMES = 2
SIGN_MATCH = 0.75
SIGN_WORDS_MAX = 5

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


def grey_small(data: bytes):
    """camera bytes -> small blurred grey picture (numpy) for comparing, or None if it is not a picture"""
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE)
    if img is None:
        return None
    h, w = img.shape[:2]
    img = cv2.resize(img, (CHANGE_WIDTH, max(1, round(h * CHANGE_WIDTH / w))), interpolation=cv2.INTER_AREA)
    return cv2.GaussianBlur(img, (5, 5), 0)


def changed_share(a, b) -> float:
    """share of pixels that differ by more than CHANGE_PIXEL (0..1)"""
    if a is None or b is None or a.shape != b.shape:
        return 1.0
    return float(np.count_nonzero(cv2.absdiff(a, b) > CHANGE_PIXEL)) / a.size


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


def detect(data: bytes, color: str):
    """look for the biggest blob of a colour. None if none; else {x: centre -0.5 (left) .. 0.5 (right),
    width: blob width / picture width, area: blob area / picture area}. In memory only."""
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("not a picture")
    h, w = img.shape[:2]
    if w > DETECT_WIDTH:
        img = cv2.resize(img, (DETECT_WIDTH, round(h * DETECT_WIDTH / w)), interpolation=cv2.INTER_AREA)
        h, w = img.shape[:2]
    hsv = cv2.cvtColor(cv2.GaussianBlur(img, (5, 5), 0), cv2.COLOR_BGR2HSV)
    mask = None
    for lo, hi in COLORS[color]:
        m = cv2.inRange(hsv, np.array(lo, np.uint8), np.array(hi, np.uint8))
        mask = m if mask is None else cv2.bitwise_or(mask, m)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    c = max(contours, key=cv2.contourArea)
    area = cv2.contourArea(c) / (w * h)
    if area < MIN_AREA:
        return None
    x, y, bw, bh = cv2.boundingRect(c)
    return {"x": round((x + bw / 2) / w - 0.5, 3), "width": round(bw / w, 3), "area": round(area, 4)}


def where(d) -> str:
    if d["x"] < -0.15:
        return "ทางซ้าย"
    if d["x"] > 0.15:
        return "ทางขวา"
    return "ตรงหน้า"


COLOR_ARG = "red | orange | yellow | green | blue"


def check_color(color):
    if color not in COLORS:
        return f"color ต้องเป็นหนึ่งใน {COLOR_ARG}"
    return None


@server.tool(description=(
    "Look for an object of one colour (red, orange, yellow, green, blue) in the latest camera picture. "
    "result.found, result.x (-0.5 left .. 0.5 right of the picture centre), result.width (object width / picture "
    "width: bigger = closer). Read-only: the robot does not move. Use it before follow_object."),
    annotations=ToolAnnotations(readOnlyHint=True))
async def find_object(color: str) -> dict:
    p = {"color": color}
    bad = check_color(color)
    if bad:
        return logged("find_object", p, res(False, bad))
    img = R.image_with_seq()
    if img is None or img[1] > IMAGE_MAX_AGE:
        return logged("find_object", p, res(False, "ไม่มีภาพจากกล้อง"))
    try:
        d = await asyncio.to_thread(detect, img[2], color)
    except ValueError:
        return logged("find_object", p, res(False, "ภาพจากกล้องเปิดไม่ได้ (ไฟล์เสียหาย)"))
    name = COLOR_TH[color]
    if d is None:
        return logged("find_object", p, res(True, f"ไม่เห็นวัตถุสี{name}ในภาพ", found=False))
    return logged("find_object", p, res(True, f"เห็นวัตถุสี{name}{where(d)}", found=True, **d))


@server.tool(description=(
    "Follow an object of one colour (red, orange, yellow, green, blue) with the camera for duration_s seconds "
    "(5..120, default 30): turns left / right to keep it in the middle of the picture, drives forward when it is "
    "far and backward when it is too close. Ends ok true when the time is up; ok false when the object is lost "
    "for 1.5 s, the camera or odometry stops, or on stop. Will not drive toward an obstacle the lidar sees "
    "(it keeps turning). Slow: at most 0.15 m/s forward, 0.1 m/s back. Fails if another motion or a Nav2 goal "
    "runs, or the object is not in the picture at the start. Call get_status and find_object first."))
async def follow_object(color: str, duration_s: float = 30.0) -> dict:
    global busy
    p = {"color": color, "duration_s": duration_s}
    bad = check_color(color) or check_number(duration_s, 5.0, 120.0, "duration_s")
    if bad:
        return logged("follow_object", p, res(False, bad))
    name = COLOR_TH[color]
    why = claim("follow_object")
    if why:
        return logged("follow_object", p, res(False, why))
    my_stop = stop_seq
    why = await preflight()
    first = R.image_with_seq()
    if not why and (first is None or first[1] > IMAGE_MAX_AGE):
        why = "ไม่มีภาพจากกล้อง"
    if not why:
        try:
            if await asyncio.to_thread(detect, first[2], color) is None:
                why = f"ไม่เห็นวัตถุสี{name}ในภาพ จึงยังไม่เริ่มติดตาม"
        except ValueError:
            why = "ภาพจากกล้องเปิดไม่ได้ (ไฟล์เสียหาย)"
    if not why and stop_seq != my_stop:
        why = "ถูกสั่งหยุด (stop) ก่อนเริ่มเคลื่อนที่"
    if why:
        release()
        return logged("follow_object", p, res(False, why))

    t0 = time.monotonic()
    start = R.odom_now()
    seen_t = t0
    last_seq = None
    last = None                  # last detection
    v = w = 0.0
    stats = {"frames": 0, "seen": 0, "blocked": 0, "no_scan": 0}
    ok, why = True, ""
    try:
        while True:
            await asyncio.sleep(1.0 / RATE)
            now = time.monotonic()
            if stop_seq != my_stop:
                ok, why = False, "ถูกสั่งหยุด (stop)"
                break
            raw, o = R.raw_age(), R.odom_now()
            if raw is None or raw > RAW_MAX_AGE or o is None or o[0] > ODOM_MAX_AGE:
                ok, why = False, "ขาดข้อมูล odometry ระหว่างติดตาม (micro-ROS agent หรือ ESP32 อาจหลุด) หยุดหุ่นแล้ว"
                break
            if now - t0 >= duration_s:
                why = f"ติดตามวัตถุสี{name}ครบ {duration_s:g} วินาทีแล้ว"
                break
            img = R.image_with_seq()
            if img is None or img[1] > FOLLOW_LOST_S:   # checked before "lost": no picture is not a lost object
                ok, why = False, "ไม่มีภาพจากกล้องระหว่างติดตาม หยุดหุ่นแล้ว"
                break
            if img[0] != last_seq:            # a new picture: look again and work out the speeds
                last_seq = img[0]
                stats["frames"] += 1
                try:
                    d = await asyncio.to_thread(detect, img[2], color)
                except ValueError:
                    d = None
                if d is not None:
                    stats["seen"] += 1
                    seen_t, last = now, d
                    ex, ew = d["x"], TARGET_WIDTH - d["width"]
                    w = 0.0 if abs(ex) < FOLLOW_X_DEADBAND else max(-FOLLOW_MAX_ANG, min(FOLLOW_MAX_ANG, -FOLLOW_K_W * ex))
                    v = 0.0 if abs(ew) < FOLLOW_W_DEADBAND or abs(ex) > FOLLOW_TURN_FIRST else FOLLOW_K_V * ew
                    v = max(-FOLLOW_MAX_BACK, min(FOLLOW_MAX_LIN, v))
                    if v and abs(v) < MIN_LIN:
                        v = math.copysign(MIN_LIN, v)
                    if not v and w and abs(w) < MIN_ANG:
                        w = math.copysign(MIN_ANG, w)      # turning in place needs this much to move at all
                else:
                    v = w = 0.0
            if now - seen_t > FOLLOW_LOST_S:
                ok, why = False, f"มองไม่เห็นวัตถุสี{name}แล้ว หยุดหุ่นแล้ว"
                break
            cv, cw = (v, w) if img[1] <= FOLLOW_FRAME_HOLD_S else (0.0, 0.0)
            if cv:
                ob = R.obstacle(0.0 if cv > 0 else 180.0, 30.0)
                limit = FOLLOW_FRONT_STOP if cv > 0 else FOLLOW_REAR_STOP
                if ob is None or ob[0] > SCAN_MAX_AGE:
                    cv = 0.0
                    stats["no_scan"] += 1
                elif ob[1] < limit:
                    cv = 0.0
                    stats["blocked"] += 1
            R.drive(cv, cw)
    finally:
        R.halt()
        await settle()
        busy = None
    o = R.odom_now()
    moved = math.hypot(o[1] - start[1], o[2] - start[2]) if o and start else None
    out = {"color": color, "seconds": round(time.monotonic() - t0, 1), "frames": stats["frames"],
           "frames_seen": stats["seen"], "blocked_by_lidar_s": round(stats["blocked"] / RATE, 1),
           "no_lidar_s": round(stats["no_scan"] / RATE, 1),
           "moved_m": round(moved, 2) if moved is not None else None,
           "heading_change_deg": round(math.degrees(rb.wrap(o[3] - start[3])), 1) if o and start else None,
           "last_seen": last}
    if ok and stats["no_scan"]:
        why += " (ไม่มีข้อมูลไลดาร์ จึงหมุนตามได้อย่างเดียว ไม่เดินหน้าหรือถอยหลัง)"
    return logged("follow_object", p, res(ok, why, **out))


@server.tool(description=(
    "Wait, with the robot standing still, until something new appears in front of the camera (for example a "
    "person raising a hand sign or holding up a card), then return that picture as a JPEG image so you can check "
    "it, like capture_image. timeout_s 5..180 (default 60). result.changed is false when nothing changed before "
    "the time ran out (then there is no image). If the picture does not show what you wait for, call "
    "wait_for_change again: each call compares with the picture at its own start. Ends ok false on stop or when "
    "the camera stops. Uses the motion slot, so the robot cannot be moved while it waits."),
    structured_output=False)
async def wait_for_change(timeout_s: float = 60.0) -> CallToolResult:
    global busy
    p = {"timeout_s": timeout_s}
    bad = check_number(timeout_s, 5.0, WAIT_MAX_S, "timeout_s")
    if bad:
        return image_reply(logged("wait_for_change", p, res(False, bad)))
    first = R.image_with_seq()
    if first is None or first[1] > IMAGE_MAX_AGE:
        return image_reply(logged("wait_for_change", p, res(False, "ไม่มีภาพจากกล้อง")))
    base = await asyncio.to_thread(grey_small, first[2])
    if base is None:
        return image_reply(logged("wait_for_change", p, res(False, "ภาพจากกล้องเปิดไม่ได้ (ไฟล์เสียหาย)")))
    why = claim("wait_for_change")
    if why:
        return image_reply(logged("wait_for_change", p, res(False, why)))
    my_stop = stop_seq
    t0 = time.monotonic()
    seq, run, share = first[0], 0, 0.0
    hit = None                                   # (bytes, share) of the picture that changed
    ok, why = True, ""
    try:
        while True:
            await asyncio.sleep(0.05)
            if stop_seq != my_stop:
                ok, why = False, "ถูกสั่งหยุด (stop)"
                break
            if time.monotonic() - t0 > timeout_s:
                why = f"ไม่มีอะไรเปลี่ยนหน้ากล้องภายใน {timeout_s:g} วินาที"
                break
            img = R.image_with_seq()
            if img is None or img[1] > IMAGE_MAX_AGE:
                ok, why = False, "ไม่มีภาพจากกล้องระหว่างรอ"
                break
            if img[0] == seq:
                continue
            seq = img[0]
            g = await asyncio.to_thread(grey_small, img[2])
            share = changed_share(base, g)
            run = run + 1 if share >= CHANGE_FRAC else 0
            if run >= CHANGE_FRAMES:
                hit = (img[2], share)
                break
        if hit is not None:                      # let the scene hold still, so the sign is fully up
            last, t_settle = await asyncio.to_thread(grey_small, hit[0]), time.monotonic()
            while time.monotonic() - t_settle < SETTLE_S and stop_seq == my_stop:
                await asyncio.sleep(0.05)
                img = R.image_with_seq()
                if img is None or img[0] == seq or img[1] > IMAGE_MAX_AGE:
                    continue
                seq = img[0]
                g = await asyncio.to_thread(grey_small, img[2])
                if changed_share(base, g) >= CHANGE_FRAC:
                    hit = (img[2], changed_share(base, g))
                    if changed_share(last, g) < STILL_FRAC:
                        break
                last = g
            if stop_seq != my_stop:
                ok, why, hit = False, "ถูกสั่งหยุด (stop)", None
    finally:
        busy = None
    waited = round(time.monotonic() - t0, 1)
    if hit is None:
        return image_reply(logged("wait_for_change", p, res(ok, why, changed=False, waited_s=waited)))
    try:
        jpeg, w, h = await asyncio.to_thread(to_jpeg, hit[0])
    except (UnidentifiedImageError, OSError, ValueError):
        return image_reply(logged("wait_for_change", p, res(False, "ภาพจากกล้องเปิดไม่ได้ (ไฟล์เสียหาย)",
                                                             changed=True, waited_s=waited)))
    out = logged("wait_for_change", p, res(True, f"มีบางอย่างเปลี่ยนหน้ากล้องหลังรอ {waited:g} วินาที ดูภาพเพื่อตรวจ",
                                           changed=True, waited_s=waited, change=round(hit[1], 3),
                                           width=w, height=h))
    return image_reply(out, jpeg)


def place_list(stations) -> list:
    """mtrobo_manager stations -> [{name, label, x, y, yaw}] (name = station id, label = station name)"""
    out = []
    for st in stations:
        try:
            out.append({"name": str(st.get("id", "")), "label": str(st.get("name", "")),
                        "x": round(float(st["x"]), 3), "y": round(float(st["y"]), 3),
                        "yaw_deg": round(math.degrees(float(st.get("yaw", 0.0))), 1)})
        except (KeyError, TypeError, ValueError):
            continue
    return out


def current_places():
    """(map, places, reason): reason (Thai) is set when there is no map with places to use"""
    mode = R.snapshot()["mode"]
    if mode != "nav":
        now = {"slam": "ทำแผนที่ (SLAM)", "idle": "ว่าง", None: "ไม่ทราบ (ไม่มีข้อมูล /mtrobo/mode)"}.get(mode, mode)
        return None, [], f"Nav2 ยังไม่ได้นำทางด้วยแผนที่ (โหมดตอนนี้: {now}) ต้องเปิดโหมดนำทางพร้อมแผนที่จากเว็บก่อน"
    pl = R.places()
    if pl is None or not pl[0]:
        return None, [], "ยังไม่ได้รับรายชื่อจุดของแผนที่จาก mtrobo_manager (/mtrobo/stations)"
    return pl[0], place_list(pl[1]), ""


def names_of(places) -> str:
    return ", ".join(f"{p['name']} ({p['label']})" for p in places) or "ไม่มีจุดที่ตั้งชื่อไว้"


@server.tool(description=(
    "List the named places of the map Nav2 is using now (set on the MTRobo web as stations). Each place has name "
    "(id), label (Thai name), x, y (m, map frame) and yaw_deg. Use go_to with a name or label from this list only; "
    "never guess coordinates. Read-only."),
    annotations=ToolAnnotations(readOnlyHint=True))
async def list_places() -> dict:
    m, places, why = current_places()
    if why:
        return logged("list_places", {}, res(False, why, places=[]))
    return logged("list_places", {}, res(True, f"แผนที่ {m} มี {len(places)} จุด", map=m, places=places))


THAI_MARKS = re.compile("[\u0e31\u0e34-\u0e3a\u0e47-\u0e4e\\s]")


def sign_key(text: str) -> str:
    """text for matching: no spaces, no Thai tone / vowel marks above or below, lower case"""
    return THAI_MARKS.sub("", text).casefold()


def sign_match(read: str, words) -> str:
    """the first word that the OCR text contains (near match allowed), or None"""
    r = sign_key(read)
    for w in words:
        k = sign_key(w)
        if not k:
            continue
        if k in r:
            return w
        if len(k) >= 4 and len(r) >= len(k) - 1:
            for n in (len(k) - 1, len(k), len(k) + 1):
                if any(difflib.SequenceMatcher(None, k, r[i:i + n]).ratio() >= SIGN_MATCH
                       for i in range(0, max(1, len(r) - n + 1))):
                    return w
    return None


def ocr(img) -> str:
    """Tesseract on a picture in memory (PNG through stdin, text through stdout)"""
    ok, png = cv2.imencode(".png", img)
    if not ok:
        return ""
    try:
        r = subprocess.run(["tesseract", "stdin", "stdout", "-l", "tha+eng", "--psm", "6"], input=png.tobytes(),
                           capture_output=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return r.stdout.decode("utf-8", "replace").replace("\n", " ").strip()


def read_signs(data: bytes) -> str:
    """text on the biggest sign boards in the picture, joined with ' | ' ('' if none). In memory only."""
    try:
        return _read_signs(data)
    except cv2.error:
        return ""


def sign_boxes(img):
    """[(box, is_board)]: places in the picture that may hold sign writing, biggest first: lines of text found from their edges (any
    background: printed paper on a wall, a white board) plus flat blobs of a board colour (SIGN_BOARDS)"""
    h, w = img.shape[:2]
    out = []
    grey = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    grad = cv2.morphologyEx(grey, cv2.MORPH_GRADIENT, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)))
    _, edges = cv2.threshold(grad, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    lines = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (max(9, w // 40), 3)))
    for c in cv2.findContours(lines, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, bw, bh = cv2.boundingRect(c)
        if bh < SIGN_TEXT_MIN_H * h or bh > h / 3 or bw < 1.2 * bh or bw > 0.9 * w:
            continue
        density = cv2.countNonZero(edges[y:y + bh, x:x + bw]) / float(bw * bh)
        if not 0.15 <= density <= 0.8:                                   # writing: many edges, not a solid block
            continue
        p = int(bh * 0.4)                                               # room for Thai marks above and below
        out.append((bw * bh, (max(0, x - p), max(0, y - p), min(w, x + bw + p) - max(0, x - p),
                              min(h, y + bh + p) - max(0, y - p)), False))
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    for ranges in SIGN_BOARDS:
        m = None
        for lo, hi in ranges:
            x = cv2.inRange(hsv, np.array(lo, np.uint8), np.array(hi, np.uint8))
            m = x if m is None else cv2.bitwise_or(m, x)
        m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
        for c in cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
            x, y, bw, bh = cv2.boundingRect(c)
            if not SIGN_MIN_AREA * w * h <= bw * bh <= 0.7 * w * h or not 0.3 <= bw / bh <= 4:
                continue
            if cv2.contourArea(cv2.convexHull(c)) < 0.6 * bw * bh:          # boards are filled shapes
                continue
            out.append((bw * bh, (x, y, bw, bh), True))
    return [(b, board) for _, b, board in sorted(out, reverse=True)]


def split(grey) -> float:
    """how well Otsu splits a grey picture into two tones (between-class variance / total variance, 0..1)"""
    t, _ = cv2.threshold(grey, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    lo, hi = grey[grey <= t], grey[grey > t]
    var = float(grey.var())
    if not lo.size or not hi.size or var <= 0:
        return 0.0
    return lo.size * hi.size / float(grey.size) ** 2 * (float(hi.mean()) - float(lo.mean())) ** 2 / var


def level(bw_img):
    """black writing on white -> [the same turned so its line of letters is level, and that upside down]; letters
    = dark blobs of a sensible size not touching the edge. [bw_img] if there are not two letters to go by."""
    h, w = bw_img.shape[:2]
    n, labels, stats, cent = cv2.connectedComponentsWithStats(255 - bw_img)
    keep = [i for i in range(1, n)
            if 0.08 * h <= max(stats[i][2], stats[i][3]) <= 0.7 * h and stats[i][4] >= 20
            and stats[i][0] > 0 and stats[i][1] > 0 and stats[i][0] + stats[i][2] < w and stats[i][1] + stats[i][3] < h]
    if len(keep) < 2:
        return [bw_img]
    pts = [cent[i] for i in keep]
    small = [i for i in range(1, n) if stats[i][4] >= 4 and max(stats[i][2], stats[i][3]) < 0.08 * h]
    letters = np.isin(labels, keep + small)       # the letters and their marks only: no ring, edge or corners
    bw_img = np.where(letters, 0, 255).astype(np.uint8)
    vx, vy = cv2.fitLine(np.array(pts, np.float32), cv2.DIST_L2, 0, 0.01, 0.01)[:2].ravel()
    angle = math.degrees(math.atan2(float(vy), float(vx)))
    side = int(math.hypot(w, h)) + 4                                   # room so nothing is cut when turned
    big = cv2.copyMakeBorder(bw_img, (side - h) // 2, side - h - (side - h) // 2, (side - w) // 2,
                             side - w - (side - w) // 2, cv2.BORDER_CONSTANT, value=255)
    out = big if abs(angle) < 2 else cv2.warpAffine(big, cv2.getRotationMatrix2D((side / 2, side / 2), angle, 1.0),
                                                     (side, side), flags=cv2.INTER_NEAREST, borderValue=255)
    return [out, cv2.rotate(out, cv2.ROTATE_180)]


def ocr_box(img, box, board: bool) -> str:
    """read one place: a line of writing is enlarged to about SIGN_OCR_H (never shrunk); a whole board is scaled
    to SIGN_BOARD_H high (its writing is then a readable size), its writing levelled and also read upside down
    (camera mounted turned, sign held tilted)"""
    x, y, bw, bh = box
    part = img[y:y + bh, x:x + bw]
    # grey, or the darkest channel (white writing on a red / blue / green board): the one that splits best
    crop = max((cv2.cvtColor(part, cv2.COLOR_BGR2GRAY), part.min(axis=2)), key=split) if board else \
        cv2.cvtColor(part, cv2.COLOR_BGR2GRAY)
    k = SIGN_BOARD_H / bh if board else min(4.0, max(1.0, SIGN_OCR_H / bh))
    if k != 1:
        crop = cv2.resize(crop, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC if k > 1 else cv2.INTER_AREA)
    _, bw_img = cv2.threshold(crop, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    if np.count_nonzero(bw_img) < bw_img.size / 2:                         # make it dark writing on light
        bw_img = 255 - bw_img
    texts = []
    for im in (level(bw_img) if board else [bw_img]):
        t = ocr(cv2.copyMakeBorder(im, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=255))
        if t:
            texts.append(t)
    return " / ".join(texts)


def overlap(a, b) -> float:
    """intersection over union of two (x, y, w, h) boxes"""
    iw = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    ih = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    if iw <= 0 or ih <= 0:
        return 0.0
    i = iw * ih
    return i / float(a[2] * a[3] + b[2] * b[3] - i)


def _read_signs(data: bytes) -> str:
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return ""
    h, w = img.shape[:2]
    if w > SIGN_MAX_WIDTH:
        img = cv2.resize(img, (SIGN_MAX_WIDTH, round(h * SIGN_MAX_WIDTH / w)), interpolation=cv2.INTER_AREA)
    texts, done = [], []
    for box, board in sign_boxes(img):
        if len(done) >= SIGN_MAX_BOXES:
            break
        if any(overlap(box, d) > 0.9 for d in done):
            continue                                                    # nearly the same place already read
        done.append(box)
        t = ocr_box(img, box, board)
        if t:
            texts.append(t)
    return " | ".join(texts)


last_start = None        # {"map", "x", "y", "yaw", "from"}: where the last go_to started, for return_to_start


async def navigate(target, my_stop, words):
    """drive to target (x, y, yaw) with Nav2 at GOTO_MAX_LIN. The caller holds the motion slot; this releases it.
    words: sign words to watch for (empty: do not watch). Returns (status or None, reason (Thai) or "",
    sign or None) where sign = (picture bytes, word, OCR text)."""
    global busy
    t0 = time.monotonic()
    handle = None
    status = None
    why = ""
    sign = None
    try:
        R.speed_limit(GOTO_MAX_LIN)
        fut = R.send_nav_goal(*target)
        while not fut.done():
            await asyncio.sleep(0.05)
            if time.monotonic() - t0 > 5.0:
                break
        handle = fut.result() if fut.done() else None
        if handle is None or not handle.accepted:
            why = "Nav2 ไม่รับเป้าหมาย (อาจยังไม่ได้ตั้งตำแหน่งเริ่มต้นของหุ่นบนแผนที่)"
            handle = None
        else:
            rfut = handle.get_result_async()
            last_limit = time.monotonic()
            seq, run, last_word, reading = -1, 0, None, None     # reading: (task, picture) of the OCR running
            while True:
                await asyncio.sleep(0.1)
                if rfut.done():
                    status = rfut.result().status
                    break
                if stop_seq != my_stop:
                    why = "ถูกสั่งหยุด (stop)"
                    break
                raw = R.raw_age()
                if raw is None or raw > RAW_MAX_AGE:
                    why = "ขาดข้อมูลจาก ESP32 ระหว่างนำทาง (micro-ROS agent หรือ ESP32 อาจหลุด) ยกเลิกและหยุดหุ่นแล้ว"
                    break
                if time.monotonic() - t0 > GOTO_TIMEOUT:
                    why = f"หมดเวลา {GOTO_TIMEOUT:.0f} วินาที ยังไปไม่ถึง ยกเลิกและหยุดหุ่นแล้ว"
                    break
                if time.monotonic() - last_limit > 1.0:      # again, in case the controller started after us
                    R.speed_limit(GOTO_MAX_LIN)
                    last_limit = time.monotonic()
                if words:
                    img = R.image_with_seq()
                    if img is None or img[1] > IMAGE_MAX_AGE:
                        why = "กล้องหยุดส่งภาพระหว่างเฝ้าดูป้าย ยกเลิกและหยุดหุ่นแล้ว"
                        break
                    if reading is not None and reading[0].done():
                        text = reading[0].result()
                        word = sign_match(text, words) if text else None
                        run = run + 1 if word and (run == 0 or word == last_word) else (1 if word else 0)
                        last_word = word
                        if run >= SIGN_FRAMES:
                            sign = (reading[1], word, text)
                            why = f"เห็นป้าย '{word}' ระหว่างทาง (อ่านได้: {text[:80]}) หยุดหุ่นแล้ว ดูภาพเพื่อตรวจ"
                            break
                        reading = None
                    if reading is None and img[0] != seq:
                        seq = img[0]
                        reading = (asyncio.create_task(asyncio.to_thread(read_signs, img[2])), img[2])
    finally:
        if handle is not None and status is None:
            handle.cancel_goal_async()
        R.speed_limit(0.0)                                  # back to Nav2's own speeds
        if status != GoalStatus.STATUS_SUCCEEDED:
            R.halt()
            await settle()
        busy = None
    if status is not None and status != GoalStatus.STATUS_SUCCEEDED and not why:
        why = {GoalStatus.STATUS_ABORTED: "Nav2 ไปไม่ถึง (หาเส้นทางไม่ได้ หรือติดสิ่งกีดขวาง)",
               GoalStatus.STATUS_CANCELED: "การนำทางถูกยกเลิก"}.get(status, f"Nav2 จบด้วยสถานะ {status}")
    return status, why, sign


async def start_nav(name: str, p: dict, words):
    """claim + checks before a Nav2 drive. (my_stop, None) or (None, reason)"""
    if words:
        img = R.image_with_seq()
        if img is None or img[1] > IMAGE_MAX_AGE:
            return None, "ไม่มีภาพจากกล้อง เฝ้าดูป้ายระหว่างทางไม่ได้ (ไม่ส่ง watch_signs ถ้าไม่ต้องดูป้าย)"
    why = claim(name)
    if why:
        return None, why
    my_stop = stop_seq
    why = await preflight()
    if not why and not await asyncio.to_thread(R.nav_client.wait_for_server, timeout_sec=2.0):
        why = "ไม่พบ Nav2 (/navigate_to_pose) ไม่ตอบ"
    if not why and stop_seq != my_stop:
        why = "ถูกสั่งหยุด (stop) ก่อนเริ่มเคลื่อนที่"
    if why:
        release()
        return None, why
    return my_stop, None


async def nav_reply(name, p, out, target, t0, status, why, sign, arrived_why):
    """fill distance / yaw error, the sign picture if any, and make the reply"""
    pose = R.map_pose()
    out["seconds"] = round(time.monotonic() - t0, 1)
    if pose is not None:
        out["distance_m"] = round(math.hypot(pose[0] - target[0], pose[1] - target[1]), 3)
        out["yaw_error_deg"] = round(math.degrees(rb.wrap(pose[2] - target[2])), 1)
    ok = status == GoalStatus.STATUS_SUCCEEDED
    if ok:
        why = arrived_why
        if "distance_m" in out:
            why += f" (ห่างจุด {out['distance_m']:.2f} m หันผิด {abs(out['yaw_error_deg']):.0f}°)"
    jpeg = None
    if sign is not None:
        out.update(sign_seen=True, sign_word=sign[1], sign_text=sign[2][:200])
        try:
            jpeg, out["width"], out["height"] = await asyncio.to_thread(to_jpeg, sign[0])
        except (UnidentifiedImageError, OSError, ValueError):
            jpeg = None
    return image_reply(logged(name, p, res(ok, why, **out)), jpeg)


@server.tool(description=(
    "Drive to a named place with Nav2 (NavigateToPose): place is a name or label from list_places, exactly. "
    "Faces the place's saved yaw at the end. Returns when the robot arrives (ok true) or fails, is stopped, or "
    "times out after 180 s (ok false). If the place does not exist, ok false and result.places lists the places "
    "there are. Speed limited to 0.2 m/s. Call get_status first. "
    "watch_signs: the words of the signs the user told you to watch for on the way, as written on the sign "
    "(for example [\"หยุด\", \"STOP\"], [\"ระวัง\"], [\"เลี้ยวซ้าย\"]; at most 5). The robot reads sign boards "
    "with its camera while it drives; when it reads one of the words it stops at once and the reply is ok false "
    "with result.sign_seen true, sign_word (the word matched), sign_text (all it read) and the picture as a "
    "JPEG image. Look at the picture: if the sign is really there, do what the user said for that sign (for "
    "example return_to_start to go back); if not, call go_to again to carry on. Text signs only. Needs the camera."),
    structured_output=False)
async def go_to(place: str, watch_signs: list[str] | None = None) -> CallToolResult:
    global last_start
    p = {"place": place, "watch_signs": watch_signs}
    if not isinstance(place, str) or not place.strip() or len(place) > 64:
        return image_reply(logged("go_to", p, res(False, "place ต้องเป็นชื่อจุดจาก list_places")))
    words = [w.strip() for w in (watch_signs or []) if isinstance(w, str) and w.strip()]
    if len(words) != len(watch_signs or []) or len(words) > SIGN_WORDS_MAX or any(len(w) > 40 for w in words):
        return image_reply(logged("go_to", p, res(
            False, f"watch_signs ต้องเป็นรายการคำบนป้าย ไม่เกิน {SIGN_WORDS_MAX} คำ คำละไม่เกิน 40 ตัวอักษร")))
    m, places, why = current_places()
    if why:
        return image_reply(logged("go_to", p, res(False, why)))
    key = place.strip().casefold()
    hit = next((x for x in places if x["name"].casefold() == key), None) or \
        next((x for x in places if x["label"].strip().casefold() == key), None)
    if hit is None:
        return image_reply(logged("go_to", p, res(
            False, f"ไม่มีจุดชื่อ '{place}' ในแผนที่ {m} จุดที่มี: {names_of(places)}", map=m, places=places)))
    my_stop, why = await start_nav("go_to", p, words)
    if why:
        return image_reply(logged("go_to", p, res(False, why)))
    pose = R.map_pose()
    last_start = None if pose is None else \
        {"map": m, "x": pose[0], "y": pose[1], "yaw": pose[2], "to": hit["label"] or hit["name"]}
    target = (hit["x"], hit["y"], math.radians(hit["yaw_deg"]))
    t0 = time.monotonic()
    status, why, sign = await navigate(target, my_stop, words)
    out = {"place": hit["name"], "label": hit["label"], "map": m,
           "target": {"x": target[0], "y": target[1], "yaw_deg": hit["yaw_deg"]}}
    return await nav_reply("go_to", p, out, target, t0, status, why, sign,
                           f"ถึง {hit['label'] or hit['name']} แล้ว")


@server.tool(description=(
    "Drive back with Nav2 to where the last go_to started (the robot turns around if needed) and face the way it "
    "faced there, at 0.2 m/s. Use it when go_to stopped for a stop sign that you checked in the picture, or "
    "when the user asks to go back. ok false if no go_to has started since the MCP server started, the map has "
    "changed, or it fails / is stopped / times out like go_to. Call get_status first."),
    structured_output=False)
async def return_to_start() -> CallToolResult:
    p = {}
    m, places, why = current_places()
    if why:
        return image_reply(logged("return_to_start", p, res(False, why)))
    if last_start is None:
        return image_reply(logged("return_to_start", p, res(False, "ยังไม่มีจุดเริ่มต้นให้กลับ (ยังไม่เคยสั่ง go_to)")))
    if last_start["map"] != m:
        return image_reply(logged("return_to_start", p, res(
            False, f"จุดเริ่มต้นอยู่บนแผนที่ {last_start['map']} แต่ตอนนี้ใช้แผนที่ {m} กลับไม่ได้")))
    my_stop, why = await start_nav("return_to_start", p, [])
    if why:
        return image_reply(logged("return_to_start", p, res(False, why)))
    target = (last_start["x"], last_start["y"], last_start["yaw"])
    t0 = time.monotonic()
    status, why, _ = await navigate(target, my_stop, [])
    out = {"map": m, "target": {"x": round(target[0], 3), "y": round(target[1], 3),
                                "yaw_deg": round(math.degrees(target[2]), 1)}, "was_going_to": last_start["to"]}
    return await nav_reply("return_to_start", p, out, target, t0, status, why, None, "กลับถึงจุดเริ่มต้นแล้ว")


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
