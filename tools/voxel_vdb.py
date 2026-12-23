#!/usr/bin/env python3
"""占有（log-odds）の 3D ボクセルの地図と OpenVDB（.vdb）の読み書き。座標とボクセルの番号の変換の決まりはこのファイルだけに書く。

import して使う（コンテナの中。apt の python3-openvdb）：voxel_merge.py・voxel_compare.py・map_saver.py
番号と座標（nvblox の 3D の地図と同じ。s はボクセルの大きさ）：
  ボクセルの番号 i = VOXELS_PER_SIDE × ブロックの番号 + ブロックの中の番号
  ボクセルの中心の座標 = s × (i + 0.5)
  .vdb の transform は s の拡大に s/2 の平行移動を足したもの。番号をそのまま indexToWorld に渡すと中心の座標になる
配列の形：値は (ブロック数, 8, 8, 8)［x, y, z］、ブロックの番号は (ブロック数, 3)（nvblx_occupancy_to_2d.py の load_occupancy と同じ）。
.vdb のグリッド（FloatGrid。background は 0）：
  log_odds … 占有の log-odds。観測のあるボクセル（0 でない）だけが active
  last_seq … 値が最後に変わった保存の番号（voxel_merge.py の合成した地図だけ）。active は log_odds と同じ
観測のあるボクセルが 1 つも無いブロックは .vdb に残らない（読み直すと無いブロックになる。値はどちらも観測なし）。
"""
import os

import numpy as np
import pyopenvdb as vdb

from nvblx_occupancy_to_2d import UNOBSERVED_LOG_ODDS, VOXEL_DTYPE, VOXELS_PER_SIDE, load_occupancy

# ---- .vdb の形 ----
VDB_EXT = '.vdb'
LOG_ODDS_GRID = 'log_odds'
LAST_SEQ_GRID = 'last_seq'
BACKGROUND = UNOBSERVED_LOG_ODDS           # active でないボクセルの値（観測なし）
TOLERANCE = 0.0                            # background とみなす差（0：ちょうど background の値だけを active にしない）
CENTER_OFFSET = 0.5                        # ボクセルの角から中心まで [ボクセル]


def make_transform(voxel_size):
    """番号 → ボクセルの中心の座標の変換を作る。入力：ボクセルの大きさ [m]。出力：.vdb の Transform。"""
    transform = vdb.createLinearTransform(voxelSize=voxel_size)
    transform.translate((CENTER_OFFSET * voxel_size,) * 3)
    return transform


def voxel_centers(blocks, mask, voxel_size):
    """選んだボクセルの中心の座標を求める。入力：ブロックの番号、選ぶボクセルの bool (ブロック数, 8, 8, 8)、ボクセルの大きさ [m]。
    出力：座標 (選んだ数, 3) [m]（mask で値の配列から取り出した順と同じ）。"""
    b, *inside = np.nonzero(mask)
    return (blocks[b] * VOXELS_PER_SIDE + np.stack(inside, axis=1) + CENTER_OFFSET) * voxel_size


def make_grid(name, values, blocks, voxel_size):
    """ブロックの配列から .vdb のグリッドを作る。入力：グリッドの名前、値、ブロックの番号、ボクセルの大きさ [m]。出力：FloatGrid。"""
    grid = vdb.FloatGrid(BACKGROUND)
    grid.name = name
    grid.transform = make_transform(voxel_size)
    # ブロックごとに書くと、ブロックの無い所は確保されず疎のままになる
    for block, first in zip(values, (blocks * VOXELS_PER_SIDE).tolist()):
        grid.copyFromArray(block, ijk=first, tolerance=TOLERANCE)
    return grid


def write_vdb(path, layers, blocks, voxel_size, metadata):
    """.vdb を書く。入力：.vdb の場所、{グリッドの名前: 値} の辞書、ブロックの番号、ボクセルの大きさ [m]、ファイルのメタデータ（辞書）。"""
    vdb.write(path, grids=[make_grid(name, values, blocks, voxel_size) for name, values in layers.items()], metadata=metadata)


def read_vdb(path, name):
    """.vdb のグリッドをブロックの配列にする。入力：.vdb の場所、グリッドの名前。
    出力：(値, ブロックの番号, ボクセルの大きさ [m])。観測のあるボクセルを持つブロックだけ。"""
    n = VOXELS_PER_SIDE
    grid = vdb.read(path, name)
    lo, hi = (np.array(corner) // n for corner in grid.evalActiveVoxelBoundingBox())   # 囲む箱の両端のブロックの番号
    size_y, size_z = (hi - lo + 1)[1:]
    # x のブロック 1 つ分の板ごとに密な配列へ写し、観測のあるブロックだけを残す（全体を密にするとメモリを使いすぎる）
    slab = np.empty((n, size_y * n, size_z * n), dtype=VOXEL_DTYPE)
    values, blocks = [], []
    for bx in range(lo[0], hi[0] + 1):
        grid.copyToArray(slab, ijk=(int(bx) * n, int(lo[1]) * n, int(lo[2]) * n))
        cut = slab.reshape(n, size_y, n, size_z, n).transpose(1, 3, 0, 2, 4)   # (ブロック y, ブロック z, x, y, z)
        by, bz = np.nonzero((cut != BACKGROUND).any(axis=(2, 3, 4)))
        values.append(cut[by, bz])
        blocks.append(np.stack([np.full_like(by, bx), by + lo[1], bz + lo[2]], axis=1))
    return np.concatenate(values), np.concatenate(blocks), grid.transform.voxelSize()[0]


def load_map(path):
    """3D の地図の log-odds を読む。入力：.vdb か .nvblx の場所。出力：(log-odds, ブロックの番号, ボクセルの大きさ [m])。"""
    if os.path.splitext(path)[1] == VDB_EXT:
        return read_vdb(path, LOG_ODDS_GRID)
    log_odds, blocks, block_size = load_occupancy(path)
    return log_odds, blocks, block_size / VOXELS_PER_SIDE
