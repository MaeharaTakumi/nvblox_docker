#!/usr/bin/env python3
"""区間ごとの 3D の地図（点群の除去なし）から、ロボットのいた部屋の範囲のボクセルだけを残す（オフライン）。この後に voxel_merge.py で合成する。

room_cloud_filter.py のように点群を部屋で除くと、戸口を通り抜けた光線（空きにする観測）も消え、戸口が占有のまま残る（dev_log.md の 33）。
地図はすべての点群で作り、できたボクセルの方を部屋で切れば、戸口を空きにする観測が残る。
使い方（コンテナの中。apt の python3-openvdb を使う）：
  python3 voxel_room_mask.py <走行のフォルダ（除去なし）> <出力のフォルダ> [run（既定）|section|save]
残す範囲（どれも部屋を MARGIN_M の円で膨張したものの和。x, y で決め、z では切らない）：
  run     … 走行の全体でロボットのいた部屋
  section … その区間（前回の保存から今回の保存まで）でロボットのいた部屋
  save    … 保存したときにロボットのいた部屋（部屋を移った区間では、移る前の部屋の更新は捨てる）
出力：<出力のフォルダ>/voxels/NNNN.vdb と、合成に要る layers.yaml・patches/index.csv・trajectory.csv の写し
"""
import csv
import os
import shutil
import sys

import numpy as np

from room_cloud_filter import NO_ROOM, PARAMS, dilate_room, load_rooms, sample_grid, xy_to_cell
from voxel_merge import INDEX_CSV, LAYERS_YAML, find_saves, read_index
from voxel_vdb import LOG_ODDS_GRID, load_map, read_header, voxel_centers, write_vdb

MARGIN_M = PARAMS['margin_m']              # 部屋を膨張する量 [m]（room_cloud_filter.py と同じ）
TRAJECTORY_CSV = 'trajectory.csv'


def rooms_on_path(run_dir, labels, resolution, origin):
    """軌跡の点ごとの部屋の番号を求める。入力：走行のフォルダ、load_rooms の値。出力：(時刻 [s], 部屋の番号) の配列 2 つ。"""
    with open(os.path.join(run_dir, TRAJECTORY_CSV)) as f:
        rows = [(float(r['ros_time_s']), float(r['x']), float(r['y'])) for r in csv.DictReader(f)]
    t, x, y = np.array(rows).T
    return t, sample_grid(labels, *xy_to_cell(x, y, origin, resolution, labels.shape[0]), NO_ROOM)


def main(run_dir, out_dir, scope='run'):
    """区間ごとの地図を部屋で切って書く。入力：走行のフォルダ、出力のフォルダ、残す範囲の決め方。"""
    labels, resolution, origin, _ = load_rooms(PARAMS['rooms_yaml'])
    t, room = rooms_on_path(run_dir, labels, resolution, origin)
    os.makedirs(os.path.join(out_dir, 'voxels'), exist_ok=True)
    os.makedirs(os.path.join(out_dir, os.path.dirname(INDEX_CSV)), exist_ok=True)
    for name in (LAYERS_YAML, INDEX_CSV, TRAJECTORY_CSV):
        shutil.copyfile(os.path.join(run_dir, name), os.path.join(out_dir, name))
    masks, previous = {}, -np.inf
    times = {int(r['seq']): float(r['ros_time_s']) for r in read_index(run_dir)}
    for seq, path in find_saves(run_dir):
        used = {'run': np.ones(len(t), bool), 'section': (t > previous) & (t <= times[seq]),
                'save': np.arange(len(t)) == np.flatnonzero((t <= times[seq]) & (room != NO_ROOM))[-1]}[scope]
        previous = times[seq]
        rooms = sorted(set(room[used].tolist()) - {NO_ROOM})
        area = np.zeros(labels.shape, bool)
        for i in rooms:
            r0, c0, mask = masks.setdefault(i, dilate_room(labels, i, int(round(MARGIN_M / resolution))))
            area[r0:r0 + mask.shape[0], c0:c0 + mask.shape[1]] |= mask
        log_odds, blocks, voxel_size = load_map(path)
        xyz = voxel_centers(blocks, np.ones(log_odds.shape, bool), voxel_size)
        keep = sample_grid(area, *xy_to_cell(xyz[:, 0], xyz[:, 1], origin, resolution, labels.shape[0]), False)
        write_vdb(os.path.join(out_dir, 'voxels', os.path.basename(path)),
                  {LOG_ODDS_GRID: np.where(keep.reshape(log_odds.shape), log_odds, 0).astype(log_odds.dtype)},
                  blocks, voxel_size, {k: v for k, v in read_header(path)[0].items() if not k.startswith('file_')})
        print(f'{seq:04d}: rooms {rooms}, kept {keep.mean():.0%} of voxels')


if __name__ == '__main__':
    main(*sys.argv[1:4])
