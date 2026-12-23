#!/usr/bin/env python3
"""2 つの占有（log-odds）の 3D ボクセルの地図を、同じ番号のボクセルどうしで比べる。

使い方（コンテナの中。apt の python3-openvdb を使う）：
  python3 voxel_compare.py <地図 A> <地図 B>   （.vdb か .nvblx。ボクセルの大きさは同じにする）
出すもの（標準出力）：
  - 占有（log-odds > 0）・空き（< 0）・未観測（0）の混同行列（行 = A、列 = B）。どちらかの地図にあるブロックのボクセルだけを数えるので、
    「両方とも未観測」の数はブロックの確保のしかたで変わる
  - 両方で観測のあるボクセルの占有・空きの一致率と、A と B の占有の IoU（両方で占有 ÷ どちらかで占有。両方で観測のあるボクセルだけ）
  - 両方で観測のあるボクセルの log-odds の差（A − B）の分布
"""
import sys

import numpy as np

from nvblx_occupancy_to_2d import VOXEL_DTYPE, VOXELS_PER_SIDE
from voxel_vdb import load_map

# ---- 比べ方 ----
STATES = ('free', 'unobserved', 'occupied')          # log-odds の符号 -1・0・1 の順
FREE, UNOBSERVED, OCCUPIED = range(len(STATES))
DIFF_PERCENTILES = (1, 5, 25, 50, 75, 95, 99)        # 差の分布を出す点 [%]
ABS_DIFF_LIMITS = (0.0, 0.1, 0.5, 1.0, 2.0)          # |差| がこれ以下の割合を出す


def align(values, blocks, rows):
    """地図を共通のブロックの並びに置く。入力：値、ブロックの番号、{ブロックの番号: 行} の辞書。
    出力：値 (行の数, 8, 8, 8)（この地図に無いブロックは 0 = 観測なし）。"""
    out = np.zeros((len(rows),) + (VOXELS_PER_SIDE,) * 3, VOXEL_DTYPE)
    out[[rows[block] for block in map(tuple, blocks.tolist())]] = values
    return out


def confusion(a, b):
    """占有・空き・未観測の混同行列を求める。入力：align した 2 つの値。出力：数 (3, 3)（行 = a、列 = b、STATES の順）。"""
    n = len(STATES)
    code = (np.sign(a).astype(np.int8) + 1) * n + np.sign(b).astype(np.int8) + 1
    return np.bincount(code.ravel(), minlength=n * n).reshape(n, n)


def main(path_a, path_b):
    """2 つの地図を比べて標準出力に書く。入力：地図 A・B の場所。"""
    (values_a, blocks_a, size_a), (values_b, blocks_b, size_b) = load_map(path_a), load_map(path_b)
    print(f'A: {path_a} ({len(blocks_a)} blocks, voxel {size_a:g} m)\nB: {path_b} ({len(blocks_b)} blocks, voxel {size_b:g} m)')
    union = np.unique(np.concatenate([blocks_a, blocks_b]), axis=0)
    rows = {block: row for row, block in enumerate(map(tuple, union.tolist()))}
    a, b = align(values_a, blocks_a, rows), align(values_b, blocks_b, rows)

    counts = confusion(a, b)
    print('\nA \\ B      ' + ''.join(f'{name:>14}' for name in STATES))
    for name, line in zip(STATES, counts):
        print(f'{name:<11}' + ''.join(f'{count:>14,}' for count in line))

    both = (a != 0) & (b != 0)
    agree = counts[FREE, FREE] + counts[OCCUPIED, OCCUPIED]
    either_occupied = agree - counts[FREE, FREE] + counts[FREE, OCCUPIED] + counts[OCCUPIED, FREE]
    print(f'\nobserved in both: {both.sum():,}\nfree/occupied agreement: {agree / both.sum():.4%}'
          f'\noccupied IoU: {counts[OCCUPIED, OCCUPIED] / either_occupied:.4%}')

    diff = a[both] - b[both]
    print(f'\nlog-odds A - B: mean {diff.mean():.4f}, std {diff.std():.4f}, mean |diff| {np.abs(diff).mean():.4f}')
    print('percentiles: ' + ', '.join(f'{q}%: {v:.3f}' for q, v in zip(DIFF_PERCENTILES, np.percentile(diff, DIFF_PERCENTILES))))
    print('|diff| <= : ' + ', '.join(f'{limit:g}: {(np.abs(diff) <= limit).mean():.2%}' for limit in ABS_DIFF_LIMITS))


if __name__ == '__main__':
    main(*sys.argv[1:3])
