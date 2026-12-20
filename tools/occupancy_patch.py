#!/usr/bin/env python3
"""保存地図 1 つ分の「パッチ」を作る（map_saver.py が保存のたびに使う）。パッチは全体地図の合成（patch_merge.py）の入力。

パッチ（<走行のフォルダ>/patches/NNNN.npz）の中身：
  見出し：robot（ロボットの名前）、ros_time_s（保存を頼んだ ROS の時刻）、trigger（保存のきっかけ）、
          robot_xyz・robot_yaw（map でのロボットの位置 [m] と向き [rad]）、
          origin_index（原点の (x, y) の番号。全体で共通のボクセルの格子の番号。座標 = 番号 × resolution）、origin [m]、
          resolution [m]、shape（行の数, 列の数）、layers_version・layer_ids（層の z の範囲は書かない。config/map_layers.yaml にだけある）
  層ごと・マスごと（配列は (層, 行, 列)。行 = y（行 0 が -y の端）、列 = x）：
    n_occupied      … 層に掛かるボクセルのうち占有（log-odds > 0）の数（uint8）
    n_free          … 同じく空き（log-odds < 0）の数（uint8）
    last_observed_s … 最後に観測した時刻 [s]（ROS の時刻。観測なしは NaN）
  層ごと：n_voxels … 柱のボクセルの数 N（層に掛かるボクセルの段の数。どのマスも同じなので層ごとに 1 つ）
最後に観測した時刻の付け方：.nvblx にはボクセルごとの時刻が無いので、保存の時刻で代える。
  前回のパッチから柱の値（層の中の log-odds の和）が変わったマスと、前回は観測が無かったマスに今回の保存の時刻を付け、
  変わらないマスは前回の時刻を引き継ぐ。nvblox の log-odds は ±4.595（確率 0.01・0.99）で頭打ちになるので、
  頭打ちのボクセルだけの柱は観測し直しても値が変わらず、時刻は前のままになる。
"""
import numpy as np

# ---- 出力 ----
PATCH_DTYPE = np.uint8                     # ボクセルの数の型（層に掛かるボクセルの段は 255 までとする）
TIME_DTYPE = np.float64                    # 時刻の型（ROS の時刻 [s] を float32 にすると桁が足りない）


def overlap(src_origin, src_shape, dst_origin, dst_shape):
    """2 つの格子（全体で共通のボクセルの格子の上）の重なりを求める。
    入力：元の格子の原点の (x, y) の番号と (行の数, 列の数)、先の格子の原点の (x, y) の番号と (行の数, 列の数)。
    出力：(先の格子の (行, 列) のスライス, 元の格子の (行, 列) のスライス)。重ならなければ空のスライス。"""
    dx, dy = (int(v) for v in np.asarray(src_origin) - np.asarray(dst_origin))
    y0, x0 = max(dy, 0), max(dx, 0)
    y1, x1 = max(min(dy + src_shape[0], dst_shape[0]), y0), max(min(dx + src_shape[1], dst_shape[1]), x0)
    return (slice(y0, y1), slice(x0, x1)), (slice(y0 - dy, y1 - dy), slice(x0 - dx, x1 - dx))


def align(values, src_origin, dst_origin, dst_shape, fill):
    """(層, 行, 列) の配列を別の格子に置き直す。
    入力：配列、その原点の (x, y) の番号、先の原点の (x, y) の番号、先の (行の数, 列の数)、重ならない所の値。
    出力：(層, 先の行の数, 先の列の数) の配列。"""
    out = np.full(values.shape[:1] + tuple(dst_shape), fill, dtype=values.dtype)
    dst, src = overlap(src_origin, values.shape[1:], dst_origin, dst_shape)
    out[:, dst[0], dst[1]] = values[:, src[0], src[1]]
    return out


class PatchMaker:
    """前回のパッチの柱の値と時刻を覚えておき、保存のたびにパッチの配列を作る。"""

    def __init__(self, n_layers):
        """入力：層の数。最初は前回のパッチを大きさ 0 の格子として始める（どのマスも前回は観測なし）。"""
        self.origin = np.zeros(2, dtype=np.int64)
        self.signature = np.empty((n_layers, 0, 0), dtype=TIME_DTYPE)
        self.last_observed = np.empty((n_layers, 0, 0), dtype=TIME_DTYPE)

    def make(self, columns, origin_index, t_now):
        """パッチの配列を作り、次の保存のために柱の値と時刻を覚える。
        入力：層ごとの layer_columns の配列（nvblx_occupancy_to_2d.py）、原点の (x, y) の番号、保存の時刻 [s]。
        出力：(n_occupied, n_free, n_voxels, last_observed_s)。"""
        n_occupied = np.stack([(c > 0).sum(axis=2) for c in columns]).astype(PATCH_DTYPE)
        n_free = np.stack([(c < 0).sum(axis=2) for c in columns]).astype(PATCH_DTYPE)
        n_voxels = np.array([c.shape[2] for c in columns], dtype=PATCH_DTYPE)
        observed = (n_occupied > 0) | (n_free > 0)
        # 柱の値の目印（層の中の log-odds の和）。観測なしは NaN にして、前回と比べたときに「同じ」にならないようにする
        signature = np.where(observed, np.stack([c.sum(axis=2, dtype=TIME_DTYPE) for c in columns]), np.nan)
        shape = signature.shape[1:]
        prev_signature = align(self.signature, self.origin, origin_index, shape, np.nan)
        prev_time = align(self.last_observed, self.origin, origin_index, shape, np.nan)
        last_observed = np.where(observed, np.where(signature == prev_signature, prev_time, t_now), np.nan)
        self.origin, self.signature, self.last_observed = origin_index, signature, last_observed
        return n_occupied, n_free, n_voxels, last_observed
