#!/usr/bin/env python3
"""走行 1 回のパッチ（map_saver.py が書く patches/）を重ねて、層ごとと全層の占有の確率の地図を作る（オフラインで動かす）。

使い方（numpy・opencv・yaml と、同じフォルダの patch_merge.py などを使う）：
  python3 patch_overlay.py <走行のフォルダ>
決め方（マスごと。値は占有の確率 [%] のままで、2 値にしない）：
  層ごと：柱の中の未観測のボクセルがいちばん少ないパッチの値（柱の中の確率の最大 p_max）を残す。同じ数なら新しいパッチの値にする。
          柱のボクセルがすべて未観測のマスは変えない。過去の値との平均はしない（平均と BIM の地図を使う合成は patch_merge.py）
  全層　：重ねた後の層の値の最大。観測のある層だけで取り、どの層も観測が無いマスは観測なし
出力（map_server の raw の png と yaml。0〜100 %、観測なし 255。範囲はすべてのパッチを囲む格子）：
  <走行のフォルダ>/occ_L<層>/ … 層ごと
  <走行のフォルダ>/occ_max/   … 全層の最大
"""
import os
import sys

import numpy as np

from nvblx_occupancy_to_2d import UNKNOWN_PIXEL, write_map_server
from occupancy_patch import overlap
from patch_merge import GRID_KEYS, new_patches, write_images

OUTPUT_KIND = 'occ'                    # 層ごとの出力の名前の前半（occ_L<層>）
MAX_NAME = 'occ_max'                   # 全層の最大の出力の名前
UNSEEN = -1                            # 最大を取る間の観測なしの値（どの確率よりも小さい）


def enclosing_grid(patches):
    """すべてのパッチを囲む格子を求める。入力：パッチのリスト。出力：(原点の (x, y) の番号, (行の数, 列の数))。"""
    origins = np.array([p['origin_index'] for p in patches])
    ends = origins + np.array([p['shape'][::-1] for p in patches])   # shape は (行, 列) なので (x, y) の順にする
    lo = origins.min(axis=0)
    width, height = ends.max(axis=0) - lo
    return lo, (int(height), int(width))


def overlay(patches, origin_index, shape):
    """パッチを時刻の順に重ね、未観測のボクセルが少ない方の値を残す（同じ数なら新しい方）。入力：時刻の順のパッチのリスト、格子の原点の (x, y) の番号、(行の数, 列の数)。
    出力：確率 [%] (層, 行, 列)（観測なし 255）。"""
    values = np.full((len(patches[0]['layer_ids']),) + shape, UNKNOWN_PIXEL)
    n_observed = np.ones_like(values)                  # 残した値の柱の、観測のあるボクセルの数（1 で始めると、観測が無い柱は選ばれない）
    for p in patches:
        dst, src = overlap(p['origin_index'], p['shape'], origin_index, shape)
        cells, view = (slice(None),) + src, (slice(None),) + dst
        n = p['n_occupied'][cells] + p['n_free'][cells]
        better = n >= n_observed[view]                 # 柱のボクセルの数はどのパッチも同じなので、観測が多い = 未観測が少ない
        values[view][better] = p['p_max'][cells][better]
        n_observed[view][better] = n[better]
    return values


def max_layers(values):
    """観測のある層の最大を取る。入力：確率 [%] (層, 行, 列)（観測なし 255）。出力：(行, 列) の配列（どの層も観測なしなら 255）。"""
    highest = np.where(values == UNKNOWN_PIXEL, UNSEEN, values).max(axis=0)
    return np.where(highest == UNSEEN, UNKNOWN_PIXEL, highest)


def main(run_dir):
    """走行 1 回のパッチを重ねて、層ごとと全層の最大の地図を書く。入力：走行のフォルダ。"""
    listed = new_patches([run_dir], set())             # 時刻の順のすべてのパッチ
    patches = [dict(np.load(path)) for _, _, _, path in listed]
    origin_index, shape = enclosing_grid(patches)
    values, t = overlay(patches, origin_index, shape), listed[-1][0]
    grid = {**{k: patches[0][k] for k in GRID_KEYS}, 'origin_index': origin_index}
    write_images(run_dir, OUTPUT_KIND, values, grid, t)
    resolution = float(grid['resolution'])
    write_map_server(os.path.join(run_dir, MAX_NAME, MAX_NAME), max_layers(values), origin_index * resolution, resolution,
                     {'layers': [int(i) for i in grid['layer_ids']], 'layers_version': int(grid['layers_version']), 'ros_time_s': t})
    print(f'{len(patches)} patches -> {run_dir}/{OUTPUT_KIND}_L*, {MAX_NAME}, {shape[1]} x {shape[0]} cells')


if __name__ == '__main__':
    main(sys.argv[1])
