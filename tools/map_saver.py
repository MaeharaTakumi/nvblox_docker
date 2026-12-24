#!/usr/bin/env python3
"""ロボットが前回の保存から distance_m 離れたか、折り返したか、period_s 経ったら、nvblox の地図を保存し、2D の地図・パッチ・3D ボクセルの地図（.vdb）にする。

nvblox_node の地図の消去（map_clearing_radius_m = R）と組にして使う：保存される地図は保存したときの位置の周り約 R になる（dev_log.md）。
R は R ≥ D + r にする（D = distance_m、r = 点群を積み上げる距離の上限。config/nvblox/mapper.yaml の
lidar_projective_integrator_max_integration_distance_m）。保存の直後に後ろ向きに r 先まで見た観測は、次の保存のときに
ロボットから最大 D + r 離れるので、R がそれより小さいと次の保存の前に消され、どの保存にも残らない。
D = 10 m・r = 10 m なので R = 20 m（nvblox_config.py の引数 map_clearing_radius_m:=20.0）。
使うのは占有（mapping_type: static_occupancy）の層。パッチ（occupancy_patch.py）は全体地図の合成（patch_merge.py。送り先のサーバーで
オフラインで動かす）の入力で、層（config/map_layers.yaml の z の範囲）ごと・マスごとの占有と空きのボクセルの数・占有の確率の最大と、保存の時刻を持つ。
使い方（コンテナの中。bag では use_sim_time:=true で、時間は bag の時刻で測る）：
  python3 /home/ubuntu/nvblox/tools/map_saver.py --ros-args -p use_sim_time:=true [-p distance_m:=10.0 …]（パラメータは PARAMS）
走行の終わりなど、きっかけが起きない所の地図を残すときは、サービス ~/save_now（std_srvs/Trigger）で今の地図を保存する（きっかけは manual）。
check_period_s ごとに map → robot_frame の TF（最新）を引き、起動して最初に TF が引けた位置・時刻を「前回」とする。
折り返し：前回の保存から最も遠くまで行った点から turnback_m 戻ったら保存する。前回の保存からの距離だけでは、通路の端で
distance_m 離れる前に折り返すと、端を見た位置から離れてから保存することになり、端が消去された後の地図しか残らないため。
前に進む間や 90° の曲がり角では最も遠い点がロボットの位置になるので、このきっかけは起きない。
出力（save_dir/<起動した実時間>/）：
  layers.yaml        … 層の定義（layers_yaml を写したもの。パッチと 2D の地図には層の番号と version だけを書く）
  trajectory.csv     … 確かめるたびのロボットの位置と向き（ros_time_s は TF の時刻）
  patches/NNNN.npz   … パッチ（中身は occupancy_patch.py の先頭）
  patches/index.csv  … パッチごとに 1 行（ロボットの名前・時刻・きっかけ・位置・格子・前回からの距離と時間・かかった時間）
  voxels/NNNN.vdb    … 3D ボクセルの地図（OpenVDB。グリッド log_odds。形と座標は voxel_vdb.py の先頭）。全体の 3D の地図の合成
                         （voxel_merge.py）の入力。メタデータは ros_time_s・robot・robot_xyz・robot_yaw・trigger・frame
  nvblx/NNNN.nvblx   … ~/save_map の地図（範囲は切らない。メモリにある地図すべて）
  nvblx/NNNN_info.yaml … 保存の情報：きっかけ・保存を頼んだ ROS の時刻・実時間・ロボットの位置・前回からの距離と時間・保存にかかった時間
  nvblx/NNNN_L<層>/   … nvblx_occupancy_to_2d.py の 2D の地図（層ごとのフォルダに map_server の png と yaml）。
                         同じく NNNN_L<層>.npz（正確な値）・NNNN_L<層>_check.png（確認用）
"""
import os
import shutil
import time
from datetime import datetime

import numpy as np
import rclpy
import yaml
from nvblox_msgs.srv import FilePath
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.time import Time
from std_srvs.srv import Trigger
from tf2_ros import Buffer, TransformListener

from nvblx_occupancy_to_2d import convert, count_blocks, load_layers
from occupancy_patch import make_patch
from voxel_vdb import LOG_ODDS_GRID, VDB_EXT, write_vdb

# ---- ROS のパラメータ（名前 → 既定値） ----
PARAMS = {
    'distance_m': 10.0,                   # 前回の保存からこれだけ離れたら保存する [m]（3 次元の直線距離。R ≥ D + r。上の説明）
    'turnback_m': 3.0,                    # 前回の保存から最も遠くまで行った点からこれだけ戻ったら保存する [m]（折り返しの端を残す）
    'period_s': 600.0,                    # 前回の保存からこれだけ経ったら保存する [s]（ROS の時刻）（仮）
    'check_period_s': 1.0,                # 位置と時間を確かめる間隔 [s]
    'map_frame': 'map',                   # nvblox の global_frame
    'robot_frame': 'base_link',           # ロボットのフレーム（nvblox の map_clearing_frame_id と同じにする）
    'robot_name': 'robot',                # パッチに書くロボットの名前（仮）
    'save_service': '/nvblox_node/save_map',
    'layers_yaml': '/home/ubuntu/nvblox/config/map_layers.yaml',   # 層の定義
    'save_dir': '/home/ubuntu/nvblox/maps/runs',   # この下に起動ごとのフォルダを作る
}

# ---- 定数 ----
RUN_DIR_FORMAT = '%Y_%m%d_%H%M%S'         # 起動ごとのフォルダの名前（実時間）
LAYERS_NAME = 'layers.yaml'
TRAJECTORY_NAME = 'trajectory.csv'
TRAJECTORY_HEADER = 'ros_time_s,x,y,z,qx,qy,qz,qw\n'
NVBLX_DIR = 'nvblx'                       # 保存した地図と 2D の地図
PATCH_DIR = 'patches'
VOXEL_DIR = 'voxels'                      # 3D ボクセルの地図（.vdb）
SAVE_NAME = '{:04d}'                      # 保存ごとの名前（番号は 1 から）
MAP_EXT = '.nvblx'
PATCH_EXT = '.npz'
INFO_SUFFIX = '_info.yaml'                # nvblx_occupancy_to_2d.py が読む名前と同じ
INDEX_NAME = 'index.csv'
INDEX_HEADER = ('seq,file,robot,ros_time_s,trigger,x,y,z,yaw,origin_x,origin_y,rows,cols,'
                'distance_from_last_m,back_from_farthest_m,elapsed_from_last_s,save_wall_s,process_wall_s\n')
TRIGGER_DISTANCE = 'distance'
TRIGGER_TURNBACK = 'turnback'
TRIGGER_TIME = 'time'
TRIGGER_MANUAL = 'manual'                 # ~/save_now で頼まれた保存
NS_PER_S = 1e9
TIME_DECIMALS = 3                         # 時刻・時間を書く桁
XYZ_DECIMALS = 3
QUAT_DECIMALS = 5
WARN_THROTTLE_S = 10.0                    # 待ちの警告を出す間隔の下限 [s]


def to_seconds(stamp):
    """ROS の時刻を秒にする。入力：rclpy の Time。出力：float [s]。"""
    return stamp.nanoseconds / NS_PER_S


def yaw_of(q):
    """四元数から z 軸まわりの向きを求める。入力：geometry_msgs の Quaternion。出力：向き [rad]。"""
    return float(np.arctan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z)))


def open_csv(path, header):
    """1 行ずつ書き出す CSV を開いて見出しを書く。入力：場所、見出しの行。出力：ファイル。"""
    f = open(path, 'w', buffering=1)
    f.write(header)
    return f


class MapSaver(Node):
    """距離・折り返し・時間をきっかけに nvblox の地図を保存し、2D の地図・パッチ・3D ボクセルの地図にするノード。"""

    def __init__(self):
        """パラメータを読み、保存のフォルダ・TF・サービスの呼び出し・確かめのタイマーを用意する。"""
        super().__init__('map_saver')
        p = {name: self.declare_parameter(name, value).value for name, value in PARAMS.items()}
        self.distance_m, self.turnback_m, self.period_s = p['distance_m'], p['turnback_m'], p['period_s']
        self.map_frame, self.robot_frame, self.robot_name = p['map_frame'], p['robot_frame'], p['robot_name']
        self.layers = load_layers(p['layers_yaml'])
        self.run_dir = os.path.join(p['save_dir'], datetime.now().strftime(RUN_DIR_FORMAT))
        self.nvblx_dir, self.patch_dir = os.path.join(self.run_dir, NVBLX_DIR), os.path.join(self.run_dir, PATCH_DIR)
        self.voxel_dir = os.path.join(self.run_dir, VOXEL_DIR)
        os.makedirs(self.nvblx_dir)
        os.makedirs(self.patch_dir)
        os.makedirs(self.voxel_dir)
        shutil.copyfile(p['layers_yaml'], os.path.join(self.run_dir, LAYERS_NAME))
        self.trajectory = open_csv(os.path.join(self.run_dir, TRAJECTORY_NAME), TRAJECTORY_HEADER)
        self.index = open_csv(os.path.join(self.patch_dir, INDEX_NAME), INDEX_HEADER)
        self.last = None                      # 前回の保存の (位置 (3,), ROS の時刻)。最初は TF が引けた位置・時刻
        self.farthest = None                  # 前回の保存から最も遠くまで行った点の (位置 (3,), 前回の保存からの距離 [m])
        self.seq = 0                          # 保存した数
        self.busy = False                     # 保存の返事を待っている間は次を頼まない

        self.tf_buffer = Buffer()
        self.tf_listener = TransformListener(self.tf_buffer, self)
        self.client = self.create_client(FilePath, p['save_service'])
        self.create_timer(p['check_period_s'], self.check)
        self.create_service(Trigger, '~/save_now', self.on_save_now)
        self.get_logger().info(f'save to {self.run_dir} every {self.distance_m:g} m, {self.turnback_m:g} m turnback or '
                               f"{self.period_s:g} s, layers {self.layers['layers']} (version {self.layers['version']})")

    def check(self):
        """位置を軌跡に書き、前回の保存から distance_m 離れたか、最も遠い点から turnback_m 戻ったか、period_s 経っていたら保存を頼む。"""
        if not self.tf_buffer.can_transform(self.map_frame, self.robot_frame, Time()):
            return
        tf = self.tf_buffer.lookup_transform(self.map_frame, self.robot_frame, Time())
        t, q = tf.transform.translation, tf.transform.rotation
        self.trajectory.write(f'{to_seconds(Time.from_msg(tf.header.stamp)):.{TIME_DECIMALS}f},'
                              + ','.join(f'{v:.{XYZ_DECIMALS}f}' for v in (t.x, t.y, t.z)) + ','
                              + ','.join(f'{v:.{QUAT_DECIMALS}f}' for v in (q.x, q.y, q.z, q.w)) + '\n')
        if self.busy:
            return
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
        self.request_save(trigger, pos, yaw_of(q), now, distance, back, elapsed)

    def on_save_now(self, _, response):
        """~/save_now を受けて、今の地図の保存を頼む（保存の完了は待たない。ログの saved で確かめる）。
        入力：Trigger の要求と返事。出力：返事（保存を待っている間や、まだ TF が引けていないときは success が False）。"""
        if self.busy or self.last is None or not self.client.service_is_ready():
            response.success, response.message = False, 'busy, no TF yet, or the save service is not ready'
            return response
        tf = self.tf_buffer.lookup_transform(self.map_frame, self.robot_frame, Time())
        t, now = tf.transform.translation, self.get_clock().now()
        pos = np.array([t.x, t.y, t.z])
        self.request_save(TRIGGER_MANUAL, pos, yaw_of(tf.transform.rotation), now, float(np.linalg.norm(pos - self.last[0])),
                          float(np.linalg.norm(pos - self.farthest[0])), to_seconds(now - self.last[1]))
        response.success, response.message = True, f'requested save {self.seq + 1}'
        return response

    def request_save(self, trigger, pos, yaw, now, distance, back, elapsed):
        """~/save_map を頼む（返事は on_saved で受ける）。
        入力：きっかけ・位置・向き [rad]・ROS の時刻・前回の保存からの距離 [m]・最も遠い点から戻った距離 [m]・前回の保存からの時間 [s]。"""
        self.busy = True
        name = SAVE_NAME.format(self.seq + 1)
        info = {'map': name + MAP_EXT, 'robot': self.robot_name, 'trigger': trigger,
                'ros_time_s': round(to_seconds(now), TIME_DECIMALS), 'wall_time': datetime.now().astimezone().isoformat(),
                'robot_frame': self.robot_frame, 'robot_xyz': [round(float(v), XYZ_DECIMALS) for v in pos],
                'robot_yaw': round(yaw, XYZ_DECIMALS),
                'distance_from_last_m': round(distance, XYZ_DECIMALS), 'back_from_farthest_m': round(back, XYZ_DECIMALS),
                'elapsed_from_last_s': round(elapsed, TIME_DECIMALS)}
        t_request = time.perf_counter()
        future = self.client.call_async(FilePath.Request(file_path=os.path.join(self.nvblx_dir, name + MAP_EXT)))
        future.add_done_callback(lambda f: self.on_saved(f, name, info, pos, yaw, now, t_request))

    def on_saved(self, future, name, info, pos, yaw, now, t_request):
        """保存の返事を受け、保存の情報を書いて 2D の地図・パッチ・3D ボクセルの地図にする。保存に失敗したときと、地図が空（点群を積み上げる前。
        bag の始めの TF が遅れる間など）のときは、前回を変えずに次の確かめで頼み直す（同じ番号の名前で上書きする）。
        入力：返事・保存の名前（番号）・保存の情報・頼んだときの位置と向きと ROS の時刻・頼んだ実時間（perf_counter）。"""
        self.busy = False
        save_wall = time.perf_counter() - t_request
        stem = os.path.join(self.nvblx_dir, name)
        if not future.result().success:
            self.get_logger().error(f'save failed: {stem}{MAP_EXT}')
            return
        if count_blocks(stem + MAP_EXT) == 0:
            self.get_logger().warn(f'empty map, retry later: {stem}{MAP_EXT}')
            return
        self.seq += 1
        self.last, self.farthest = (pos, now), (pos, 0.0)
        info['save_wall_s'] = round(save_wall, TIME_DECIMALS)
        with open(stem + INFO_SUFFIX, 'w') as f:
            yaml.safe_dump(info, f, sort_keys=False, allow_unicode=True)
        # 2D の地図を書き、同じ列の値からパッチを作る（パッチの時刻は保存を頼んだ ROS の時刻）
        t0 = time.perf_counter()
        _, columns, origin_index, voxel_size, log_odds, blocks = convert(stem + MAP_EXT, self.layers)
        n_occupied, n_free, p_max, n_voxels = make_patch(columns)
        origin = origin_index * voxel_size
        np.savez_compressed(os.path.join(self.patch_dir, name + PATCH_EXT), robot=self.robot_name, ros_time_s=to_seconds(now),
                            trigger=info['trigger'], robot_xyz=pos, robot_yaw=yaw, origin_index=origin_index, origin=origin,
                            resolution=voxel_size, shape=np.array(n_occupied.shape[1:]),
                            layers_version=self.layers['version'], layer_ids=[layer['id'] for layer in self.layers['layers']],
                            n_occupied=n_occupied, n_free=n_free, p_max=p_max, n_voxels=n_voxels)
        # 3D の地図を書く（値は convert が読んだもの）
        write_vdb(os.path.join(self.voxel_dir, name + VDB_EXT), {LOG_ODDS_GRID: log_odds}, blocks, voxel_size,
                  {'ros_time_s': to_seconds(now), 'robot': self.robot_name, 'robot_xyz': tuple(pos.tolist()), 'robot_yaw': yaw,
                   'trigger': info['trigger'], 'frame': self.map_frame})
        process_wall = time.perf_counter() - t0
        x, y, z = info['robot_xyz']
        self.index.write(f"{self.seq},{name + PATCH_EXT},{self.robot_name},{to_seconds(now):.{TIME_DECIMALS}f},{info['trigger']},{x},{y},{z},"
                         f"{info['robot_yaw']},{origin[0]:.{XYZ_DECIMALS}f},{origin[1]:.{XYZ_DECIMALS}f},"
                         f"{n_occupied.shape[1]},{n_occupied.shape[2]},{info['distance_from_last_m']},"
                         f"{info['back_from_farthest_m']},{info['elapsed_from_last_s']},"
                         f"{save_wall:.{TIME_DECIMALS}f},{process_wall:.{TIME_DECIMALS}f}\n")
        self.get_logger().info(f"saved {name} ({info['trigger']}, ros time {info['ros_time_s']}, save {save_wall:.2f} s, "
                               f'2D, patch and vdb {process_wall:.2f} s, {n_occupied.shape[1]} x {n_occupied.shape[2]} cells)')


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
