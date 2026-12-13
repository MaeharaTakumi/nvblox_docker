#!/usr/bin/env python3
"""run の esdf_slice.csv（最後に配信された 2D の ESDF の断面）を PNG にする。

使い方：python3 esdf_slice_to_png.py <run のフォルダ>（ホストで動かす。コンテナには matplotlib が無い）
出力（run のフォルダの png/）：
  esdf_<層>.png        … 断面そのもの。1 画素 = 1 マス、上が +y、右が +x。断面に値の無いマスは灰色
  esdf_<層>.yaml       … PNG の左下のマスの角の座標・解像度・色の範囲
  esdf_<層>_figure.png … 座標軸と色の目盛りを付けた図
<層> は run の params.yaml の mapping_type から決める（static_tsdf → tsdf、static_occupancy → occupancy）。
色：距離 -0.5〜+2 m（viridis。≦ 0 が障害物、負は TSDF のときの障害物の内側。-0.5 より下は -0.5 の色）。TSDF と Log-odds を同じ色の範囲で比べられるようにした。
"""
import os
import re
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt          # noqa: E402
import numpy as np                       # noqa: E402
from mpl_toolkits.axes_grid1 import make_axes_locatable  # noqa: E402

from grid2d_to_png import PNG_DIR, UNKNOWN_RGB, load, to_raster  # noqa: E402

plt.rcParams['font.family'] = ['Noto Sans CJK JP', 'DejaVu Sans']

CMAP = 'viridis'
VRANGE = (-0.5, 2.0)                     # 上は esdf_integrator_max_distance_m（2.0）。負（TSDF の内側）は 95 % が -0.3 m より上なので -0.5 で切る
LAYER_NAMES = {'tsdf': 'TSDF', 'occupancy': 'Log-odds'}


def mapping_layer(run):
    """params.yaml から層を決める。入力：run のフォルダ。出力：'tsdf' か 'occupancy'。"""
    with open(os.path.join(run, 'params.yaml')) as f:
        m = re.search(r'mapping_type:\s*(\S+)', f.read())
    return 'occupancy' if m and 'occupancy' in m.group(1) else 'tsdf'


def main():
    """引数の run から PNG・yaml・図を書く。"""
    run = sys.argv[1].rstrip('/')
    layer = mapping_layer(run)
    d = load(os.path.join(run, 'esdf_slice.csv'))
    x, y, v = d['x'], d['y'], d['distance']
    resolution = float(np.min(np.diff(np.unique(np.round(x, 3)))))
    img, x0, y0 = to_raster(x, y, v, resolution, CMAP, VRANGE)

    out_dir = os.path.join(run, PNG_DIR)
    os.makedirs(out_dir, exist_ok=True)
    stem = os.path.join(out_dir, f'esdf_{layer}')
    plt.imsave(stem + '.png', img)
    with open(stem + '.yaml', 'w') as f:
        f.write(f'source_csv: esdf_slice.csv\nslice_z_m: {float(d["z"][0]):.3f}\nresolution_m: {resolution:g}\n'
                f'origin_lower_left_m: [{x0:.3f}, {y0:.3f}]\nwidth_px: {img.shape[1]}\nheight_px: {img.shape[0]}\n'
                f'colormap: {CMAP}\nvalue_range: [{VRANGE[0]}, {VRANGE[1]}]\nunknown_rgb: {list(UNKNOWN_RGB)}\n')

    fig, ax = plt.subplots(figsize=(12, 12 * img.shape[0] / img.shape[1] + 1.0), dpi=150)
    ax.imshow(img, extent=(x0, x0 + img.shape[1] * resolution, y0, y0 + img.shape[0] * resolution))
    sm = plt.cm.ScalarMappable(cmap=CMAP, norm=plt.Normalize(*VRANGE))
    cax = make_axes_locatable(ax).append_axes('right', size='2%', pad=0.1)   # 色の目盛りを図の高さに合わせる
    fig.colorbar(sm, cax=cax)
    ax.set_title(f'ESDF（{LAYER_NAMES[layer]} から）：障害物までの距離 [m]、{resolution:g} m、灰色は値なし')
    ax.set_xlabel('x(m)')
    ax.set_ylabel('y(m)')
    fig.tight_layout()
    fig.savefig(stem + '_figure.png')
    print(f'{stem}.png ({img.shape[1]} x {img.shape[0]} px), {stem}.yaml, {stem}_figure.png')


if __name__ == '__main__':
    main()
