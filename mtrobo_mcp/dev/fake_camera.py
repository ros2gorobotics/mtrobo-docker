#!/usr/bin/env python3
"""Test only (not in the image): publish a JPEG on /camera/image/compressed like phone_camera_node does.

    python3 fake_camera.py [picture.jpg]      # no file: draws a test card (shapes, colours, a number)
    python3 fake_camera.py --world            # a red ball in a simple world, seen from fake_base's /odom
                                              # (for follow_object), plus a fake /scan

Control files, so a test can change it while it runs:
    /tmp/fake_camera_off     exists -> stop publishing (capture_image must then answer "ไม่มีภาพจากกล้อง")
    /tmp/fake_camera_bad     exists -> publish bytes that are not a picture
    /tmp/fake_camera_ok      exists -> a card saying "OK" is held up in front of the camera (for wait_for_change)
    /tmp/fake_sign           exists -> a red octagon sign is in view (for go_to watch_signs), with the file's text
                             written on it (default STOP; Thai needs FAKE_THAI_FONT, a Thai .ttf); "plain" -> no text
--world only:
    /tmp/fake_obj            "x y" of the ball in the odom frame, metres (default "1.2 0.3"); change it to move the ball
    /tmp/fake_scan_near      exists -> the lidar sees a wall 0.2 m in front (follow_object must not drive forward)
"""
import io
import math
import os
import sys

import rclpy
from nav_msgs.msg import Odometry
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import CompressedImage, LaserScan

W, H = 640, 480
HFOV = math.radians(60)          # horizontal field of view of the fake camera
BALL_R = 0.10                    # m


def jpeg(im) -> bytes:
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def ok_card(base: bytes) -> bytes:
    """the same picture with a big white card saying OK held up in the middle"""
    from PIL import Image, ImageDraw, ImageFont
    im = Image.open(io.BytesIO(base)).convert("RGB")
    w, h = im.size
    d = ImageDraw.Draw(im)
    d.rectangle((w * 0.3, h * 0.2, w * 0.7, h * 0.75), fill=(250, 250, 250), outline=(0, 0, 0), width=8)
    try:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", int(h * 0.25))
    except OSError:
        font = ImageFont.load_default()
    d.text((w * 0.36, h * 0.3), "OK", fill=(0, 120, 0), font=font)
    return jpeg(im)


def stop_sign(base: bytes, text: str = "STOP") -> bytes:
    """the same picture with a red octagon sign (white border, white text) on the right"""
    from PIL import Image, ImageDraw, ImageFont
    im = Image.open(io.BytesIO(base)).convert("RGB")
    w, h = im.size
    d = ImageDraw.Draw(im)
    cx, cy, r = w * 0.72, h * 0.42, h * 0.2
    pts = [(cx + r * math.cos(math.radians(22.5 + 45 * i)), cy + r * math.sin(math.radians(22.5 + 45 * i)))
           for i in range(8)]
    d.polygon(pts, fill=(250, 250, 250))
    d.polygon([(cx + (x - cx) * 0.9, cy + (y - cy) * 0.9) for x, y in pts], fill=(200, 20, 25))
    if text != "plain":
        thai = any("\u0e00" <= ch <= "\u0e7f" for ch in text)
        try:
            font = ImageFont.truetype(os.environ.get("FAKE_THAI_FONT", "") if thai else "DejaVuSans-Bold.ttf",
                                      int(r * (0.6 if thai else 0.5)))
        except OSError:
            font = ImageFont.load_default()
        d.text((cx, cy), text, fill=(250, 250, 250), font=font, anchor="mm")
    return jpeg(im)


def test_card() -> bytes:
    from PIL import Image, ImageDraw, ImageFont
    im = Image.new("RGB", (1920, 1080), (235, 235, 235))
    d = ImageDraw.Draw(im)
    d.ellipse((150, 300, 650, 800), fill=(220, 30, 30))              # red circle, left
    d.rectangle((750, 300, 1150, 700), fill=(30, 60, 220))           # blue square, middle
    d.polygon([(1450, 300), (1250, 750), (1650, 750)], fill=(30, 170, 60))  # green triangle, right
    try:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", 140)
    except OSError:
        font = ImageFont.load_default()
    d.text((700, 820), "MTROBO 42", fill=(0, 0, 0), font=font)
    return jpeg(im)


class FakeCamera(Node):
    def __init__(self, picture: bytes = None, world: bool = False):
        super().__init__("fake_camera")
        qos = QoSProfile(reliability=ReliabilityPolicy.RELIABLE, history=HistoryPolicy.KEEP_LAST, depth=1,
                         durability=DurabilityPolicy.VOLATILE)
        self.pub = self.create_publisher(CompressedImage, "/camera/image/compressed", qos)
        self.picture = picture
        self.ok_picture = ok_card(picture) if picture else None
        self.world = world
        self.pose = (0.0, 0.0, 0.0)
        if world:
            self.create_subscription(Odometry, "/odom", self.on_odom, 10)
            self.scan_pub = self.create_publisher(LaserScan, "/scan", 10)
            self.create_timer(0.1, self.scan)                            # 10 Hz like a small lidar
        self.create_timer(0.2, self.tick)                                # 5 Hz like the phone camera

    def on_odom(self, m):
        q = m.pose.pose.orientation
        self.pose = (m.pose.pose.position.x, m.pose.pose.position.y,
                     math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z)))

    def ball(self):
        try:
            bx, by = (float(v) for v in open("/tmp/fake_obj").read().split()[:2])
        except (OSError, ValueError):
            bx, by = 1.2, 0.3
        return bx, by

    def render(self) -> bytes:
        from PIL import Image, ImageDraw
        im = Image.new("RGB", (W, H), (200, 200, 195))
        d = ImageDraw.Draw(im)
        d.rectangle((0, H // 2, W, H), fill=(150, 120, 90))              # floor
        x, y, th = self.pose
        bx, by = self.ball()
        dist = math.hypot(bx - x, by - y)
        bearing = math.atan2(math.sin(math.atan2(by - y, bx - x) - th), math.cos(math.atan2(by - y, bx - x) - th))
        if dist > BALL_R and abs(bearing) < HFOV / 2:
            cx = W / 2 - bearing / HFOV * W                              # + bearing = left = smaller x
            r = math.atan(BALL_R / dist) / HFOV * W
            d.ellipse((cx - r, H / 2 - r, cx + r, H / 2 + r), fill=(215, 25, 25))
        return jpeg(im)

    def scan(self):
        m = LaserScan()
        m.header.stamp = self.get_clock().now().to_msg()
        m.header.frame_id = "laser"
        m.angle_min, m.angle_max = -math.pi, math.pi
        m.angle_increment = math.radians(1)
        m.range_min, m.range_max = 0.05, 8.0
        near = os.path.exists("/tmp/fake_scan_near")
        n = 360
        m.ranges = [0.2 if near and abs(-math.pi + i * m.angle_increment) < math.radians(40) else 2.0
                    for i in range(n)]
        self.scan_pub.publish(m)

    def tick(self):
        if os.path.exists("/tmp/fake_camera_off"):
            return
        m = CompressedImage()
        m.header.stamp = self.get_clock().now().to_msg()
        m.header.frame_id = "camera_link"
        m.format = "jpeg"
        if os.path.exists("/tmp/fake_camera_bad"):
            m.data = b"not a picture"
        else:
            m.data = self.render() if self.world else \
                (self.ok_picture if os.path.exists("/tmp/fake_camera_ok") else self.picture)
            if os.path.exists("/tmp/fake_sign"):
                m.data = stop_sign(m.data, open("/tmp/fake_sign", encoding="utf-8").read().strip() or "STOP")
        self.pub.publish(m)


def main():
    args = sys.argv[1:]
    rclpy.init()
    if args and args[0] == "--world":
        node = FakeCamera(world=True)
    else:
        node = FakeCamera(open(args[0], "rb").read() if args else test_card())
    rclpy.spin(node)


if __name__ == "__main__":
    main()
