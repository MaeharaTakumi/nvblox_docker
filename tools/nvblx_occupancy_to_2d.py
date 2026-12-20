#!/usr/bin/env python3
"""nvblox の保存地図（~/save_map の .nvblx）の占有（log-odds）の層を、z の範囲ごとに 2D の地図にする。

使い方（コンテナの中でもホストでも。numpy・opencv・yaml だけを使う）：
  python3 nvblx_occupancy_to_2d.py <地図>.nvblx [z_min z_max ...]   （z の範囲を省くと Z_RANGES）
  map_saver.py は保存のたびに convert() を呼ぶ。
2D の 1 マス（ボクセルと同じ大きさ）の値：
  - 占有の最大値：z の範囲に少しでも掛かるボクセル（nvblox の 2D の ESDF と同じ決め方）のうち、観測のあるもの（log-odds ≠ 0）の
    log-odds の最大（確率の最大と同じ）
  - 観測の数：同じくその列の観測のあるボクセルの数（0 なら観測なし）
  nvblox の占有のボクセルは log-odds だけを持つので、観測した後に確率がちょうど 0.5 に戻ったボクセルは観測なしと区別できない。
出力（<地図> と同じ場所に、z の範囲ごとに <名前> = <地図>_z<z_min>_<z_max>）：
  <名前>/<名前>.png  … map_server の raw の形（8 bit の灰色、可逆圧縮）：画素 = 確率の最大 [%]（0〜100）、観測なしは 255
                       （raw では 0〜100 の外は未知）
  <名前>/<名前>.yaml … map_server の yaml（mode: raw）。<地図>_info.yaml（map_saver.py が書く保存の時刻など）があれば save: に写す
                       （png と yaml の組はそのまま map_server に渡せるよう、組ごとにフォルダに入れる）
  <名前>.npz  … max_log_odds（float32。観測なしは NaN）、observed_count（uint8）、resolution、origin、z_min、z_max、n_layers（範囲に掛かるボクセルの段の数）
  <名前>_check.png … 確認用。左：確率の最大（白 = 空き、黒 = 占有）、右：観測の数。観測なしはどちらも UNKNOWN_RGB
画像の行 0 は +y の端（map_server と同じ）。原点は地図のブロックを囲む矩形の (x, y) の最小の角。
"""
import os
import sqlite3
import sys

import cv2
import numpy as np
import yaml

# ---- パラメータ ----
Z_RANGES = [(12.44, 13.24)]   # 2D にする z の範囲 [m]（map の z の絶対値）。10 号館は床 z ≈ 12.24 の + 0.2〜1.0 m（ESDF と同じ）

# ---- nvblox 4.6.0 の保存地図の形（dev_log.md で確かめた） ----
LAYER_TABLE = 'occupancy_layer_data'       # ブロックごとの行（index_x, index_y, index_z, data）
META_TABLE = 'occupancy_layer_metadata'    # block_size などの行（param_name, value_string, value_int, value_float）
BLOCK_SIZE_KEY = 'block_size'
VOXELS_PER_SIDE = 8                        # ブロックの 1 辺のボクセルの数。data は [x][y][z]（z がいちばん速く変わる）
VOXEL_DTYPE = np.float32                   # ボクセルの値（log-odds）
UNOBSERVED_LOG_ODDS = 0.0                  # 観測の無いボクセルの値（確率 0.5）
INDEX_DECIMALS = 6                         # z ÷ ボクセルの大きさを丸める桁（割り算の誤差で境目の段が 1 つずれないように）

# ---- 出力 ----
RANGE_SUFFIX = '_z{:.2f}_{:.2f}'           # z の範囲ごとの名前の後ろ
INFO_SUFFIX = '_info.yaml'                 # map_saver.py が書く保存の情報
CHECK_SUFFIX = '_check.png'
PERCENT = 100.0                            # 確率 → 百分率（map_server の raw の値）
MAP_IMAGE_EXT = '.png'                     # map_server の画像（8 bit の灰色）
MAP_PNG_PARAMS = [cv2.IMWRITE_PNG_COMPRESSION, 9]   # png の圧縮の強さ（0〜9。可逆なので値は変わらない）
UNKNOWN_PIXEL = 255                        # map_server の画像の観測なしの値
MAP_NEGATE = 0                             # map_server の yaml の項目（raw では使わないが読まれる）
MAP_OCCUPIED_THRESH = 0.65
MAP_FREE_THRESH = 0.196
XY_DECIMALS = 3                            # yaml に書く原点の桁
PIXEL_MAX = 255                            # 8 bit の画素の最大
UNKNOWN_RGB = (120, 160, 220)              # 確認用の画像の観測なしの色
CHECK_GAP_PX = 10                          # 確認用の画像の 2 つの図の間
GAP_RGB = (255, 255, 255)


def load_occupancy(path):
    """.nvblx の占有の層を読む。入力：.nvblx の場所。
    出力：(log-odds の配列 (ブロック数, 8, 8, 8)［x, y, z］, ブロックの番号 (ブロック数, 3), ブロックの大きさ [m])。"""
    with sqlite3.connect(f'file:{path}?mode=ro', uri=True) as db:
        rows = db.execute(f'SELECT index_x, index_y, index_z, data FROM {LAYER_TABLE}').fetchall()
        block_size = db.execute(f'SELECT value_float FROM {META_TABLE} WHERE param_name = ?', (BLOCK_SIZE_KEY,)).fetchone()[0]
    shape = (VOXELS_PER_SIDE,) * 3
    log_odds = np.stack([np.frombuffer(r[3], VOXEL_DTYPE).reshape(shape) for r in rows])
    return log_odds, np.array([r[:3] for r in rows]), block_size


def column_stats(log_odds, blocks, voxel_size, z_min, z_max):
    """z の範囲の観測のあるボクセルを (x, y) の列ごとにまとめる。
    入力：load_occupancy の log-odds とブロックの番号、ボクセルの大きさ [m]、z の範囲 [m]。
    出力：(log-odds の最大 (行 = y, 列 = x。行 0 が -y の端。観測なしは NaN), 観測の数 (uint8), 範囲に掛かるボクセルの段の数)。
    格子の範囲は全ブロックを囲む矩形（z の範囲によらない）なので、同じ地図の z の範囲どうしで重なる。"""
    n = VOXELS_PER_SIDE
    # z の範囲に少しでも掛かるボクセルの段の番号（全体の z の番号。段 k は z が k × 大きさ 〜 (k + 1) × 大きさ）の最小と最大
    k_min = int(np.floor(round(z_min / voxel_size, INDEX_DECIMALS)))
    k_max = int(np.ceil(round(z_max / voxel_size, INDEX_DECIMALS))) - 1
    k = blocks[:, 2:3] * n + np.arange(n)          # ブロック × ブロックの中の z の番号 → 全体の z の番号
    in_range = (k >= k_min) & (k <= k_max)
    used = in_range[:, None, None, :] & (log_odds != UNOBSERVED_LOG_ODDS)
    # ブロックの中で z の方向にまとめる（観測のあるボクセルが無ければ -inf・0）
    block_max = np.where(used, log_odds, -np.inf).max(axis=3)
    block_count = used.sum(axis=3)
    # 全体の格子の中の (x, y) の番号。同じ列に z の違うブロックが重なるので、最大と和で入れる
    xy0 = blocks[:, :2].min(axis=0)
    width, height = (blocks[:, :2].max(axis=0) - xy0 + 1) * n
    gx = (blocks[:, 0:1, None] - xy0[0]) * n + np.arange(n)[None, :, None]
    gy = (blocks[:, 1:2, None] - xy0[1]) * n + np.arange(n)[None, None, :]
    flat = (gy * width + gx).ravel()
    max_lo = np.full(height * width, -np.inf, dtype=VOXEL_DTYPE)
    count = np.zeros(height * width, dtype=np.int64)
    np.maximum.at(max_lo, flat, block_max.ravel())
    np.add.at(count, flat, block_count.ravel())
    max_lo[count == 0] = np.nan
    return max_lo.reshape(height, width), count.reshape(height, width).astype(np.uint8), k_max - k_min + 1


def to_probability(log_odds):
    """log-odds を確率にする。入力：配列。出力：配列（NaN は NaN のまま）。"""
    return 1.0 / (1.0 + np.exp(-log_odds))


def check_image(prob, count, n_layers):
    """確認用の画像を作る。入力：確率の最大（観測なしは NaN、行 0 が +y の端）、観測の数、段の数。出力：BGR の画像。"""
    unknown = count == 0
    gray = np.round((1.0 - np.nan_to_num(prob)) * PIXEL_MAX).astype(np.uint8)   # 白 = 空き、黒 = 占有
    left = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
    right = cv2.applyColorMap(np.round(count / n_layers * PIXEL_MAX).astype(np.uint8), cv2.COLORMAP_VIRIDIS)
    left[unknown] = right[unknown] = UNKNOWN_RGB[::-1]
    gap = np.full((prob.shape[0], CHECK_GAP_PX, 3), GAP_RGB[::-1], dtype=np.uint8)
    return np.hstack([left, gap, right])


def write_range(stem, z_min, z_max, max_lo, count, n_layers, origin, voxel_size, info):
    """z の範囲 1 つの出力を書く（map_server の png と yaml の組をフォルダに・npz・確認用の画像）。
    入力：出力の名前の前半、z の範囲、column_stats の結果、原点 (x, y)、ボクセルの大きさ、保存の情報（辞書）。出力：書いた yaml の場所。"""
    name = stem + RANGE_SUFFIX.format(z_min, z_max)
    base = os.path.basename(name)
    map_path = os.path.join(name, base)          # map_server の png と yaml（フォルダの名前 = ファイルの名前）
    # 行 0 を +y の端にする（map_server と同じ）
    max_lo, count = max_lo[::-1], count[::-1]
    prob = to_probability(max_lo)
    np.savez_compressed(name + '.npz', max_log_odds=max_lo, observed_count=count, resolution=voxel_size,
                        origin=np.asarray(origin), z_min=z_min, z_max=z_max, n_layers=n_layers)
    image = np.where(count > 0, np.round(np.nan_to_num(prob) * PERCENT), UNKNOWN_PIXEL).astype(np.uint8)
    os.makedirs(name, exist_ok=True)             # 同じ地図を変換し直すときは上書きする
    cv2.imwrite(map_path + MAP_IMAGE_EXT, image, MAP_PNG_PARAMS)
    doc = {'image': base + MAP_IMAGE_EXT, 'mode': 'raw', 'resolution': float(voxel_size),
           'origin': [round(float(origin[0]), XY_DECIMALS), round(float(origin[1]), XY_DECIMALS), 0.0],
           'negate': MAP_NEGATE, 'occupied_thresh': MAP_OCCUPIED_THRESH, 'free_thresh': MAP_FREE_THRESH,
           'value': f'max occupancy probability [%] over observed voxels overlapping [z_min, z_max]; {UNKNOWN_PIXEL} = no observed voxel',
           'z_min': float(z_min), 'z_max': float(z_max), 'n_layers': n_layers,
           'source_map': os.path.join(os.pardir, os.path.basename(stem) + '.nvblx'), 'save': info}   # yaml から見た場所
    with open(map_path + '.yaml', 'w') as f:
        yaml.safe_dump(doc, f, sort_keys=False, allow_unicode=True)
    cv2.imwrite(name + CHECK_SUFFIX, check_image(prob, count, n_layers))
    return map_path + '.yaml'


def convert(path, z_ranges):
    """.nvblx を z の範囲ごとに 2D にして書く。入力：.nvblx の場所、z の範囲 [(z_min, z_max), ...]。出力：書いた yaml の場所のリスト。"""
    log_odds, blocks, block_size = load_occupancy(path)
    voxel_size = block_size / VOXELS_PER_SIDE
    origin = blocks[:, :2].min(axis=0) * block_size
    stem = os.path.splitext(path)[0]
    info_path = stem + INFO_SUFFIX
    info = {}
    if os.path.exists(info_path):                 # map_saver.py で保存した地図なら、保存の時刻などを写す
        with open(info_path) as f:
            info = yaml.safe_load(f)
    return [write_range(stem, z_min, z_max, *column_stats(log_odds, blocks, voxel_size, z_min, z_max), origin, voxel_size, info)
            for z_min, z_max in z_ranges]


def main(argv):
    """コマンドとして使う。入力：[.nvblx の場所, z_min, z_max, ...]。"""
    values = [float(v) for v in argv[1:]]
    z_ranges = list(zip(values[::2], values[1::2])) or Z_RANGES
    for out in convert(argv[0], z_ranges):
        print(out)


if __name__ == '__main__':
    main(sys.argv[1:])
