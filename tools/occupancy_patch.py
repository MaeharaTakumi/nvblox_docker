#!/usr/bin/env python3
"""保存地図 1 つ分の「パッチ」を作る（map_saver.py が保存のたびに使う）。パッチは全体地図の合成（patch_merge.py）の入力。

パッチ（<走行のフォルダ>/patches/NNNN.npz）の中身：
  見出し：robot（ロボットの名前）、ros_time_s（保存を頼んだ ROS の時刻）、trigger（保存のきっかけ）、
          robot_xyz・robot_yaw（map でのロボットの位置 [m] と向き [rad]）、
          origin_index（原点の (x, y) の番号。全体で共通のボクセルの格子の番号。座標 = 番号 × resolution）、origin [m]、
          resolution [m]、shape（行の数, 列の数）、layers_version・layer_ids（層の z の範囲は書かない。config/map_layers.yaml にだけある）
  層ごと・マスごと（配列は (層, 行, 列)。行 = y（行 0 が -y の端）、列 = x）：
    n_occupied … 層に掛かるボクセルのうち占有（log-odds > 0）の数（uint8）
    n_free     … 同じく空き（log-odds < 0）の数（uint8）
    p_max      … 同じく占有の確率の最大 [%]（uint8、0〜100。観測なしは 255）
  層ごと：n_voxels … 柱のボクセルの数 N（層に掛かるボクセルの段の数。どのマスも同じなので層ごとに 1 つ）
観測の時刻：観測のあるマス（n_occupied か n_free が 1 以上）は、すべて ros_time_s に観測したとみなす。柱のボクセルがすべて
  未観測のマス（どちらも 0）は、全体地図を更新しない。消去の半径の中に残っているが LiDAR が届いていないマス（保存の位置から
  10〜20 m）も今回の観測になるが、10 号館の 1 周では観測のあるマスの 6 % だった。
"""
import numpy as np

from nvblx_occupancy_to_2d import column_stats, to_percent

# ---- 出力 ----
PATCH_DTYPE = np.uint8                     # ボクセルの数と確率 [%] の型（層に掛かるボクセルの段は 255 までとする）


def overlap(src_origin, src_shape, dst_origin, dst_shape):
    """2 つの格子（全体で共通のボクセルの格子の上）の重なりを求める。
    入力：元の格子の原点の (x, y) の番号と (行の数, 列の数)、先の格子の原点の (x, y) の番号と (行の数, 列の数)。
    出力：(先の格子の (行, 列) のスライス, 元の格子の (行, 列) のスライス)。重ならなければ空のスライス。"""
    dx, dy = (int(v) for v in np.asarray(src_origin) - np.asarray(dst_origin))
    y0, x0 = max(dy, 0), max(dx, 0)
    y1, x1 = max(min(dy + src_shape[0], dst_shape[0]), y0), max(min(dx + src_shape[1], dst_shape[1]), x0)
    return (slice(y0, y1), slice(x0, x1)), (slice(y0 - dy, y1 - dy), slice(x0 - dx, x1 - dx))


def make_patch(columns):
    """パッチの配列を作る。入力：層ごとの layer_columns の配列（nvblx_occupancy_to_2d.py）。出力：(n_occupied, n_free, p_max, n_voxels)。"""
    n_occupied = np.stack([(c > 0).sum(axis=2) for c in columns]).astype(PATCH_DTYPE)
    n_free = np.stack([(c < 0).sum(axis=2) for c in columns]).astype(PATCH_DTYPE)
    p_max = np.stack([to_percent(column_stats(c)[0]) for c in columns]).astype(PATCH_DTYPE)
    n_voxels = np.array([c.shape[2] for c in columns], dtype=PATCH_DTYPE)
    return n_occupied, n_free, p_max, n_voxels
