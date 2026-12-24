#!/usr/bin/env python3
"""走行中に、ロボット（LiDAR）のいる部屋の範囲の点だけを残して点群を配信する（nvblox に入れる前の前処理）。

部屋番号の格子地図（tools/room_segmentation.py の出力。16 bit の PNG と yaml。膨張していない）を起動時に 1 回だけ読む。
使い方（コンテナの中。bag では nvblox_bag_env の後で、/clock に合わせる）：
  python3 /home/ubuntu/nvblox/tools/room_cloud_filter.py --ros-args -p use_sim_time:=true [-p margin_m:=0.25 …]（パラメータは PARAMS）
フレームごとの処理：
  1. 点群を待ち行列に入れ、点群の時刻の map → 点群のフレーム（LiDAR）の TF が引けるものから古い順に処理する。
     待ち行列が queue_length 個を超えたら、いちばん古い点群を捨てる（nvblox の maximum_input_queue_length と同じ考え）
  2. LiDAR の位置のマスの部屋番号を見る。番号 0（ドアの上・地図の外）なら、点群をそのまま出す（素通し）
  3. 番号があれば、その部屋を margin_m の円で膨張した範囲（部屋ごとに初めて使うときに作って取っておく）に入る点だけを選ぶ。
     点は map に変換して x, y で判定する（z では除かない）。NaN の点は範囲に入らないので除かれる
  4. 選んだ点を、元のフレーム・時刻・全フィールドのまま出す（nvblox が LiDAR の原点から光線を引くため、点ごとの時刻を使うため）
出力：
  output_topic（/room_filtered_points） … 残した点群。部屋の中では height 1 の点の並び、素通しでは元の点群のまま
  room_topic（/current_room）           … 今の部屋の番号（std_msgs/Int32、0 = 素通し）。フレームごとに出す
  room_grid_topic（/current_room_grid）  … 確認用。今の部屋の膨張した範囲（地図全体の OccupancyGrid、範囲 100・外 0）。部屋が変わったときに出す
  map_grid_topic（/room_map_grid）       … 確認用。部屋番号の格子地図（部屋でないマス = 番号 0 の壁・地図の外が 100、部屋が 0。
                                           RViz の Map の map の色で黒と白）。起動時に 1 回だけ出す（transient_local）
  timing_csv（空なら書かない）           … フレームごとの時刻・部屋・点の数・TF を待った時間（届いてから処理を始めるまで）・処理時間
"""
import os
import time
from collections import deque

import cv2
import numpy as np
import rclpy
import yaml
from array import array
from geometry_msgs.msg import Pose
from nav_msgs.msg import MapMetaData, OccupancyGrid
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from rclpy.time import Time
from sensor_msgs.msg import PointCloud2
from sensor_msgs_py.point_cloud2 import dtype_from_fields
from std_msgs.msg import Int32
from tf2_ros import Buffer, TransformListener

# ---- ROS のパラメータ（名前 → 既定値） ----
PARAMS = {
    'rooms_yaml': '/home/ubuntu/nvblox/maps/BIM/10B4F_BIM/rooms/10B4F_BIM_rooms.yaml',   # room_segmentation.py の yaml
    'margin_m': 0.25,                     # 部屋を膨張する量 [m]（壁の厚み＋自己位置のずれ）
    'input_topic': '/velodyne_points',    # 入力の点群
    'output_topic': '/room_filtered_points',   # 残した点群
    'room_topic': '/current_room',        # 今の部屋の番号
    'room_grid_topic': '/current_room_grid',   # 確認用の今の部屋の膨張した範囲
    'map_grid_topic': '/room_map_grid',   # 確認用の部屋番号の格子地図（部屋でないマスと部屋の 2 値）
    'map_frame': 'map',                   # 部屋番号の格子地図のフレーム
    'queue_length': 10,                   # TF を待つ点群の数の上限（超えたら古いものを捨てる。20 Hz で 0.5 s）
    'timing_csv': '',                     # フレームごとの記録の CSV の場所（空なら書かない）
}

# ---- 定数 ----
NO_ROOM = 0                               # 部屋でないマスの番号（素通し）
GRID_INSIDE = 100                         # 確認用の OccupancyGrid の範囲の値
GRID_OUTSIDE = 0                          # 範囲の外の値（RViz の Map の costmap の色では透明）
MAP_NO_ROOM = 100                         # 確認用の部屋番号の格子地図の、部屋でないマスの値（RViz の Map の map の色で黒）
MAP_ROOM = 0                              # 部屋のマスの値（白）
CLOUD_QOS_DEPTH = 10                      # 点群の購読・配信の履歴の深さ
STATS_EVERY_FRAMES = 200                  # このフレーム数ごとに処理時間などをログに出す（20 Hz で 10 s）
MS_PER_S = 1000.0                         # 秒 → ミリ秒
NS_PER_S = 1e9                            # ナノ秒 → 秒
TF_POLL_S = 0.01                          # 待ち行列の点群の TF が引けるかを確かめる間隔 [s]
WARN_THROTTLE_S = 1.0                     # 点群を捨てた警告を出す間隔の下限 [s]
CSV_HEADER = 'stamp,room,points_in,points_out,wait_ms,filter_ms\n'


def load_rooms(yaml_path):
    """部屋番号の格子地図を読む。入力：room_segmentation.py の yaml の場所。
    出力：(部屋番号の uint16 配列（行 0 が +y の端）, 解像度 [m], 原点 (x, y) [m], 部屋の数)。"""
    with open(yaml_path) as f:
        info = yaml.safe_load(f)
    labels = cv2.imread(os.path.join(os.path.dirname(yaml_path), info['image']), cv2.IMREAD_UNCHANGED)
    return labels, info['resolution'], info['origin'][:2], info['num_rooms']


def disk(radius):
    """円の構造要素を作る。入力：半径 [マス]。出力：(2r+1, 2r+1) の uint8 配列（円の中が 1）。"""
    y, x = np.ogrid[-radius:radius + 1, -radius:radius + 1]
    return (x * x + y * y <= radius * radius).astype(np.uint8)


def dilate_room(labels, room, margin_cells):
    """部屋を円で膨張した範囲を、部屋を囲む矩形の中だけで作る。
    入力：部屋番号・部屋の番号・膨張量 [マス]。出力：(矩形の左上の行, 列, 矩形の中の範囲の bool 配列)。"""
    rows, cols = np.nonzero(labels == room)
    # 膨張がはみ出さないよう、部屋の矩形を膨張量だけ広げる（地図の端で切る）
    r0, c0 = max(rows.min() - margin_cells, 0), max(cols.min() - margin_cells, 0)
    r1 = min(rows.max() + margin_cells + 1, labels.shape[0])
    c1 = min(cols.max() + margin_cells + 1, labels.shape[1])
    crop = (labels[r0:r1, c0:c1] == room).astype(np.uint8)
    return r0, c0, cv2.dilate(crop, disk(margin_cells)) > 0


def xy_to_cell(x, y, origin, resolution, height):
    """map の x, y を格子のマスの番号にする（行 0 が +y の端。NaN は NaN のまま）。
    入力：x, y（配列）・原点・解像度・格子の行数。出力：(行, 列) の float の配列（小数点以下は切り捨て）。"""
    return height - 1 - np.floor((y - origin[1]) / resolution), np.floor((x - origin[0]) / resolution)


def sample_grid(grid, rows, cols, fill):
    """格子の値をマスの番号で引く。入力：2D 配列・行・列（float の配列）・格子の外（と NaN）の値。出力：値の配列。"""
    inside = (rows >= 0) & (rows < grid.shape[0]) & (cols >= 0) & (cols < grid.shape[1])   # NaN は比べると偽
    out = np.full(rows.shape, fill, dtype=grid.dtype)
    out[inside] = grid[rows[inside].astype(int), cols[inside].astype(int)]
    return out


def quaternion_to_matrix(q):
    """クォータニオンを回転行列にする。入力：geometry_msgs の Quaternion。出力：3×3 の配列。"""
    x, y, z, w = q.x, q.y, q.z, q.w
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def cloud_rows(msg):
    """点群のバイト列を 1 点 1 行にする（行の末尾の詰め物は除く）。入力：PointCloud2。出力：(点の数, point_step) の uint8 配列。"""
    data = np.frombuffer(msg.data, dtype=np.uint8).reshape(msg.height, msg.row_step)
    return np.ascontiguousarray(data[:, :msg.width * msg.point_step]).reshape(-1, msg.point_step)


def make_cloud(msg, rows):
    """残した点で点群を作る（フレーム・時刻・フィールドは元のまま）。入力：元の PointCloud2・残す点の行。出力：PointCloud2（height 1）。"""
    return PointCloud2(header=msg.header, height=1, width=len(rows), fields=msg.fields, is_bigendian=msg.is_bigendian,
                       point_step=msg.point_step, row_step=len(rows) * msg.point_step, data=rows.tobytes(),
                       is_dense=msg.is_dense)


class RoomCloudFilter(Node):
    """ロボットのいる部屋の範囲の点だけを残して点群を配信するノード。"""

    def __init__(self):
        """パラメータを読み、部屋番号の格子地図を読み、購読・配信・TF を用意する。"""
        super().__init__('room_cloud_filter')
        p = {name: self.declare_parameter(name, value).value for name, value in PARAMS.items()}
        self.labels, self.resolution, self.origin, n_rooms = load_rooms(p['rooms_yaml'])
        self.margin_cells = int(round(p['margin_m'] / self.resolution))
        self.map_frame = p['map_frame']
        self.queue_length = p['queue_length']
        self.queue = deque()                  # TF を待つ (点群, 届いた時刻 [s]) の待ち行列
        self.dropped = 0                      # TF を待ちきれずに捨てた点群の数
        self.masks = {}                       # 部屋の番号 → dilate_room の結果（初めて使うときに作る）
        self.room = None                      # 前のフレームの部屋（最初のフレームで必ず「変わった」とする）
        self.stats = []                       # ログに出すまでのフレームごとの (素通しか, 残した割合, 待ち [ms], 処理 [ms])

        # TF は待たずに確かめるだけにし、点群が届いたときと TF_POLL_S ごとに待ち行列を処理する
        self.tf_buffer = Buffer()
        self.tf_listener = TransformListener(self.tf_buffer, self)
        self.create_timer(TF_POLL_S, self.process_queue)
        latched = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE, durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.pub_cloud = self.create_publisher(
            PointCloud2, p['output_topic'], QoSProfile(depth=CLOUD_QOS_DEPTH, reliability=ReliabilityPolicy.RELIABLE))
        self.pub_room = self.create_publisher(Int32, p['room_topic'], latched)
        self.pub_grid = self.create_publisher(OccupancyGrid, p['room_grid_topic'], latched)
        # 部屋番号の格子地図は変わらないので、起動時に 1 回だけ出す（時刻 0 = RViz は最新の TF で表示する）
        self.pub_map = self.create_publisher(OccupancyGrid, p['map_grid_topic'], latched)
        self.pub_map.publish(self.to_grid(np.where(self.labels == NO_ROOM, MAP_NO_ROOM, MAP_ROOM).astype(np.int8), Time().to_msg()))
        # 入力は BEST_EFFORT で受ける（RELIABLE の配信も受けられる）
        self.create_subscription(PointCloud2, p['input_topic'], self.on_cloud,
                                 QoSProfile(depth=CLOUD_QOS_DEPTH, reliability=ReliabilityPolicy.BEST_EFFORT))
        # 記録の CSV（空なら /dev/null に書き捨てる）。1 行ごとに書き出す
        self.csv = open(p['timing_csv'] or os.devnull, 'w', buffering=1)
        self.csv.write(CSV_HEADER)
        self.get_logger().info(f"rooms {n_rooms} from {p['rooms_yaml']} ({self.labels.shape[1]} x {self.labels.shape[0]}, "
                               f"{self.resolution} m), margin {self.margin_cells * self.resolution:g} m, "
                               f"{p['input_topic']} -> {p['output_topic']}")

    def find_room(self, msg):
        """点群の時刻の LiDAR の位置から部屋を決める（TF は引けると確かめた後で呼ぶ）。入力：PointCloud2。
        出力：(部屋の番号（地図の外は NO_ROOM）, map → LiDAR の回転 3×3, 並進 (3,))。"""
        tf = self.tf_buffer.lookup_transform(self.map_frame, msg.header.frame_id, Time.from_msg(msg.header.stamp))
        t = tf.transform.translation
        trans = np.array([t.x, t.y, t.z])
        row, col = xy_to_cell(trans[:1], trans[1:2], self.origin, self.resolution, self.labels.shape[0])
        return int(sample_grid(self.labels, row, col, NO_ROOM)[0]), quaternion_to_matrix(tf.transform.rotation), trans

    def room_mask(self, room):
        """部屋の膨張した範囲を返す（初めてなら作って取っておく）。入力：部屋の番号。出力：dilate_room の結果。"""
        if room not in self.masks:
            self.masks[room] = dilate_room(self.labels, room, self.margin_cells)
        return self.masks[room]

    def filter_cloud(self, msg, room, rot, trans):
        """部屋の膨張した範囲に入る点だけを残す。入力：PointCloud2・部屋の番号・map → LiDAR の回転と並進。出力：残した点の PointCloud2。"""
        rows = cloud_rows(msg)
        pts = rows.view(dtype_from_fields(msg.fields, point_step=msg.point_step)).reshape(-1)
        xyz = np.stack([pts['x'], pts['y'], pts['z']], axis=1)
        xy = xyz @ rot[:2].T + trans[:2]                  # map での x, y（z は使わない）
        r0, c0, mask = self.room_mask(room)
        row, col = xy_to_cell(xy[:, 0], xy[:, 1], self.origin, self.resolution, self.labels.shape[0])
        keep = sample_grid(mask, row - r0, col - c0, False)
        return make_cloud(msg, rows[keep])

    def room_grid(self, room, stamp):
        """今の部屋の膨張した範囲を地図全体の OccupancyGrid にする（部屋が無ければ全部 GRID_OUTSIDE）。
        入力：部屋の番号・時刻。出力：OccupancyGrid（行 0 が -y の端）。"""
        grid = np.full(self.labels.shape, GRID_OUTSIDE, dtype=np.int8)
        if room != NO_ROOM:
            r0, c0, mask = self.room_mask(room)
            grid[r0:r0 + mask.shape[0], c0:c0 + mask.shape[1]][mask] = GRID_INSIDE
        return self.to_grid(grid, stamp)

    def to_grid(self, grid, stamp):
        """部屋番号の格子地図と同じ形の値を、地図全体の OccupancyGrid にする。
        入力：int8 の 2D 配列（行 0 が +y の端）・時刻。出力：OccupancyGrid（行 0 が -y の端）。"""
        pose = Pose()
        pose.position.x, pose.position.y = float(self.origin[0]), float(self.origin[1])
        info = MapMetaData(map_load_time=stamp, resolution=float(self.resolution),
                           width=self.labels.shape[1], height=self.labels.shape[0], origin=pose)
        msg = OccupancyGrid(info=info, data=array('b', grid[::-1].tobytes()))
        msg.header.frame_id, msg.header.stamp = self.map_frame, stamp
        return msg

    def on_cloud(self, msg):
        """届いた点群を待ち行列に入れ、溢れたらいちばん古いものを捨てて、待ち行列を処理する。入力：PointCloud2。"""
        self.queue.append((msg, time.perf_counter()))
        if len(self.queue) > self.queue_length:
            self.queue.popleft()
            self.dropped += 1
            self.get_logger().warn(f'no TF for {self.queue_length} clouds, dropped {self.dropped} in total',
                                   throttle_duration_sec=WARN_THROTTLE_S)
        self.process_queue()

    def process_queue(self):
        """待ち行列の点群を、TF が引けるものから古い順に処理する（引けない点群に当たったら止める）。"""
        while self.queue:
            msg, arrived = self.queue[0]
            if not self.tf_buffer.can_transform(self.map_frame, msg.header.frame_id, Time.from_msg(msg.header.stamp)):
                return
            self.queue.popleft()
            self.process(msg, arrived)

    def process(self, msg, arrived):
        """点群を 1 つ処理する：部屋を決め、範囲の点を残して配信し、部屋の番号・範囲・処理時間を出す。
        入力：PointCloud2・届いた時刻（time.perf_counter() [s]）。"""
        t1 = time.perf_counter()
        room, rot, trans = self.find_room(msg)
        out = msg if room == NO_ROOM else self.filter_cloud(msg, room, rot, trans)
        self.pub_cloud.publish(out)
        t2 = time.perf_counter()

        self.pub_room.publish(Int32(data=room))
        if room != self.room:                             # 部屋が変わったら範囲を出し直す
            self.get_logger().info(f'room {self.room} -> {room}')
            self.pub_grid.publish(self.room_grid(room, msg.header.stamp))
            self.room = room
        # 記録とログ
        n_in, n_out = msg.width * msg.height, out.width * out.height
        wait_ms, filter_ms = (t1 - arrived) * MS_PER_S, (t2 - t1) * MS_PER_S
        stamp = Time.from_msg(msg.header.stamp).nanoseconds / NS_PER_S
        self.csv.write(f'{stamp:.3f},{room},{n_in},{n_out},{wait_ms:.3f},{filter_ms:.3f}\n')
        self.stats.append((room == NO_ROOM, n_out / n_in, wait_ms, filter_ms))
        if len(self.stats) == STATS_EVERY_FRAMES:
            s = np.array(self.stats)
            self.get_logger().info(f'last {len(s)} frames: pass-through {int(s[:, 0].sum())}, kept {s[:, 1].mean():.0%}, '
                                   f'TF wait {s[:, 2].mean():.1f} ms, filter mean {s[:, 3].mean():.2f} / max {s[:, 3].max():.2f} ms, '
                                   f'dropped {self.dropped} in total')
            self.stats.clear()


def main():
    """ノードを起動して回す（Ctrl+C で終わる）。"""
    rclpy.init()
    node = RoomCloudFilter()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass


if __name__ == '__main__':
    main()
