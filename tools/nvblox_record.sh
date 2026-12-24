#!/bin/bash
# bag を再生して nvblox で地図を作り、1 回ごとのフォルダ /home/ubuntu/nvblox/maps/runs/<年_月日_時分>/ に保存する（コンテナの中で使う）。
# 使い方：nvblox_record.sh <場所> <bag のフォルダ> [倍速（既定 1.0）] [rviz（true（既定）|false）] [引数 …]
#   例：nvblox_record.sh bldg10_bag /home/ubuntu/data/10号館通路1周/rosbag2_2026_12_01-14_50_53
#   例：nvblox_record.sh bldg10_bag /home/ubuntu/data/10号館通路1周/rosbag2_2026_12_01-14_50_53 1.0 false mapping_type:=static_occupancy
#   場所は config/nvblox/sites/<場所>.yaml。引数（mapping_type:=・voxel_size:=・sensors:=・view:=・mesh:=）と設定の重ね方は
#   config/nvblox_config.py の先頭（nvblox.launch.py と同じものを使う）。
# 先に nvblox_bag_env（domain 10・SHM）をしておく。nvblox_node は nsys（Nsight Systems）の下で動かし、計算時間を記録する。
# フォルダの中身：
#   params.yaml       … 重ねた設定（書いた項目だけ。nvblox_config.py merged。tools の plot_timings.py などが mapping_type を読む）
#   params_dump.yaml  … nvblox_node が実際に使った全項目の値（起動後の ros2 param dump。既定の値も入る）
#   config/           … 重ねた yaml の写し（config/nvblox/ と同じ並び）
#   nvblox.rviz       … 使った RViz の設定
#   run_info.txt      … 場所・引数・bag・倍速・時刻など
#   map.nvblx         … 地図（~/save_map。TSDF・ESDF などの層。メッシュは入らない）
#   timings_summary.txt … 1 周の集計（~/save_timings。処理ごとの回数・合計・平均・標準偏差・最小・最大）
#   esdf_slice.csv    … 最後の 2D の ESDF の断面（x,y,z,distance。esdf_slice_recorder.py。再生中は購読するので断面の計算がその分増える）
#   cpu_timings.csv   … 処理 1 回ごとの CPU 側の時間（nvblox_nsys_to_csv.py）
#   gpu_timings.csv   … 処理 1 回ごとの GPU 側の時間（同上）
#   nvblox.nsys-rep   … nsys の元の記録（nsys-ui で開ける）
#   nvblox.log        … nvblox_node のログ
set -u

# ---------- 定数 ----------
CONFIG=/home/ubuntu/nvblox/config
CONFIG_PY=${CONFIG}/nvblox_config.py    # 設定の重ね方（nvblox.launch.py と同じ）
PARAM_DIR=${CONFIG}/nvblox
RUNS_DIR=/home/ubuntu/nvblox/maps/runs
TOOLS=/home/ubuntu/nvblox/tools
NODE_NAME=nvblox_node                   # nvblox_config.py の NODE_NAME と同じ
CLOCK_HZ=100                            # ros2 bag play --clock の周期
SETTLE_S=3                              # bag が終わってから保存するまで待つ [s]
USAGE="Usage: nvblox_record.sh <site> <bag dir> [rate] [rviz] [name:=value ...]"

SITE=${1:?"$USAGE"}
BAG=${2:?"$USAGE"}
RATE=${3:-1.0}
RVIZ=${4:-true}
shift $(( $# < 4 ? $# : 4 ))
OVERRIDES=("$@")                        # mapping_type:=… など（nvblox_config.py の先頭）
[ -d "$BAG" ] || { echo "Error: no bag ${BAG}"; exit 1; }
# 場所・センサ・引数が違えば nvblox_config.py がエラーを出すので、ここで止める
NODE_ARGS_TEXT=$(python3 "$CONFIG_PY" ros-args "$SITE" "${OVERRIDES[@]}") || exit 1
mapfile -t NODE_ARGS <<< "$NODE_ARGS_TEXT"
mapfile -t PARAM_FILES < <(python3 "$CONFIG_PY" files "$SITE" "${OVERRIDES[@]}")
SITE_FILE=$(python3 "$CONFIG_PY" site-file "$SITE")

# 同じ分に 2 回動かしたときは _2, _3 … を付ける
RUN=${RUNS_DIR}/$(date +%Y_%m%d_%H%M)
[ -e "$RUN" ] && { i=2; while [ -e "${RUN}_${i}" ]; do i=$((i + 1)); done; RUN=${RUN}_${i}; }
mkdir -p "$RUN"
python3 "$CONFIG_PY" merged "$SITE" "$RUN/params.yaml" "${OVERRIDES[@]}"
RVIZ_CONFIG=$RUN/nvblox.rviz
python3 "$CONFIG_PY" rviz "$SITE" "$RVIZ_CONFIG" "${OVERRIDES[@]}"
for f in "${PARAM_FILES[@]}"; do              # 重ねた yaml を config/nvblox/ と同じ並びで写す
  rel=${f#"${PARAM_DIR}/"}
  mkdir -p "$(dirname "$RUN/config/$rel")"
  cp "$f" "$RUN/config/$rel"
done
{
  echo "site: ${SITE}"
  echo "arguments: ${OVERRIDES[*]}"
  echo "bag: ${BAG}"
  echo "rate: ${RATE}"
  echo "rviz: ${RVIZ} (${RVIZ_CONFIG})"
  echo "ROS_DOMAIN_ID: ${ROS_DOMAIN_ID:-}"
  echo "FASTRTPS_DEFAULT_PROFILES_FILE: ${FASTRTPS_DEFAULT_PROFILES_FILE:-}"
  python3 "$CONFIG_PY" summary "$SITE" "${OVERRIDES[@]}"
} > "$RUN/run_info.txt"
echo "run folder: ${RUN}"

# nvblox_node を nsys の下で起動する（-t cuda,nvtx：CUDA と nvblox のタイマー（NVTX）を記録）
nsys profile -t cuda,nvtx -o "$RUN/nvblox" --force-overwrite true \
  ros2 run nvblox_ros nvblox_node --ros-args -r __node:=${NODE_NAME} "${NODE_ARGS[@]}" \
  > "$RUN/nvblox.log" 2>&1 &
NSYS_PID=$!
RVIZ_PID=
if [ "$RVIZ" = true ]; then
  ros2 run rviz2 rviz2 -d "$RVIZ_CONFIG" --ros-args --params-file "$SITE_FILE" > /dev/null 2>&1 &
  RVIZ_PID=$!
fi
until ros2 service list 2>/dev/null | grep -q /${NODE_NAME}/save_map; do sleep 1; done
sleep 2
# 実際に使った全項目の値を残す（既定の値も入る）
ros2 param dump /${NODE_NAME} > "$RUN/params_dump.yaml" 2>/dev/null || echo "Warning: ros2 param dump failed"

python3 ${TOOLS}/esdf_slice_recorder.py "$RUN/esdf_slice.csv" &
ESDF_PID=$!
echo "bag_play_start_epoch_s: $(date +%s.%N)" >> "$RUN/run_info.txt"
ros2 bag play "$BAG" --clock ${CLOCK_HZ} --rate "$RATE"
echo "bag_play_end_epoch_s: $(date +%s.%N)" >> "$RUN/run_info.txt"
sleep ${SETTLE_S}
kill -INT ${ESDF_PID}; wait ${ESDF_PID}

ros2 service call /${NODE_NAME}/save_map nvblox_msgs/srv/FilePath "{file_path: $RUN/map.nvblx}" | tail -1
ros2 service call /${NODE_NAME}/save_timings nvblox_msgs/srv/FilePath "{file_path: $RUN/timings_summary.txt}" | tail -1

# nvblox_node を止めると nsys が記録を書き出す
pkill -INT -f "lib/nvblox_ros/nvblox_node"
wait ${NSYS_PID}
python3 ${TOOLS}/nvblox_nsys_to_csv.py "$RUN"
[ -n "$RVIZ_PID" ] && echo "RViz is still open (pid ${RVIZ_PID}). Close it when done."
ls -la "$RUN"
