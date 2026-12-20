#!/usr/bin/env python3
"""走行ごとのパッチ（map_saver.py が書く patches/）を全体地図（長期・短期）に合成し、走行に使う地図を書く。送り先のサーバーでオフラインで動かす。

使い方（numpy・opencv・yaml と、同じフォルダの nvblx_occupancy_to_2d.py・occupancy_patch.py を使う）：
  python3 patch_merge.py <走行のフォルダ> [<走行のフォルダ> ...]
  全体地図（GLOBAL_DIR）が無ければ BIM の地図から始める。合成したパッチは GLOBAL_DIR/merged.csv に書き、もう一度渡しても合成しない。
  新しいパッチは走行をまたいで時刻の順に合成する（全体地図の時刻より前のパッチを後から合成すると減衰の時間が負になるので、時刻の順に送る前提）。
更新（層ごと・マスごと。パッチの last_observed_s がそのパッチの時刻と同じマス = 前回の保存からの新しい観測のマスだけを更新する）：
  パッチの値：柱に占有のボクセルが 1 つでもあれば l = L_OCC、w = 1 ／ 占有がなく空きが見えたら l = L_FREE、w = n_free / N
  長期・短期とも：W ← W・exp(−(t − t_last) / τ)、L ← (W・L + w・l) / (W + w)、W ← min(W + w, W_max)、t_last ← t
    （長期は τ = TAU_L_S・W_max = W_L_MAX。短期は τ = TAU_S_S・W_max = W_S_MAX、ただし L_S < L_L（長期より空き寄り）のマスは TAU_S_FREE_S）
  走行に使う値（時刻 t）：α = W_S・exp(−(t − t_S) / τ_S) / W_S_MAX、L_nav = α・L_S + (1 − α)・L_L、占有は L_nav > L_TH
  BIM の地図の壁のマス（すべての層）は、長期を L_L = L_OCC、W_L = W_BIM、t_L = 最初のパッチの時刻で始める。
出力：
  GLOBAL_DIR/long.npz・short.npz … L・W・t（(層, 行, 列)。行 = y、行 0 が -y の端）、origin_index・resolution・layers_version・layer_ids
  GLOBAL_DIR/merged.csv          … 合成したパッチ（走行のフォルダの名前・番号・時刻）
  GLOBAL_DIR/long_L<層>/・nav_L<層>/ … map_server の raw の png と yaml。long は長期の確率 [%]、nav は最後のパッチの時刻の占有 100・空き 0。
                                      観測も BIM の壁も無いマスは 255
  <走行のフォルダ>/nav_L<層>/     … その走行の最後のパッチの時刻の nav
全体地図の格子は BIM の地図を囲む、パッチと同じボクセルの格子（原点はマスの大きさの倍数）。BIM の画素とは半マスずれることがあるので、
BIM の壁の画素に少しでも掛かるマスを壁にする（10 号館では壁が 1 マス太る）。全体地図の外に出るパッチのマスは捨てる。
"""
import csv
import os
import sys

import cv2
import numpy as np
import yaml

from nvblx_occupancy_to_2d import PERCENT, UNKNOWN_PIXEL, to_probability, write_map_server
from occupancy_patch import overlap

# ---- 合成のパラメータ（どれも仮の値） ----
L_OCC = 2.0                    # 占有の観測 1 回の値（log-odds。確率 0.88）（仮）
L_FREE = -2.0                  # 空きの観測 1 回の値（log-odds）（仮）
L_TH = 0.0                     # 走行に使う値 L_nav がこれを超えたら占有（仮）
TAU_L_S = 7 * 24 * 3600.0      # 長期の重みの減衰の時定数 [s]（仮。7 日）
TAU_S_S = 600.0                # 短期の重みの減衰の時定数 [s]（仮）
TAU_S_FREE_S = 60.0            # 短期のうち長期より空き寄りのマスの時定数 [s]（仮。壁の誤観測で通れる時間を短くする）
W_L_MAX = 50.0                 # 長期の重みの上限（仮）
W_S_MAX = 5.0                  # 短期の重みの上限（仮）
W_BIM = 20.0                   # BIM の壁のマスの長期の重みの初め（仮）

# ---- 場所 ----
MAPS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, 'maps')
BIM_PGM = os.path.join(MAPS_DIR, 'BIM', '10B4F_BIM', '10B4F_BIM.pgm')   # yaml は同じ名前の .yaml（yaml の image: は古い名前なので使わない）
GLOBAL_DIR = os.path.join(MAPS_DIR, 'global')

# ---- 定数 ----
PATCH_DIR = 'patches'                  # map_saver.py と同じ
INDEX_NAME = 'index.csv'
STATE_NAMES = ('long', 'short')        # 長期・短期の全体地図のファイルの名前
STATE_KEYS = ('L', 'W', 't')
GRID_KEYS = ('origin_index', 'resolution', 'layers_version', 'layer_ids')
MERGED_NAME = 'merged.csv'
MERGED_FIELDS = ('run', 'seq', 'ros_time_s')
OUTPUT_NAME = '{}_L{}'                 # map_server の png と yaml の名前（種類, 層の番号）
OCCUPIED_VALUE = 100                   # nav の占有の画素（map_server の raw で 100 %）
FREE_VALUE = 0
PIXEL_MAX = 255
INDEX_DECIMALS = 6                     # 座標 ÷ マスの大きさを丸める桁（割り算の誤差で番号が 1 つずれないように）
L_DTYPE = np.float32
T_DTYPE = np.float64                   # 時刻（ROS の時刻 [s]）


def load_bim(pgm_path):
    """BIM の地図を読み、壁の画素を求める。入力：pgm の場所（同じ名前の yaml を読む）。
    出力：(壁 (行 = y、行 0 が -y の端) の bool, 原点 (x, y) [m], 画素の大きさ [m])。"""
    with open(os.path.splitext(pgm_path)[0] + '.yaml') as f:
        doc = yaml.safe_load(f)
    image = cv2.imread(pgm_path, cv2.IMREAD_GRAYSCALE)[::-1]
    wall = (PIXEL_MAX - image.astype(np.float64)) / PIXEL_MAX > doc['occupied_thresh']   # map_server（negate: 0）の占有の決め方
    return wall, np.array(doc['origin'][:2], dtype=np.float64), float(doc['resolution'])


def to_index(values, resolution, rounding):
    """座標をマスの番号にする。入力：座標 [m] の配列、マスの大きさ [m]、np.floor か np.ceil。出力：番号の配列。"""
    return rounding(np.round(values / resolution, INDEX_DECIMALS)).astype(np.int64)


def bim_grid(wall, bim_origin, bim_resolution, resolution):
    """BIM の壁を、BIM の地図を囲むボクセルの格子に移す。入力：load_bim の結果、格子のマスの大きさ [m]。
    出力：(格子の原点の (x, y) の番号, 壁 (行, 列) の bool)。壁の画素に少しでも掛かるマスを壁にする。"""
    lo = to_index(bim_origin, resolution, np.floor)
    hi = to_index(bim_origin + np.array(wall.shape[::-1]) * bim_resolution, resolution, np.ceil)
    out = np.zeros((hi[1] - lo[1], hi[0] - lo[0]), dtype=bool)
    rows, cols = np.nonzero(wall)
    # 壁の画素の範囲 [左, 右)・[下, 上) に掛かるマスの番号（右・上は含まない）
    x0 = to_index(bim_origin[0] + cols * bim_resolution, resolution, np.floor) - lo[0]
    x1 = to_index(bim_origin[0] + (cols + 1) * bim_resolution, resolution, np.ceil) - lo[0]
    y0 = to_index(bim_origin[1] + rows * bim_resolution, resolution, np.floor) - lo[1]
    y1 = to_index(bim_origin[1] + (rows + 1) * bim_resolution, resolution, np.ceil) - lo[1]
    span = int(np.ceil(bim_resolution / resolution)) + 1   # 1 画素が掛かるマスの数の上限（1 辺）
    for dy in range(span):
        for dx in range(span):
            m = (y0 + dy < y1) & (x0 + dx < x1)
            out[y0[m] + dy, x0[m] + dx] = True
    return lo, out


def init_global(patch):
    """全体地図を BIM の地図から始める。入力：最初に合成するパッチ（格子の大きさ・層・時刻をこれに合わせる）。
    出力：(長期, 短期, 格子の情報)。長期・短期は {L, W, t} の (層, 行, 列) の配列の辞書。"""
    resolution = float(patch['resolution'])
    origin_index, wall = bim_grid(*load_bim(BIM_PGM), resolution)
    shape = (len(patch['layer_ids']),) + wall.shape
    t0 = float(patch['ros_time_s'])
    walls = np.broadcast_to(wall, shape)
    long = {'L': np.where(walls, L_OCC, 0.0).astype(L_DTYPE), 'W': np.where(walls, W_BIM, 0.0).astype(L_DTYPE),
            't': np.full(shape, t0, dtype=T_DTYPE)}
    short = {'L': np.zeros(shape, L_DTYPE), 'W': np.zeros(shape, L_DTYPE), 't': np.full(shape, t0, dtype=T_DTYPE)}
    grid = {'origin_index': origin_index, 'resolution': resolution,
            'layers_version': int(patch['layers_version']), 'layer_ids': np.asarray(patch['layer_ids'])}
    return long, short, grid


def load_global():
    """保存した全体地図を読む。出力：(長期, 短期, 格子の情報)（init_global と同じ形）。"""
    states = [dict(np.load(os.path.join(GLOBAL_DIR, name + '.npz'))) for name in STATE_NAMES]
    long, short = ({k: s[k] for k in STATE_KEYS} for s in states)
    return long, short, {k: states[0][k] for k in GRID_KEYS}


def save_global(long, short, grid):
    """全体地図を書く。入力：長期・短期・格子の情報。"""
    for name, state in zip(STATE_NAMES, (long, short)):
        np.savez_compressed(os.path.join(GLOBAL_DIR, name + '.npz'), **state, **grid)


def short_tau(l_long, l_short):
    """短期の時定数をマスごとに決める。入力：長期と短期の L（同じ形の配列）。出力：時定数 [s] の配列。"""
    return np.where(l_short < l_long, TAU_S_FREE_S, TAU_S_S)


def update(state, region, new, l, w, t, tau, w_max):
    """長期か短期の全体地図のうち、新しい観測のあるマスを更新する。
    入力：全体地図（{L, W, t} の辞書。その場で書き換える）、パッチの重なる (行, 列) のスライス、新しい観測のマス (層, 行, 列) の bool、
    観測の値 l・重み w（同じ形）、パッチの時刻 [s]、時定数 [s]（数かマスごとの配列）、重みの上限。"""
    L, W, T = (state[k][(slice(None),) + region] for k in STATE_KEYS)   # 全体地図の重なる所（書き換えると全体地図も変わる）
    decayed = W[new] * np.exp(-(t - T[new]) / np.broadcast_to(tau, new.shape)[new])
    L[new] = (decayed * L[new] + w[new] * l[new]) / (decayed + w[new])
    W[new] = np.minimum(decayed + w[new], w_max)
    T[new] = t


def merge_patch(long, short, grid, patch):
    """パッチ 1 つを長期・短期の全体地図に合成する。入力：長期・短期（その場で書き換える）、格子の情報、パッチ（np.load の結果）。"""
    region, src = overlap(patch['origin_index'], patch['shape'], grid['origin_index'], long['L'].shape[1:])
    cells, view = (slice(None),) + src, (slice(None),) + region   # パッチの重なる所・全体地図の重なる所
    n_occupied, n_free = patch['n_occupied'][cells], patch['n_free'][cells]
    t = float(patch['ros_time_s'])
    new = patch['last_observed_s'][cells] == t          # 前回の保存からの新しい観測のマス（観測なしは NaN なので外れる）
    occupied = n_occupied > 0
    l = np.where(occupied, L_OCC, L_FREE)
    w = np.where(occupied, 1.0, n_free / patch['n_voxels'][:, None, None])
    tau_s = short_tau(long['L'][view], short['L'][view])   # 長期を更新する前の値で決める
    update(long, region, new, l, w, t, TAU_L_S, W_L_MAX)
    update(short, region, new, l, w, t, tau_s, W_S_MAX)


def nav_values(long, short, t):
    """走行に使う地図の画素を求める。入力：長期・短期、時刻 [s]。出力：画素 (層, 行, 列)（占有 100・空き 0・未観測 255）。"""
    alpha = short['W'] * np.exp(-(t - short['t']) / short_tau(long['L'], short['L'])) / W_S_MAX
    l_nav = alpha * short['L'] + (1.0 - alpha) * long['L']
    known = (long['W'] > 0) | (short['W'] > 0)
    return np.where(known, np.where(l_nav > L_TH, OCCUPIED_VALUE, FREE_VALUE), UNKNOWN_PIXEL)


def write_images(out_dir, kind, values, grid, t):
    """層ごとの map_server の png と yaml を書く。入力：書くフォルダ、種類（long か nav）、画素 (層, 行, 列)、格子の情報、時刻 [s]。"""
    origin = grid['origin_index'] * grid['resolution']
    for layer, v in zip(grid['layer_ids'], values):
        name = OUTPUT_NAME.format(kind, int(layer))
        write_map_server(os.path.join(out_dir, name, name), v, origin, grid['resolution'],
                         {'layer': int(layer), 'layers_version': int(grid['layers_version']), 'ros_time_s': float(t)})


def new_patches(run_dirs, merged):
    """まだ合成していないパッチを時刻の順に並べる。入力：走行のフォルダのリスト、合成済みの (走行の名前, 番号) の集合。
    出力：(時刻 [s], 走行のフォルダ, 番号, パッチの場所) のリスト。"""
    found = []
    for run_dir in run_dirs:
        with open(os.path.join(run_dir, PATCH_DIR, INDEX_NAME)) as f:
            found += [(float(r['ros_time_s']), run_dir, r['seq'], os.path.join(run_dir, PATCH_DIR, r['file']))
                      for r in csv.DictReader(f) if (os.path.basename(os.path.normpath(run_dir)), r['seq']) not in merged]
    return sorted(found)


def main(run_dirs):
    """パッチを合成して全体地図と走行に使う地図を書く。入力：走行のフォルダのリスト。"""
    os.makedirs(GLOBAL_DIR, exist_ok=True)
    merged_path = os.path.join(GLOBAL_DIR, MERGED_NAME)
    started = os.path.exists(merged_path)              # 合成済みのパッチの記録があれば、保存した全体地図から続ける
    merged = set()
    if started:
        with open(merged_path) as f:
            merged = {(r['run'], r['seq']) for r in csv.DictReader(f)}
    todo = new_patches(run_dirs, merged)
    if not todo:
        print('no new patches')
        return
    long, short, grid = load_global() if started else init_global(np.load(todo[0][3]))
    last_of_run = {run_dir: t for t, run_dir, _, _ in todo}   # 時刻の順なので、走行ごとの最後のパッチの時刻が残る
    with open(merged_path, 'a', newline='') as f:
        writer = csv.DictWriter(f, MERGED_FIELDS)
        if not started:
            writer.writeheader()
        for t, run_dir, seq, path in todo:
            patch = np.load(path)
            if int(patch['layers_version']) != int(grid['layers_version']):
                raise ValueError(f"{path}: layers_version {int(patch['layers_version'])} != global {int(grid['layers_version'])}")
            merge_patch(long, short, grid, patch)
            writer.writerow({'run': os.path.basename(os.path.normpath(run_dir)), 'seq': seq, 'ros_time_s': f'{t:.3f}'})
            if t == last_of_run[run_dir]:              # 走行の最後のパッチを合成したら、その時刻の nav を走行のフォルダに書く
                write_images(run_dir, 'nav', nav_values(long, short, t), grid, t)
            print(f'merged {path} (t = {t:.3f})')
    save_global(long, short, grid)
    t_last = todo[-1][0]
    write_images(GLOBAL_DIR, 'long', np.where(long['W'] > 0, np.round(to_probability(long['L']) * PERCENT), UNKNOWN_PIXEL),
                 grid, t_last)
    write_images(GLOBAL_DIR, 'nav', nav_values(long, short, t_last), grid, t_last)


if __name__ == '__main__':
    main(sys.argv[1:])
