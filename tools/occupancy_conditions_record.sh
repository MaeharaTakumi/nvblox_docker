#!/bin/bash
# bag を 1 回再生し、条件の違う 3 つの nvblox_node で同時に占有の地図を作る（コンテナの中で使う）。同じ再生を分けるので、再生ごとのばらつきが条件の差に混ざらない。
# 使い方：occupancy_conditions_record.sh <bag のフォルダ> <出力のフォルダ> [ボクセルの大きさ [m]（既定 0.1）] [条件の並び（既定 "c1 c2 c3"。1 つだけ動かすなら c1 など）]
#   c1 … BIM による点群の除去なし・離れたボクセルの削除あり（区間ごとに保存。map_saver.py）
#   c2 … BIM による点群の除去あり（room_cloud_filter.py）・離れたボクセルの削除あり（同上）
#   c3 … BIM による点群の除去なし・離れたボクセルの削除なし（最後に 1 回だけ保存）
# 先に nvblox_bag_env（domain 10・SHM）をしておく。トピックとノードの名前に _c1〜_c3 を付け、同じ domain の別の room_cloud_filter と混ざらないようにする。
# 出力：c1・c2/<日時>/（map_saver.py）、c3/map.nvblx、<条件>_nvblox.log・<条件>_timings.txt・<条件>_params.yaml（実際の全項目）・play_times.txt（再生の始まりと終わりの実時間 [s]）ほかログ
set -u

# ---------- 定数 ----------
CONFIG_PY=/home/ubuntu/nvblox/config/nvblox_config.py
TOOLS=/home/ubuntu/nvblox/tools
SITE=bldg10_bag
RADIUS_M=20.0            # 離れたボクセルの削除の半径（map_saver.py の先頭の R ≥ D + r）
NO_CLEARING_M=-1.0       # 削除しない
FILTERED_TOPIC=/room_filtered_points_c2
CLOCK_HZ=100
SETTLE_S=3               # bag が終わってから保存するまで待つ [s]
SAVE_WAIT_S=5            # 最後の保存（.nvblx と .vdb）を待つ [s]

BAG=${1:?bag dir}; OUT=${2:?output dir}; VOXEL=${3:-0.1}
read -ra CONDS <<< "${4:-c1 c2 c3}"
SAVER_CONDS=()           # 区間ごとに保存する条件（c3 以外）
for c in "${CONDS[@]}"; do mkdir -p "$OUT/$c"; [ "$c" = c3 ] || SAVER_CONDS+=("$c"); done
PIDS=()
trap 'kill -INT "${PIDS[@]}" 2>/dev/null' EXIT

# nvblox_node を 1 つ起動する。入力：条件の名前、削除の半径、入力の点群のトピック
start_nvblox() {
  local text args
  text=$(python3 $CONFIG_PY ros-args $SITE mapping_type:=static_occupancy voxel_size:="$VOXEL" map_clearing_radius_m:="$2") || exit 1
  mapfile -t args <<< "${text/pointcloud:=\/velodyne_points/pointcloud:=$3}"
  /opt/ros/jazzy/lib/nvblox_ros/nvblox_node --ros-args -r __node:="nvblox_$1" "${args[@]}" > "$OUT/$1_nvblox.log" 2>&1 &
  PIDS+=($!)
}
for c in "${CONDS[@]}"; do
  case $c in
    c1) start_nvblox c1 $RADIUS_M /velodyne_points ;;
    c2) start_nvblox c2 $RADIUS_M $FILTERED_TOPIC ;;
    c3) start_nvblox c3 $NO_CLEARING_M /velodyne_points ;;
    *) echo "Error: unknown condition $c"; exit 1 ;;
  esac
done
for c in "${CONDS[@]}"; do
  until ros2 service list 2>/dev/null | grep -q "/nvblox_$c/save_map"; do sleep 1; done
  ros2 param dump "/nvblox_$c" > "$OUT/${c}_params.yaml"
done

if [[ " ${CONDS[*]} " = *" c2 "* ]]; then
  python3 $TOOLS/room_cloud_filter.py --ros-args -r __node:=room_cloud_filter_c2 -p use_sim_time:=true -p output_topic:=$FILTERED_TOPIC \
    -p room_topic:=/current_room_c2 -p room_grid_topic:=/current_room_grid_c2 -p map_grid_topic:=/room_map_grid_c2 \
    -p timing_csv:="$OUT/c2_filter.csv" > "$OUT/c2_filter.log" 2>&1 &
  PIDS+=($!)
fi
for c in "${SAVER_CONDS[@]}"; do
  python3 $TOOLS/map_saver.py --ros-args -r __node:="map_saver_$c" -p use_sim_time:=true -p save_service:="/nvblox_$c/save_map" \
    -p save_dir:="$OUT/$c" > "$OUT/${c}_saver.log" 2>&1 &
  PIDS+=($!)
done
sleep $SETTLE_S

date +%s.%N > "$OUT/play_times.txt"
ros2 bag play "$BAG" --clock $CLOCK_HZ --topics /tf /tf_static /velodyne_points > "$OUT/play.log" 2>&1
date +%s.%N >> "$OUT/play_times.txt"
sleep $SETTLE_S
# 最後の保存から先の区間を残す
for c in "${SAVER_CONDS[@]}"; do ros2 service call "/map_saver_$c/save_now" std_srvs/srv/Trigger | tail -1; done
[[ " ${CONDS[*]} " = *" c3 "* ]] && ros2 service call /nvblox_c3/save_map nvblox_msgs/srv/FilePath "{file_path: $OUT/c3/map.nvblx}" | tail -1
for c in "${CONDS[@]}"; do
  ros2 service call "/nvblox_$c/save_timings" nvblox_msgs/srv/FilePath "{file_path: $OUT/${c}_timings.txt}" | tail -1
done
sleep $SAVE_WAIT_S
echo "done: $OUT"
