#!/usr/bin/env python3
"""走行ごとの 3D ボクセルの地図（voxel_merge.py の voxel_map.vdb）を、長期・短期の占有率の地図に統合する（オフラインで動かす）。

使い方（コンテナの中。apt の python3-openvdb を使う）：
  python3 voxel_long_short.py [<走行のフォルダ> ...] [--time <ROS の時刻 [s]>] [--out-dir <出力のフォルダ>]
  統合した地図が無ければ新しく作る。走行は時刻の順に統合し、統合済みの走行は飛ばす。走行を渡さなければ --time の地図だけを作り直す。
式（ボクセルごと。1 走行に 1 回、その走行で観測したボクセルだけ。定数は config/voxel_long_short.yaml）：
  P_run_k … k 回目に観測した走行の占有率（走行の log-odds から作る。作り方は p_run）。|log-odds| ≤ min_abs_log_odds は未観測とみなす
  t_k     … その走行でボクセルに観測のある最後の保存の時刻（seen_seq）。t_1 は最初の観測の時刻
  k = 1：P_LTM_1 = P_run_1
  k ≥ 2：g_k = (1 − exp(−(t_k − t_{k−1}) / tau_ltm)) / (1 − exp(−(t_k − t_1) / tau_ltm))
         w_k = 1 / a_k − 1 / (exp(a_k) − 1)、a_k = (t_k − t_{k−1}) / tau_ltm
         P_LTM_k = (1 − g_k) P_LTM_{k−1} + g_k (w_k P_run_{k−1} + (1 − w_k) P_run_k)
  P_LTM は古い情報ほど指数的に弱めた占有率の時間平均で、観測と観測の間の占有率を前後 2 回の値の直線で補間したもの。
  未観測のボクセルは値も時刻も変えず、k も増やさない。
使うとき：P_STM(t) = r P_run_k + (1 − r) P_LTM_k、r = exp(−(t − t_k) / tau_stm)、t ≥ t_k。未観測は p0。統合した地図には書き戻さない
出力（OUT_DIR。一時ファイルに書いてから置き換える）：
  voxel_long_short.vdb … グリッド t_k・t_1・P_run（直近の 1 回分）・P_LTM。t_k・t_1 は基準の時刻（最初に統合した走行の最初の保存）
                         からの経過 [s] で、背景値は −1。P_run・P_LTM の背景値は p0。観測の有無は t_k ≥ 0 で見る。
                         メタデータは frame・base_time_s（文字列）・config・runs（JSON の文字列）
  voxel_stm.vdb        … グリッド P_STM（背景値 p0）。時刻 t は --time（省くと統合した最後の走行の最後の保存の時刻）
  voxel_stm.ply        … 確認用。P_STM > 0.5 のボクセルの中心の点を高さで色分けしたもの
"""
import argparse
import json
import os

import numpy as np
import yaml

from nvblx_occupancy_to_2d import VOXEL_DTYPE, VOXELS_PER_SIDE, to_probability
from voxel_merge import MAP_NAME, write_ply
from voxel_vdb import (LOG_ODDS_GRID, SEEN_SEQ_GRID, VDB_EXT, block_rows, grow, read_grids, read_header, voxel_centers,
                       write_vdb)

# ---- 入力 ----
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir)
CONFIG_YAML = os.path.join(ROOT, 'config', 'voxel_long_short.yaml')
RUN_MAP = MAP_NAME + VDB_EXT               # 走行のフォルダの中の地図
TO_P_RUN = {'probability': to_probability, 'binary': lambda log_odds: (log_odds > 0).astype(VOXEL_DTYPE)}   # p_run の名前 → log-odds を占有率にする関数

# ---- 出力 ----
OUT_DIR = os.path.join(ROOT, 'maps', 'global')
GLOBAL_MAP = 'voxel_long_short.vdb'
STM_MAP = 'voxel_stm.vdb'
STM_PLY = 'voxel_stm.ply'
TEMP_PREFIX = 'tmp_'                       # 書いている間の名前の前に付ける（拡張子は .vdb の書き出しに要るので変えない）
T_K_GRID, T_1_GRID, P_RUN_GRID, P_LTM_GRID = GLOBAL_GRIDS = ('t_k', 't_1', 'P_run', 'P_LTM')   # t_k が観測の有無を決める
P_STM_GRID = 'P_STM'
NEVER = -1.0                               # t_k・t_1 の未観測の値
OCCUPIED_P = 0.5                           # これより大きければ占有とみなす


def load_config():
    """定数を読み、時定数の範囲を確かめる。出力：定数（辞書）。"""
    with open(CONFIG_YAML) as f:
        config = yaml.safe_load(f)
    if not config['tau_ltm_s'] > config['tau_stm_s'] > 0:
        raise SystemExit(f"tau_ltm_s > tau_stm_s > 0 にしてください：{config['tau_ltm_s']}, {config['tau_stm_s']}")
    return config


def to_p_run(log_odds, config):
    """走行の log-odds を占有率にする。入力：log-odds、定数。出力：P_run（NaN は観測として扱わない）。"""
    return np.where(np.abs(log_odds) > config['min_abs_log_odds'], TO_P_RUN[config['p_run']](log_odds), np.nan)


def update(t_prev, t_1, p_prev, p_ltm, p_run, t_k, config):
    """1 回の観測で保存する値を更新する。入力：今の t_k・t_1・P_run・P_LTM、今回の占有率 p_run（NaN は更新しない）と観測の時刻 t_k [s]
    （保存する時刻と同じ基準。数か配列）、定数。出力：更新した (t_k, t_1, P_run, P_LTM)（型は入力と同じ）。"""
    seen, first, tau = ~np.isnan(p_run), t_prev < 0, config['tau_ltm_s']
    # g：時間平均のうち前回から今回までの区間の割合（時刻の差は float64、1 − exp は桁落ちしない expm1 で計算する）
    g = np.expm1((t_prev.astype(np.float64) - t_k) / tau) / np.expm1((t_1.astype(np.float64) - t_k) / tau)
    # w：前回から今回までの区間の平均のうち、前回の占有率の割合（間隔が短いと 1/2 に近づく）
    a = (t_k - t_prev.astype(np.float64)) / tau
    w = 1 / a - 1 / np.expm1(a)
    new_ltm = np.where(first, p_run, (1 - g) * p_ltm + g * (w * p_prev + (1 - w) * p_run))
    pairs = ((t_k, t_prev), (np.where(first, t_k, t_1), t_1), (p_run, p_prev), (new_ltm, p_ltm))
    return tuple(np.where(seen, new, old).astype(old.dtype) for new, old in pairs)


def short_term(t_k, p_run, p_ltm, t, config):
    """時刻 t の短期の占有率を求める。入力：t_k・P_run・P_LTM、時刻 t [s]（t_k と同じ基準）、定数。出力：P_STM（未観測は p0）。"""
    r = np.exp((t_k.astype(np.float64) - t) / config['tau_stm_s'])
    return np.where(t_k < 0, config['p0'], r * p_run + (1 - r) * p_ltm).astype(p_run.dtype)


def backgrounds(config):
    """グリッドごとの背景値（未観測の値）。入力：定数。出力：{グリッドの名前: 背景値} の辞書。"""
    return {T_K_GRID: NEVER, T_1_GRID: NEVER, P_RUN_GRID: config['p0'], P_LTM_GRID: config['p0'], P_STM_GRID: config['p0']}


def load_run(run_dir):
    """走行 1 回の地図を読む。入力：走行のフォルダ。
    出力：辞書（run・robot・frame・saves（時刻の順の保存の一覧）・grids・blocks・voxel_size）。"""
    path = os.path.join(run_dir, RUN_MAP)
    metadata, names = read_header(path)
    if SEEN_SEQ_GRID not in names:
        raise SystemExit(f'{path} に {SEEN_SEQ_GRID} がありません。先に python3 voxel_merge.py {run_dir} を実行してください')
    grids, blocks, voxel_size = read_grids(path, [LOG_ODDS_GRID, SEEN_SEQ_GRID])
    return {**{k: metadata[k] for k in ('run', 'robot', 'frame')}, 'saves': json.loads(metadata['saves']),
            'grids': grids, 'blocks': blocks, 'voxel_size': voxel_size}


def new_global(run, config):
    """統合した地図を空から始める。入力：最初に統合する走行、定数。
    出力：辞書（grids・rows（ブロックの番号 → 行）・voxel_size・frame・base_time_s・config・runs（統合した走行の一覧））。"""
    empty = np.empty((0,) + (VOXELS_PER_SIDE,) * 3, VOXEL_DTYPE)
    return {'grids': {name: empty for name in GLOBAL_GRIDS}, 'rows': {}, 'voxel_size': run['voxel_size'], 'frame': run['frame'],
            'base_time_s': run['saves'][0]['ros_time_s'], 'config': config, 'runs': []}


def load_global(path, config):
    """統合した地図を読む。入力：.vdb の場所、今の定数（統合したときと違えば止める）。出力：new_global と同じ辞書。"""
    metadata, _ = read_header(path)
    if json.loads(metadata['config']) != config:
        raise SystemExit(f"定数が統合したときと違います：{metadata['config']} → {config}")
    grids, blocks, voxel_size = read_grids(path, GLOBAL_GRIDS)
    rows = {}
    block_rows(rows, blocks)
    return {'grids': grids, 'rows': rows, 'voxel_size': voxel_size, 'frame': metadata['frame'],
            'base_time_s': float(metadata['base_time_s']), 'config': config, 'runs': json.loads(metadata['runs'])}


def add_run(state, run):
    """走行 1 回を統合する。入力：統合した地図（その場で書き換える）、load_run の辞書。"""
    start, end = run['saves'][0]['ros_time_s'], run['saves'][-1]['ros_time_s']
    for key in ('voxel_size', 'frame'):
        if run[key] != state[key]:
            raise SystemExit(f"{run['run']} の {key} が統合した地図と違います：{run[key]}（統合した地図は {state[key]}）")
    if state['runs'] and start <= state['runs'][-1]['end_s']:
        raise SystemExit(f"{run['run']} は統合済みの時刻より前から始まります：{start} ≤ {state['runs'][-1]['end_s']}")
    config, fill = state['config'], backgrounds(state['config'])
    at = block_rows(state['rows'], run['blocks'])
    state['grids'] = {name: grow(values, len(state['rows']), fill[name]) for name, values in state['grids'].items()}
    old = [state['grids'][name][at] for name in GLOBAL_GRIDS]
    # 保存の番号 → 基準の時刻からの経過 [s]（番号 0 = 観測なしは NaN）
    elapsed = np.full(run['saves'][-1]['seq'] + 1, np.nan)
    for save in run['saves']:
        elapsed[save['seq']] = save['ros_time_s'] - state['base_time_s']
    p_run = to_p_run(run['grids'][LOG_ODDS_GRID], config)
    t_k = elapsed[run['grids'][SEEN_SEQ_GRID].astype(np.int64)]
    seen = ~np.isnan(p_run)
    print(f"{run['run']}: {np.count_nonzero(seen)} voxels observed", end='')
    if state['runs']:                                   # 前回までの直近の走行と今回の占有の重なり
        t_prev, _, p_prev, _ = old
        both = (t_prev >= 0) & seen
        before, now = both & (p_prev > OCCUPIED_P), both & (p_run > OCCUPIED_P)
        print(f', {np.count_nonzero(both)} seen before, occupied IoU with previous P_run {(before & now).sum() / (before | now).sum():.4f}', end='')
    print()
    for name, values in zip(GLOBAL_GRIDS, update(*old, p_run, t_k, config)):
        state['grids'][name][at] = values
    state['runs'].append({'run': run['run'], 'robot': run['robot'], 'start_s': start, 'end_s': end})


def replace_file(path, write):
    """一時ファイルに書いてから置き換える（途中で止まっても前のファイルが残る）。入力：場所、場所を受けて書く関数。"""
    temp = os.path.join(os.path.dirname(path), TEMP_PREFIX + os.path.basename(path))
    write(temp)
    os.replace(temp, path)


def save_global(out_dir, state):
    """統合した地図を書く。入力：出力のフォルダ、統合した地図。"""
    metadata = {'frame': state['frame'], 'base_time_s': repr(state['base_time_s']), 'config': json.dumps(state['config']),
                'runs': json.dumps(state['runs'])}
    replace_file(os.path.join(out_dir, GLOBAL_MAP),
                 lambda path: write_vdb(path, state['grids'], np.array(list(state['rows'])), state['voxel_size'], metadata,
                                        backgrounds(state['config'])))


def save_short_term(out_dir, state, time_s):
    """時刻 time_s の P_STM を .vdb と .ply に書く。入力：出力のフォルダ、統合した地図、ROS の時刻 [s]。"""
    config, grids, blocks = state['config'], state['grids'], np.array(list(state['rows']))
    p_stm = short_term(grids[T_K_GRID], grids[P_RUN_GRID], grids[P_LTM_GRID], time_s - state['base_time_s'], config)
    metadata = {'frame': state['frame'], 'ros_time_s': repr(time_s), 'config': json.dumps(config)}
    replace_file(os.path.join(out_dir, STM_MAP),
                 lambda path: write_vdb(path, {P_STM_GRID: p_stm}, blocks, state['voxel_size'], metadata, backgrounds(config)))
    occupied = p_stm > OCCUPIED_P
    replace_file(os.path.join(out_dir, STM_PLY), lambda path: write_ply(path, voxel_centers(blocks, occupied, state['voxel_size'])))
    print(f'P_STM at {time_s!r}: {np.count_nonzero(occupied)} voxels > {OCCUPIED_P} -> {out_dir}/{STM_MAP}, {STM_PLY}')


def main():
    """コマンドとして使う（引数はファイルの先頭）。"""
    parser = argparse.ArgumentParser()
    parser.add_argument('run_dirs', nargs='*')
    parser.add_argument('--time', type=float)
    parser.add_argument('--out-dir', default=OUT_DIR)
    args = parser.parse_args()
    config = load_config()
    path = os.path.join(args.out_dir, GLOBAL_MAP)
    runs = sorted(map(load_run, args.run_dirs), key=lambda run: run['saves'][0]['ros_time_s'])
    state = load_global(path, config) if os.path.exists(path) else new_global(runs[0], config)
    merged = {run['run'] for run in state['runs']}
    for run in runs:
        if run['run'] in merged:
            print(f"{run['run']}: already merged, skipped")
        else:
            add_run(state, run)
    time_s = state['runs'][-1]['end_s'] if args.time is None else args.time
    if time_s < state['runs'][-1]['end_s']:
        raise SystemExit(f"--time {time_s} は統合した最後の時刻 {state['runs'][-1]['end_s']} より前です")
    os.makedirs(args.out_dir, exist_ok=True)
    save_global(args.out_dir, state)
    save_short_term(args.out_dir, state, time_s)


if __name__ == '__main__':
    main()
