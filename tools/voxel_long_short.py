#!/usr/bin/env python3
"""走行ごとの 3D ボクセルの地図（voxel_merge.py の voxel_map.vdb）を、長期・短期の占有の確率の地図に統合する（オフラインで動かす）。

使い方（コンテナの中。apt の python3-openvdb を使う）：
  python3 voxel_long_short.py [<走行のフォルダ> ...] [--time <ROS の時刻 [s]>] [--out-dir <出力のフォルダ>]
  統合した地図が無ければ新しく作る。走行は時刻の順に統合し、統合済みの走行は飛ばす。走行を渡さなければ --time の地図だけを作り直す。
更新（1 走行に 1 回、観測 z のあるボクセルだけ。定数は config/voxel_long_short.yaml）：
  z   … 走行の log-odds L が z_min_abs_log_odds より大きければ 1、−z_min_abs_log_odds より小さければ 0。間と未観測は更新しない
  t_z … その走行でボクセルに観測のある最後の保存の時刻（seen_seq）
  初めて    ：P_STM ← z、t_last ← t_z（P_LTM は p0 のまま）
  2 回目以降：r = exp(−(t_z − t_last) / tau_stm)
              P_LTM ← [1 − a_ltm(1 − r)] P_LTM + a_ltm(1 − r) P_STM   （前の P_STM を使う）
              P_STM ← a_stm r P_STM + (1 − a_stm r) z、t_last ← t_z
使うとき：P_nav(t) = (1 − r) P_LTM + r P_STM、r = exp(−(t − t_last) / tau_stm)。未観測は p0。統合した地図には書き戻さない
出力（OUT_DIR。一時ファイルに書いてから置き換える）：
  voxel_long_short.vdb … グリッド t_last・P_STM・P_LTM。t_last は基準の時刻（最初に統合した走行の最初の保存）からの経過 [s] で、
                         背景値は −1。P_STM・P_LTM の背景値は p0。P_LTM は初めは p0 なので active にならない。観測の有無は t_last ≥ 0 で見る。
                         メタデータは frame・base_time_s（文字列）・config・runs（JSON の文字列）
  voxel_nav.vdb        … グリッド P_nav（背景値 p0）。時刻 t は --time（省くと統合した最後の走行の最後の保存の時刻）
  voxel_nav.ply        … 確認用。P_nav > 0.5 のボクセルの中心の点を高さで色分けしたもの
"""
import argparse
import json
import os

import numpy as np
import yaml

from nvblx_occupancy_to_2d import VOXEL_DTYPE, VOXELS_PER_SIDE
from voxel_merge import MAP_NAME, write_ply
from voxel_vdb import (LOG_ODDS_GRID, SEEN_SEQ_GRID, VDB_EXT, block_rows, grow, read_grids, read_header, voxel_centers,
                       write_vdb)

# ---- 入力 ----
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir)
CONFIG_YAML = os.path.join(ROOT, 'config', 'voxel_long_short.yaml')
RUN_MAP = MAP_NAME + VDB_EXT               # 走行のフォルダの中の地図

# ---- 出力 ----
OUT_DIR = os.path.join(ROOT, 'maps', 'global')
GLOBAL_MAP = 'voxel_long_short.vdb'
NAV_MAP = 'voxel_nav.vdb'
NAV_PLY = 'voxel_nav.ply'
TEMP_PREFIX = 'tmp_'                       # 書いている間の名前の前に付ける（拡張子は .vdb の書き出しに要るので変えない）
T_LAST_GRID, P_STM_GRID, P_LTM_GRID = GLOBAL_GRIDS = ('t_last', 'P_STM', 'P_LTM')   # t_last が観測の有無を決める
NAV_GRID = 'P_nav'
NEVER = -1.0                               # t_last の未観測の値
OCCUPIED_P = 0.5                           # これより大きければ占有とみなす


def decay(t, t_last, config):
    """短期の記憶が残る割合 r を求める。入力：時刻・最後に観測した時刻 [s]（同じ基準）、定数。出力：r の配列（float64）。"""
    return np.exp((t_last.astype(np.float64) - t) / config['tau_stm_s'])


def to_observation(log_odds, config):
    """走行の log-odds を観測 z にする。入力：log-odds、定数。出力：z（1 = 占有、0 = 空き、NaN = 更新しない）。"""
    limit = config['z_min_abs_log_odds']
    return np.select([log_odds > limit, log_odds < -limit], [1.0, 0.0], np.nan)


def update(t_last, p_stm, p_ltm, z, t_z, config):
    """1 回の観測で長期・短期の値を更新する。入力：今の t_last・P_STM・P_LTM、観測 z（NaN は更新しない）、観測の時刻 t_z [s]
    （t_last と同じ基準。数か配列）、定数。出力：更新した (t_last, P_STM, P_LTM)（型は入力と同じ）。"""
    seen, first = ~np.isnan(z), t_last < 0
    r = decay(t_z, t_last, config)
    to_ltm, keep_stm = config['a_ltm'] * (1 - r), config['a_stm'] * r
    new_ltm = np.where(first, p_ltm, (1 - to_ltm) * p_ltm + to_ltm * p_stm)
    new_stm = np.where(first, z, keep_stm * p_stm + (1 - keep_stm) * z)
    return tuple(np.where(seen, new, old).astype(old.dtype) for new, old in ((t_z, t_last), (new_stm, p_stm), (new_ltm, p_ltm)))


def navigation(t_last, p_stm, p_ltm, t, config):
    """時刻 t に使う占有の確率を求める。入力：t_last・P_STM・P_LTM、時刻 t [s]（t_last と同じ基準）、定数。
    出力：P_nav（未観測は p0）。"""
    r = decay(t, t_last, config)
    return np.where(t_last < 0, config['p0'], (1 - r) * p_ltm + r * p_stm).astype(p_stm.dtype)


def backgrounds(config):
    """グリッドごとの背景値（未観測の値）。入力：定数。出力：{グリッドの名前: 背景値} の辞書。"""
    return {T_LAST_GRID: NEVER, P_STM_GRID: config['p0'], P_LTM_GRID: config['p0'], NAV_GRID: config['p0']}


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
    # 保存の番号 → 基準の時刻からの経過 [s]（番号 0 = 観測なしは z が NaN なので使われない）
    elapsed = np.zeros(run['saves'][-1]['seq'] + 1)
    for save in run['saves']:
        elapsed[save['seq']] = save['ros_time_s'] - state['base_time_s']
    z = to_observation(run['grids'][LOG_ODDS_GRID], config)
    t_z = elapsed[run['grids'][SEEN_SEQ_GRID].astype(np.int64)]
    print(f"{run['run']}: {np.count_nonzero(~np.isnan(z))} voxels with z", end='')
    if state['runs']:                                   # 統合する前の短期の地図と今回の占有の重なり
        both = (old[0] >= 0) & ~np.isnan(z)
        before, now = both & (old[1] > OCCUPIED_P), both & (z == 1)
        print(f', {np.count_nonzero(both)} seen before, occupied IoU with P_STM {(before & now).sum() / (before | now).sum():.4f}', end='')
    print()
    for name, values in zip(GLOBAL_GRIDS, update(*old, z, t_z, config)):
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


def save_navigation(out_dir, state, time_s):
    """時刻 time_s の P_nav を .vdb と .ply に書く。入力：出力のフォルダ、統合した地図、ROS の時刻 [s]。"""
    config, blocks = state['config'], np.array(list(state['rows']))
    p_nav = navigation(*(state['grids'][name] for name in GLOBAL_GRIDS), time_s - state['base_time_s'], config)
    metadata = {'frame': state['frame'], 'ros_time_s': repr(time_s), 'config': json.dumps(config)}
    replace_file(os.path.join(out_dir, NAV_MAP),
                 lambda path: write_vdb(path, {NAV_GRID: p_nav}, blocks, state['voxel_size'], metadata, backgrounds(config)))
    occupied = p_nav > OCCUPIED_P
    replace_file(os.path.join(out_dir, NAV_PLY), lambda path: write_ply(path, voxel_centers(blocks, occupied, state['voxel_size'])))
    print(f'P_nav at {time_s!r}: {np.count_nonzero(occupied)} voxels > {OCCUPIED_P} -> {out_dir}/{NAV_MAP}, {NAV_PLY}')


def main():
    """コマンドとして使う（引数はファイルの先頭）。"""
    parser = argparse.ArgumentParser()
    parser.add_argument('run_dirs', nargs='*')
    parser.add_argument('--time', type=float)
    parser.add_argument('--out-dir', default=OUT_DIR)
    args = parser.parse_args()
    with open(CONFIG_YAML) as f:
        config = yaml.safe_load(f)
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
    save_navigation(args.out_dir, state, time_s)


if __name__ == '__main__':
    main()
