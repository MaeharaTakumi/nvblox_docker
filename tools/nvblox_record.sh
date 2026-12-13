#!/bin/bash
# bag を再生して nvblox で地図を作り、1 回ごとのフォルダ /root/nvblox/maps/runs/<年_月日_時分>/ に保存する（コンテナの中で使う）。
# 使い方：nvblox_record.sh <env> <bag のフォルダ> [倍速（既定 1.0）] [rviz（true（既定）|false）]
#   例：nvblox_record.sh bldg10_bag /root/data/10号館通路1周/rosbag2_2026_12_01-14_50_53
# 先に nvblox_bag_env（domain 10・SHM）をしておく。nvblox_node は nsys（Nsight Systems）の下で動かし、計算時間を記録する。
# フォルダの中身：
#   params.yaml       … 使った設定（config/param/<env>/params.yaml の写し）
#   run_info.txt      … env・bag・倍速・時刻など
#   map.nvblx         … 地図（~/save_map。TSDF・ESDF などの層。メッシュは入らない）
#   timings_summary.txt … 1 周の集計（~/save_timings。処理ごとの回数・合計・平均・標準偏差・最小・最大）
#   esdf_slice.csv    … 最後の 2D の ESDF の断面（x,y,z,distance。esdf_slice_recorder.py。再生中は購読するので断面の計算がその分増える）
#   cpu_timings.csv   … 処理 1 回ごとの CPU 側の時間（nvblox_nsys_to_csv.py）
#   gpu_timings.csv   … 処理 1 回ごとの GPU 側の時間（同上）
#   nvblox.nsys-rep   … nsys の元の記録（nsys-ui で開ける）
#   nvblox.log        … nvblox_node のログ
set -u

# ---------- 定数 ----------
CONFIG=/root/nvblox/config
RUNS_DIR=/root/nvblox/maps/runs
TOOLS=/root/nvblox/tools
CLOUD_TOPIC=/velodyne_points            # nvblox.launch.py と同じ付け替え先
CLOCK_HZ=100                            # ros2 bag play --clock の周期
SETTLE_S=3                              # bag が終わってから保存するまで待つ [s]

ENV_NAME=${1:?"Usage: nvblox_record.sh <env> <bag dir> [rate] [rviz]"}
BAG=${2:?"Usage: nvblox_record.sh <env> <bag dir> [rate] [rviz]"}
RATE=${3:-1.0}
RVIZ=${4:-true}
PARAMS=${CONFIG}/param/${ENV_NAME}/params.yaml
[ -f "$PARAMS" ] || { echo "Error: no ${PARAMS}"; exit 1; }
[ -d "$BAG" ] || { echo "Error: no bag ${BAG}"; exit 1; }
RVIZ_CONFIG=${CONFIG}/rviz/${ENV_NAME}.rviz
[ -f "$RVIZ_CONFIG" ] || RVIZ_CONFIG=${CONFIG}/rviz/nvblox.rviz

# 同じ分に 2 回動かしたときは _2, _3 … を付ける
RUN=${RUNS_DIR}/$(date +%Y_%m%d_%H%M)
[ -e "$RUN" ] && { i=2; while [ -e "${RUN}_${i}" ]; do i=$((i + 1)); done; RUN=${RUN}_${i}; }
mkdir -p "$RUN"
cp "$PARAMS" "$RUN/params.yaml"
{
  echo "env: ${ENV_NAME}"
  echo "bag: ${BAG}"
  echo "rate: ${RATE}"
  echo "rviz: ${RVIZ} (${RVIZ_CONFIG})"
  echo "ROS_DOMAIN_ID: ${ROS_DOMAIN_ID:-}"
  echo "FASTRTPS_DEFAULT_PROFILES_FILE: ${FASTRTPS_DEFAULT_PROFILES_FILE:-}"
} > "$RUN/run_info.txt"
echo "run folder: ${RUN}"

# nvblox_node を nsys の下で起動する（-t cuda,nvtx：CUDA と nvblox のタイマー（NVTX）を記録）
nsys profile -t cuda,nvtx -o "$RUN/nvblox" --force-overwrite true \
  ros2 run nvblox_ros nvblox_node --ros-args --params-file "$PARAMS" \
  -r __node:=nvblox_node -r pointcloud:=${CLOUD_TOPIC} > "$RUN/nvblox.log" 2>&1 &
NSYS_PID=$!
RVIZ_PID=
if [ "$RVIZ" = true ]; then
  ros2 run rviz2 rviz2 -d "$RVIZ_CONFIG" --ros-args --params-file "$PARAMS" > /dev/null 2>&1 &
  RVIZ_PID=$!
fi
until ros2 service list 2>/dev/null | grep -q /nvblox_node/save_map; do sleep 1; done
sleep 2

python3 ${TOOLS}/esdf_slice_recorder.py "$RUN/esdf_slice.csv" &
ESDF_PID=$!
echo "bag_play_start_epoch_s: $(date +%s.%N)" >> "$RUN/run_info.txt"
ros2 bag play "$BAG" --clock ${CLOCK_HZ} --rate "$RATE"
echo "bag_play_end_epoch_s: $(date +%s.%N)" >> "$RUN/run_info.txt"
sleep ${SETTLE_S}
kill -INT ${ESDF_PID}; wait ${ESDF_PID}

ros2 service call /nvblox_node/save_map nvblox_msgs/srv/FilePath "{file_path: $RUN/map.nvblx}" | tail -1
ros2 service call /nvblox_node/save_timings nvblox_msgs/srv/FilePath "{file_path: $RUN/timings_summary.txt}" | tail -1

# nvblox_node を止めると nsys が記録を書き出す
pkill -INT -f "lib/nvblox_ros/nvblox_node"
wait ${NSYS_PID}
python3 ${TOOLS}/nvblox_nsys_to_csv.py "$RUN"
[ -n "$RVIZ_PID" ] && echo "RViz is still open (pid ${RVIZ_PID}). Close it when done."
ls -la "$RUN"
