#!/usr/bin/env python3
"""Test without the robot: a fake differential base for mtrobo_mcp.

Integrates /cmd_vel (Twist) into /odom and /odom/unfiltered at 50 Hz and publishes /battery. Not used on the robot.
  touch /tmp/fake_base_off      micro-ROS agent / ESP32 gone: /odom/unfiltered stops, /odom keeps coming (as the EKF
                                does) and the base keeps its last speed (worst case: no cmd_vel timeout in firmware)
  echo 15 > /tmp/fake_base_pct  battery percent to publish (default 82)
  echo -0.06 > /tmp/fake_base_drift   unequal wheels: adds drift x v to the real yaw rate (rad/s per m/s; - = right)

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
        self.raw = self.create_publisher(Odometry, "/odom/unfiltered", 10)
        self.bat = self.create_publisher(BatteryState, "/battery", 10)
        self.create_subscription(Twist, "/cmd_vel", self.on_cmd, 10)
        self.create_timer(0.02, self.step)
        self.create_timer(1.0, self.battery)

    def on_cmd(self, m):
        if os.path.exists("/tmp/fake_base_off"):   # the ESP32 cannot hear /cmd_vel without the agent
            return
        self.v, self.w = m.linear.x, m.angular.z

    def step(self):
        now = time.monotonic()
        dt, self.t = now - self.t, now
        try:
            drift = float(open("/tmp/fake_base_drift").read())
        except (OSError, ValueError):
            drift = 0.0
        self.th += (self.w + drift * self.v) * dt
        self.x += self.v * math.cos(self.th) * dt
        self.y += self.v * math.sin(self.th) * dt
        m = Odometry()
        m.header.stamp = self.get_clock().now().to_msg()
        m.header.frame_id, m.child_frame_id = "odom", "base_footprint"
        m.pose.pose.position.x, m.pose.pose.position.y = self.x, self.y
        m.pose.pose.orientation.z, m.pose.pose.orientation.w = math.sin(self.th / 2), math.cos(self.th / 2)
        self.odom.publish(m)
        if not os.path.exists("/tmp/fake_base_off"):
            self.raw.publish(m)

    def battery(self):
        b = BatteryState()
        try:
            pct = float(open("/tmp/fake_base_pct").read())
        except (OSError, ValueError):
            pct = 82.0
        b.voltage, b.percentage = 7.9, pct / 100.0
        self.bat.publish(b)


def main():
    rclpy.init()
    rclpy.spin(Fake())


if __name__ == "__main__":
    main()
