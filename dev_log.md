# 開発ログ（nvblox）

作業したら日付・項目ごとに末尾へ追記する。各項目は目的・やったこと・結果（数値）・図。図は `dev_log_images/` に置く。

## 2026-11-17

### 1. GPU の確認と Isaac ROS の版の決定

- 目的：nvblox を動かす Isaac ROS の版を GPU で決める。
- やったこと：ホストで `nvidia-smi --query-gpu=name,compute_cap,driver_version,memory.total --format=csv`。
- 結果：
  - `NVIDIA GeForce RTX 5080, 12.0, 595.99.02, 16303 MiB`、CUDA Version 13.2。
  - compute capability 12.0（Blackwell）は Isaac ROS 3.2（Ubuntu 22.04・Humble・CUDA 12.6）が対応しない。
  - ユーザーと相談して **Isaac ROS 4.6**（4.x の最新。Ubuntu 24.04・ROS 2 Jazzy・CUDA 13.2 以上・ドライバ 595 以上・Ampere 以降）にした。
    Humble の他のコンテナ（Gazebo `20261002`・`test`・`octomap`）とは DDS で通信する（つながるかは項目 2）。
  - apt リポジトリは版を固定する `release-4.6`。ベースは `nvidia/cuda:13.2.1-runtime-ubuntu24.04`（ドライバ 595.99 が扱えるのは CUDA 13.2 まで）。
  - `.bashrc` の通信設定は localization の写しを Jazzy に直した（非推奨の `ROS_LOCALHOST_ONLY` をやめ、`ROS_AUTOMATIC_DISCOVERY_RANGE=SUBNET`。
    127.0.0.1 に限るのは今までどおり `fastdds_localhost.xml`）。

### 2. イメージのビルド

- 目的：自前の Dockerfile で Isaac ROS 4.6 の nvblox を入れる。
- やったこと・結果：
  - 1 回目は apt の依存で失敗：
    - `libnvvpi4`・`vpi4-dev`（VPI）が無い → Isaac ROS 4.6 の文書の x86 の手順どおり、Jetson の apt リポジトリ
      （`https://repo.download.nvidia.com/jetson/x86_64/noble r39.2 main`）を足した。
    - ベースのイメージが `libcublas-13-2` を 13.4.0.1 で固定（apt-mark hold）していて、`cuda-libraries-13-2` が求める 13.4.1.3 以上にできない
      → `apt-mark unhold libcublas-13-2`。runtime のままで足りた（devel にしても同じく固定されている）。
  - 2 回目で成功。入った版は `ros-jazzy-isaac-ros-nvblox 4.6.0`（`nvblox_ros`・`nvblox_msgs`・`nvblox_rviz_plugin` など）。イメージは 29 GB。
  - `ros2 pkg executables nvblox_ros` に `nvblox_node` があるので、launch は実行ファイルで起動する（コンポーネントにはしない）。
  - nvblox_rviz_plugin の表示は `nvblox_rviz_plugin/NvbloxMesh`（`NvbloxVoxelBlockLayer` もある）。
- パラメータ：nvblox_node を単体で起動して `ros2 param dump`・`describe` で全項目と既定値を確かめ、`param/gazebo/params.yaml` に全部書いた。
  launch で起動した後の `ros2 param dump` は yaml の全項目と一致した（yaml に無いのは読み取り専用の `qos_overrides.*` だけ）。
  - 既定で `base_link` を指すのは `pose_frame`・`map_clearing_frame_id`・`esdf_slice_bounds_visualization_attachment_frame_id`・
    `workspace_height_bounds_visualization_attachment_frame_id`・`ground_plane_visualization_attachment_frame_id` の 5 つ → `base_footprint`。
  - Gazebo の VLP-16（`wheelchair_2.xacro`：16 本・上下 ±15°・水平 `samples="440"`・10 Hz・`organize_cloud` false）に合わせ、
    `lidar_width` を 1800 → 440。`lidar_height` 16・`lidar_vertical_fov_rad` 0.5236 は既定のまま合っている。
  - 4.6 には `use_lidar_motion_compensation`（既定 true）・`pointcloud2_timestamps_are_relative`（既定 true）がある。
    Gazebo の点群の `time` は全点 0.0 なので、補正は実質かからない（既定のままにしたが、起動すると落ちたので項目 3 で false にした）。
  - 起動のたびに `Requested weighting function: "kInverseSquareWeight" not recognized. Defaulting to: kInverseSquareWeight`・
    `workspace bounds type: "kUnbounded" not recognized` の WARN が出る。yaml を渡さず既定値で起動しても同じなので、nvblox 側の表示の癖（動作は既定どおり）。

### 3. 段階 1 の確認（GPU・描画・Humble との通信・DDS）と、起動して分かったこと

- 目的：コンテナで GPU と描画が使えること、Humble の Gazebo・`test` と Jazzy の nvblox が通信できること、DDS が 127.0.0.1 だけであることを確かめる。
- やったこと：Gazebo（`connection_wheelchair.launch.py`）→ `test` の推定（`env:=gazebo rviz:=false map_path:=/root/ros2_ws/map/SC10_4_0.05.pcd`）を起動し、
  nvblox のコンテナから受信した。nvblox は `ros2 launch /root/nvblox/config/nvblox.launch.py env:=gazebo rviz:=true`。
- 結果：
  - `nvidia-smi`：`NVIDIA GeForce RTX 5080, 595.99.02`。`glxinfo -B`：renderer `NVIDIA GeForce RTX 5080/PCIe/SSE2`（OpenGL 4.6.0 NVIDIA 595.99.02、direct rendering）。
  - **Humble ↔ Jazzy**：`/velodyne_points`・`/tf`・`/tf_static`（transient_local）・`/clock` が見え、どれも受信できた。`tf2_echo map velodyne` も引ける。
    点群は 7040 点（440 × 16）、`height` 1（organize されていない）、frame `velodyne`。
    `ros2 topic info -v` で Humble 側のノードは `_NODE_NAME_UNKNOWN_`・型のハッシュ `INVALID` と出る（Humble は Jazzy の型のハッシュを持たない。通信には影響しない）。
  - **QoS**：`/velodyne_points` の配信は RELIABLE・VOLATILE。`input_qos: SYSTEM_DEFAULT` の nvblox_node の購読は BEST_EFFORT・VOLATILE（互換）。`input_qos` は既定のまま。
  - **DDS は 127.0.0.1 の UDP だけ**：`nvblox_node`・`rviz2` のソケット（`/proc/<pid>/fd` の inode を `/proc/<pid>/net/{udp,udp6,tcp,tcp6}` と突き合わせた）は
    各 4 つで全部 `127.0.0.1`、TCP なし。ホストの `/proc/net/igmp` で 239.255.0.1 にはどのインタフェース（lo・enp129s0・docker0）も参加していない。
  - **nvblox_node が起動直後に落ちた**：`Check failed: maybe_scan_duration_ms.value() > Time(0)`（`pointcloud_to_depth_conversion_impl.cuh:176`）。
    Gazebo の点群の点ごとの `time` が全部 0.0 で、歪みの補正（`use_lidar_motion_compensation`、既定 true）がスキャンの長さを 0 と見るため。
    → `use_lidar_motion_compensation: false`。以後は落ちない。
  - **メッシュが RViz に出ない**（下図。点群と地図だけ）：`/nvblox_node/mesh` は 4.6 Hz で届くが、ブロックの頂点が全部空。
    診断の表示（`print_rates`・`print_timings` など）で、点群は 10.3 Hz で積み上がり、深度画像（`/nvblox_node/lidar_image`）も 7024 / 7040 画素が有効だった。
    原因は**表示の除外**：`layer_visualization_exclusion_height_m`（既定 2.0。「z がこれより上のボクセルは表示しない」）で、Gazebo の地図は床が map の z ≈ 12.3 m なので全部除かれる。
    一時的に値を変えて起動し、10〜12 s 受けたメッシュで比べた（止まったまま、ロボットは (80.1, 7.0)）：

    | `layer_visualization_exclusion_height_m` / `_radius_m` | 頂点のあるブロック | ロボットからの最大の水平距離 |
    |---|---|---|
    | 2.0 / 5.0（既定） | 0 | — |
    | 100 / 5.0 | 229 | 5.0 m |
    | 100 / 100 | 347 | 9.2 m |
    | -1 / -1 | 349 | 9.2 m |

    半径（`layer_visualization_exclusion_radius_m`、既定 5.0。「ロボットからこれより遠いボクセルは表示しない」）も表示を 5 m に限る（9.2 m は点群を積み上げる上限 10 m による）。
    負の値でどちらも無効になる。どうするかはユーザーに確認する。
  - 既定のままの `decay_tsdf_rate_hz` 5 Hz で「Last view not set for sensor type. Decaying all voxels」の INFO が 0.2 s ごとに出る（static_tsdf でも TSDF を減衰させている。
    影響は段階 2 の走行で見る）。

![段階 1：メッシュが出ない（既定の表示の除外）](dev_log_images/stage1_rviz_no_mesh.png)

### 4. 表示の除外を無効にする（ユーザー確認済み）

- `layer_visualization_exclusion_height_m`・`layer_visualization_exclusion_radius_m` を -1（無効）にした（項目 3 の表）。
  `use_lidar_motion_compensation: false`（項目 3）もユーザーに確認した。

### 5. 段階 2：テスト走行（Gazebo、slalom、案 A）

- 目的：走行中にメッシュが積み上がり、ロボットから離れた所も残ることを確かめる。GPU メモリを記録する。
- やったこと：
  - `drive`（localization_tools の `run_test.sh`）は Gazebo では**推定を自分で起動する**（推定が動いていると「localization processes are still running」で止まる）。
    起動の順（Gazebo → test → nvblox）を保つため：Gazebo を起動 → `test` の中で `drive gazebo slalom check/nvblox_slalom map_path:=/root/ros2_ws/map/SC10_4_0.05.pcd`
    （`docker exec -d`）→ 「start recording and localization」が出て 8 s 後に nvblox（`rviz:=true`）→ 走り出す（推定の起動から 25 s 後）。
  - 走行中、1 s ごとに `nvidia-smi --query-compute-apps` で nvblox_node の GPU メモリを取り、RViz の窓を `import -window` で撮った。
- 結果：
  - 走行：forward 1.10 s・1.01 m、slalom 12.47 s・7.52 m。録画は localization の `docker/data/bags/gazebo/check/nvblox_slalom`（42.9 s、75.3 MB）。
    走り終えると `drive` が推定を止める。
  - **メッシュは走行に沿って積み上がる**（下図。左から走る前・走行中・走行後 5 s。灰色がメッシュ、白は今の点群）。床と壁が 0.05 m のボクセルで埋まる。
  - **nvblox_node の GPU メモリ**：起動後 1302 MiB → 走行の開始 1366 MiB → 走行の終わり 1818 MiB（走行中 1 s ごとに 1366・1430・1462・1558・1590・1622・1654・1686・1786・1818 MiB）。
    GPU の全体 16303 MiB。
  - **nvblox_node のログ**：TF 待ち・入力の取りこぼしの警告は出なかった（起動時の「Lookup transform failed for frame base_footprint」が 1 回だけ。推定が TF を出す前）。
    「Last view not set for sensor type. Decaying all voxels」の INFO が 5 Hz で出続ける（約 300 s で 1509 回）。
  - **走行後、地図が消えた**：走行後 5 s の RViz にはメッシュがあったが、約 2 分後には RViz からも消え（下の 2 枚目）、`~/mesh` を新しく購読して
    地図全体を受け直しても頂点のあるブロックは 0。RViz は削除（空のブロック）を受け取るまでブロックを持ち続けるので、nvblox が地図を消したと考えられる。
    static_tsdf でも TSDF の減衰（`decay_tsdf_rate_hz` 5 Hz、`tsdf_decay_factor` 0.95、`tsdf_decayed_weight_threshold` 0.001 で
    ブロックを解放）がかかり、LiDAR では「最後の視野」（減衰から除く範囲）が設定されないので全部のボクセルが減衰する、と読める。
    重みの上限 5 から 0.001 までは 0.95 を 166 回（5 Hz で約 33 s）。見えなくなった所は数十秒で消える計算で、完了条件「離れた所も消えずに残る」を満たさない。
    （推定が止まると TF が無くなり点群を積めないので、走行後は全部が「見えない所」になる。）
  - `drive` のログに「sequence size exceeds remaining buffer」（Fast DDS がメッセージを読めないときの表示）が 2 回出た。これまでの drive のログには無い。
    Jazzy のノードが加わったためかもしれないが、原因は調べていない。走行と録画は正常に終わった。

![slalom で積み上がるメッシュ（走る前・走行中・走行後 5 s）](dev_log_images/stage2_slalom.png)

RViz の画面全体（走行後 5 s）と、約 2 分後（メッシュが消えた）：

![RViz の画面（走行後 5 s）](dev_log_images/stage2_rviz_window.png)
![RViz の画面（走行後 約 2 分）](dev_log_images/stage2_after_stop.png)

## 2026-11-18

### 6. 段階 2：減衰を止めて走り直し、メッシュを保存する（ユーザー指示）

- 目的：TSDF の減衰（項目 5）を止め、離れた所が走行後も残ることを確かめる。できたメッシュをファイルに保存する。
- やったこと：
  - `param/gazebo/params.yaml` の `decay_tsdf_rate_hz` を 5.0 → **0.0**（減衰しない）。`static_mapper.tsdf_decay_factor: 1.0` は nvblox_node が落ちるので使わない（項目 5）。
  - Gazebo を起動し直して車椅子を初期位置に戻し、項目 5 と同じ順で `drive gazebo slalom check/nvblox_slalom_nodecay map_path:=/root/ros2_ws/map/SC10_4_0.05.pcd`。
  - 走行後に nvblox_node のサービス `~/save_ply`（`nvblox_msgs/srv/FilePath`）でメッシュを PLY（ascii）に保存した：
    `ros2 service call /nvblox_node/save_ply nvblox_msgs/srv/FilePath "{file_path: '/tmp/<名前>.ply'}"`。走行後 5 s と 2 分後に 1 回ずつ。
- 結果：
  - 走行：forward 1.09 s・1.00 m、slalom 12.47 s・7.52 m。録画は `check/nvblox_slalom_nodecay`（43.9 s、72.7 MiB）。
  - **減衰は止まった**：「Decaying all voxels」は 0 回。nvblox_node の WARN は起動時の 2 種（項目 2 と同じ、無害）だけで、TF 待ち・取りこぼしは無し。
  - **離れた所も残る**：保存したメッシュは走行後 5 s・2 分後とも **頂点 158,789・面 225,714**（数は同じ）。範囲は x 64.1〜84.1 m・y 2.4〜10.6 m・z 12.3〜15.7 m。
    到着位置 (72.0, 6.5) から最大 12.7 m、10 m より遠い頂点が 21.9 %。出発位置の後ろの壁（x ≈ 84、到着から約 12 m）も残っている（下の図）。
    RViz でも 2 分後にメッシュが残っている（下の帯の右端）。
  - **nvblox_node の GPU メモリ**：走り出す時点 1270 MiB → 最大 1498 MiB → 走行の終わり 1434 MiB。2 分待って `save_ply` を 2 回呼んだ後は 1882 MiB。
  - メッシュのファイル：`maps/nvblox_slalom_nodecay.ply`（14.9 MB。`.gitignore` の `*.ply` で git には入れない）。
    コンテナには `config/` しか割り当てていないので、`/tmp` に保存して `docker cp` でホストに移した。
  - 項目 5 の訂正：`~/mesh` を新しく購読しても、nvblox は更新されたブロックしか送らないので、地図があっても 0 ブロックになる（今回、メッシュが残っているのに 0 だった）。
    項目 5 で地図が消えた根拠は、RViz から消えたことと減衰のログの方になる。
  - `drive` のログの「sequence size exceeds remaining buffer」は今回も 2 回出た（原因は調べていない）。

![保存したメッシュを上から見た図（色は高さ。▲出発、■到着）](dev_log_images/stage2_nodecay_mesh_top.png)

![RViz（左から走る前・走行中・走行後 5 s・走行後 2 分。視点は途中で動かしている）](dev_log_images/stage2_nodecay_rviz.png)

### 7. ボクセルの表示と計算時間の計測を試す（ユーザーの質問）

- 目的：RViz で地図をボクセルとして表示できるか、nvblox の計算時間を測れるかを確かめる。
- やったこと：
  - nvblox_node は TSDF のボクセルを `~/tsdf_layer`（`nvblox_msgs/VoxelBlockLayer`）と `~/tsdf_layer_marker`（Marker の CUBE_LIST、一辺 0.049 m）で配信している。
    RViz のプラグインには `nvblox_rviz_plugin/NvbloxVoxelBlockLayer` がある（`NvbloxMesh` と同じく、届いたブロックを積み上げて持つ）。
  - `nvblox.rviz` の写しに `NvbloxVoxelBlockLayer`（`/nvblox_node/tsdf_layer`、Reliable）を足し、メッシュの表示を切った設定を一時ファイルで作った（`config/` は変えていない）。
  - 計算時間は nvblox_node の `print_timings_to_console:=true`（`print_statistics_on_console_period_ms` ごとにログに出す）と、
    サービス `~/save_timings`（`nvblox_msgs/srv/FilePath`。起動からの集計をテキストに書く）で取れる。
  - Gazebo を起動し直して `drive gazebo slalom check/nvblox_slalom_voxel` を項目 6 と同じ順で走らせ、nvblox_node を上の 2 つを有効にして `ros2 run` で起動した。
    走行後に `~/save_timings` を呼んだ。
- 結果：
  - **ボクセルとして表示できる**（下図、走行後 5 s）。床と壁が立方体で積み上がる。
    層は更新されたブロックだけを送るので、走行の途中から購読するとそれまでの分は届かない（メッシュと同じ）。
  - **計算時間**（nvblox_node の起動から走行後まで約 42 s。LiDAR は 10 Hz で 391 回積み上げた。単位 ms、平均 ± 標準偏差［最大］）：

    | 処理 | 回数 | 時間 [ms] |
    |---|---|---|
    | 点群 1 回の処理（`ros/lidar`：変換・TSDF への積み上げ） | 416 | 1.14 ± 0.42［17.9］ |
    | 　うち TSDF への積み上げ（`tsdf/integrate`） | 391 | 0.83 ± 0.37［17.0］ |
    | ESDF の更新（`ros/esdf`、5 Hz） | 196 | 0.65 ± 0.29［4.5］ |
    | 層の配信（`ros/publish_layers`、10 Hz） | 373 | 1.21 ± 1.13［8.8］ |
    | 1 周期の処理全体（`ros/tick`） | 4216 | 0.31 ± 0.49［19.5］ |

    点群は 100 ms ごとに来るので、点群 1 回の処理（平均 1.1 ms）は十分間に合う。最大 17.9 ms は 1 回目（GPU のメモリの確保など）と思われる。
  - **メッシュの計算時間は出なかった**：メッシュの表示を切って購読者がいないと、nvblox はメッシュを作らない（集計に `mesh` の項目が無い）。
    メッシュの時間を測るにはメッシュも購読して走らせる必要がある。
  - 全体の集計は `NVBlox Timings` の表（処理ごとの回数・合計・平均・標準偏差・最小・最大）で出る。

![ボクセル（TSDF の層）の表示（走行後 5 s）](dev_log_images/stage2_tsdf_voxels.png)

### 8. ボクセルの表示と計算時間の出力を常に使う設定に加える（ユーザー指示）

- 目的：項目 7 で確かめたボクセルの表示と計算時間の出力を、`nvblox` の標準の起動で使えるようにする。
- やったこと：
  - `config/rviz/nvblox.rviz` に `NvbloxTsdfVoxels`（`nvblox_rviz_plugin/NvbloxVoxelBlockLayer`、`/nvblox_node/tsdf_layer`、Reliable）を足した。
    メッシュ（`NvbloxMesh`）と両方を有効にしている。どちらも更新されたブロックだけが届くので、表示を切ると購読が止まり、その間の分は入れ直しても出ない（コメントに書いた）。
    プラグインに透明度の項目は無い（項目は Cut Ceiling・Ceiling Height）。
  - `config/param/gazebo/params.yaml` の `print_timings_to_console` を false → **true**。`print_statistics_on_console_period_ms`（10000 ms）ごとに処理時間の表がログに出る。
    起動からの集計は `~/save_timings` でファイルにも書ける（コメントに書いた）。
- 結果：`nvblox`（launch）で起動し直し、`print_timings_to_console` が True、`~/tsdf_layer`・`~/mesh` の購読者が 1 ずつ（RViz）、
  ログに処理時間の表が出ることを確かめた。WARN は項目 2 と同じ 2 種だけ。RViz の 2 つの表示は正常に読み込まれた（推定を止めていて TF が無いので、走行での表示は確かめていない。
  ボクセルの表示は項目 7、メッシュは項目 6 で確かめた）。

## 2026-12-11

### 9. 実機の rosbag（YC3_6_outside_20261112_tf）から減衰なしでメッシュを作る（ユーザー指示）

- 目的：屋外の実機の bag から 3D モデル（メッシュ）を作る。ユーザーは別の ROS 2（domain 11）を動かしているので ROS_DOMAIN_ID=10、減衰なし。
- bag：`/velodyne_points`（frame velodyne、16 × 912 点、約 20 Hz、29,020 個、点ごとの time −0.049〜0.001 s）、`/tf`（map -> velodyne だけ）、`/current_pose`。長さ 24 分 23 秒。
- やったこと：
  - `config/param/yc_bag/params.yaml` を足した（gazebo の写し。`pose_frame` などのフレームを velodyne、`lidar_width` 912、`decay_tsdf_rate_hz` 0 のまま）。
  - 別のコンテナ `nvblox_bag`（同じイメージ、bag を /root/bag に読み取り専用、`maps/` を割り当て）で、domain 10・`fastdds_localhost.xml` のまま
    `ros2 launch ... env:=yc_bag rviz:=false`、RViz2 は別に起動、`ros2 bag play /root/bag --clock 100`（1 倍速）。
- 結果：
  - 1 回目：再生は最後まで終わったが、`~/save_ply` を呼ぶと nvblox_node が GPU のメモリ不足（`cudaMallocAsync ... out of memory`）で落ち、地図を失った。
    地図全体のメッシュを GPU で作り直すため。走行中の nvblox_node は約 9.5 GB 使っていた（GPU 16 GB）。
  - 2 回目：`~/mesh`（更新されたブロックだけ）を CPU 側でブロックごとに持って PLY（binary）に書く購読者（`mesh_recorder.py`）で保存した。
    **`maps/yc3_6_outside_20261112_nodecay.ply`：頂点 7,374,688・面 9,902,416（228 MiB）、x −55.0〜27.6 m・y −200.0〜57.9 m・z −3.5〜10.0 m**。
  - 点群の積み上げは 1 回目 15,926 回、2 回目 10,926 回（29,020 個のうち。RViz2 も動かしていた 2 回目の方が少ない）。
  - 壁のメッシュが水平な帯状に抜ける（ユーザーの指摘）：16 本のリング（仰角 −14.83°〜+14.81°）は nvblox の 16 行に 1 本ずつ入っていて、使われていない層は無い。
    nvblox の LiDAR の補間（`lidar_impl.h`）は、上下のリングの深度の差が 2 ボクセル（0.1 m）を超えると線形補間をやめ、ビームから 0.5 ボクセル以内のボクセルしか積まない。
    リングの間隔は 10 m で約 0.35 m あり、斜めに見た壁ではリングの当たった高さだけが残る。この 2 つのしきい値は ROS のパラメータに無い。
    改善の候補：`voxel_size` 0.1、`lidar_projective_integrator_max_integration_distance_m` を 5〜7 m、点群の取りこぼしを減らす（未検証）。
  - **voxel_size 0.1 で作り直し**（`config/param/yc_bag_vox01/params.yaml`、ほかは yc_bag と同じ。ユーザー指示）：
    `maps/yc3_6_outside_20261112_nodecay_vox0.1.ply`：頂点 2,068,141・面 2,873,080（65 MiB）、範囲はほぼ同じ。nvblox_node の GPU メモリは約 3.0 GB。
    点群の積み上げは 8,223 回（1 回の処理は平均 0.76 ms なので、処理の遅れではない理由で飛ばされている。原因は未調査）。
  - **点群の取りこぼしの原因は DDS**：点群 1 個 321 KB に対し、ホストの `net.core.rmem_max` は 212,992 B。`fastdds_localhost.xml` は 127.0.0.1 の UDP だけ（SHM なし）なので、
    BEST_EFFORT の購読（nvblox・RViz）では溢れた点群が捨てられる（ホストの UDP の receive buffer errors が 17 万件超）。
    bag の 300 s から 30 s 再生して数えると、UDP だけでは 595 個中 180 個、SHM を足した `src/fastdds_localhost_shm.xml` では 595 個全部が届いた。
  - **SHM で voxel_size 0.1 を作り直し**：点群の積み上げは 28,967 回（29,020 個のうち）、受信バッファのエラー 0。
    `maps/yc3_6_outside_20261112_nodecay_vox0.1_shm.ply`：頂点 2,161,941・面 3,054,845（69 MiB）。
  - **コンテナを 1 つにした**（ユーザー指示）：`nvblox_bag` を消し、`docker-compose.yml` の `nvblox` に `maps/`・`tools/`（`mesh_recorder.py`）・
    `src/fastdds_localhost_shm.xml`・`src/aliases.txt`・実験データ（`/root/data`、読み取り専用）の割り当てを足して作り直した（イメージはそのまま）。
    `aliases.txt` に `nvblox_bag_env`（domain 10・SHM）と `nvblox_mesh_rec <名前>` を足した。bag を 20 s 再生してメッシュが PLY に書けることを確かめた。

### 10. nvblox のボクセル（TSDF）の更新方法を図にする（ユーザーの質問）

- nvblox のソース（GitHub nvidia-isaac/nvblox の public、コミット 5bd2d73。入っている 4.6 と同じかは未確認）を読み、1 スキャンでの更新の手順・式・今回の設定値を図にした。
  要点：sdf = d − r（sdf < −τ は更新しない）、w = 1/r²（kInverseSquareWeight）、D ← clip((w·sdf + W·D)/(w + W), ±τ)、W ← min(W + w, 5)、τ = 4 ボクセル。

![nvblox の TSDF の更新](dev_log_images/nvblox_tsdf_update.png)

### 11. TSDF と log-odds（占有）の更新の違いを図にする（ユーザーの質問）

- 項目 10 と同じソースで、占有の更新（`projective_occupancy_integrator_impl.cuh`）を読んだ。L ← clip(L + Δ, logit(0.01), logit(0.99))、
  Δ は r ≦ d − 0.1 m で logit(0.3)、d ± 0.1 m で logit(0.7)、その奥で 0。距離による重みは無い。メッシュは TSDF の層からしか作らない（`mapper.cpp:158`）。ESDF は占有からも作る。
- 入っている nvblox_node を `mapping_type:=static_occupancy` で起動し、OccupancyVoxel の層ができ、確率の 3 つの値が読まれることを確かめた（bag は流していない）。
- static_occupancy で `decay_tsdf_rate_hz` が効くかは未確認。

![TSDF と log-odds の違い](dev_log_images/nvblox_tsdf_vs_logodds.png)

### 12. TSDF と log-odds のボクセル地図の違いと、通常の占有格子地図との比較（ユーザーの質問、理論のみ）

- 実験はせず、ソース（nvblox・nvblox_ros・OctoMap）と教科書の式（Probabilistic Robotics 9.2 節）で整理した。
  nvblox の log-odds は通常の占有格子地図と同じ加算の更新（事前 p 0.5、上下限 0.01〜0.99）で、逆センサモデルも「手前は空き・d ± 0.1 m は占有・奥は変えない」の同じ形。
  違いは、ボクセルを深度画像に投影して当てること（レイキャストではない）、返りの無い画素では更新しないこと、LiDAR の補間。

![TSDF と log-odds の理論の比較](dev_log_images/nvblox_tsdf_logodds_theory.png)

### 13. 実機の `lidar_width` を 912 → 900 にする（ユーザー指示）

- bag の点群 290 スキャンを深度画像（16 × 912）に入れて数えた：1 リング 912 点、方位の間隔 0.40°（中央値）、1 スキャンで約 362°。
  1 画素の幅 0.395° の方が狭く、1 スキャンあたり 2 点以上入る画素が平均 139（約 1 % の点を捨てる）、点の入らない画素が平均 1,690（多くは返りの無い点）。
- VLP-16 は 20 Hz（1200 rpm）で方位 0.4°、1 周 900 点なので、`yc_bag`・`yc_bag_vox01` の `lidar_width` を 900 にした。地図は作り直していない（効果は未確認）。

## 2026-12-14

### 14. ESDF の地面の扱い・ボクセル系の出力・`save_map`/`load_map` をソースで確かめる（ユーザーの質問）

- 読んだソース：`isaac_ros_nvblox` のタグ `v4.6-0`（Dockerfile の apt `release-4.6` に合わせた）と、そのサブモジュール `nvblox_core`（commit `24eee49`）。
  以下 `nvblox/…` は nvblox_core、`nvblox_ros/…` は isaac_ros_nvblox の中のパス。**コンテナに入っている deb の版とこのタグが同じかは確かめていない。**
  設定は `config/param/{gazebo,yc_bag,yc_bag_vox01}/params.yaml`（ESDF の設定は 3 つとも同じ）。実験はしていない（ソースを読んだだけ）。

#### 14.1 ESDF は地面をどう扱うか

- 結論：**地面を地面として見分ける処理は無い**。今の設定（`esdf_mode: 2d`、`experimental_use_ground_plane_estimation: false`）では、
  **`global_frame`（map）の $z$ が `esdf_slice_min_height`〜`esdf_slice_max_height`（0.0〜1.0 m）にある面だけを障害物に使う**。地面がこの範囲の下にあれば無視され、範囲に入れば障害物になる。
- 処理の流れ：
  - 地面の推定を使わないので平面は渡されず（`nvblox/src/mapper/multi_mapper.cpp:160-168`）、2D の ESDF は `updateEsdfSlice` に平面なしで入る（同 `:222-223`）。
  - 平面なしの断面は「$z$ 一定の帯」：`z_min = esdf_slice_min_height`、`z_max = esdf_slice_max_height`、出力の高さ `esdf_slice_height`（`nvblox/src/integrators/esdf_integrator.cu:347-353`）。
    帯の端は floor でボクセルの番号にする（`nvblox/include/nvblox/core/internal/impl/indexing_impl.h:105-115`）。$z_{min}=0$ なら $[0, v)$ のボクセル（$v$ はボクセルの大きさ）から入り、$z<0$ は入らない。
  - 各 $(x, y)$ の列で、帯の中の観測済み（重み $\ge$ `esdf_integrator_min_weight`）のボクセルの TSDF の最小値をとる（`esdf_integrator.cu:955-967`、最小は `:145`）。

    $$d_{\min}(x,y) = \min_{z_{min} \le z \le z_{max}} d(x,y,z)$$

  - $d_{\min} \le 0$ なら「内部」（`:445-446`、`:125`）、さらに $|d_{\min}| \le$ `esdf_integrator_max_site_distance_vox` × $v$ なら「表面（site）」（`:450-453`、`:129`）。
    ESDF はこの表面からの距離で、内部は負の距離になる（`nvblox/src/integrators/esdf_slicer.cu:62-67`）。
  - つまり**帯の中に 1 つでも $d \le 0$（面の裏側）のボクセルがある列は障害物**になる。地面は上から見ると、地面より上が $d>0$、地面の下が $d<0$。
    地面の高さを $h$ とすると、帯の一番下のボクセルが地面の下に入る（おおよそ $h > z_{min} + v/2$）ときに地面が障害物になる（ボクセルの中心で TSDF を持つと仮定した見積もり。中心で持つことは該当行を確認していない）。
- このリポジトリの設定に当てはめると（推論。動かしては確かめていない）：
  - **Gazebo**：床が map の $z \approx 12.3$ m（項目 3）なので、帯 0〜1 m には何も無く、**2D の ESDF は全部が未観測（未知）になるはず**。
  - **YC の bag**：メッシュの範囲が $z$ −3.5〜10 m（項目 9）で、地面の高さが場所で変わる。地面が map の 0〜1 m（vox0.05 では約 0.025 m 以上）にある所では、**地面が障害物になる**はず。
  - 使うには、帯を「地面より上・車体の高さまで」に合わせる（例：地面 $h$ に対し `esdf_slice_min_height` を $h + 0.1$ 程度）必要があるが、地面の高さが場所で変わると $z$ 一定の帯では合わない。
- 地面の推定（実験的）を有効にした場合：TSDF から平面を推定し（`multi_mapper.cpp:161-165`）、帯は「その平面から `slice_height_above_plane_m` 上を下端、厚さ `slice_height_thickness_m`」になる（`esdf_integrator.cu:380-388`、`nvblox/include/nvblox/integrators/internal/cuda/esdf_integrator_slicing.cuh:37-57`）。
  平面は 1 枚なので坂や段差には合わない。地面の候補の点を選ぶ高さ（`ground_points_candidates_min/max_z_m`、−0.1〜0.15 m）がどの座標系での値かは確かめていない。
- 3D モード（`esdf_mode: 3d`）では帯を使わず全ボクセルで ESDF を作る（`multi_mapper.cpp:219-220`）。地面も他の面と同じく表面として扱う（地面を除く処理はソースに見当たらない）。

#### 14.2 ボクセル系で具体的に何を出すか

- `mapping_type: static_tsdf` で作られるボクセル系の配信（`nvblox_ros/src/lib/layer_publishing.cpp:586-636`）：
  - `~/tsdf_layer`（`nvblox_msgs/VoxelBlockLayer`、RViz のプラグイン用）と `~/tsdf_layer_marker`（`Marker`）。
    **出すボクセルは $d \le 0$ かつ 重み $>$ `layer_visualization_min_tsdf_weight`（0.1）のもの**（`:177-180`）、つまり**面のすぐ裏側（物体の内側）のボクセル**。面の手前の自由空間は出ない。
    色は重み $w$ で $\mathrm{clamp}(w/5, 0, 1)$ を色に変えたもの（`:108-114`）。
  - `~/color_layer`・`~/color_layer_marker`：形は TSDF と同じ選び方で、色だけ色の層から取る（`:741-767`）。今は `use_color: false` なので色は積み上げられていない（何色で出るかは確かめていない）。
  - `~/mesh`（`nvblox_msgs/Mesh`）。
  - **占有（occupancy）の層は static_tsdf では出ない**。`~/dynamic_occupancy_layer`・`~/freespace_layer` は dynamic / people のモードだけ（`:615-635`）。
    （前に「TSDF・占有・色の層の可視化」と説明したのは、占有の部分が今の設定には当てはまらない。）
- 送り方：購読者がいる層だけを直列化し（`:638-672`）、**変わったブロックだけ**を帯域の上限（`layer_streamer_bandwidth_limit_mbps`、30 Mbps）の中で送る。消えたブロックは削除のメッセージで送る（`:425-428`）。
  だから途中から購読すると前の分は届かない（項目 7 と同じ）。
- ESDF の出力（2D モード。`nvblox_ros/src/lib/nvblox_node.cpp:781-878`）。ESDF の計算自体は購読者が無くても `update_esdf_rate_hz` で回るが、下の 3 つは購読者がいるときだけ作る（`:818-821`）：
  - `~/static_esdf_pointcloud`（`PointCloud2`）：断面の 1 マス = 1 点、$z$ は `esdf_slice_height`（1.0 m）、**intensity が距離 [m]**（内部は負）。未知のマスは点を出さない
    （`nvblox_ros/src/lib/conversions/esdf_slice_conversions.cu:54-67`）。
  - `~/static_map_slice`（`nvblox_msgs/DistanceMapSlice`）：**距離 [m] の 2D 配列**（`resolution`・`width`・`height`・`origin`・`unknown_value`・`data`）。未知は `distance_map_unknown_value_optimistic`（1000.0）。nav2 のコストマップ用。
    `output_pessimistic_distance_map: true` なので、未知を別の値にした `~/pessimistic_static_map_slice` も出る（`nvblox_node.cpp:799-805`）。
  - `~/static_occupancy_grid`（`nav_msgs/OccupancyGrid`）：距離 $< 0.01$ m を 100（占有）、未知を −1、それ以外を 0（`nvblox/src/integrators/esdf_slicer.cu:99-108`）。
    つまり**表面と内部だけが占有で、0〜100 の中間の値は無い**。
  - 今の RViz の設定（`config/rviz/nvblox.rviz`）は `tsdf_layer` と `mesh` だけを購読していて、ESDF の 3 つは出ていない。

#### 14.3 `save_map` / `load_map`（「マップ全体のシリアライズ保存と読み込み」）の中身

- `~/save_map`（`nvblox_msgs/srv/FilePath`）：パスに `.nvblx` が無ければ付け（`nvblox_node.cpp:1654-1657`）、**静的な地図（static_mapper）の層をまとめて 1 つのファイルに書く**（`:1659`、`nvblox/src/mapper/mapper.cpp:446-448`）。
  - ファイルは **SQLite のデータベース**（`nvblox/src/map_saving/serializer.cpp:29-32`）。層ごとに 2 つの表を作る（`:186-201`）：
    `<層>_metadata`（ボクセルの大きさなどの設定）と `<層>_data`（ブロックの番号 `index_x, index_y, index_z` と、そのブロックのボクセルをそのままバイト列にした `data`）。
  - 書ける層は TSDF・ESDF・色・占有・特徴・自由空間（`nvblox/include/nvblox/map_saving/internal/impl/common_types_impl.h:74-86`）のうち、地図が持っているもの。**メッシュは保存しない**（`mapper.cpp:483` のコメント「mesh layers can't be serialized yet」）。
  - 「シリアライズ」は、GPU のメモリにあるボクセルのブロック（構造体の配列）をバイト列にしてファイルに書くこと。**TSDF の距離と重みをそのまま残す**ので、後で続きから積み上げられる。
- `~/load_map`：`.nvblx` を読み、**今の地図を丸ごと置き換える**（足し合わせない）（`mapper.cpp:454-479`）。
  - TSDF の層が無いファイルは失敗。ボクセルの大きさはファイルの値に変わる（`:464-476`）。
  - 更新の記録を作り直す（`:481`）ので、次の ESDF・メッシュの更新は全ブロックをやり直す（`nvblox/src/map/blocks_to_update_tracker.cpp:97-105`）。メッシュはその場で TSDF から作り直す（`mapper.cpp:483-494`）。
  - 座標を変える処理は無いので、**保存したときと同じ `global_frame`（map）の座標で使う前提**（推論）。読み込んだ後に来た点群は、その地図に続けて積み上がる（推論）。
  - 対象は static_mapper だけ（dynamic_mapper は保存・読み込みしない）。
- 似たもの：
  - `~/save_ply`：見るための PLY。`.ply` を付ければメッシュだけ、付けなければフォルダに TSDF・ESDF のボクセル（点）とメッシュを書く（`nvblox_node.cpp:1600-1620`）。**PLY は `load_map` で読めない**。
  - `after_shutdown_map_save_path`：終了時に **2D の ESDF の断面を占有格子の PNG と YAML**（nav2 の map_server の形）で書く（`nvblox_node.cpp:135-173`）。3D の地図は残らない。今は空で使っていない。

#### 14.4 地面の推定（`experimental_use_ground_plane_estimation`）の手法（ユーザーの質問）

- 設定：`multi_mapper` の `experimental_use_ground_plane_estimation: true` で有効になる（既定 false。名前のとおり実験的な機能）。
  ROS のパラメータとして読むのは、この有効・無効と `ground_points_candidates_min/max_z_m`・`ransac_distance_threshold_m`・`num_ransac_iterations` の 5 つ（`nvblox_ros/src/lib/mapper_initialization.cpp:155-172`）。
  使われるのは `esdf_mode: 2d` のときだけ（`nvblox/src/mapper/multi_mapper.cpp:159-173, 222-223`）。
- 手法：**TSDF のゼロ交差（面）の点から、RANSAC（評価は MSAC）で平面を 1 枚当てはめる**（`nvblox/src/experimental/ground_plane/ground_plane_estimator.cpp:27-56`）。
  1. **上から見た面の点を取り出す**：TSDF の全ブロックで、縦に隣り合う 2 つのボクセル（どちらも重み $\ge 0.1$）が「上が $d>0$、下が $d\le0$」のとき、その間に面があるとみなし、線形補間で高さを求める
     （`tsdf_zero_crossings_extractor.cu:56-75`、重みの下限は `tsdf_zero_crossings_extractor.h:89`）。下のボクセルの位置を $z_b$、TSDF を $d_a$（上）・$d_b$（下）、ボクセルの大きさを $v$ とすると

     $$z = z_b + \frac{-d_b\, v}{d_a - d_b}$$

     「上が外・下が内」だけを取るので、上を向いた面（地面・机の上面など）の点だけが集まる。
  2. **高さで候補を絞る**：点の $z$ が `ground_points_candidates_min_z_m`〜`max_z_m`（既定 −0.1〜0.15 m）のものだけを残す（`ground_plane_estimator.cpp:39-41, 109-125`）。点は地図の座標（layer＝`global_frame`）なので、**この範囲は map の $z$**。
  3. **平面を当てはめる**（GPU、`ransac_plane_fitter.cu:38-143`）：`num_ransac_iterations`（既定 1000）回、ランダムに 3 点を選んで平面を作り、全候補点で次のコスト（MSAC、Torr 2000）を計算する。閾値 $t$ は `ransac_distance_threshold_m`（既定 0.2 m）、$e_i$ は点と平面の距離。

     $$C = \sum_i \min(e_i^2,\ t^2)$$

     コストが最小の平面をそのまま使う（`:130-143`）。最小二乗での当てはめ直しは無い。`ransac_type`（RANSAC と MSAC の切り替え）は CPU 版（`ransac_plane_fitter_cpu.cpp:62-65`）にだけあり、ここで使う GPU 版は MSAC だけ。
  4. **ESDF の帯に使う**：帯の下端を「平面から `slice_height_above_plane_m` 上」、厚さを `slice_height_thickness_m` にする（14.1）。平面がほぼ垂直（法線の $z$ 成分 $<10^{-4}$）なら $z=0$ の平面に置き換える（`esdf_integrator.cu:227-235`）。
- 性質（ソースからの推論）：ESDF を更新するたび（5 Hz）に TSDF の全ブロックから推定し直す。平面は地図全体で 1 枚なので、坂や段差のある屋外（YC の bag）には合わない。
  候補の高さの範囲が map の $z$ なので、Gazebo（床 $z \approx 12.3$ m）では既定の範囲に点が無く、推定は失敗する（失敗すると平面なしの $z$ 一定の帯に戻る：`multi_mapper.cpp:160-168`）。

## 2026-12-15

### 15. 2D の ESDF の計算の順序（ユーザーの質問、理論のみ）

- 結論：**3D の TSDF を先に 2D に潰し、その 2D の面の上だけで ESDF を計算する**。3D の ESDF を作ってから切り出すのではない。
  ソースは項目 14 と同じ（isaac_ros_nvblox `v4.6-0`、nvblox_core `24eee49`）。実験はしていない。
- 流れ（`esdf_mode: 2d`。`nvblox/src/mapper/multi_mapper.cpp:222-223` → `nvblox/src/mapper/mapper.cpp` の `updateEsdfSlice` → `integrateSlice`）：
  1. **潰す（3D → 2D）**：`integrateSliceTemplate` は先に `markSitesInSlice` を呼ぶ（`nvblox/src/integrators/esdf_integrator.cu:325-327`）。
     更新されたブロックの $z$ 番号を出力の高さ（`esdf_slice_height`）のものに置き換えて 1 列に 1 つにし、ESDF のブロックはその高さにだけ確保する（`:1052-1089`）。
     各 $(x,y)$ の列で帯 $[z_{min}, z_{max}]$ の観測済みの TSDF の最小値をとる（`:955-967`、14.1 の式）。

     $$d_{\min}(x,y) = \min_{z_{min} \le z \le z_{max}} d(x,y,z)$$

     この $d_{\min}$ から「内部・表面（site）・観測済み」を決め、**出力の高さの 1 層のボクセルにだけ**書く（`:977-993`）。
  2. **2D の ESDF を計算する**：次に `computeEsdf`（`:328-340`、本体 `:1558-1590`）。3D と同じ関数で、
     ブロックの中で $x \to y \to z$ の順に前後 2 方向へ掃引し（`:1483-1520`、`:621-679`）、隣のブロックへ伝える（`:1416-1470`）ことを、更新が無くなるまで繰り返す。
     各ボクセルは一番近い site への向き $\mathbf{p}$（ボクセル単位の整数ベクトル）とその長さの 2 乗を持ち、距離は

     $$D = v \sqrt{\lVert \mathbf{p} \rVert^2}$$

     （$v$ はボクセルの大きさ。`nvblox/src/integrators/esdf_slicer.cu:64`）。上限は `esdf_integrator_max_distance_m`（2.0 m）。
- 同じ関数なのに 2D になる理由：
  - ESDF のボクセルは最初は未観測（`observed = false`、`nvblox/include/nvblox/map/voxels.h:57-61`）。1. で観測済みになるのは出力の高さの 1 層だけ。
  - $z$ 方向の掃引は未観測のボクセルを飛ばし（`esdf_integrator.cu:647-649`）、隣への伝搬も未観測には書かない（`:695-699`）。
    上下のブロックは確保されていないので、ブロックをまたぐ伝搬も起きない（`:1245-1246`）。
  - だから site も伝搬も 1 層の中だけになり、$\mathbf{p}$ の $z$ 成分は 0 のまま、$D = v\sqrt{p_x^2 + p_y^2}$ という **$(x,y)$ 面の中の距離**になる（推論）。
- 3D の ESDF（`esdf_mode: 3d`）は別の経路で、全ブロックの TSDF から 3D の site を作り、同じ `computeEsdf` で 3D に伝える（`mapper.cpp` の `updateEsdf`、`multi_mapper.cpp:219-220`）。
  2D と 3D は同時には作れない（`mapper.cpp:218-219, 244-245` の CHECK）。ROS の断面の出力（`~/static_map_slice` など）は 2D のときだけ（`nvblox_ros/src/lib/nvblox_node.cpp:781`）。
- 注意：
  - 帯の中のどの高さに物体があっても、出力の高さ（1.0 m）の面での障害物として扱われる。高さの情報は潰した時点で消える。
  - 掃引と隣への伝搬は「近い site の向き」を受け渡すやり方で、厳密なユークリッド距離変換と常に一致するかは確かめていない。

### 16. 2D の ESDF は連続か・指定した位置の ESDF を出せるか（ユーザーの質問、理論のみ）

ソースは項目 14 と同じ。実験はしていない。

#### 16.1 ESDF が連続になる保証はあるか

- 結論：**連続になる保証は無い**。ESDF は格子の上の離散的な値で、さらに次の理由で値が飛ぶ。
  1. **値はボクセルごと**：各ボクセルは一番近い site への整数のベクトル $\mathbf{p}$ だけを持ち（`nvblox/include/nvblox/map/voxels.h:63-66`）、距離は

     $$D = \pm\, v \sqrt{p_x^2 + p_y^2}, \quad p_x, p_y \in \mathbb{Z}$$

     （`nvblox/src/integrators/esdf_slicer.cu:62-67`）。取りうる値も $v\sqrt{n}$（$n$ は 2 つの平方の和）にとびとびになる。ボクセルの間の値は定義されていない。
  2. **上限で平らになる**：`esdf_integrator_max_distance_m`（2.0 m）より遠い所は伝搬しない（`esdf_integrator.cu:1567-1570`、`:695-699`）。上限の外は一定の値になる。
  3. **未知の所は特別な値**：断面の未知は 1000.0（悲観的な方は別の値）で、観測済みとの境で値が飛ぶ（`nvblox_ros/src/lib/conversions/esdf_slice_conversions.cu:54-58`）。
  4. **伝搬は近似のやり方**：ブロックの中を軸ごとに掃引し、隣のブロックへ「近い site の向き」を渡す（`esdf_integrator.cu:621-679, 1416-1470`）。
     正確なユークリッド距離の変換なら隣り合うボクセルで $|D(a) - D(b)| \le \lVert a - b \rVert$（1-リプシッツ）が成り立つ。しかし、このやり方でいつも正確な最近の site が求まるという保証は、ソースにもコメントにも見当たらない。
  5. **高さ方向はもともと無い**：帯の中を最小値で潰すので（項目 15）、高さについての連続性は考えていない。
- 連続な値が要るときは、使う側で補間する。nvblox のライブラリには ESDF の 3 線形補間（8 つのボクセルの値から、`nvblox/src/interpolation/interpolation_3d.cpp:39-53, 73-96`）がある。
  しかし nvblox_ros からは使われていない。また 8 つのボクセルがすべて観測済みでないと失敗する（`nvblox/include/nvblox/interpolation/internal/impl/interpolation_3d_impl.h:105-117`）。
  2D の ESDF は観測済みのボクセルが 1 層しか無いので、この 3D の補間はいつも失敗するはず（推論）。補間しても値は連続（$C^0$）になるだけで、勾配はボクセルの境で飛ぶ。

#### 16.2 指定した位置の ESDF を出せるか

「計算する層の高さを指定できるか」と「任意の点で値を問い合わせられるか」の 2 つの読み方で答える。

- **層の高さ**：指定できる。`esdf_slice_height`（既定 1.0 m）が、2D の ESDF を書く高さと、出力の点群の $z$ を決める（`esdf_integrator.cu:1052-1058`、`nvblox_ros/src/lib/conversions/esdf_slice_conversions.cu:64`）。
  障害物として使う高さの範囲は別のパラメータで、`esdf_slice_min_height`〜`max_height` で決まる（14.1）。
  - 層は 1 枚だけで、複数の高さは作れない。
  - パラメータは起動時に読む（`nvblox_ros/src/lib/mapper_initialization.cpp:279`）。実行中に変える仕組み（パラメータの変更のコールバック）は nvblox_ros の中に見当たらない。
- **任意の点での問い合わせ**：
  - ROS のサービス `~/get_esdf_and_gradient`（`nvblox_msgs/srv/EsdfAndGradients`）がある。これは**指定した直方体（AABB）の中の ESDF を、ボクセルの格子の符号付き距離 [m] の 3D 配列で返す**もので（`nvblox_ros/src/lib/conversions/esdf_and_gradients_conversions.cu:31-47, 53-123`）、点を指定する形ではない。
    名前に gradient とあるが、返すのは距離だけで、勾配はこの変換の中では計算していない。`frame_id` が `global_frame` と違うと失敗する（`nvblox_node.cpp:1798-1806`）。
  - **このサービスは 3D モード専用**で、`esdf_mode: 2d` で呼ぶと FATAL のログを出して**ノードが終了する**（`exit(1)`、`nvblox_node.cpp:1782-1789`）。今の設定（2d）では使えない。
  - 2D モードで値を知るには、`~/static_map_slice`（距離 [m] の 2D 配列、`origin` と `resolution` 付き）を受け取り、使う側で点の位置からマスを引くしかない。マスの番号は

    $$i = \left\lfloor \frac{x - x_0}{r} \right\rfloor, \quad j = \left\lfloor \frac{y - y_0}{r} \right\rfloor$$

    （$x_0, y_0$ は `origin`、$r$ は `resolution`）。メッセージの並び（行と列のどちらが $x$ か）は確かめていない。

### 17. 観測済みの内側でもリプシッツ性は崩れるか（ユーザーの質問、理論のみ）

- 結論：**崩れることがある**。未知との境や 2.0 m の上限とは別に、次の 2 つの仕組みで崩れる（どちらもソースを追った推論。動かしてはいない）。
  1. 掃引で site を取りこぼし、距離を**大きめに**出す（A）。
  2. 2D に潰したとき「内部だが表面（site）でない」列ができ、そこで**符号が飛ぶ**（B）。
- 記号：$D_e$ は正確な距離（一番近い site までのユークリッド距離）、$D_c$ は nvblox の値、単位はボクセル。正確な距離では隣り合うセルで $|D_e(a)-D_e(b)| \le 1$ が成り立つ。

#### 17.1 (A) 掃引での取りこぼし

- 仕組み：`sweepSingleBand`（`nvblox/src/integrators/esdf_integrator.cu:621-679`）は 1 本の線を前後に進みながら **site を 1 つだけ**（`last_site`）持ち運ぶ。
  各セルでは「持ち運んできた site」と「そのセルが前から持つ site」を比べて近い方を残し（`:663-675`）、負けた方は捨てる。
  ブロック（$8\times8\times8$、`nvblox/include/nvblox/map/blox.h:36`）の中は $x \to y \to z$ を 1 回ずつ掃引するだけ（`:1510-1520`）。このため「今は負けたが、先へ進むと近くなる site」が失われる。
- 例（1 つのブロックの中、座標はブロック内の番号 $(x, y)$。site は $S_1=(0,0)$ と $S_2=(4,3)$ だけ）：
  - $x$ の掃引の後：行 3 の $(0,3)$ は同じ行の $S_2$ から $4^2=16$、$(1,3)$ は $3^2=9$。それ以外の行には site が無い。
  - 列 $x=0$ の $y$ の掃引：$y=0$ で $S_1$ を持ち、$y=3$ で $S_1$ の $3^2=9$ と自分の $S_2$ の $16$ を比べて $S_1$ を残す。この時点で $S_2$ は失われる。以後 $y=7$ まで $S_1$ を運ぶ。

    $$D_c(0,7) = 7, \qquad D_e(0,7) = \sqrt{4^2 + 4^2} \approx 5.66$$

  - 列 $x=1$ では $y=3$ で自分の $S_2$（9）が $S_1$（$1+9=10$）に勝つので、$S_2$ を運ぶ。$D_c(1,7) = \sqrt{3^2+4^2} = 5 = D_e(1,7)$。
  - 隣り合う $(0,7)$ と $(1,7)$ の差：$|D_c(0,7) - D_c(1,7)| = 2 > 1$。**リプシッツ性が崩れる**（正確な値では $0.66$）。
- 一般の形：列の上で site $S_1$ を真下 $k_0$ に持ち、同じ列から横に $d_x$、上に $k$ の所の site $S_2$ がある場合（上の例を一般にしたもの）。
  - $S_2$ の行で $S_1$ が残る条件は $k^2 < d_x^2$（`:668` は「厳密に大きいときだけ置き換える」）。
  - 高さ $y$ で $S_2$ の方が近くなる条件は $y^2 > d_x^2 + (y-k)^2$、つまり $y > \dfrac{d_x^2 + k^2}{2k}$。
  - そのときの誤差は

    $$e = D_c - D_e = y - \sqrt{d_x^2 + (y-k)^2}$$

    $y \to \infty$ で $e \to k$ に近づく。1 ブロックの中（座標 0〜7）でこの形の誤差の最大は、上の例の $e \approx 1.34$ ボクセル（$v=0.05$ m で約 0.067 m）。
- 誤差の性質：
  - $D_c$ はいつも実在する site までの距離なので（向き $\mathbf{p}$ は site から渡されたもの）、$D_c \ge D_e$（**大きめにしかずれない**）。
  - したがって隣り合うセルでは

    $$|D_c(a) - D_c(b)| \le 1 + \max\bigl(e(a),\, e(b)\bigr)$$

    リプシッツ性の崩れの大きさは、その点の誤差 $e$ を超えない。
- 後で直ることもある：`computeEsdf` は、隣のブロックへ値を渡し、値が変わったブロックを掃引し直すことを、変化が無くなるまで繰り返す（`:1574-1588`、変わったブロックの記録は `:1262-1274`）。
  - 上の例で真上のブロックがあれば、そのブロックの $x$ の掃引で $(0,8)$ が $S_2$（$4^2+5^2=41$）を得る。その値が $(0,7)$ に返り（$4^2+4^2=32$ で $49$ より小さい、`:695-711`）、このブロックが掃引し直されて誤差は消える（手で追った例の推論）。
  - 誤差が残るのは、隣のブロックが無い所（ESDF のブロックは TSDF のブロックがある列にだけ作る、`:1052-1089`）や、隣から改善が返ってこない場合。どの形が最終的に残るかの一般の上限は、導けていない。

#### 17.2 (B) 内部だが site でない列での符号の飛び

- 仕組み：2D では列の最小値 $d_{\min}$ で判定する。
  - 内部：$d_{\min} \le 0$（`esdf_integrator.cu:445-446`）。
  - site：内部かつ $|d_{\min}| \le$ `esdf_integrator_max_site_distance_vox`$\times v$（今は $1 \times 0.05$ m、`:450-453`）。
  - 距離の伝搬は内部・外部を区別せず（`:645-675`）、内部の値は最後に負にする（`nvblox/src/integrators/esdf_slicer.cu:65-66`）。
- 条件：隣り合う列 $a, b$ で

  $$d_{\min}(a) > 0, \qquad d_{\min}(b) < -v$$

  （$b$ は内部だが site でない）。間に site が無いと、$a$ と $b$ の一番近い site はほぼ同じ所になり、$|D| \approx R$（その site までの距離）で

  $$D_c(a) \approx +R, \quad D_c(b) \approx -R, \quad |D_c(a) - D_c(b)| \approx 2R$$

  $R$ は最大で上限の 2.0 m なので、**隣り合うセルで最大約 4 m 飛ぶ**。近くに site が無ければ、$b$ は上限のまま $-2.0$ m になる（初期値は上限、`:190-194`）。
- 起きやすい所（推論）：帯（0〜1 m）の中に地面などの面があると、その列は面の下の観測済みのボクセル（TSDF は打ち切り $-0.2$ m まで）を含むので、$d_{\min}$ は $-v$ より小さくなり「内部だが site でない」になる。
  - 地面がなだらかなら、高さが帯の下端をまたぐ所に $d_{\min} \in [-v, 0]$ の列（site）ができて符号は滑らかにつながる。
  - 段差のように 1 セルで $d_{\min}$ が $+$ から $-v$ 未満へ跳ぶ所では、site が無く符号が飛ぶ。
  - `add_negative_truncation_band_sites`（今は false、`unobserved_esdf_policy: kFree` が必要、`:313-317`）は、打ち切りの端の近くのボクセルも site にする設定で、この種の取りこぼしを減らすためのものと思われる（効果は確かめていない）。

### 18. 勾配を使う制御器（MPC など）で ESDF を使うには（ユーザーの質問、理論のみ）

- 前提（項目 16・17）：nvblox の 2D の ESDF は格子の上の値で、次の問題がある。
  - ボクセルの間の値が無い（勾配はそのままでは取れない）。
  - 掃引の取りこぼしで、距離が最大約 1.3 ボクセル大きめに出ることがある（17.1）。
  - 内部だが site でない列の所で符号が飛ぶ（17.2）。
  - 2.0 m の上限と、未知の値（楽観 1000.0／悲観 −1000.0、`nvblox_ros/include/nvblox_ros/node_params.hpp:105, 109`）。
  - 正確な距離でも、2 つの障害物から等距離の所（ボロノイ境界）では勾配が飛ぶ（距離の場そのものの性質）。
- 2D の距離の配列の並び（16.2 で未確認としたもの）：`~/static_map_slice` の `data` は行優先で、列の番号 $i$ が $x$、行の番号 $j$ が $y$。$k = j \cdot \text{width} + i$ のセルの中心は

  $$(x, y) = \bigl(x_0 + (i + \tfrac12) r,\ y_0 + (j + \tfrac12) r\bigr)$$

  （`nvblox/src/integrators/esdf_slicer.cu:30-41, 185-188`、`nvblox/include/nvblox/sensors/image.h:41`、`nvblox_ros/src/lib/conversions/esdf_slice_conversions.cu:87-105`）。

#### 18.1 方法の比較

| 方法 | 17.1 の取りこぼし | 17.2 の符号の飛び | 勾配の滑らかさ | 手間・負荷 |
|---|---|---|---|---|
| ① `static_map_slice` をそのまま双線形補間 | 残る | 残る | $C^0$（セルの境で勾配が飛ぶ） | 小 |
| ② ① をガウスなどで平滑化してから補間 | 小さくなるが残る | 鈍るが残る（最大 4 m の段差は消えない） | 平滑化の幅しだい | 小 |
| ③ 3D モード＋`~/get_esdf_and_gradient` | 残る（同じ `computeEsdf`） | 3D では帯で潰さないので起きにくい（推論） | 自分で補間が要る（勾配は返らない、16.2） | 大（3D の格子を毎回送る） |
| ④ **占有だけを nvblox から取り、自分で正確な符号付き EDT を計算し、滑らかに補間** | **消える** | **消える** | 補間しだいで $C^1$/$C^2$ | 中（2D なら軽い） |

- ③ の注意：2D と 3D は同時に使えない（`nvblox/src/mapper/mapper.cpp:218-219, 244-245`）。2D の出力（`static_map_slice` など）が出なくなる（`nvblox_ros/src/lib/nvblox_node.cpp:781`）。
  サービスは毎回、直方体の中の 3D の配列を返す（`esdf_and_gradients_conversions.cu:53-123`）。

#### 18.2 勧める方法：④（自分で EDT を計算し直す）

- 理由：17.1・17.2 の問題は**距離の大きさ**の誤りで、**内部か外部か（符号）は正しい**。
  符号は列の $d_{\min} \le 0$ だけで決まり、掃引とは関係しない（`esdf_integrator.cu:445-446`、`esdf_slicer.cu:65-66`）。
  そこで nvblox からは「障害物か・空きか・未知か」だけを取り、距離は自分で正確に計算し直せば両方の問題が消える。
- 手順：
  1. **占有を取る**：`~/static_map_slice` の各セルの $D$ について（$u$ は `unknown_value`）
     - $|D - u| < 0.01$ なら未知（`esdf_slice_conversions.cu:56` と同じ判定）。
     - $D \le 0$ なら障害物（site と内部）。
     - それ以外は空き。

     （`~/static_occupancy_grid` は距離 $< 0.01$ m を 100 にするので、ほぼ同じものが取れる。`esdf_slicer.cu:99-108`）
  2. **未知の扱いを決める**：MPC で安全側にするなら未知を障害物とみなす（悲観）。
     見えていない所へ進ませたくないならこれがよい。走れる範囲が狭くなりすぎる場合は、ロボットの近くだけ未知を空きとみなすなどの折衷にする。
  3. **符号付きの正確な EDT**：障害物の集合を $O$、空きの集合を $F$ とし、それぞれへの正確な距離変換を $\mathrm{EDT}_O$、$\mathrm{EDT}_F$ とする。

     $$\phi(\mathbf{x}) = \mathrm{EDT}_O(\mathbf{x}) - \mathrm{EDT}_F(\mathbf{x})$$

     空きでは正、障害物では負になり、境の両側で $\pm\tfrac12$ セル程度の値になる（境に半セルずれがあることに注意）。
     正確な EDT は分離可能な $O(N)$ の方法（Felzenszwalb–Huttenlocher など）で求まり、$1$-リプシッツ（$|\phi(a) - \phi(b)| \le \lVert a - b\rVert$）が保証される。
     2D で 1 辺 $n$ セルなら計算量は $O(n^2)$ で、5 Hz（`update_esdf_rate_hz`）の更新なら負荷は小さい（見積もり）。
  4. **滑らかに補間する**：MPC は $\nabla \phi$ を使うので、双線形（$C^0$、勾配がセルの境で飛ぶ）ではなく、**双 3 次（$C^1$）や 3 次 B スプライン（$C^2$）**で補間し、勾配は補間式を微分して解析的に求める。
     ボロノイ境界での勾配の飛びは距離の場そのものの性質なので、補間では消えない。必要なら弱い平滑化（幅は 1〜2 セル）を加える。平滑化すると障害物の近くの距離が少し変わるので、余裕（マージン）を少し大きめにとる。
  5. **コストの形**：上限や遠方の値に勾配を求めないよう、安全距離 $d_s$（$d_s <$ 2.0 m、ロボットの半径＋余裕）の内側だけ効く罰則にする。

     $$J_{\text{obs}} = \sum_t w \,\max\bigl(0,\ d_s - \phi(\mathbf{x}_t)\bigr)^2$$

     これは $\phi$ が $C^1$ なら $C^1$ になる。制約 $\phi(\mathbf{x}_t) \ge d_s$ として使う場合も同じ $\phi$ を使える。
     $\phi$ を自分で計算するので 2.0 m の上限は関係なくなるが、地図の範囲（`origin`〜`origin` $+$ 大きさ）の外は未知として扱う。
- 帯（`esdf_slice_min/max_height`）は ④ でも nvblox の設定のまま効く。14.1 のとおり map の $z$ で決まるので、地面が障害物にならないよう先に合わせる必要がある（Gazebo では床が $z \approx 12.3$ m）。
- ①〜③ を使うのは、試しに動かすだけのときや、MPC が勾配の飛びに強い（サンプリング型の MPPI など、勾配を使わない）ときに限るのがよい。
