"""ROS 2 side of mtrobo_mcp: what the MCP tools read and the only things they command.

Reads   /odom (nav_msgs/Odometry, EKF: distance and heading), /odom/unfiltered (the ESP32's raw odometry: is the
        robot link alive? the EKF keeps publishing /odom at 20 Hz after the micro-ROS agent stops), /battery (sensor_msgs/BatteryState, ESP32), /mtrobo/mode (std_msgs/String JSON,
        mtrobo_manager), the Nav2 action status topics, /camera/image/compressed (sensor_msgs/CompressedImage, the
        phone camera: only the latest picture is kept, in memory, never on disk), /scan (sensor_msgs/LaserScan:
        follow_object will not drive into what the lidar sees), /mtrobo/stations (std_msgs/String JSON, latched,
        mtrobo_manager: the named places of the map Nav2 runs), TF map -> base_footprint, and
        GET http://127.0.0.1:<status port>/status (status_server).
Writes  /cmd_vel (geometry_msgs/Twist) while a move / turn runs and on stop; Nav2 cancel-all requests on stop;
        /mtrobo/route/cancel on stop; a NavigateToPose goal on go_to, and /speed_limit (nav2_msgs/SpeedLimit)
        while go_to runs.
Nothing else: no shell, no files, no parameters.
"""
import json
import math
import os
import threading
import time
import urllib.request

import rclpy
from action_msgs.msg import GoalStatus, GoalStatusArray
from action_msgs.srv import CancelGoal
from geometry_msgs.msg import PoseStamped, Twist
from nav2_msgs.action import NavigateToPose
from nav2_msgs.msg import SpeedLimit
from nav_msgs.msg import Odometry
from rclpy.action import ActionClient
from rclpy.node import Node
from rclpy.time import Time
from tf2_ros import Buffer, TransformException, TransformListener
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy, qos_profile_sensor_data
from sensor_msgs.msg import BatteryState, CompressedImage, LaserScan
from std_msgs.msg import String

# Nav2 actions that drive the robot; stop cancels every goal on each of them
NAV_ACTIONS = ("/navigate_to_pose", "/navigate_through_poses", "/follow_waypoints", "/follow_path",
               "/compute_and_track_route")
ACTIVE = (GoalStatus.STATUS_ACCEPTED, GoalStatus.STATUS_EXECUTING, GoalStatus.STATUS_CANCELING)


def yaw_of(q) -> float:
    return math.atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z))


def wrap(a: float) -> float:
    return math.atan2(math.sin(a), math.cos(a))


def finite(x):
    return x if isinstance(x, (int, float)) and math.isfinite(x) else None


class Robot(Node):
    def __init__(self):
        super().__init__("mtrobo_mcp")
        env = os.environ.get
        self.status_url = env("MTROBO_MCP_STATUS_URL", "http://127.0.0.1:9092/status")
        self.lock = threading.Lock()
        self.odom = None          # (monotonic time, x, y, yaw)
        self.raw_t = None         # monotonic time of the last raw ESP32 odometry
        self.battery = None       # (monotonic time, BatteryState)
        self.mode = None          # (monotonic time, dict from /mtrobo/mode)
        self.nav_active = {}      # action name -> bool (a goal is accepted / executing / canceling)
        self.image = None         # (monotonic time, header stamp s, format, bytes): the latest camera picture, RAM only
        self.image_seq = 0        # counts pictures, so a control loop can tell a new one from the one it has seen
        self.scan = None          # (monotonic time, LaserScan)
        self.stations = None      # (map name, [station dict]) from /mtrobo/stations; map "" = Nav2 not running
        self.map_frame = env("MTROBO_MCP_MAP_FRAME", "map")
        self.base_frame = env("MTROBO_MCP_BASE_FRAME", "base_footprint")
        # lidar angle 0 = robot front (URDF laser_pose: yaw 0; roll pi only mirrors left/right, and the sectors
        # used here are symmetric about the front and the back). Set if a lidar is mounted turned.
        self.scan_yaw = math.radians(float(env("MTROBO_MCP_SCAN_YAW_DEG", "0")))

        self.cmd_pub = self.create_publisher(Twist, env("MTROBO_MCP_CMD_VEL", "/cmd_vel"), 10)
        self.route_cancel_pub = self.create_publisher(String, "/mtrobo/route/cancel", 10)
        # best effort subscriptions also match reliable publishers
        self.create_subscription(Odometry, env("MTROBO_MCP_ODOM", "/odom"), self.on_odom, qos_profile_sensor_data)
        self.create_subscription(Odometry, env("MTROBO_MCP_RAW_ODOM", "/odom/unfiltered"), self.on_raw,
                                 qos_profile_sensor_data)
        self.create_subscription(BatteryState, "/battery", self.on_battery, qos_profile_sensor_data)
        self.create_subscription(String, "/mtrobo/mode", self.on_mode, 10)
        self.create_subscription(CompressedImage, env("MTROBO_MCP_CAMERA", "/camera/image/compressed"),
                                 self.on_image, qos_profile_sensor_data)
        self.create_subscription(LaserScan, env("MTROBO_MCP_SCAN", "/scan"), self.on_scan, qos_profile_sensor_data)
        status_qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                                durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.create_subscription(String, "/mtrobo/stations", self.on_stations, status_qos)
        self.nav_client = ActionClient(self, NavigateToPose, "/navigate_to_pose")
        self.speed_pub = self.create_publisher(SpeedLimit, env("MTROBO_MCP_SPEED_LIMIT", "/speed_limit"), 10)
        self.tf_buf = Buffer()
        self.tf_listener = TransformListener(self.tf_buf, self)
        self.cancel_clients = {}
        for a in NAV_ACTIONS:
            self.create_subscription(GoalStatusArray, f"{a}/_action/status",
                                     lambda m, a=a: self.on_nav_status(a, m), status_qos)
            self.cancel_clients[a] = self.create_client(CancelGoal, f"{a}/_action/cancel_goal")

    # ---- subscriptions (spin thread) ----
    def on_odom(self, m: Odometry):
        p = m.pose.pose
        with self.lock:
            self.odom = (time.monotonic(), p.position.x, p.position.y, yaw_of(p.orientation))

    def on_raw(self, _m: Odometry):
        with self.lock:
            self.raw_t = time.monotonic()

    def on_battery(self, m: BatteryState):
        with self.lock:
            self.battery = (time.monotonic(), m)

    def on_image(self, m: CompressedImage):
        stamp = m.header.stamp.sec + m.header.stamp.nanosec * 1e-9
        with self.lock:
            self.image = (time.monotonic(), stamp, m.format, bytes(m.data))
            self.image_seq += 1

    def on_scan(self, m: LaserScan):
        with self.lock:
            self.scan = (time.monotonic(), m)

    def on_stations(self, m: String):
        try:
            d = json.loads(m.data)
        except ValueError:
            return
        if isinstance(d, dict) and isinstance(d.get("stations", []), list):
            with self.lock:
                self.stations = (str(d.get("map") or ""), [x for x in d.get("stations", []) if isinstance(x, dict)])

    def on_mode(self, m: String):
        try:
            d = json.loads(m.data)
        except ValueError:
            return
        if isinstance(d, dict):
            with self.lock:
                self.mode = (time.monotonic(), d)

    def on_nav_status(self, action: str, m: GoalStatusArray):
        busy = any(s.status in ACTIVE for s in m.status_list)
        with self.lock:
            self.nav_active[action] = busy

    # ---- reads (MCP thread) ----
    def odom_now(self):
        """(age s, x, y, yaw) or None"""
        with self.lock:
            o = self.odom
        return None if o is None else (time.monotonic() - o[0], o[1], o[2], o[3])

    def raw_age(self):
        """seconds since the ESP32's raw odometry last arrived, or None if never"""
        with self.lock:
            t = self.raw_t
        return None if t is None else time.monotonic() - t

    def latest_image(self):
        """(age s, header stamp s, format, bytes) of the latest camera picture, or None if none arrived"""
        with self.lock:
            i = self.image
        return None if i is None else (time.monotonic() - i[0], i[1], i[2], i[3])

    def image_with_seq(self):
        """(seq, age s, bytes) of the latest camera picture, or None"""
        with self.lock:
            i, n = self.image, self.image_seq
        return None if i is None else (n, time.monotonic() - i[0], i[3])

    def obstacle(self, center_deg: float, half_deg: float):
        """(scan age s, nearest range m in the sector around center_deg, robot frame, 0 = front) or None if no scan.
        Range is inf when nothing valid is in the sector."""
        with self.lock:
            sc = self.scan
        if sc is None:
            return None
        t, m = sc
        c, h = math.radians(center_deg), math.radians(half_deg)
        near = math.inf
        a = m.angle_min + self.scan_yaw
        for r in m.ranges:
            if math.isfinite(r) and m.range_min <= r <= m.range_max and abs(wrap(a - c)) <= h:
                near = min(near, r)
            a += m.angle_increment
        return time.monotonic() - t, near

    def places(self):
        """(map, [station dict]) of the map Nav2 runs, as mtrobo_manager last published it, or None"""
        with self.lock:
            return self.stations

    def map_pose(self):
        """(x, y, yaw) of the robot in the map frame from TF, or None"""
        try:
            t = self.tf_buf.lookup_transform(self.map_frame, self.base_frame, Time())
        except TransformException:
            return None
        tr = t.transform
        return tr.translation.x, tr.translation.y, yaw_of(tr.rotation)

    def send_nav_goal(self, x: float, y: float, yaw: float):
        """send NavigateToPose; returns the rclpy future of the goal handle"""
        g = NavigateToPose.Goal()
        g.pose = PoseStamped()
        g.pose.header.frame_id = self.map_frame
        g.pose.header.stamp = self.get_clock().now().to_msg()
        g.pose.pose.position.x, g.pose.pose.position.y = float(x), float(y)
        g.pose.pose.orientation.z, g.pose.pose.orientation.w = math.sin(yaw / 2), math.cos(yaw / 2)
        return self.nav_client.send_goal_async(g)

    def speed_limit(self, v: float):
        """Nav2 controller speed limit in m/s; 0 = no limit (back to the configured speeds)"""
        m = SpeedLimit()
        m.header.stamp = self.get_clock().now().to_msg()
        m.percentage, m.speed_limit = False, float(v)
        self.speed_pub.publish(m)

    def nav_goal_active(self) -> bool:
        with self.lock:
            return any(self.nav_active.values())

    def machine_status(self):
        """the status_server checks as {id: check}, or None when :9092 does not answer"""
        try:
            with urllib.request.urlopen(self.status_url, timeout=1.5) as r:
                d = json.loads(r.read().decode())
            return {c["id"]: c for c in d.get("checks", []) if isinstance(c, dict) and "id" in c}
        except Exception:  # noqa: BLE001 - endpoint down or not this machine
            return None

    def snapshot(self) -> dict:
        now = time.monotonic()
        with self.lock:
            bat, mode = self.battery, self.mode
        out = {"battery": None, "mode": None, "map": None}
        if bat is not None:
            t, m = bat
            pct = finite(m.percentage)
            out["battery"] = {"voltage": round(m.voltage, 2) if finite(m.voltage) is not None else None,
                              "percent": round(pct * 100) if pct is not None else None,
                              "age_s": round(now - t, 1)}
        if mode is not None and now - mode[0] < 5.0:
            out["mode"] = mode[1].get("mode")
            out["map"] = mode[1].get("map") or None
        return out

    # ---- commands ----
    def drive(self, v: float, w: float):
        t = Twist()
        t.linear.x, t.angular.z = float(v), float(w)
        self.cmd_pub.publish(t)

    def halt(self):
        """zero velocity now (Twist() is zero)"""
        self.cmd_pub.publish(Twist())

    def cancel_navigation(self) -> list:
        """cancel every goal on every Nav2 action that is up; returns the names it asked"""
        asked = []
        req = CancelGoal.Request()   # zero goal id + zero stamp = cancel all goals (action_msgs/srv/CancelGoal)
        for a, c in self.cancel_clients.items():
            if c.service_is_ready():
                c.call_async(req)
                asked.append(a)
        self.route_cancel_pub.publish(String(data="{}"))
        return asked


def start() -> Robot:
    rclpy.init()
    r = Robot()
    threading.Thread(target=rclpy.spin, args=(r,), daemon=True).start()
    return r
