#!/usr/bin/env python3
"""layer_to_2d_grid.py の CSV（2D 格子地図）を PNG にする。TSDF は列の最小（value_min）、占有（log-odds）は列の最大（value_max）を使う。

使い方：python3 grid2d_to_png.py <grid2d_*.csv>（ホストで動かす。コンテナには matplotlib が無い）
出力（CSV と同じフォルダの png/、<名前> は grid2d_tsdf_min_z12.5-14 など）：
  <名前>.png        … 格子地図そのもの。1 画素 = 1 マス、上が +y、右が +x。観測済みのボクセルが無いマスは灰色（UNKNOWN_RGB）
  <名前>.yaml       … PNG の左下のマスの角の座標・解像度・色の範囲（画素から map の座標に戻すため）
  <名前>_figure.png … 座標軸と色の目盛りを付けた図
色：TSDF の最小は -0.2〜+0.2 m（viridis。≦ 0 が面の内側）、log-odds の最大は logit(0.01)〜logit(0.99)（coolwarm。> 0 が占有寄り）。
"""
import os
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt          # noqa: E402
import numpy as np                       # noqa: E402
from mpl_toolkits.axes_grid1 import make_axes_locatable  # noqa: E402

plt.rcParams['font.family'] = ['Noto Sans CJK JP', 'DejaVu Sans']

PNG_DIR = 'png'                          # run のフォルダの中の PNG の置き場
UNKNOWN_RGB = (128, 128, 128)            # 観測済みのボクセルが無いマスの色
STYLES = {                               # 層 → (使う列, 色, 範囲, 説明)
    'tsdf': ('value_min', 'viridis', (-0.2, 0.2), 'TSDF：列の最小の距離 [m]（≦ 0 が面の内側）'),
    'occupancy': ('value_max', 'coolwarm', (-4.595, 4.595), 'Log-odds：列の最大の log-odds（> 0 が占有寄り）'),
}


def load(path):
    """CSV を読む。入力：CSV の場所。出力：列の名前 → 値の配列の辞書。"""
    data = np.genfromtxt(path, delimiter=',', names=True)
    return {name: data[name] for name in data.dtype.names}


def to_raster(x, y, v, resolution, cmap, vrange):
    """マスの値を画像にする。入力：中心の座標・値・解像度・色・範囲。出力：(RGB の配列（上が +y）, 左下の角の x, y)。"""
    ix = np.round((x - x.min()) / resolution).astype(int)
    iy = np.round((y - y.min()) / resolution).astype(int)
    img = np.empty((iy.max() + 1, ix.max() + 1, 3), dtype=np.uint8)
    img[:] = UNKNOWN_RGB
    norm = np.clip((v - vrange[0]) / (vrange[1] - vrange[0]), 0, 1)
    img[iy, ix] = (plt.get_cmap(cmap)(norm)[:, :3] * 255).astype(np.uint8)
    return img[::-1], x.min() - resolution / 2, y.min() - resolution / 2


def main():
    """引数の CSV から PNG・yaml・図を書く。"""
    path = sys.argv[1]
    name = os.path.basename(path)
    layer = 'tsdf' if name.startswith('grid2d_tsdf') else 'occupancy'
    column, cmap, vrange, title = STYLES[layer]
    d = load(path)
    x, y, v = d['x'], d['y'], d[column]
    resolution = float(np.min(np.diff(np.unique(np.round(x, 3)))))
    img, x0, y0 = to_raster(x, y, v, resolution, cmap, vrange)

    out_dir = os.path.join(os.path.dirname(path), PNG_DIR)
    os.makedirs(out_dir, exist_ok=True)
    stem = os.path.join(out_dir, name.replace(f'grid2d_{layer}', f'grid2d_{layer}_{column[6:]}')[:-4])
    plt.imsave(stem + '.png', img)
    with open(stem + '.yaml', 'w') as f:
        f.write(f'source_csv: {name}\nvalue: {column}\nresolution_m: {resolution:g}\n'
                f'origin_lower_left_m: [{x0:.3f}, {y0:.3f}]\nwidth_px: {img.shape[1]}\nheight_px: {img.shape[0]}\n'
                f'colormap: {cmap}\nvalue_range: [{vrange[0]}, {vrange[1]}]\nunknown_rgb: {list(UNKNOWN_RGB)}\n')

    fig, ax = plt.subplots(figsize=(12, 12 * img.shape[0] / img.shape[1] + 1.0), dpi=150)
    ax.imshow(img, extent=(x0, x0 + img.shape[1] * resolution, y0, y0 + img.shape[0] * resolution))
    sm = plt.cm.ScalarMappable(cmap=cmap, norm=plt.Normalize(*vrange))
    cax = make_axes_locatable(ax).append_axes('right', size='2%', pad=0.1)   # 色の目盛りを図の高さに合わせる
    fig.colorbar(sm, cax=cax)
    ax.set_title(f'{title}　{name[7:-4]}、{resolution:g} m、灰色は未観測')
    ax.set_xlabel('map x [m]')
    ax.set_ylabel('map y [m]')
    fig.tight_layout()
    fig.savefig(stem + '_figure.png')
    print(f'{stem}.png ({img.shape[1]} x {img.shape[0]} px), {stem}.yaml, {stem}_figure.png')


if __name__ == '__main__':
    main()
