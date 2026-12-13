#!/usr/bin/env python3
"""保存した地図（.nvblx）の TSDF か占有（log-odds）の層から、高さの範囲のボクセルを取り出し、(x, y) の列ごとの最大値の 2D 格子地図を作る。

使い方：python3 layer_to_2d_grid.py <run のフォルダ> <z の下限 [m]> <z の上限 [m]>
入力：<フォルダ>/map.nvblx（nvblox_record が保存する SQLite。tsdf_layer_data か occupancy_layer_data にブロックがある方を使う）
出力：<フォルダ>/grid2d_<層>_z<下限>-<上限>.csv。1 行が 1 マス（ボクセルと同じ大きさ）で、列は
  x, y           … マスの中心 [m]（map）
  value_max      … 範囲内の観測済みボクセルの値の最大（TSDF は距離 [m]、占有は log-odds）
  value_min      … 同じく最小（TSDF で障害物を見るなら最小の方が向く。参考）
  n_observed     … 範囲内の観測済みボクセルの数
観測済みの判定：TSDF は weight > 0、占有は log-odds ≠ 0（確率 0.5 でない。nvblox の esdf_integrator.cu の isVoxelObserved と同じ考え）。
観測済みのボクセルが 1 つも無い列は出力しない。ボクセルの高さはボクセルの中心（nvblox の getCenterPositionFromBlockIndexAndVoxelIndex）で判定する。
ブロックの中身は voxels[x][y][z]（z が最も速く変わる）で、TSDF は (distance, weight) の float 2 つ、占有は log_odds の float 1 つ（nvblox の blox.h・voxels.h・block_serialization_impl.h）。
"""
import os
import sqlite3
import sys

import numpy as np

VOXELS_PER_SIDE = 8                     # nvblox の VoxelBlock::kVoxelsPerSide
LAYERS = {                              # 層の名前 → (1 ボクセルの float の数, 値の列, 観測済みの判定)
    'tsdf': (2, 0, lambda v: v[..., 1] > 0.0),
    'occupancy': (1, 0, lambda v: v[..., 0] != 0.0),
}


def pick_layer(con):
    """ブロックのある層を選ぶ。入力：SQLite の接続。出力：層の名前（'tsdf' か 'occupancy'）。"""
    for name in LAYERS:
        if con.execute(f'select count(*) from {name}_layer_data').fetchone()[0] > 0:
            return name
    raise RuntimeError('no tsdf / occupancy blocks in the map')


def load_voxels(con, layer, z_min, z_max):
    """範囲の高さの観測済みボクセルを読む。入力：接続・層・z の範囲。出力：(x, y の整数の格子番号 (N, 2), 値 (N,), ボクセルの大きさ)。"""
    block_size = con.execute(f"select value_float from {layer}_layer_metadata where param_name='block_size'").fetchone()[0]
    voxel = block_size / VOXELS_PER_SIDE
    n_float, value_col, observed = LAYERS[layer]
    # 範囲に掛かるブロックだけを読む
    bz_min = int(np.floor(z_min / block_size))
    bz_max = int(np.floor(z_max / block_size))
    rows = con.execute(f'select index_x, index_y, index_z, data from {layer}_layer_data '
                       'where index_z between ? and ?', (bz_min, bz_max)).fetchall()
    idx = np.arange(VOXELS_PER_SIDE)
    vx, vy, vz = np.meshgrid(idx, idx, idx, indexing='ij')   # voxels[x][y][z] の順
    cells, values = [], []
    for bx, by, bz, data in rows:
        v = np.frombuffer(data, dtype='<f4').reshape(VOXELS_PER_SIDE, VOXELS_PER_SIDE, VOXELS_PER_SIDE, n_float)
        zc = bz * block_size + (vz + 0.5) * voxel            # ボクセルの中心の高さ
        mask = observed(v) & (zc >= z_min) & (zc <= z_max)
        if not mask.any():
            continue
        gx = bx * VOXELS_PER_SIDE + vx[mask]
        gy = by * VOXELS_PER_SIDE + vy[mask]
        cells.append(np.stack([gx, gy], axis=1))
        values.append(v[..., value_col][mask])
    return np.concatenate(cells), np.concatenate(values), voxel


def reduce_columns(cells, values):
    """(x, y) の列ごとに最大・最小・数を出す。入力：格子番号 (N, 2)・値 (N,)。出力：一意の格子番号、最大、最小、数。"""
    uniq, inv = np.unique(cells, axis=0, return_inverse=True)
    inv = inv.ravel()
    vmax = np.full(len(uniq), -np.inf)
    vmin = np.full(len(uniq), np.inf)
    np.maximum.at(vmax, inv, values)
    np.minimum.at(vmin, inv, values)
    count = np.bincount(inv, minlength=len(uniq))
    return uniq, vmax, vmin, count


def main():
    """引数の run の地図から 2D 格子地図の CSV を書く。"""
    folder, z_min, z_max = sys.argv[1], float(sys.argv[2]), float(sys.argv[3])
    con = sqlite3.connect(f'file:{os.path.join(folder, "map.nvblx")}?mode=ro', uri=True)
    layer = pick_layer(con)
    cells, values, voxel = load_voxels(con, layer, z_min, z_max)
    uniq, vmax, vmin, count = reduce_columns(cells, values)
    xy = (uniq + 0.5) * voxel                                # マスの中心
    out = os.path.join(folder, f'grid2d_{layer}_z{z_min:g}-{z_max:g}.csv')
    with open(out, 'w') as f:
        f.write('x,y,value_max,value_min,n_observed\n')
        for (x, y), a, b, n in zip(xy, vmax, vmin, count):
            f.write(f'{x:.3f},{y:.3f},{a:.5f},{b:.5f},{n}\n')
    print(f'{out}: layer {layer}, voxel {voxel:g} m, {len(uniq)} cells, {len(values)} voxels')


if __name__ == '__main__':
    main()
