#!/usr/bin/env python3
"""nvblox_node の VRAM の推移を描く（ホスト）。横軸は bag の再生を始めてからの時間。

使い方：python3 plot_vram.py <出力の png> <測定のフォルダ> <見出し> [<測定のフォルダ> <見出し> ...]
入力：<フォルダ>/pmon.txt（nvidia-smi pmon -s um -d 1 -o T）と play_times.txt（occupancy_conditions_record.sh）
出力：png と、同じ名前の .csv（condition,time_s,vram_mib）
"""
import os
import sys
from datetime import datetime, time

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt          # noqa: E402

plt.rcParams['font.family'] = ['Noto Sans CJK JP', 'DejaVu Sans']

PROCESS = 'nvblox_node'
TIME_COLUMN, FB_COLUMN = 0, 10           # pmon の時刻と VRAM [MiB] の列
COLORS = ('#2a6fbb', '#d1602b')
DPI = 200


def load(folder):
    """VRAM の記録を読む。入力：測定のフォルダ。出力：(再生の始まりからの時間 [s] のリスト, VRAM [MiB] のリスト, 再生の長さ [s])。"""
    with open(os.path.join(folder, 'play_times.txt')) as f:
        start, end = map(float, f)
    day = datetime.fromtimestamp(start).date()
    with open(os.path.join(folder, 'pmon.txt')) as f:
        rows = [line.split() for line in f if PROCESS in line]
    seconds = [datetime.combine(day, time.fromisoformat(r[TIME_COLUMN])).timestamp() - start for r in rows]
    used = [(t, float(r[FB_COLUMN])) for t, r in zip(seconds, rows) if 0 <= t <= end - start]
    return *map(list, zip(*used)), end - start


def main(out, *pairs):
    """図と CSV を書く。入力：出力の png、測定のフォルダと見出しの並び。"""
    fig, ax = plt.subplots(figsize=(9, 4.5), dpi=DPI, layout='constrained')
    with open(os.path.splitext(out)[0] + '.csv', 'w') as f:
        f.write('condition,time_s,vram_mib\n')
        for folder, title, color in zip(pairs[::2], pairs[1::2], COLORS):
            t, v, length = load(folder)
            ax.step(t, v, where='post', color=color, lw=2)
            ax.annotate(f'{title}\n{v[-1]:.0f} MiB', (t[-1], v[-1]), xytext=(0, 6), textcoords='offset points',
                        ha='right', va='bottom', color=color)
            f.writelines(f'{title},{a:.1f},{b:.0f}\n' for a, b in zip(t, v))
    ax.set(xlabel='再生を始めてからの時間 [s]', ylabel='VRAM [MiB]', xlim=(0, length), ylim=(960, 1080),
           title='nvblox_node の VRAM の推移（縦軸は 960 MiB から）')
    ax.grid(alpha=0.3)
    ax.spines[['top', 'right']].set_visible(False)
    fig.savefig(out)
    print(out)


if __name__ == '__main__':
    main(*sys.argv[1:])
