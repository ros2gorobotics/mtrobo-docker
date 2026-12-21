#!/usr/bin/env python3
"""Test only (not in the image): a fake Nav2 + mtrobo_manager for go_to / list_places, on top of fake_base.py.

  - /mtrobo/mode       {"mode": "nav", "map": "classroom"} at 1 Hz ("idle" while /tmp/fake_nav_off exists)
  - /mtrobo/stations   latched, like mtrobo_manager: {"map", "stations": [{"id", "name", "x", "y", "yaw", "color"}]}
  - TF map -> base_footprint = fake_base's /odom pose (map = odom)
  - /navigate_to_pose  NavigateToPose action: turn to the goal, drive, turn to the goal yaw, with /cmd_vel;
                       honours cancel and /speed_limit (nav2_msgs/SpeedLimit, 0 = no limit, own top speed 0.25 m/s)
  - /tmp/fake_nav_block     exists -> goals abort after 2 s ("no path")
  - /tmp/fake_nav_maxv      written: the highest linear speed sent while the last goal ran (to check the limit)

  python3 fake_nav.py   (same ROS_DOMAIN_ID as fake_base.py and mtrobo_mcp)
"""
import json
import math
import os
import time

import rclpy
from geometry_msgs.msg import TransformStamped, Twist
from nav2_msgs.action import NavigateToPose
from nav2_msgs.msg import SpeedLimit
from nav_msgs.msg import Odometry
from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import String
from tf2_ros import TransformBroadcaster

STATIONS = [
    {"id": "waste_area", "name": "จุดทิ้งขยะ", "x": 1.5, "y": 0.5, "yaw": 1.5708, "color": "#1f56c9"},
    {"id": "s2", "name": "ประตูห้อง", "x": -0.5, "y": -1.0, "yaw": 3.1416, "color": "#1f56c9"},
]
TOP_V, TOP_W = 0.25, 0.8


def wrap(a):
    return math.atan2(math.sin(a), math.cos(a))


class FakeNav(Node):
    def __init__(self):
        super().__init__("fake_nav")
        cb = ReentrantCallbackGroup()
        self.pose = None
        self.limit = 0.0
        latched = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE, durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.mode_pub = self.create_publisher(String, "/mtrobo/mode", 10)
        self.st_pub = self.create_publisher(String, "/mtrobo/stations", latched)
        self.cmd = self.create_publisher(Twist, "/cmd_vel", 10)
        self.tf = TransformBroadcaster(self)
        self.create_subscription(Odometry, "/odom", self.on_odom, 10, callback_group=cb)
        self.create_subscription(SpeedLimit, "/speed_limit", self.on_limit, 10, callback_group=cb)
        self.create_timer(1.0, self.mode, callback_group=cb)
        self.st_pub.publish(String(data=json.dumps({"map": "classroom", "stations": STATIONS}, ensure_ascii=False)))
        ActionServer(self, NavigateToPose, "/navigate_to_pose", self.execute, callback_group=cb,
                     goal_callback=lambda _g: GoalResponse.ACCEPT, cancel_callback=lambda _g: CancelResponse.ACCEPT)

    def on_odom(self, m):
        p, q = m.pose.pose.position, m.pose.pose.orientation
        self.pose = (p.x, p.y, math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z)))
        t = TransformStamped()
        t.header.stamp = m.header.stamp
        t.header.frame_id, t.child_frame_id = "map", "base_footprint"
        t.transform.translation.x, t.transform.translation.y = p.x, p.y
        t.transform.rotation = q
        self.tf.sendTransform(t)

    def on_limit(self, m):
        self.limit = m.speed_limit
        self.get_logger().info(f"speed limit {m.speed_limit:g}")

    def mode(self):
        off = os.path.exists("/tmp/fake_nav_off")
        self.mode_pub.publish(String(data=json.dumps({"mode": "idle" if off else "nav", "map": "" if off else "classroom"})))

    def execute(self, gh):
        g = gh.request.pose.pose
        gx, gy = g.position.x, g.position.y
        gyaw = 2 * math.atan2(g.orientation.z, g.orientation.w)
        t0, maxv = time.monotonic(), 0.0
        result = NavigateToPose.Result()
        try:
            while rclpy.ok():
                time.sleep(0.05)
                if gh.is_cancel_requested:
                    gh.canceled()
                    return result
                if os.path.exists("/tmp/fake_nav_block") and time.monotonic() - t0 > 2.0:
                    gh.abort()
                    return result
                if self.pose is None:
                    continue
                x, y, th = self.pose
                d = math.hypot(gx - x, gy - y)
                top = min(TOP_V, self.limit) if self.limit > 0 else TOP_V
                v = w = 0.0
                if d > 0.05:
                    e = wrap(math.atan2(gy - y, gx - x) - th)
                    w = max(-TOP_W, min(TOP_W, 2.0 * e))
                    v = 0.0 if abs(e) > 0.4 else min(top, 0.8 * d)
                else:
                    e = wrap(gyaw - th)
                    if abs(e) < 0.08:
                        self.cmd.publish(Twist())
                        gh.succeed()
                        return result
                    w = math.copysign(max(0.3, min(TOP_W, 2.0 * abs(e))), e)
                maxv = max(maxv, v)
                t = Twist()
                t.linear.x, t.angular.z = v, w
                self.cmd.publish(t)
        finally:
            self.cmd.publish(Twist())
            with open("/tmp/fake_nav_maxv", "w") as fh:
                fh.write(f"{maxv:.3f}")


def main():
    rclpy.init()
    ex = MultiThreadedExecutor()
    ex.add_node(FakeNav())
    ex.spin()


if __name__ == "__main__":
    main()
