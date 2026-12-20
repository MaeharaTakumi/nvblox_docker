#!/usr/bin/env python3
"""ロボットが前回の保存から distance_m 離れたか、折り返したか、period_s 経ったら、nvblox の地図を保存して 2D にする。

nvblox_node の地図の消去（map_clearing_radius_m）と組にして使う：消去の半径を点群を積み上げる距離の上限（10 m）と同じにすると、
保存される地図は保存したときの位置の周り半径約 10 m になる（dev_log.md）。2D にするのは占有（mapping_type: static_occupancy）の層。
使い方（コンテナの中。bag では use_sim_time:=true で、時間は bag の時刻で測る）：
  python3 /root/nvblox/tools/map_saver.py --ros-args -p use_sim_time:=true [-p distance_m:=10.0 …]（パラメータは PARAMS）
check_period_s ごとに map → robot_frame の TF（最新）を引き、起動して最初に TF が引けた位置・時刻を「前回」とする。
折り返し：前回の保存から最も遠くまで行った点から turnback_m 戻ったら保存する。前回の保存からの距離だけでは、通路の端で
distance_m 離れる前に折り返すと、端を見た位置から離れてから保存することになり、端が消去された後の地図しか残らないため。
前に進む間や 90° の曲がり角では最も遠い点がロボットの位置になるので、このきっかけは起きない。
出力（save_dir/<起動した実時間>/）：
  map_<番号>.nvblx       … ~/save_map の地図（範囲は切らない。メモリにある地図すべて）
  map_<番号>_info.yaml   … 保存の情報：きっかけ・保存を頼んだ ROS の時刻・実時間・ロボットの位置・前回からの距離と時間・保存にかかった時間
  map_<番号>_z…/         … nvblx_occupancy_to_2d.py の 2D の地図（z の範囲ごとのフォルダに map_server の png と yaml。yaml に保存の情報を写す）
  map_<番号>_z….npz・_check.png … 同じく 2D の正確な値と確認用の画像
  saves.csv              … 保存ごとに 1 行
"""
import os
import time
from datetime import datetime

import numpy as np
import rclpy
import yaml
from nvblox_msgs.srv import FilePath
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.time import Time
from tf2_ros import Buffer, TransformListener

from nvblx_occupancy_to_2d import convert

# ---- ROS のパラメータ（名前 → 既定値） ----
PARAMS = {
    'distance_m': 10.0,                   # 前回の保存からこれだけ離れたら保存する [m]（3 次元の直線距離）
    'turnback_m': 3.0,                    # 前回の保存から最も遠くまで行った点からこれだけ戻ったら保存する [m]（折り返しの端を残す）
    'period_s': 600.0,                    # 前回の保存からこれだけ経ったら保存する [s]（ROS の時刻）
    'check_period_s': 1.0,                # 位置と時間を確かめる間隔 [s]
    'map_frame': 'map',                   # nvblox の global_frame
    'robot_frame': 'base_link',           # ロボットのフレーム（nvblox の map_clearing_frame_id と同じにする）
    'save_service': '/nvblox_node/save_map',
    'save_dir': '/root/nvblox/maps/map_saver',   # この下に起動ごとのフォルダを作る
    'z_ranges': [12.44, 13.24],           # 2D にする z の範囲 [m]（z_min, z_max の組を並べる）。10 号館は床 + 0.2〜1.0 m
}

# ---- 定数 ----
RUN_DIR_FORMAT = '%Y_%m%d_%H%M%S'         # 起動ごとのフォルダの名前（実時間）
MAP_NAME = 'map_{:03d}'                   # 保存する地図の名前（番号は 1 から）
MAP_EXT = '.nvblx'
INFO_SUFFIX = '_info.yaml'                # nvblx_occupancy_to_2d.py が読む名前と同じ
CSV_NAME = 'saves.csv'
CSV_HEADER = 'seq,trigger,ros_time_s,x,y,z,distance_from_last_m,back_from_farthest_m,elapsed_from_last_s,save_wall_s,convert_wall_s\n'
TRIGGER_DISTANCE = 'distance'
TRIGGER_TURNBACK = 'turnback'
TRIGGER_TIME = 'time'
NS_PER_S = 1e9
TIME_DECIMALS = 3                         # 時刻・時間を書く桁
XYZ_DECIMALS = 3
WARN_THROTTLE_S = 10.0                    # 待ちの警告を出す間隔の下限 [s]


def to_seconds(stamp):
    """ROS の時刻を秒にする。入力：rclpy の Time。出力：float [s]。"""
    return stamp.nanoseconds / NS_PER_S


class MapSaver(Node):
    """距離か時間をきっかけに nvblox の地図を保存し、2D にするノード。"""

    def __init__(self):
        """パラメータを読み、保存のフォルダ・TF・サービスの呼び出し・確かめのタイマーを用意する。"""
        super().__init__('map_saver')
        p = {name: self.declare_parameter(name, value).value for name, value in PARAMS.items()}
        self.distance_m, self.turnback_m, self.period_s = p['distance_m'], p['turnback_m'], p['period_s']
        self.map_frame, self.robot_frame = p['map_frame'], p['robot_frame']
        self.z_ranges = list(zip(p['z_ranges'][::2], p['z_ranges'][1::2]))
        self.run_dir = os.path.join(p['save_dir'], datetime.now().strftime(RUN_DIR_FORMAT))
        os.makedirs(self.run_dir)
        self.csv = open(os.path.join(self.run_dir, CSV_NAME), 'w', buffering=1)
        self.csv.write(CSV_HEADER)
        self.last = None                      # 前回の保存の (位置 (3,), ROS の時刻)。最初は TF が引けた位置・時刻
        self.farthest = None                  # 前回の保存から最も遠くまで行った点の (位置 (3,), 前回の保存からの距離 [m])
        self.seq = 0                          # 保存した数
        self.busy = False                     # 保存の返事を待っている間は次を頼まない

        self.tf_buffer = Buffer()
        self.tf_listener = TransformListener(self.tf_buffer, self)
        self.client = self.create_client(FilePath, p['save_service'])
        self.create_timer(p['check_period_s'], self.check)
        self.get_logger().info(f'save to {self.run_dir} every {self.distance_m:g} m, {self.turnback_m:g} m turnback or {self.period_s:g} s, '
                               f'2D z ranges {self.z_ranges}')

    def check(self):
        """位置と時間を確かめ、前回の保存から distance_m 離れたか、最も遠い点から turnback_m 戻ったか、period_s 経っていたら保存を頼む。"""
        if self.busy or not self.tf_buffer.can_transform(self.map_frame, self.robot_frame, Time()):
            return
        t = self.tf_buffer.lookup_transform(self.map_frame, self.robot_frame, Time()).transform.translation
        pos, now = np.array([t.x, t.y, t.z]), self.get_clock().now()
        if self.last is None:                 # 最初に TF が引けた位置・時刻を前回とする
            self.last, self.farthest = (pos, now), (pos, 0.0)
            return
        distance = float(np.linalg.norm(pos - self.last[0]))
        if distance > self.farthest[1]:       # 前回の保存から最も遠い点を更新する（前に進む間はロボットの位置になる）
            self.farthest = (pos, distance)
        back = float(np.linalg.norm(pos - self.farthest[0]))   # 最も遠い点から戻った距離（折り返すと増える）
        elapsed = to_seconds(now - self.last[1])
        trigger = (TRIGGER_DISTANCE if distance >= self.distance_m else TRIGGER_TURNBACK if back >= self.turnback_m
                   else TRIGGER_TIME if elapsed >= self.period_s else None)
        if trigger is None:
            return
        if not self.client.service_is_ready():
            self.get_logger().warn(f'{self.client.srv_name} is not ready', throttle_duration_sec=WARN_THROTTLE_S)
            return
        self.request_save(trigger, pos, now, distance, back, elapsed)

    def request_save(self, trigger, pos, now, distance, back, elapsed):
        """~/save_map を頼む（返事は on_saved で受ける）。
        入力：きっかけ・位置・ROS の時刻・前回の保存からの距離 [m]・最も遠い点から戻った距離 [m]・前回の保存からの時間 [s]。"""
        self.busy = True
        name = os.path.join(self.run_dir, MAP_NAME.format(self.seq + 1))
        info = {'map': os.path.basename(name) + MAP_EXT, 'trigger': trigger,
                'ros_time_s': round(to_seconds(now), TIME_DECIMALS), 'wall_time': datetime.now().astimezone().isoformat(),
                'robot_frame': self.robot_frame, 'robot_xyz': [round(float(v), XYZ_DECIMALS) for v in pos],
                'distance_from_last_m': round(distance, XYZ_DECIMALS), 'back_from_farthest_m': round(back, XYZ_DECIMALS),
                'elapsed_from_last_s': round(elapsed, TIME_DECIMALS)}
        t_request = time.perf_counter()
        future = self.client.call_async(FilePath.Request(file_path=name + MAP_EXT))
        future.add_done_callback(lambda f: self.on_saved(f, name, info, pos, now, t_request))

    def on_saved(self, future, name, info, pos, now, t_request):
        """保存の返事を受け、保存の情報を書いて 2D にする。保存に失敗したら前回を変えずに次の確かめで頼み直す。
        入力：返事・地図の名前（拡張子なし）・保存の情報・頼んだときの位置と ROS の時刻・頼んだ実時間（perf_counter）。"""
        self.busy = False
        save_wall = time.perf_counter() - t_request
        if not future.result().success:
            self.get_logger().error(f'save failed: {name}{MAP_EXT}')
            return
        self.seq += 1
        self.last, self.farthest = (pos, now), (pos, 0.0)
        info['save_wall_s'] = round(save_wall, TIME_DECIMALS)
        with open(name + INFO_SUFFIX, 'w') as f:
            yaml.safe_dump(info, f, sort_keys=False, allow_unicode=True)
        t0 = time.perf_counter()
        outputs = convert(name + MAP_EXT, self.z_ranges)
        convert_wall = time.perf_counter() - t0
        x, y, z = info['robot_xyz']
        self.csv.write(f"{self.seq},{info['trigger']},{info['ros_time_s']:.{TIME_DECIMALS}f},{x},{y},{z},"
                       f"{info['distance_from_last_m']},{info['back_from_farthest_m']},{info['elapsed_from_last_s']},{save_wall:.{TIME_DECIMALS}f},"
                       f"{convert_wall:.{TIME_DECIMALS}f}\n")
        self.get_logger().info(f"saved {info['map']} ({info['trigger']}, ros time {info['ros_time_s']}, "
                               f'save {save_wall:.2f} s, 2D {convert_wall:.2f} s): {[os.path.basename(o) for o in outputs]}')


def main():
    """ノードを起動して回す（Ctrl+C で終わる）。"""
    rclpy.init()
    node = MapSaver()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass


if __name__ == '__main__':
    main()
