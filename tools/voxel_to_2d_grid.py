#!/usr/bin/env python3
"""占有（log-odds）の 3D ボクセルの地図の z の範囲を取り出し、(x, y) の列ごとの占有の確率の最大の 2D 占有格子地図にする。

使い方（コンテナの中。apt の python3-openvdb を使う）：
  python3 voxel_to_2d_grid.py <地図（.vdb か .nvblx）> <z の下限 [m]> <z の上限 [m]> <出力の名前（拡張子なし）>
決め方：z の範囲に少しでも掛かるボクセル（nvblx_occupancy_to_2d.py の layer_columns）のうち、未観測（log-odds = 0、確率 0.5）を除いた最大。
  列に観測のあるボクセルが 1 つも無いマスは未観測とする。
出力：
  <名前>/<フォルダの名前>.png・.yaml … map_server の raw の形（画素 = 確率の最大 [%]、未観測は 255）
  <名前>.npz … probability（float32。未観測は NaN）、observed_count、resolution、origin（左下の角 (x, y) [m]）、z_range。行 0 が -y の端
図は plot_occupancy_2d.py（ホスト）で描く。
"""
import os
import sys

import numpy as np

from nvblx_occupancy_to_2d import (UNKNOWN_PIXEL, column_stats, grid_of, layer_columns, to_percent, to_probability,
                                   write_map_server)
from voxel_vdb import load_map


def main(path, z_min, z_max, out):
    """3D の地図から 2D の占有格子地図を書く。入力：地図の場所、z の範囲 [m]、出力の名前。"""
    log_odds, blocks, voxel_size = load_map(path)
    columns = layer_columns(log_odds, blocks, voxel_size, z_min, z_max)
    max_lo, count = column_stats(columns)
    origin = grid_of(blocks)[0] * voxel_size
    write_map_server(os.path.join(out, os.path.basename(out)), to_percent(max_lo), origin, voxel_size,
                     {'value': f'max occupancy probability [%] over observed voxels; {UNKNOWN_PIXEL} = no observed voxel',
                      'z_range': [z_min, z_max], 'n_voxels': columns.shape[2], 'source_map': os.path.abspath(path)})
    np.savez_compressed(out + '.npz', probability=to_probability(max_lo).astype(np.float32), observed_count=count,
                        resolution=voxel_size, origin=origin, z_range=np.array([z_min, z_max]))
    print(f'{out}: voxel {voxel_size:g} m, z {z_min:g}-{z_max:g} m ({columns.shape[2]} voxels), {max_lo.shape[1]} x {max_lo.shape[0]} cells, '
          f'observed {(count > 0).sum()}, max > 0.5: {(max_lo > 0).sum()}, max < 0.5: {(max_lo < 0).sum()}')


if __name__ == '__main__':
    main(sys.argv[1], float(sys.argv[2]), float(sys.argv[3]), sys.argv[4])
