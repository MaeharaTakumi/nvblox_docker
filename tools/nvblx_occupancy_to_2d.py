#!/usr/bin/env python3
"""nvblox の保存地図（~/save_map の .nvblx）の占有（log-odds）の層を、層（config/map_layers.yaml の z の範囲）ごとに 2D の地図にする。

使い方（コンテナの中でもホストでも。numpy・opencv・yaml だけを使う）：
  python3 nvblx_occupancy_to_2d.py <地図>.nvblx [層の yaml]   （層の yaml を省くと LAYERS_YAML）
  map_saver.py は保存のたびに convert() を呼び、返った列の値でパッチ（occupancy_patch.py）を、3D の値で .vdb（voxel_vdb.py）を作る。
2D の 1 マス（ボクセルと同じ大きさ）の値：
  - 占有の最大値：層の z の範囲に少しでも掛かるボクセル（nvblox の 2D の ESDF と同じ決め方）のうち、観測のあるもの（log-odds ≠ 0）の
    log-odds の最大（確率の最大と同じ）
  - 観測の数：同じくその列の観測のあるボクセルの数（0 なら観測なし）
  nvblox の占有のボクセルは log-odds だけを持つので、観測した後に確率がちょうど 0.5 に戻ったボクセルは観測なしと区別できない。
出力（<地図> と同じ場所に、層ごとに <名前> = <地図>_L<層の番号>。層の z の範囲は書かず、層の番号と層の yaml の version だけを書く）：
  <名前>/<名前>.png  … map_server の raw の形（8 bit の灰色、可逆圧縮）：画素 = 確率の最大 [%]（0〜100）、観測なしは 255
                       （raw では 0〜100 の外は未知）
  <名前>/<名前>.yaml … map_server の yaml（mode: raw）。<地図>_info.yaml（map_saver.py が書く保存の時刻など）があれば save: に写す
                       （png と yaml の組はそのまま map_server に渡せるよう、組ごとにフォルダに入れる）
  <名前>.npz  … max_log_odds（float32。観測なしは NaN）、observed_count（uint8）、resolution、origin、layer、layers_version、
                 n_voxels（層に掛かるボクセルの段の数）
  <名前>_check.png … 確認用。左：確率の最大（白 = 空き、黒 = 占有）、右：観測の数。観測なしはどちらも UNKNOWN_RGB
配列（npz）は行 = y（行 0 が -y の端）、列 = x。画像は行 0 が +y の端（map_server と同じ）。原点は地図のブロックを囲む矩形の (x, y) の最小の角。
"""
import os
import sqlite3
import sys

import cv2
import numpy as np
import yaml

# ---- パラメータ ----
LAYERS_YAML = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, 'config', 'map_layers.yaml')   # 層の定義

# ---- nvblox 4.6.0 の保存地図の形（dev_log.md で確かめた） ----
LAYER_TABLE = 'occupancy_layer_data'       # ブロックごとの行（index_x, index_y, index_z, data）
META_TABLE = 'occupancy_layer_metadata'    # block_size などの行（param_name, value_string, value_int, value_float）
BLOCK_SIZE_KEY = 'block_size'
VOXELS_PER_SIDE = 8                        # ブロックの 1 辺のボクセルの数。data は [x][y][z]（z がいちばん速く変わる）
VOXEL_DTYPE = np.float32                   # ボクセルの値（log-odds）
UNOBSERVED_LOG_ODDS = 0.0                  # 観測の無いボクセルの値（確率 0.5）
INDEX_DECIMALS = 6                         # z ÷ ボクセルの大きさを丸める桁（割り算の誤差で境目の段が 1 つずれないように）

# ---- 出力 ----
LAYER_SUFFIX = '_L{}'                      # 層ごとの名前の後ろ（層の番号）
INFO_SUFFIX = '_info.yaml'                 # map_saver.py が書く保存の情報
CHECK_SUFFIX = '_check.png'
MAP_IMAGE_EXT = '.png'                     # map_server の画像（8 bit の灰色）
MAP_PNG_PARAMS = [cv2.IMWRITE_PNG_COMPRESSION, 9]   # png の圧縮の強さ（0〜9。可逆なので値は変わらない）
PERCENT = 100.0                            # 確率 → 百分率（map_server の raw の値）
UNKNOWN_PIXEL = 255                        # map_server の画像の観測なしの値
MAP_NEGATE = 0                             # map_server の yaml の項目（raw では使わないが読まれる）
MAP_OCCUPIED_THRESH = 0.65
MAP_FREE_THRESH = 0.196
XY_DECIMALS = 3                            # yaml に書く原点の桁
PIXEL_MAX = 255                            # 8 bit の画素の最大
UNKNOWN_RGB = (120, 160, 220)              # 確認用の画像の観測なしの色
CHECK_GAP_PX = 10                          # 確認用の画像の 2 つの図の間
GAP_RGB = (255, 255, 255)


def load_layers(path):
    """層の定義を読む。入力：層の yaml の場所。出力：辞書（version・frame・resolution・layers = [{id, z_min, z_max}, ...]）。"""
    with open(path) as f:
        return yaml.safe_load(f)


def load_occupancy(path):
    """.nvblx の占有の層を読む。入力：.nvblx の場所。
    出力：(log-odds の配列 (ブロック数, 8, 8, 8)［x, y, z］, ブロックの番号 (ブロック数, 3), ブロックの大きさ [m])。"""
    with sqlite3.connect(f'file:{path}?mode=ro', uri=True) as db:
        rows = db.execute(f'SELECT index_x, index_y, index_z, data FROM {LAYER_TABLE}').fetchall()
        block_size = db.execute(f'SELECT value_float FROM {META_TABLE} WHERE param_name = ?', (BLOCK_SIZE_KEY,)).fetchone()[0]
    shape = (VOXELS_PER_SIDE,) * 3
    log_odds = np.stack([np.frombuffer(r[3], VOXEL_DTYPE).reshape(shape) for r in rows])
    return log_odds, np.array([r[:3] for r in rows]), block_size


def count_blocks(path):
    """.nvblx の占有の層のブロックの数を数える。入力：.nvblx の場所。出力：ブロックの数（点群を積み上げる前の地図は 0）。"""
    with sqlite3.connect(f'file:{path}?mode=ro', uri=True) as db:
        return db.execute(f'SELECT COUNT(*) FROM {LAYER_TABLE}').fetchone()[0]


def grid_of(blocks):
    """地図のブロックを囲む 2D の格子を求める。入力：ブロックの番号 (ブロック数, 3)。
    出力：(原点の (x, y) の番号（全体で共通のボクセルの格子の番号。座標 = 番号 × ボクセルの大きさ）, (行の数, 列の数))。"""
    n = VOXELS_PER_SIDE
    lo, hi = blocks[:, :2].min(axis=0), blocks[:, :2].max(axis=0)
    width, height = (hi - lo + 1) * n
    return lo * n, (int(height), int(width))


def layer_columns(log_odds, blocks, voxel_size, z_min, z_max):
    """z の範囲に少しでも掛かるボクセルを、(y, x) の列ごとに z の段を並べた配列にする（格子は grid_of）。
    入力：load_occupancy の log-odds とブロックの番号、ボクセルの大きさ [m]、z の範囲 [m]。
    出力：log-odds の配列 (行の数, 列の数, 段の数)。行 = y（行 0 が -y の端）、列 = x。ブロックの無い所は 0（観測なし）。"""
    n = VOXELS_PER_SIDE
    # z の範囲に少しでも掛かるボクセルの段の番号（全体の z の番号。段 k は z が k × 大きさ 〜 (k + 1) × 大きさ）の最小と最大
    k_min = int(np.floor(round(z_min / voxel_size, INDEX_DECIMALS)))
    k_max = int(np.ceil(round(z_max / voxel_size, INDEX_DECIMALS))) - 1
    origin, shape = grid_of(blocks)
    columns = np.full(shape + (k_max - k_min + 1,), UNOBSERVED_LOG_ODDS, dtype=VOXEL_DTYPE)
    # 範囲に掛かる (ブロック, ブロックの中の z の番号) の組と、その段の番号（範囲の中で 0 から）
    k = blocks[:, 2:3] * n + np.arange(n) - k_min
    b, iz = np.nonzero((k >= 0) & (k < columns.shape[2]))
    # 組ごとのブロックの中の 8 × 8（[x][y]）を全体の格子の (行, 列) に置く
    i = np.arange(n)
    rows = (blocks[b, 1] * n - origin[1])[:, None, None] + i[None, None, :]
    cols = (blocks[b, 0] * n - origin[0])[:, None, None] + i[None, :, None]
    columns[rows, cols, k[b, iz][:, None, None]] = log_odds[b, :, :, iz]
    return columns


def column_stats(columns):
    """列ごとに観測のあるボクセルをまとめる。入力：layer_columns の配列。
    出力：(log-odds の最大（観測なしは NaN）, 観測の数 (uint8))。どちらも (行の数, 列の数)。"""
    used = columns != UNOBSERVED_LOG_ODDS
    count = used.sum(axis=2)
    max_lo = np.where(used, columns, -np.inf).max(axis=2)
    max_lo[count == 0] = np.nan
    return max_lo, count.astype(np.uint8)


def to_probability(log_odds):
    """log-odds を確率にする。入力：配列。出力：配列（NaN は NaN のまま）。"""
    return 1.0 / (1.0 + np.exp(-log_odds))


def to_percent(max_lo):
    """列ごとの log-odds の最大を map_server の raw の画素にする。入力：column_stats の最大の配列。
    出力：確率 [%]（0〜100。観測なしは UNKNOWN_PIXEL）の配列。"""
    return np.where(np.isnan(max_lo), UNKNOWN_PIXEL, np.round(np.nan_to_num(to_probability(max_lo)) * PERCENT))


def write_map_server(path, values, origin, resolution, extra):
    """map_server の raw の png と yaml を書く。入力：拡張子なしの場所（<フォルダ>/<名前>。フォルダも作る）、
    画素の値 (行 = y、行 0 が -y の端。0〜100 か UNKNOWN_PIXEL)、原点 (x, y) [m]、マスの大きさ [m]、yaml に足す項目（辞書）。
    出力：書いた yaml の場所。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)   # 同じ地図を書き直すときは上書きする
    cv2.imwrite(path + MAP_IMAGE_EXT, values[::-1].astype(np.uint8), MAP_PNG_PARAMS)   # 行 0 を +y の端にする
    doc = {'image': os.path.basename(path) + MAP_IMAGE_EXT, 'mode': 'raw', 'resolution': float(resolution),
           'origin': [round(float(origin[0]), XY_DECIMALS), round(float(origin[1]), XY_DECIMALS), 0.0],
           'negate': MAP_NEGATE, 'occupied_thresh': MAP_OCCUPIED_THRESH, 'free_thresh': MAP_FREE_THRESH, **extra}
    with open(path + '.yaml', 'w') as f:
        yaml.safe_dump(doc, f, sort_keys=False, allow_unicode=True)
    return path + '.yaml'


def check_image(prob, count, n_voxels):
    """確認用の画像を作る。入力：確率の最大（観測なしは NaN）、観測の数、段の数（どれも行 0 が -y の端）。
    出力：BGR の画像（行 0 が +y の端）。"""
    unknown = count[::-1] == 0
    gray = np.round((1.0 - np.nan_to_num(prob[::-1])) * PIXEL_MAX).astype(np.uint8)   # 白 = 空き、黒 = 占有
    left = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
    right = cv2.applyColorMap(np.round(count[::-1] / n_voxels * PIXEL_MAX).astype(np.uint8), cv2.COLORMAP_VIRIDIS)
    left[unknown] = right[unknown] = UNKNOWN_RGB[::-1]
    gap = np.full((prob.shape[0], CHECK_GAP_PX, 3), GAP_RGB[::-1], dtype=np.uint8)
    return np.hstack([left, gap, right])


def write_layer(stem, layer, layers_version, columns, origin, voxel_size, info):
    """層 1 つの出力を書く（map_server の png と yaml の組をフォルダに・npz・確認用の画像）。
    入力：出力の名前の前半、層の番号、層の yaml の version、layer_columns の配列、原点 (x, y) [m]、ボクセルの大きさ [m]、
    保存の情報（辞書）。出力：書いた yaml の場所。"""
    name = stem + LAYER_SUFFIX.format(layer)
    max_lo, count = column_stats(columns)
    prob = to_probability(max_lo)
    n_voxels = columns.shape[2]
    np.savez_compressed(name + '.npz', max_log_odds=max_lo, observed_count=count, resolution=voxel_size,
                        origin=np.asarray(origin), layer=layer, layers_version=layers_version, n_voxels=n_voxels)
    extra = {'value': f'max occupancy probability [%] over observed voxels in the layer; {UNKNOWN_PIXEL} = no observed voxel',
             'layer': layer, 'layers_version': layers_version, 'n_voxels': n_voxels,
             'source_map': os.path.join(os.pardir, os.path.basename(stem) + '.nvblx'), 'save': info}   # yaml から見た場所
    out = write_map_server(os.path.join(name, os.path.basename(name)), to_percent(max_lo), origin, voxel_size, extra)
    cv2.imwrite(name + CHECK_SUFFIX, check_image(prob, count, n_voxels))
    return out


def convert(path, layers_doc):
    """.nvblx を層ごとに 2D にして書く。入力：.nvblx の場所、load_layers の辞書。
    出力：(書いた yaml の場所のリスト, 層ごとの layer_columns の配列のリスト, 原点の (x, y) の番号, ボクセルの大きさ [m],
    log-odds の配列, ブロックの番号)。最後の 2 つは load_occupancy の 3D の値（呼び出し側が読み直さずに使う）。"""
    log_odds, blocks, block_size = load_occupancy(path)
    voxel_size = block_size / VOXELS_PER_SIDE
    origin_index, _ = grid_of(blocks)
    stem = os.path.splitext(path)[0]
    info_path = stem + INFO_SUFFIX
    info = {}
    if os.path.exists(info_path):                 # map_saver.py で保存した地図なら、保存の時刻などを写す
        with open(info_path) as f:
            info = yaml.safe_load(f)
    columns = [layer_columns(log_odds, blocks, voxel_size, layer['z_min'], layer['z_max']) for layer in layers_doc['layers']]
    outputs = [write_layer(stem, layer['id'], layers_doc['version'], c, origin_index * voxel_size, voxel_size, info)
               for layer, c in zip(layers_doc['layers'], columns)]
    return outputs, columns, origin_index, voxel_size, log_odds, blocks


def main(argv):
    """コマンドとして使う。入力：[.nvblx の場所, 層の yaml（省略可）]。"""
    layers_doc = load_layers(argv[1] if len(argv) > 1 else LAYERS_YAML)
    for out in convert(argv[0], layers_doc)[0]:
        print(out)


if __name__ == '__main__':
    main(sys.argv[1:])
