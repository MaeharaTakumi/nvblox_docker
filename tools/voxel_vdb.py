#!/usr/bin/env python3
"""占有（log-odds）の 3D ボクセルの地図と OpenVDB（.vdb）の読み書き。座標とボクセルの番号の変換の決まりはこのファイルだけに書く。

import して使う（コンテナの中。apt の python3-openvdb）：voxel_merge.py・voxel_compare.py・voxel_long_short.py・map_saver.py
番号と座標（nvblox の 3D の地図と同じ。s はボクセルの大きさ）：
  ボクセルの番号 i = VOXELS_PER_SIDE × ブロックの番号 + ブロックの中の番号
  ボクセルの中心の座標 = s × (i + 0.5)
  .vdb の transform は s の拡大に s/2 の平行移動を足したもの。番号をそのまま indexToWorld に渡すと中心の座標になる
配列の形：値は (ブロック数, 8, 8, 8)［x, y, z］、ブロックの番号は (ブロック数, 3)（nvblx_occupancy_to_2d.py の load_occupancy と同じ）。
.vdb のグリッド（FloatGrid。background は 0。voxel_long_short.py のグリッドだけはそのファイルの先頭のとおり）：
  log_odds … 占有の log-odds。観測のあるボクセル（0 でない）だけが active
  last_seq … 値が最後に変わった保存の番号（voxel_merge.py の合成した地図だけ）。active は log_odds と同じ
  seen_seq … 最後に観測のある保存の番号（同上）。見ていても値が変わらなければ last_seq より新しい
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
SEEN_SEQ_GRID = 'seen_seq'
BACKGROUND = UNOBSERVED_LOG_ODDS           # active でないボクセルの値の既定（観測なし）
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


def make_grid(name, values, blocks, voxel_size, background):
    """ブロックの配列から .vdb のグリッドを作る。入力：グリッドの名前、値、ブロックの番号、ボクセルの大きさ [m]、背景値。出力：FloatGrid。"""
    grid = vdb.FloatGrid(background)
    grid.name = name
    grid.transform = make_transform(voxel_size)
    # ブロックごとに書くと、ブロックの無い所は確保されず疎のままになる
    for block, first in zip(values, (blocks * VOXELS_PER_SIDE).tolist()):
        grid.copyFromArray(block, ijk=first, tolerance=TOLERANCE)
    return grid


def write_vdb(path, layers, blocks, voxel_size, metadata, backgrounds={}):
    """.vdb を書く。入力：.vdb の場所、{グリッドの名前: 値} の辞書、ブロックの番号、ボクセルの大きさ [m]、ファイルのメタデータ（辞書）、
    {グリッドの名前: 背景値} の辞書（無いグリッドは BACKGROUND）。"""
    vdb.write(path, grids=[make_grid(name, values, blocks, voxel_size, backgrounds.get(name, BACKGROUND))
                           for name, values in layers.items()], metadata=metadata)


def read_grids(path, names):
    """.vdb の複数のグリッドを、同じブロックの並びの配列にする。
    入力：.vdb の場所、グリッドの名前のリスト（先頭のグリッドで active なボクセルを持つブロックだけを読む）。
    出力：({グリッドの名前: 値}, ブロックの番号, ボクセルの大きさ [m])。active でないボクセルの値はそのグリッドの背景値。"""
    n = VOXELS_PER_SIDE
    grids = [vdb.read(path, name) for name in names]
    lo, hi = (np.array(corner) // n for corner in grids[0].evalActiveVoxelBoundingBox())   # 囲む箱の両端のブロックの番号
    size_y, size_z = (hi - lo + 1)[1:]
    # x のブロック 1 つ分の板ごとに密な配列へ写し、先頭のグリッドに値のあるブロックだけを残す（全体を密にするとメモリを使いすぎる）
    slab = np.empty((n, size_y * n, size_z * n), dtype=VOXEL_DTYPE)
    values, blocks = {name: [] for name in names}, []
    for bx in range(lo[0], hi[0] + 1):
        for name, grid in zip(names, grids):
            grid.copyToArray(slab, ijk=(int(bx) * n, int(lo[1]) * n, int(lo[2]) * n))
            cut = slab.reshape(n, size_y, n, size_z, n).transpose(1, 3, 0, 2, 4)   # (ブロック y, ブロック z, x, y, z)
            if grid is grids[0]:
                by, bz = np.nonzero((cut != grid.background).any(axis=(2, 3, 4)))
                blocks.append(np.stack([np.full_like(by, bx), by + lo[1], bz + lo[2]], axis=1))
            values[name].append(cut[by, bz])
    return ({name: np.concatenate(parts) for name, parts in values.items()}, np.concatenate(blocks),
            grids[0].transform.voxelSize()[0])


def read_vdb(path, name):
    """.vdb のグリッド 1 つをブロックの配列にする。入力：.vdb の場所、グリッドの名前。
    出力：(値, ブロックの番号, ボクセルの大きさ [m])。観測のあるボクセルを持つブロックだけ。"""
    values, blocks, voxel_size = read_grids(path, [name])
    return values[name], blocks, voxel_size


def read_header(path):
    """.vdb の値を読まずに見出しを読む。入力：.vdb の場所。出力：(ファイルのメタデータ（辞書）, グリッドの名前のリスト)。"""
    grids, metadata = vdb.readAllGridMetadata(path), vdb.readMetadata(path)
    return metadata, [grid.name for grid in grids]


def block_rows(rows, blocks):
    """ブロックが全体の配列のどの行かを引き、無いブロックには新しい行を割り当てる。
    入力：{ブロックの番号: 行} の辞書（その場で足す）、ブロックの番号。出力：行 (ブロック数,)。"""
    return np.array([rows.setdefault(block, len(rows)) for block in map(tuple, blocks.tolist())])


def grow(values, n_rows, fill):
    """全体の配列に、新しいブロックの行を足す。入力：値、足した後の行の数、足す行の値。出力：値 (n_rows, 8, 8, 8)。"""
    return np.concatenate([values, np.full((n_rows - len(values),) + values.shape[1:], fill, values.dtype)])


def load_map(path):
    """3D の地図の log-odds を読む。入力：.vdb か .nvblx の場所。出力：(log-odds, ブロックの番号, ボクセルの大きさ [m])。"""
    if os.path.splitext(path)[1] == VDB_EXT:
        return read_vdb(path, LOG_ODDS_GRID)
    log_odds, blocks, block_size = load_occupancy(path)
    return log_odds, blocks, block_size / VOXELS_PER_SIDE
