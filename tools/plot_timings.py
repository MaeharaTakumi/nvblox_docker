#!/usr/bin/env python3
"""nvblox_record の計算時間の CSV（cpu_timings.csv・gpu_timings.csv）から、処理時間の推移の図を作る。

使い方：python3 plot_timings.py <run のフォルダ>（ホストで動かす。コンテナには matplotlib が無い）
出力：<フォルダ>/png/timings.png
図：上から「点群 1 個（ros/lidar）」「層への積み上げ（tsdf/integrate か occupancy/integrate）」「ESDF の更新（ros/esdf）」。
  横軸は bag の再生を始めてからの秒、点が処理 1 回、線が BIN_S 秒ごとの中央値。CPU 側（nvblox のタイマー）と GPU 側（範囲の中で GPU が動いていた時間）を色で分ける。
  縦軸の上限は CPU 側の 99.5 % 点の YLIM_SCALE 倍で、それを超えた点の数を凡例に書く。
"""
import csv
import collections
import os
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt          # noqa: E402
import numpy as np                       # noqa: E402

plt.rcParams['font.family'] = ['Noto Sans CJK JP', 'DejaVu Sans']

PNG_DIR = 'png'
BIN_S = 5.0                              # 中央値の線の区間 [s]
YLIM_SCALE = 1.5
SOURCES = (('cpu_timings.csv', 'CPU 側', 'tab:blue'), ('gpu_timings.csv', 'GPU 側', 'tab:orange'))


def load(path, names):
    """CSV から必要な処理だけ読む。入力：CSV・処理の名前の集合。出力：名前 → (時刻 [s], 時間 [ms]) の配列の辞書。"""
    t, d = collections.defaultdict(list), collections.defaultdict(list)
    with open(path) as f:
        for r in csv.DictReader(f):
            if r['name'] in names:
                t[r['name']].append(float(r['t_from_bag_start_s']))
                d[r['name']].append(float(r['duration_ms']))
    return {k: (np.array(t[k]), np.array(d[k])) for k in t}


def binned_median(t, d):
    """BIN_S ごとの中央値を出す。入力：時刻・時間。出力：区間の中央の時刻・中央値。"""
    edges = np.arange(np.floor(t.min()), t.max() + BIN_S, BIN_S)
    idx = np.digitize(t, edges)
    centers, medians = [], []
    for i in np.unique(idx):
        m = idx == i
        centers.append(t[m].mean())
        medians.append(np.median(d[m]))
    return np.array(centers), np.array(medians)


def main():
    """引数の run のフォルダの計算時間の推移の図を書く。"""
    folder = sys.argv[1]
    params = open(os.path.join(folder, 'params.yaml')).read()
    layer = 'occupancy' if 'mapping_type: static_occupancy' in params else 'tsdf'
    panels = [('ros/lidar', '点群 1 個（ros/lidar）'), (f'{layer}/integrate', f'層への積み上げ（{layer}/integrate）'),
              ('ros/esdf', 'ESDF の更新（ros/esdf）')]
    names = {p[0] for p in panels}
    data = [(load(os.path.join(folder, f), names), label, color) for f, label, color in SOURCES]

    fig, axs = plt.subplots(len(panels), 1, figsize=(12, 3.2 * len(panels)), dpi=150, sharex=True)
    for ax, (name, title) in zip(axs, panels):
        t_cpu, d_cpu = data[0][0][name]
        ymax = np.percentile(d_cpu, 99.5) * YLIM_SCALE
        for series, label, color in data:
            if name not in series:
                continue
            t, d = series[name]
            over = int((d > ymax).sum())
            ax.scatter(t, np.minimum(d, ymax), s=2, color=color, alpha=0.25, linewidths=0)
            bt, bm = binned_median(t, d)
            ax.plot(bt, bm, color=color, lw=1.5,
                    label=f'{label}：中央値 {np.median(d):.3f} ms・{len(d):,} 回（上限外 {over} 点）')
        ax.set_ylim(0, ymax)
        ax.set_ylabel('時間 [ms]')
        ax.set_title(title)
        ax.legend(loc='upper right', fontsize=8)
        ax.grid(alpha=0.3)
    axs[-1].set_xlabel('bag の再生を始めてからの時間 [s]')
    fig.suptitle(f'{os.path.basename(os.path.normpath(folder))}：nvblox の処理時間の推移（点＝1 回、線＝{BIN_S:g} s ごとの中央値）')
    fig.tight_layout()
    out_dir = os.path.join(folder, PNG_DIR)
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, 'timings.png')
    fig.savefig(out)
    print(out)


if __name__ == '__main__':
    main()
