#!/usr/bin/env python3
"""nvblox の 2D の ESDF の断面（~/static_esdf_pointcloud）の最新の 1 個を CSV に書く。

使い方：python3 esdf_slice_recorder.py <出力の CSV>（Ctrl+C か SIGINT で書いて終わる）
nvblox_node は bag の時刻（sim time）で ESDF を作るので、bag が止まると配信も止まる。再生中から購読して最新を持っておく。
購読している間は nvblox_node が断面の点群を作る（nvblox_node.cpp の sliceAndPublishEsdf）ので、その分の計算が増える。
出力の列：x, y, z [m]（map）、distance [m]（障害物までの距離。負は障害物の内側）
"""
import signal
import sys

import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import PointCloud2
from sensor_msgs_py import point_cloud2 as pc2

TOPIC = '/nvblox_node/static_esdf_pointcloud'
FIELDS = ('x', 'y', 'z', 'intensity')     # intensity に距離が入っている


class EsdfSliceRecorder(Node):
    """ESDF の断面を購読し、最新の 1 個を持つ。"""

    def __init__(self):
        super().__init__('esdf_slice_recorder')
        self.last = None
        qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE)
        self.create_subscription(PointCloud2, TOPIC, self.callback, qos)

    def callback(self, msg):
        """入力：断面の点群。最新として持つ。"""
        self.last = msg


def write_csv(msg, path):
    """入力：点群と出力先。CSV（x,y,z,distance）を書き、点の数を返す。"""
    points = pc2.read_points_numpy(msg, field_names=FIELDS)
    with open(path, 'w') as f:
        f.write('x,y,z,distance\n')
        for x, y, z, d in points:
            f.write(f'{x:.3f},{y:.3f},{z:.3f},{d:.4f}\n')
    return len(points)


def main():
    """SIGINT まで購読し、最後に受けた断面を CSV に書く。"""
    path = sys.argv[1]
    rclpy.init()
    node = EsdfSliceRecorder()
    stop = []
    signal.signal(signal.SIGINT, lambda *_: stop.append(True))
    signal.signal(signal.SIGTERM, lambda *_: stop.append(True))
    while not stop:
        rclpy.spin_once(node, timeout_sec=0.5)
    if node.last is None:
        print('esdf_slice_recorder: no message received')
    else:
        print(f'esdf_slice_recorder: wrote {path} ({write_csv(node.last, path)} points)')
    node.destroy_node()
    rclpy.try_shutdown()


if __name__ == '__main__':
    main()
