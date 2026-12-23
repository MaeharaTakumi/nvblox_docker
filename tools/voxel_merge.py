#!/usr/bin/env python3
"""走行 1 回の保存地図（map_saver.py）を合成して、全体の 3D ボクセルの地図を作る（オフラインで動かす）。

使い方（コンテナの中。apt の python3-openvdb を使う）：
  python3 voxel_merge.py <走行のフォルダ>
入力：<走行のフォルダ>/voxels/NNNN.vdb（無ければ nvblx/NNNN.nvblx）と、保存の時刻・位置・きっかけの patches/index.csv
決め方（ボクセルごと。保存を番号の順に処理する）：
  番号 n の保存で観測のあるボクセル（log-odds ≠ 0）だけを、その保存の値 S にする（L ← S）。値が今の L と違えば last_seq ← n。
  観測の無いボクセルは変えない（最新の保存を優先し、未観測だけを過去の値で埋める）。
  保存の値はそれまでの観測を足した log-odds なので、保存どうしは足さない（同じ観測を 2 回数えることになる）。
出力：
  <走行のフォルダ>/voxel_map.vdb … グリッド log_odds・last_seq（voxel_vdb.py の先頭）。メタデータは frame・run・robot・
    saves（JSON の文字列。保存ごとの seq・ros_time_s・xyz・trigger。last_seq から時刻と位置を引くのに使う）
  <走行のフォルダ>/voxel_map.ply … 確認用。占有（log-odds > 0）のボクセルの中心の点を高さで色分けしたもの
"""
import csv
import glob
import json
import os
import sys

import cv2
import numpy as np
import yaml

from nvblx_occupancy_to_2d import UNOBSERVED_LOG_ODDS, VOXEL_DTYPE, VOXELS_PER_SIDE
from voxel_vdb import LAST_SEQ_GRID, LOG_ODDS_GRID, load_map, voxel_centers, write_vdb

# ---- 入力（<走行のフォルダ> からの場所） ----
VDB_SAVES = 'voxels/*.vdb'
NVBLX_SAVES = 'nvblx/*.nvblx'              # voxels が無いとき（.vdb を書く前の走行）に使う
INDEX_CSV = 'patches/index.csv'
LAYERS_YAML = 'layers.yaml'                # frame を読む

# ---- 出力 ----
MAP_NAME = 'voxel_map'
OCCUPIED_LOG_ODDS = 0.0                    # これより大きければ占有（確率 0.5。nvblox の ESDF の障害物と同じ）
PLY_COLORMAP = cv2.COLORMAP_VIRIDIS        # 高さの色（低い = 紫、高い = 黄）
COLOR_MAX = 255
PLY_POINT = [('x', '<f4'), ('y', '<f4'), ('z', '<f4'), ('red', 'u1'), ('green', 'u1'), ('blue', 'u1')]
PLY_TYPES = {'<f4': 'float', 'u1': 'uchar'}


def find_saves(run_dir):
    """保存ごとの 3D の地図を探す。入力：走行のフォルダ。出力：番号の順の (番号, 場所) のリスト。"""
    paths = glob.glob(os.path.join(run_dir, VDB_SAVES)) or glob.glob(os.path.join(run_dir, NVBLX_SAVES))
    return sorted((int(os.path.splitext(os.path.basename(path))[0]), path) for path in paths)


def read_index(run_dir):
    """保存の記録を読む。入力：走行のフォルダ。出力：index.csv の行（辞書）のリスト。"""
    with open(os.path.join(run_dir, INDEX_CSV)) as f:
        return list(csv.DictReader(f))


def merge(saves):
    """保存を番号の順に合成する。入力：find_saves のリスト。
    出力：(log-odds, last_seq, ブロックの番号, ボクセルの大きさ [m])。配列の形は voxel_vdb.py の先頭。"""
    rows = {}                                           # ブロックの番号 → 全体の配列の行
    shape = (0,) + (VOXELS_PER_SIDE,) * 3
    log_odds, last_seq = np.empty(shape, VOXEL_DTYPE), np.empty(shape, VOXEL_DTYPE)
    for seq, path in saves:
        values, blocks, voxel_size = load_map(path)
        at = np.array([rows.setdefault(block, len(rows)) for block in map(tuple, blocks.tolist())])
        # 新しいブロックの行を、観測なしの値で足す
        added = np.full((len(rows) - len(log_odds),) + shape[1:], UNOBSERVED_LOG_ODDS, VOXEL_DTYPE)
        log_odds, last_seq = np.concatenate([log_odds, added]), np.concatenate([last_seq, added])
        observed = values != UNOBSERVED_LOG_ODDS
        last_seq[at] = np.where(observed & (values != log_odds[at]), seq, last_seq[at])
        log_odds[at] = np.where(observed, values, log_odds[at])
    return log_odds, last_seq, np.array(list(rows)), voxel_size


def write_ply(path, points):
    """点を高さで色分けして PLY（バイナリ）に書く。入力：PLY の場所、座標 (点の数, 3) [m]。"""
    z = points[:, 2]
    level = np.round((z - z.min()) / np.ptp(z) * COLOR_MAX).astype(np.uint8)
    vertices = np.empty(len(points), dtype=PLY_POINT)
    vertices['x'], vertices['y'], vertices['z'] = points.T
    vertices['blue'], vertices['green'], vertices['red'] = cv2.applyColorMap(level, PLY_COLORMAP)[:, 0].T   # OpenCV は BGR の順
    properties = ''.join(f'property {PLY_TYPES[kind]} {name}\n' for name, kind in PLY_POINT)
    with open(path, 'wb') as f:
        f.write(f'ply\nformat binary_little_endian 1.0\nelement vertex {len(points)}\n{properties}end_header\n'.encode())
        f.write(vertices.tobytes())


def main(run_dir):
    """走行 1 回の保存を合成して voxel_map.vdb と voxel_map.ply を書く。入力：走行のフォルダ。"""
    saves, index = find_saves(run_dir), read_index(run_dir)
    log_odds, last_seq, blocks, voxel_size = merge(saves)
    with open(os.path.join(run_dir, LAYERS_YAML)) as f:
        frame = yaml.safe_load(f)['frame']
    records = [{'seq': int(r['seq']), 'ros_time_s': float(r['ros_time_s']), 'xyz': [float(r[k]) for k in 'xyz'],
                'trigger': r['trigger']} for r in index]
    metadata = {'frame': frame, 'run': os.path.basename(os.path.abspath(run_dir)), 'robot': index[0]['robot'],
                'saves': json.dumps(records)}
    stem = os.path.join(run_dir, MAP_NAME)
    write_vdb(stem + '.vdb', {LOG_ODDS_GRID: log_odds, LAST_SEQ_GRID: last_seq}, blocks, voxel_size, metadata)
    occupied = log_odds > OCCUPIED_LOG_ODDS
    write_ply(stem + '.ply', voxel_centers(blocks, occupied, voxel_size))
    print(f'{len(saves)} saves ({saves[0][1]} ...) -> {stem}.vdb, .ply: {len(blocks)} blocks, '
          f'{(log_odds != UNOBSERVED_LOG_ODDS).sum()} observed, {occupied.sum()} occupied voxels')


if __name__ == '__main__':
    main(sys.argv[1])
