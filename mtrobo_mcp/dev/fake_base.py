#!/usr/bin/env python3
"""Test without the robot: a fake differential base for mtrobo_mcp.

Integrates /cmd_vel (Twist) into /odom at 50 Hz, publishes /battery, and stops publishing /odom when the file
/tmp/fake_base_off exists (simulates the micro-ROS agent or ESP32 dropping out). Not used on the robot.

  python3 fake_base.py   (in a container with ROS 2 sourced and the same ROS_DOMAIN_ID)
"""
import math
import os
import time

import rclpy
from geometry_msgs.msg import Twist
from nav_msgs.msg import Odometry
from rclpy.node import Node
from sensor_msgs.msg import BatteryState


class Fake(Node):
    def __init__(self):
        super().__init__("fake_base")
        self.x = self.y = self.th = 0.0
        self.v = self.w = 0.0
        self.t = time.monotonic()
        self.odom = self.create_publisher(Odometry, "/odom", 10)
        self.bat = self.create_publisher(BatteryState, "/battery", 10)
        self.create_subscription(Twist, "/cmd_vel", self.on_cmd, 10)
        self.create_timer(0.02, self.step)
        self.create_timer(1.0, self.battery)

    def on_cmd(self, m):
        self.v, self.w = m.linear.x, m.angular.z

    def step(self):
        now = time.monotonic()
        dt, self.t = now - self.t, now
        self.th += self.w * dt
        self.x += self.v * math.cos(self.th) * dt
        self.y += self.v * math.sin(self.th) * dt
        if os.path.exists("/tmp/fake_base_off"):
            return
        m = Odometry()
        m.header.stamp = self.get_clock().now().to_msg()
        m.header.frame_id, m.child_frame_id = "odom", "base_footprint"
        m.pose.pose.position.x, m.pose.pose.position.y = self.x, self.y
        m.pose.pose.orientation.z, m.pose.pose.orientation.w = math.sin(self.th / 2), math.cos(self.th / 2)
        self.odom.publish(m)

    def battery(self):
        b = BatteryState()
        b.voltage, b.percentage = 7.9, 0.82
        self.bat.publish(b)


def main():
    rclpy.init()
    rclpy.spin(Fake())


if __name__ == "__main__":
    main()
