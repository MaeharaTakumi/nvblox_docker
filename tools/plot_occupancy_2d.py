#!/usr/bin/env python3
"""voxel_to_2d_grid.py の npz（占有の確率の最大の 2D 占有格子地図）を、同じ範囲・同じ色で縦に並べて描く。

使い方（ホスト。コンテナには matplotlib が無い）：
  python3 plot_occupancy_2d.py <出力の png> <npz> <見出し> [<npz> <見出し> ...]
色：白 = 空き（0）、黒 = 占有（1）、水色 = 未観測。
"""
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt          # noqa: E402
import numpy as np                       # noqa: E402

plt.rcParams['font.family'] = ['Noto Sans CJK JP', 'DejaVu Sans']

UNKNOWN_COLOR = '#a9cbe8'                # 未観測のマスの色
FIG_WIDTH_IN = 12.0
TITLE_HEIGHT_IN = 0.8                    # 図 1 段の見出しと軸の高さ
DPI = 200
MARGIN_M = 1.0                           # 観測のある範囲の外側の余白


def extent_of(m):
    """格子の範囲を求める。入力：npz。出力：(x の最小, 最大, y の最小, 最大) [m]。"""
    (x, y), r, (rows, cols) = m['origin'], float(m['resolution']), m['probability'].shape
    return x, x + cols * r, y, y + rows * r


def observed_box(m):
    """観測のあるマスを囲む範囲を求める。入力：npz。出力：(x の最小, 最大, y の最小, 最大) [m]。"""
    rows, cols = np.nonzero(m['observed_count'])
    (x, y), r = m['origin'], float(m['resolution'])
    return x + cols.min() * r, x + (cols.max() + 1) * r, y + rows.min() * r, y + (rows.max() + 1) * r


def main(out, *pairs):
    """図を書く。入力：出力の png、npz と見出しの並び。"""
    maps, titles = [np.load(p) for p in pairs[::2]], pairs[1::2]
    boxes = np.array([observed_box(m) for m in maps])
    x0, y0 = boxes[:, [0, 2]].min(axis=0) - MARGIN_M
    x1, y1 = boxes[:, [1, 3]].max(axis=0) + MARGIN_M
    height = FIG_WIDTH_IN * 0.9 * (y1 - y0) / (x1 - x0) + TITLE_HEIGHT_IN
    fig, axes = plt.subplots(len(maps), 1, figsize=(FIG_WIDTH_IN, height * len(maps)), dpi=DPI, squeeze=False, layout='constrained')
    cmap = plt.get_cmap('gray_r').copy()
    cmap.set_bad(UNKNOWN_COLOR)
    for ax, m, title in zip(axes[:, 0], maps, titles):
        image = ax.imshow(np.ma.masked_invalid(m['probability']), origin='lower', extent=extent_of(m), cmap=cmap, vmin=0, vmax=1,
                          interpolation='nearest')
        z_min, z_max = m['z_range']
        ax.set(xlim=(x0, x1), ylim=(y0, y1), xlabel='x(m)', ylabel='y(m)', facecolor=UNKNOWN_COLOR,
               title=f'{title}（z {z_min:g}〜{z_max:g} m の最大、{float(m["resolution"]):g} m、水色は未観測）')
    fig.colorbar(image, ax=axes[:, 0].tolist(), label='占有の確率', shrink=0.6, pad=0.01)
    fig.savefig(out)
    print(out)


if __name__ == '__main__':
    main(*sys.argv[1:])
