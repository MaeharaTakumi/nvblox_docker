#!/usr/bin/env python3
"""BIM から作った 2D 格子地図（map_server 形式の pgm + yaml）を部屋ごとに分け、部屋番号の格子地図を作る（オフライン処理）。

走行中に「ロボットのいる部屋の外の点群」を nvblox に入れる前に除くための下準備。
使い方：python3 room_segmentation.py <地図の pgm>（ホストで動かす。numpy・scipy・Pillow・PyYAML・matplotlib を使う）
入力：<地図>.pgm と、同じ名前の <地図>.yaml（解像度・原点・free_thresh・negate を読む。yaml の image は見ない）
処理（地図のドアは既に閉じてある前提）：
  空きセルを 4 近傍の連結成分で部屋に分ける。面積が MIN_ROOM_AREA_M2 より小さい空間と、
  幅（内接円の直径）が MIN_ROOM_WIDTH_M より狭い空間（壁や柱の中の隙間など）は部屋にしない。
  部屋の膨張（壁の厚み＋自己位置のずれのぶん）はここではしない。走行中のノードが自分のパラメータの量で膨張する
出力（<地図のフォルダ>/rooms/。元の地図と同じ大きさ・原点・解像度。行 0 が +y の端）：
  <地図>_rooms.png        … 部屋番号（16 bit、0 = 部屋でない）。膨張していない
  <地図>_rooms.yaml       … 解像度・原点・上の画像の名前・使ったパラメータ・部屋ごとの面積・中心
  <地図>_rooms_color.png  … 確認用。1 画素 = 1 マス、部屋ごとに色、占有は黒、部屋から外した空きは灰色
  <地図>_rooms_figure.png … 確認用。座標軸・部屋番号・目安の量（PREVIEW_MARGIN_M）で膨張した範囲の輪郭を付けた図
"""
import os
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt          # noqa: E402
import numpy as np                       # noqa: E402
import yaml                              # noqa: E402
from PIL import Image                    # noqa: E402
from scipy import ndimage as ndi         # noqa: E402

plt.rcParams['font.family'] = ['Noto Sans CJK JP', 'DejaVu Sans']

# ---- パラメータ ----
MIN_ROOM_AREA_M2 = 4.0                   # 面積 [m²] がこれより小さい空間は部屋にしない
MIN_ROOM_WIDTH_M = 0.6                   # 幅 [m]（内接円の直径）がこれより狭い空間は部屋にしない
FREE_CONNECTIVITY = ndi.generate_binary_structure(2, 1)   # 空きセルのつながり（4 近傍。斜めの細い壁を通り抜けない）
PIXEL_MAX = 255                          # pgm の画素の最大値（map_server は画素 / 255 を確率にする）

# ---- 入出力のファイル（{stem} は地図の名前） ----
MAP_YAML_EXT = '.yaml'                   # 地図の yaml の拡張子（pgm と同じ名前）
OUT_DIR = 'rooms'                        # 地図のフォルダの中の出力の置き場
ROOM_PNG = '{stem}_rooms.png'            # 部屋番号
ROOM_YAML = '{stem}_rooms.yaml'          # 解像度・原点・部屋の表
COLOR_PNG = '{stem}_rooms_color.png'     # 確認用の色分け画像
FIGURE_PNG = '{stem}_rooms_figure.png'   # 確認用の図
AREA_DECIMALS = 2                        # yaml に書く面積 [m²] の小数の桁
XY_DECIMALS = 3                          # yaml に書く座標 [m] の小数の桁

# ---- 確認用の画像 ----
PREVIEW_MARGIN_M = 0.25                  # 図に描く膨張の輪郭の目安 [m]（走行中ノードの膨張量とは別。地図には保存しない）
WALL_RGB = (0, 0, 0)                     # 占有（と未知）のマスの色
EXCLUDED_RGB = (80, 80, 80)              # 部屋から外した空きセルの色（どの部屋の色よりも暗い灰色）
ROOM_RGB_MIN = 120                       # 部屋の色の RGB の下限（EXCLUDED_RGB と紛れないよう明るくする）
COLOR_SEED = 0                           # 部屋の色の乱数の種
FIGURE_WIDTH_IN = 24                     # 図の幅 [inch]
FIGURE_DPI = 150                         # 図の解像度
CONTOUR_WIDTH = 0.8                      # 膨張した範囲の輪郭の線の太さ
CONTOUR_DARKEN = 0.6                     # 輪郭の色（部屋の色にこの係数を掛けて暗くする）
CONTOUR_PAD_CELLS = 1                    # 輪郭が閉じるよう、膨張した範囲よりさらに広げて描くマス数
LABEL_FONT_SIZE = 7                      # 部屋番号の文字の大きさ


def load_map(pgm_path):
    """地図を読む。入力：pgm の場所。出力：(空きセルの bool 配列（行 0 が +y の端）, yaml の中身の辞書)。"""
    with open(os.path.splitext(pgm_path)[0] + MAP_YAML_EXT) as f:
        meta = yaml.safe_load(f)
    img = np.array(Image.open(pgm_path)).astype(float)
    # map_server と同じく、占有の確率を画素から求め、free_thresh より小さいマスを空きにする（negate: 0 なら黒いほど占有）
    occ = (img if meta['negate'] else PIXEL_MAX - img) / PIXEL_MAX
    return occ < meta['free_thresh'], meta


def disk(radius):
    """円の構造要素を作る。入力：半径 [マス]。出力：(2r+1, 2r+1) の bool 配列。"""
    y, x = np.ogrid[-radius:radius + 1, -radius:radius + 1]
    return x * x + y * y <= radius * radius


def pad_slice(sl, pad, shape):
    """矩形の範囲を広げる（画像の端で切る）。入力：(行, 列) の slice・広げるマス数・画像の形。出力：広げた slice。"""
    return tuple(slice(max(s.start - pad, 0), min(s.stop + pad, n)) for s, n in zip(sl, shape))


def label_rooms(free, dist, min_area_cells, min_width_cells):
    """空きセルを部屋に分け、小さい・狭い空間を外して 1 から番号を振り直す。
    入力：空きセル・各マスから最も近い空きでないマスまでの距離 [マス]・最小の面積 [マス]・最小の幅 [マス]。
    出力：(部屋番号（1..N、0 = 部屋でない）, 部屋の数)。"""
    labels, n = ndi.label(free, structure=FREE_CONNECTIVITY)
    ids = np.arange(1, n + 1)
    area = np.bincount(labels.ravel(), minlength=n + 1)[1:]
    width = 2 * np.array(ndi.maximum(dist, labels, ids))      # 内接円の直径 ≒ 壁から最も遠いマスの距離の 2 倍
    keep = np.concatenate([[False], (area >= min_area_cells) & (width >= min_width_cells)])   # 番号 0（空きでない）は残さない
    new_id = np.cumsum(keep) * keep          # 残す部屋は 1, 2, ...、外す部屋と 0 は 0
    return new_id[labels], int(keep.sum())


def cell_to_xy(rows, cols, shape, meta):
    """マスの番号を map の座標にする。入力：行・列・画像の形・地図の yaml。出力：(マスの中心の x, y [m])。"""
    res = meta['resolution']
    return meta['origin'][0] + (cols + 0.5) * res, meta['origin'][1] + (shape[0] - rows - 0.5) * res


def cell_extent(sl, shape, meta):
    """矩形の範囲の外側の縁の座標（imshow・contour の extent）を求める。入力：slice・画像の形・地図の yaml。出力：(x0, x1, y0, y1)。"""
    res, (ox, oy) = meta['resolution'], meta['origin'][:2]
    return (ox + sl[1].start * res, ox + sl[1].stop * res,
            oy + (shape[0] - sl[0].stop) * res, oy + (shape[0] - sl[0].start) * res)


def color_image(labels, free, palette):
    """確認用の色分け画像を作る。入力：部屋番号・元の空きセル・部屋の色 (N+1, 3)。出力：RGB の uint8 配列。"""
    rgb = palette[labels]
    rgb[labels == 0] = WALL_RGB
    rgb[free & (labels == 0)] = EXCLUDED_RGB
    return rgb


def save_figure(path, rgb, labels, centers, palette, meta, margin_cells, title):
    """座標軸・部屋番号・目安の量で膨張した範囲の輪郭を付けた図を保存する。
    入力：保存先・色分け画像・部屋番号・部屋の中心 (行, 列)・部屋の色・地図の yaml・膨張の目安 [マス]・題。出力：無し。"""
    shape = rgb.shape[:2]
    footprint = disk(margin_cells)
    fig, ax = plt.subplots(figsize=(FIGURE_WIDTH_IN, FIGURE_WIDTH_IN * shape[0] / shape[1]), dpi=FIGURE_DPI)
    ax.imshow(rgb, extent=cell_extent((slice(0, shape[0]), slice(0, shape[1])), shape, meta))
    # 部屋ごとに膨張した範囲の輪郭を描く（重なってよい）。膨張がはみ出さず輪郭が閉じるよう、部屋の矩形を広げて切り出す
    for room, sl in enumerate(ndi.find_objects(labels), start=1):
        sl = pad_slice(sl, margin_cells + CONTOUR_PAD_CELLS, shape)
        mask = ndi.binary_dilation(labels[sl] == room, structure=footprint)
        ax.contour(mask, levels=[0.5], origin='upper', extent=cell_extent(sl, shape, meta),
                   colors=[palette[room] / PIXEL_MAX * CONTOUR_DARKEN], linewidths=CONTOUR_WIDTH)
    xs, ys = cell_to_xy(centers[:, 0], centers[:, 1], shape, meta)
    for room, (x, y) in enumerate(zip(xs, ys), start=1):
        ax.text(x, y, str(room), fontsize=LABEL_FONT_SIZE, ha='center', va='center')
    ax.set_title(title)
    ax.set_xlabel('x(m)')
    ax.set_ylabel('y(m)')
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def main():
    """引数の地図から部屋番号の格子・yaml・確認用の画像を書く。"""
    pgm_path = sys.argv[1]
    free, meta = load_map(pgm_path)
    res = meta['resolution']

    # 部屋に分け、小さい・狭い空間を外す（距離は幅の判定と部屋番号を書く位置に使う）
    dist = ndi.distance_transform_edt(free)
    labels, n_rooms = label_rooms(free, dist, MIN_ROOM_AREA_M2 / res ** 2, MIN_ROOM_WIDTH_M / res)

    # 部屋番号を 16 bit の PNG に保存する
    stem = os.path.splitext(os.path.basename(pgm_path))[0]
    out_dir = os.path.join(os.path.dirname(os.path.abspath(pgm_path)), OUT_DIR)
    os.makedirs(out_dir, exist_ok=True)
    room_png = ROOM_PNG.format(stem=stem)
    Image.fromarray(labels.astype(np.uint16)).save(os.path.join(out_dir, room_png))

    # 部屋の表（面積・中心）と使った値を yaml に書く
    areas = np.bincount(labels.ravel(), minlength=n_rooms + 1)[1:] * res ** 2
    centers = np.array(ndi.maximum_position(dist, labels, np.arange(1, n_rooms + 1)))   # 部屋の中で壁から最も遠いマス
    xs, ys = cell_to_xy(centers[:, 0], centers[:, 1], labels.shape, meta)
    info = {
        'image': room_png,
        'resolution': res,
        'origin': meta['origin'],
        'source_map': os.path.basename(pgm_path),
        'min_room_area_m2': MIN_ROOM_AREA_M2,
        'min_room_width_m': MIN_ROOM_WIDTH_M,
        'num_rooms': n_rooms,
        'rooms': [{'id': i + 1, 'area_m2': round(float(areas[i]), AREA_DECIMALS),
                   'center': [round(float(xs[i]), XY_DECIMALS), round(float(ys[i]), XY_DECIMALS)]}
                  for i in range(n_rooms)],
    }
    with open(os.path.join(out_dir, ROOM_YAML.format(stem=stem)), 'w') as f:
        f.write('# 部屋番号の格子地図（room_segmentation.py）。画像は元の地図と同じ大きさ・原点・解像度で、行 0 が +y の端。\n'
                '# image: 部屋番号（16 bit、0 = 部屋でない）。膨張していない。部屋 i の範囲は image == i のマスで、\n'
                '#        走行中のノードがこれを自分の膨張量で膨張して使う\n'
                '# rooms.center: 部屋の中で壁から最も遠いマスの中心 [m]\n')
        yaml.safe_dump(info, f, sort_keys=False, allow_unicode=True, default_flow_style=None)

    # 確認用の画像（図の輪郭は目安の量で膨張した範囲）
    palette = np.random.default_rng(COLOR_SEED).integers(ROOM_RGB_MIN, PIXEL_MAX + 1, (n_rooms + 1, 3)).astype(np.uint8)
    rgb = color_image(labels, free, palette)
    Image.fromarray(rgb).save(os.path.join(out_dir, COLOR_PNG.format(stem=stem)))
    margin_cells = int(round(PREVIEW_MARGIN_M / res))
    title = (f'{stem}：部屋 {n_rooms} 個（{MIN_ROOM_AREA_M2:g} m² 未満・幅 {MIN_ROOM_WIDTH_M:g} m 未満は除外、'
             f'輪郭は目安として {PREVIEW_MARGIN_M:g} m 膨張した範囲、灰色は除外した空き）')
    save_figure(os.path.join(out_dir, FIGURE_PNG.format(stem=stem)), rgb, labels, centers, palette, meta,
                margin_cells, title)

    excluded = (free & (labels == 0)).sum() * res ** 2
    print(f'rooms: {n_rooms}, room area: {areas.sum():.1f} m2, excluded free area: {excluded:.1f} m2')
    print(f'output: {out_dir}/')


if __name__ == '__main__':
    main()
