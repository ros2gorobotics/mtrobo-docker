#!/usr/bin/env python3
"""Test only (not in the image): publish a JPEG on /camera/image/compressed like phone_camera_node does.

    python3 fake_camera.py [picture.jpg]      # no file: draws a test card (shapes, colours, a number)

Control files, so a test can change it while it runs:
    /tmp/fake_camera_off     exists -> stop publishing (capture_image must then answer "ไม่มีภาพจากกล้อง")
    /tmp/fake_camera_bad     exists -> publish bytes that are not a picture
"""
import io
import os
import sys

import rclpy
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import CompressedImage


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
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


class FakeCamera(Node):
    def __init__(self, jpeg: bytes):
        super().__init__("fake_camera")
        qos = QoSProfile(reliability=ReliabilityPolicy.RELIABLE, history=HistoryPolicy.KEEP_LAST, depth=1,
                         durability=DurabilityPolicy.VOLATILE)
        self.pub = self.create_publisher(CompressedImage, "/camera/image/compressed", qos)
        self.jpeg = jpeg
        self.create_timer(0.2, self.tick)                                # 5 Hz like the phone camera

    def tick(self):
        if os.path.exists("/tmp/fake_camera_off"):
            return
        m = CompressedImage()
        m.header.stamp = self.get_clock().now().to_msg()
        m.header.frame_id = "camera_link"
        m.format = "jpeg"
        m.data = b"not a picture" if os.path.exists("/tmp/fake_camera_bad") else self.jpeg
        self.pub.publish(m)


def main():
    jpeg = open(sys.argv[1], "rb").read() if len(sys.argv) > 1 else test_card()
    rclpy.init()
    rclpy.spin(FakeCamera(jpeg))


if __name__ == "__main__":
    main()
