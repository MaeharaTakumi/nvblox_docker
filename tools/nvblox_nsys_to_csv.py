#!/usr/bin/env python3
"""nsys の記録（.nsys-rep）から nvblox の計算時間を処理 1 回ごとの CSV にする。

使い方：python3 nvblox_nsys_to_csv.py <run のフォルダ>
入力：<フォルダ>/nvblox.nsys-rep（nvblox_record.sh が作る）と、あれば <フォルダ>/run_info.txt の bag_play_start_epoch_s
出力：
  <フォルダ>/cpu_timings.csv … nvblox のタイマー（NVTX の範囲）1 回ごとの CPU 側の時間。列は下の CSV_HEADER
  <フォルダ>/gpu_timings.csv … 同じ範囲の中で GPU が動いていた時間（nsys の nvtx_gpu_proj_trace。範囲内の最初の GPU 処理の始まりから最後の終わりまで）
時刻の列：wall_epoch_s（実時間の UNIX 時刻）、t_from_bag_start_s（bag の再生を始めてからの秒。run_info.txt が無ければ空）。
"""
import csv
import os
import sqlite3
import subprocess
import sys

NSYS_REP = 'nvblox.nsys-rep'
SQLITE = 'nvblox.sqlite'                 # 変換の途中で作り（nsys stats も同じ名前で作る）、最後に消す
RUN_INFO = 'run_info.txt'
CPU_CSV = 'cpu_timings.csv'
GPU_CSV = 'gpu_timings.csv'
NVTX_STARTEND = 60                       # NVTX_EVENTS.eventType：nvblox の timing::Timer が出す Start/End の範囲
GPU_REPORT = 'nvtx_gpu_proj_trace'
CSV_HEADER = ['name', 'wall_epoch_s', 't_from_bag_start_s', 'duration_ms']


def read_bag_start(folder):
    """run_info.txt から bag の再生を始めた実時間を読む。入力：フォルダ。出力：UNIX 時刻 [s]（無ければ None）。"""
    path = os.path.join(folder, RUN_INFO)
    if not os.path.isfile(path):
        return None
    for line in open(path):
        if line.startswith('bag_play_start_epoch_s:'):
            return float(line.split(':', 1)[1])
    return None


def row(name, wall_s, bag_start, duration_ns):
    """CSV の 1 行を作る。入力：名前、実時間 [s]、bag の開始 [s] か None、長さ [ns]。出力：CSV_HEADER の順のリスト。"""
    t_bag = '' if bag_start is None else f'{wall_s - bag_start:.6f}'
    return [name, f'{wall_s:.6f}', t_bag, f'{duration_ns / 1e6:.6f}']


def export_cpu(folder, bag_start):
    """NVTX の Start/End の範囲を cpu_timings.csv に書く。入力：フォルダ、bag の開始。出力：書いた行数。"""
    sqlite_path = os.path.join(folder, SQLITE)
    subprocess.run(['nsys', 'export', '--type', 'sqlite', '--force-overwrite', 'true',
                    '-o', sqlite_path, os.path.join(folder, NSYS_REP)],
                   check=True, stdout=subprocess.DEVNULL)
    con = sqlite3.connect(sqlite_path)
    session_start_ns = con.execute('select utcEpochNs from TARGET_INFO_SESSION_START_TIME').fetchone()[0]
    rows = con.execute('select text, start, end from NVTX_EVENTS '
                       'where eventType = ? and end is not null order by start', (NVTX_STARTEND,))
    n = 0
    with open(os.path.join(folder, CPU_CSV), 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(CSV_HEADER)
        for text, start, end in rows:
            w.writerow(row(text.lstrip(':'), (session_start_ns + start) / 1e9, bag_start, end - start))
            n += 1
    con.close()
    return n, session_start_ns


def export_gpu(folder, bag_start, session_start_ns):
    """nvtx_gpu_proj_trace を gpu_timings.csv に書く。入力：フォルダ、bag の開始、記録の開始 [ns]。出力：書いた行数。"""
    prefix = os.path.join(folder, 'tmp_gpu')
    subprocess.run(['nsys', 'stats', '--report', GPU_REPORT, '--format', 'csv', '--force-export', 'true',
                    '-o', prefix, os.path.join(folder, NSYS_REP)],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    tmp = f'{prefix}_{GPU_REPORT}.csv'
    n = 0
    with open(tmp) as fin, open(os.path.join(folder, GPU_CSV), 'w', newline='') as fout:
        w = csv.writer(fout)
        w.writerow(CSV_HEADER)
        for r in csv.DictReader(fin):
            if r['Style'] != 'StartEnd':        # thrust・cub の中の範囲（PushPop）は除き、nvblox のタイマーだけにする
                continue
            start_ns = int(r['Projected Start (ns)'])
            w.writerow(row(r['Name'].lstrip(':'), (session_start_ns + start_ns) / 1e9, bag_start,
                           int(r['Projected Duration (ns)'])))
            n += 1
    os.remove(tmp)
    return n


def main():
    """引数のフォルダの nsys の記録を CSV 2 つにする。"""
    folder = sys.argv[1]
    bag_start = read_bag_start(folder)
    n_cpu, session_start_ns = export_cpu(folder, bag_start)
    n_gpu = export_gpu(folder, bag_start, session_start_ns)
    os.remove(os.path.join(folder, SQLITE))
    print(f'{CPU_CSV}: {n_cpu} rows, {GPU_CSV}: {n_gpu} rows')


if __name__ == '__main__':
    main()
