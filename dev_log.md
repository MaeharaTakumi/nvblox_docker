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

### 14. 10 号館の通路 1 周の rosbag から TSDF と ESDF を作り、RViz で表示して保存する（ユーザー指示）

- bag：`実験データ/10号館通路1周/rosbag2_2026_12_01-14_50_53`（4 分 53 秒）。`/velodyne_points`（frame velodyne、16 × 912 点、321 KB、5,814 個、19.9 Hz）、
  `/tf`（map -> base_link）、`/tf_static`（base_link -> velodyne は z +1.2 m）。前の bag（項目 9）と違い base_link がある。
- やり方は項目 9 と同じ：`nvblox` コンテナ、domain 10・`fastdds_localhost_shm.xml`（`nvblox_bag_env`）、減衰なし、voxel_size 0.1。
- 設定 `config/param/bldg10_bag/params.yaml`（yc_bag_vox01 の写し）：フレームを base_link に、2D の ESDF の高さの帯を床に合わせた。
  - 2D の ESDF は map の z が `esdf_slice_min_height`〜`esdf_slice_max_height` の障害物だけを使う（高さは map の z そのもの。nvblox の `esdf_integrator_params.h`・`esdf_integrator_slicing_impl.cuh`、public 5bd2d73）。
  - この bag の床は map の z ≈ 12.24 m（メッシュの頂点の高さの山。最初の 60 s でも 1 周でも同じ）。既定の 0〜1 m では何も入らない。
    床 + 0.2〜1.0 m（12.44〜13.24 m）にし、断面を出す高さも 12.44 m にした。
- RViz：`nvblox.rviz` に ESDF の断面（`~/static_esdf_pointcloud`、色＝距離）と占有格子（`~/static_occupancy_grid`、既定は非表示）を足した。
  ESDF の層は購読者がいなくても更新されるが、断面の点群は購読者がいるときだけ作られる（isaac_ros_nvblox main の `nvblox_node.cpp` の `sliceAndPublishEsdf`）。
  この bag には base_footprint が無いので、launch は `rviz/<env>.rviz` があればそれを使うようにし、`rviz/bldg10_bag.rviz`（map に固定して全体を見る視点）を足した。
- 結果：
  - 点群は 5,814 個全部が nvblox_node に届いた（通信の取りこぼしは無い）。積み上げは 5,423 回で、届かなかったのではなく最初の約 19 s の 391 個を積んでいない（項目 15）。
  - **`maps/bldg10_loop_20261201_nodecay_vox0.1.nvblx`（135 MiB）**：`~/save_map` で保存（0.9 s、nvblox_node は落ちない、GPU は全体で約 3.2 GB）。
    中身（SQLite）：TSDF 20,085 ブロック、ESDF 3,946 ブロック。色・占有などは空（使っていない）。メッシュは入らない（nvblox が層として保存しない）。
  - **`maps/bldg10_loop_20261201_nodecay_vox0.1.ply`**（`mesh_recorder.py`）：頂点 795,602・範囲 x −0.9〜91.0 m・y 15.2〜47.8 m・z 11.0〜16.8 m。
  - 保存した .nvblx を新しく起動した nvblox_node に `~/load_map` で読み込み、bag の `/tf`・`/tf_static` だけを流して（地図は変わらない）
    RViz に TSDF・メッシュ・ESDF が出ることを確かめた。
- `~/save_map` は層をそのまま書くだけで、`~/save_ply` のようにメッシュを作り直さない（nvblox の `Mapper::saveLayerCake`）。
  `~/load_map` は読み込んだ後に地図全体のメッシュを作り直す（`Mapper::loadMap`）ので、大きな地図ではここで GPU のメモリが足りなくなるかもしれない（未確認）。
- `aliases.txt` に `nvblox_save_map <名前>`・`nvblox_load_map <名前>` を足した。

![10 号館通路 1 周の 2D ESDF](dev_log_images/bldg10_esdf_slice.png)

![保存した地図を読み込んだ RViz](dev_log_images/bldg10_rviz_loaded.png)

### 15. 保存の影響・計算時間・GPU・倍速再生を調べる（ユーザーの質問）

- **保存は計算を止める**：`~/save_map`・`~/load_map` の処理は、点群の積み上げと同じ `tick()` の中で先に実行される（isaac_ros_nvblox main の `nvblox_node.cpp` の
  `tick` → `processServiceRequestTaskQueue`）。保存中は積み上げが止まり、待てる点群は `maximum_input_queue_length` の 10 個（0.5 s）まで。
  - 確かめた：全体の地図（135 MiB）を読み込み、bag を再生しながら 3 回保存した。サービスの呼び出しは 1 回 0.85〜0.87 s（ros2 コマンドの起動を含む）、
    保存中の点群の取りこぼしは 0（届いた数と積んだ数の差は保存の前後で 391 のまま）。
- **最初の約 19 s の点群 391 個を積んでいない原因は bag の TF**：bag の最初の約 19 s は map -> base_link の TF が時刻より約 1.9 s 遅れて記録されている
  （19 s 以降は遅れ 0）。点群は TF が来るまで待ち行列で待つが、10 個（0.5 s）を超えると古い方から捨てられる（`nvblox_node_impl.hpp` の `pushOntoQueue`）。
  `print_queue_drops_to_console` で捨てた数を確かめた。`maximum_input_queue_length` を 50 程度にすれば積めるはず（未確認）。
- **計算時間**（1 倍速、RViz あり、`print_timings_to_console` の集計。全部 1 つのスレッド）：

  | 処理 | 回数 | 1 回の平均 |
  |---|---|---|
  | `ros/tick`（10 ms ごと。下の全部を含む） | 30,219 | 0.87 ms（最大 31 ms） |
  | 点群 1 個（`ros/lidar`。TSDF の積み上げは 0.32 ms） | 5,423 | 0.65 ms |
  | ESDF（`ros/esdf`、5 Hz） | 1,424 | 2.3 ms |
  | メッシュ（`mesh/gpu/integrate`、5 Hz） | 2,745 | 1.1 ms |
  | 表示用の配信（`ros/publish_layers`、10 Hz。RViz があるので重い） | 2,766 | 6.2 ms |

  bag 293 s の間に処理していたのは計 26.3 s（約 9 %）。点群が届いてから積み上げまでの遅れは平均 12〜14 ms。
- **GPU**（ホストの `nvidia-smi pmon`・`--query-compute-apps` を 1 s ごと。プロセスごとなので RViz と分けられる）：
  - nvblox_node の VRAM：地図作り中 980 → 1,788 MiB。保存した地図を `load_map` で読んだ nvblox_node は 8,382 MiB（1 回だけの値。地図全体のメッシュを作り直すため）。
  - nvblox_node の GPU の使用率（SM）：平均 2.6 %、95 % 点 8 %、最大 10 %。RViz は平均 3.1 %、最大 10 %、VRAM 最大 304 MiB。
- **倍速**：`ros2 bag play --rate 3` で 98 s で終わり、積み上げは 5,423 回で 1 倍速と同じ。nvblox_node の SM は平均 3.0 %、最大 18 %、VRAM は同じ 1,788 MiB。
  ESDF・メッシュ・配信の周期は bag の時刻（sim time）で数え、`tick` は実時間の 10 ms ごと。3 倍速ではメッシュの更新が 2,745 → 2,419 回に減った。

### 16. メッシュを作らない設定と、計算時間・RViz への配信・メモリの仕組み（ユーザー指示と質問）

- **メッシュを作らない**（ユーザー指示）：nvblox_node はメッシュ（`~/mesh`）の購読者がいるときだけメッシュを作る（isaac_ros_nvblox main の `layer_publishing.cpp`）。
  `rviz/bldg10_bag.rviz` の NvbloxMesh の表示を切った。45 s 再生して `mesh/gpu/integrate` が 0 回、`ros/publish_layers` は 1 回 6.2 ms → 0.43 ms。
  3 倍速で 1 周を作り直すと、nvblox_node の VRAM は 1,116 MiB（メッシュありは 1,788 MiB）。ただし `~/load_map` は読み込むと必ず地図全体のメッシュを作る（`Mapper::loadMap`）。
- **計算時間の測り方**：nvblox の `timing::Timer`（`timing.cpp`）が処理の前後で CPU の時計（`std::chrono::system_clock`）を読み、名前ごとに回数・合計・平均・最大を貯める。
  `print_timings_to_console: true` で `print_statistics_on_console_period_ms`（10 s）ごとに、起動からの累計をログに出す。タイマーは GPU を待たないので、
  GPU の処理はコードが GPU の終わりを待つところまでしか入らない。同じ区間は NVTX の範囲にもなっているので、コンテナの `nsys`（Nsight Systems）で GPU 側も測れる（未実施）。
- **RViz に送っているもの**：TSDF（`~/tsdf_layer`）とメッシュは、積み上げで変わったブロックだけを、まだ送っていない古いものから 1 回 30 Mbps ぶんまで送る
  （`layer_streamer.h` の `LayerStreamerOldestBlocks`、`layer_streamer_bandwidth_limit_mbps`）。ロボットからの距離・高さでの除外は切っている（−1）ので地図全体が対象。
  ESDF の断面（`~/static_esdf_pointcloud`）は毎回（5 Hz）地図全体の断面を送る。点群（`/velodyne_points`）は bag から RViz に直接届く。
- **メモリ**：nvblox_node は地図を `MemoryType::kDevice`（VRAM）で作る（`nvblox_node.cpp`）。更新しないボクセルも VRAM にある。ブロックの置き場（`BlockMemoryPool`）は
  足りなくなると 2 倍に広げ、使わなくなったブロックは捨てずに置き場に戻して使い回す（`block_memory_pool_impl.h`）。
  `load_map` 後の nvblox_node の VRAM は 8,382 MiB で、13 分後も同じだった（そのときの CPU のメモリ（RSS）は 659 MiB）。
- **3 倍速での取りこぼし**：届いた数と積んだ数の差は 1 倍速・3 倍速とも、bag の 20 s 以降は終わりまで 391 のまま（途中の 392 は待ち行列に 1 個あるとき）。最初の約 19 s 以外に積めなかった点群は無い。

![メッシュなしの RViz](dev_log_images/bldg10_rviz_nomesh.png)

### 17. 1 回ごとのフォルダに地図・計算時間・設定を保存する道具（ユーザー指示）

- `tools/nvblox_record.sh`（コンテナでは `nvblox_record <env> <bag> [倍速] [rviz]`）：`maps/runs/<年_月日_時分>/` を作り、bag を再生して地図を作り、次を保存する。
  `params.yaml`（使った設定の写し）、`run_info.txt`（env・bag・倍速・domain・再生の始まりと終わりの時刻）、`map.nvblx`（`~/save_map`）、
  `timings_summary.txt`（`~/save_timings`。処理ごとの回数・合計・平均・標準偏差・最小・最大）、`cpu_timings.csv`・`gpu_timings.csv`（処理 1 回ごと）、
  `nvblox.nsys-rep`（nsys の元の記録）、`nvblox.log`。`maps/` の下なので git の対象外。
- 計算時間は nvblox_node を `nsys profile -t cuda,nvtx` の下で動かして取る。nvblox の `timing::Timer` は NVTX の範囲（Start/End）も出す（`timing.cpp`）ので、
  `tools/nvblox_nsys_to_csv.py` が `nsys export --type sqlite` の `NVTX_EVENTS` から CPU 側、`nsys stats --report nvtx_gpu_proj_trace` から GPU 側
  （範囲の中の最初の GPU 処理の始まりから最後の終わりまで）を CSV にする。列は `name, wall_epoch_s, t_from_bag_start_s, duration_ms`。
- 10 号館の bag を 1 倍速で記録した（`maps/runs/2026_1214_0519`、地図 135 MiB・CSV 19 MB と 8 MB・nsys 37 MB）。
  `cpu_timings.csv` の回数と平均は `timings_summary.txt` と同じ（例：`ros/lidar` 5,423 回、0.718 ms）。
  nsys の下では点群 1 個の処理が 0.645 ms（項目 15）→ 0.718 ms と約 1 割遅い。積み上げた点群の数は同じ 5,423 個。

### 18. ボクセル 0.05 m の TSDF と Log-odds を比べる（ユーザー指示）

- 設定：`config/param/bldg10_bag_tsdf_vox005`（`mapping_type: static_tsdf`）と `bldg10_bag_occ_vox005`（`static_occupancy`）。違いは mapping_type だけで、
  どちらも voxel_size 0.05、減衰なし、メッシュなし、ESDF の帯は床 + 0.2〜1.0 m。`nvblox_record`（RViz なし、1 倍速）で記録した。
  `nvblox_record` に、最後の ESDF の断面を `esdf_slice.csv` に書く `tools/esdf_slice_recorder.py` を足した（両方とも同じ条件で購読している）。
- Log-odds の ESDF：mapping_type が占有のとき、ESDF は占有の層から作る（nvblox の `mapper.cpp`）。log-odds が logit(0.5) より大きいボクセル（確率 > 0.5）を障害物とみなす
  （`esdf_integrator.cu` の `OccupancySiteFunctor`、`esdf_integrator.h` の `occupied_threshold_log_odds_`）。占有の層は RViz に出す配信が無い（静的な占有は配信しない。`layer_publishing.cpp`）。
- 結果（`maps/runs/2026_1214_0541`＝TSDF、`2026_1214_0546`＝Log-odds）：

  | | TSDF | Log-odds |
  |---|---|---|
  | 積み上げた点群 | 5,423 | 5,423 |
  | 点群 1 個（`ros/lidar`、CPU 側の平均 / 95 % 点） | 1.14 / 1.37 ms | 1.15 / 1.40 ms |
  | 層への積み上げ（`tsdf/integrate`・`occupancy/integrate`） | 0.82 ms | 0.84 ms |
  | ESDF（`ros/esdf`、5 Hz） | 4.9 ms | 4.9 ms |
  | nvblox_node の VRAM（1 s ごとの最大） | 1,726 MiB | 1,466 MiB |
  | 地図（.nvblx） | 703 MiB（TSDF 118,905 ブロック） | 646 MiB（占有 118,904 ブロック） |
  | ESDF の障害物の点（距離 ≦ 0） | 100,656 | 103,036 |

  - 計算時間はほぼ同じ。どちらも最長の `ros/tick`（1.5〜1.6 s）は bag の後の `save_map`・`save_timings`（項目 15 のとおり tick の中で実行）。
  - ESDF の断面：両方にある 664,213 点で、距離の差（Log-odds − TSDF）は中央値 −0.05 m（1 ボクセル）、|差| ≦ 0.10 m が 75 %。
    障害物の点は、両方 72,649、TSDF だけ 14,719、Log-odds だけ 30,336。Log-odds には通路の中（x 46〜56 m・y ≈ 35 m）に TSDF に無い障害物がある。原因は未確認。
  - 参考：0.1 m の記録（項目 17。RViz あり・ESDF の購読なしで条件が違う）では点群 1 個 0.72 ms、ESDF 2.4 ms。

![TSDF と Log-odds の ESDF](dev_log_images/bldg10_tsdf_vs_logodds_vox005.png)

### 19. 高さ 12.5〜14 m のボクセルの列の最大値で 2D の格子地図を作る（ユーザー指示）

- `tools/layer_to_2d_grid.py <run> 12.5 14.0`（コンテナで実行。run のフォルダは root の持ち物のため）：保存した `map.nvblx` の TSDF か占有の層を直接読み、
  ボクセルの中心の z が 12.5〜14.0 m で観測済みのものを (x, y) の列ごとにまとめ、`grid2d_<層>_z12.5-14.csv`（列 x, y, value_max, value_min, n_observed）に書く。
  - .nvblx の中身：ブロック（8 × 8 × 8 ボクセル、0.05 m なら一辺 0.4 m）ごとに voxels[x][y][z] をそのまま書いたもの（nvblox の `block_serialization_impl.h`・`blox.h`）。
    TSDF は 1 ボクセル (distance, weight) の float 2 つで 4,096 B、占有は log_odds の float 1 つで 2,048 B（`voxels.h`。ファイルのブロックの大きさと一致）。
  - 観測済み：TSDF は weight > 0、占有は log-odds ≠ 0（確率 0.5 でない）。観測済みが無い列は出さない。
- 結果：TSDF（run 2026_1214_0541）874,865 マス、Log-odds（2026_1214_0546）869,362 マス。1 列の観測済みボクセルの数は中央値 21（1.5 m ÷ 0.05 m = 30 のうち）。
  値の範囲は TSDF ±0.20 m（打ち切り 4 ボクセル）、log-odds ±4.595（logit(0.01)〜logit(0.99)）で、どちらも nvblox の上下限と一致。
  - TSDF の最大は 95 % のマスで +0.20 m（列のどこかに何もない所があれば最大は打ち切りの値になる）ので、障害物は見えにくい。
    障害物を見るなら最小（≦ 0 が面の内側。14 % のマス）の方が向くので、CSV に value_min も入れた。Log-odds の最大 > 0（占有寄り）は 15 % のマス。

![2D の格子地図](dev_log_images/bldg10_grid2d_max_z12.5-14.png)

### 20. TSDF の最小・Log-odds の最大の 2D 格子地図を PNG にする（ユーザー指示）

- `tools/grid2d_to_png.py <grid2d_*.csv>`（ホストで実行。コンテナに matplotlib が無い）：TSDF は `value_min`、占有は `value_max` を使い、各 run のフォルダに
  `grid2d_tsdf_min_z12.5-14.png`・`grid2d_occupancy_max_z12.5-14.png`（1 画素 = 1 マス 0.05 m、2,022 × 658 画素、上が +y、未観測は灰色）、
  同じ名前の `.yaml`（左下の角の座標 (−5.50, 15.05) m・解像度・色の範囲）、`_figure.png`（座標軸と色の目盛り付き）を書いた。
- ホストの道具で書けるよう、`maps/runs` の持ち主をコンテナの root からホストのユーザー（1000）に変えた。

![TSDF の最小](dev_log_images/bldg10_grid2d_tsdf_min_z12.5-14.png)
![Log-odds の最大](dev_log_images/bldg10_grid2d_logodds_max_z12.5-14.png)

### 21. 図を run の png/ にまとめ、色の目盛りを図の高さに合わせ、計算時間の推移を図にする（ユーザー指示）

- `grid2d_to_png.py` は run のフォルダの `png/` に書くようにし、色の目盛り（カラーバー）を地図の高さに合わせた（`make_axes_locatable`）。前に run の直下に書いた PNG・yaml は消した。
- `tools/plot_timings.py <run>`（ホストで実行）：`cpu_timings.csv`・`gpu_timings.csv` から `png/timings.png` を作る。
  上から点群 1 個（`ros/lidar`）、層への積み上げ（`tsdf/integrate` か `occupancy/integrate`）、ESDF の更新（`ros/esdf`）。点が 1 回、線が 5 s ごとの中央値。
  縦軸の上限は CPU 側の 99.5 % 点の 1.5 倍で、超えた点の数を凡例に書く。3 つの run（0519・0541・0546）で作った。
- 図から読めること：最初の約 20 s は点群を積んでいない（項目 15 の TSDF の遅れ）。ESDF の更新は bag の約 128 s まで 2 → 8 ms と伸び、そこで約 5 ms に下がる（TSDF・Log-odds とも同じ。原因は未確認）。

![TSDF 0.05 m の計算時間の推移](dev_log_images/bldg10_timings_tsdf_vox005.png)
![Log-odds 0.05 m の計算時間の推移](dev_log_images/bldg10_timings_logodds_vox005.png)

### 22. 格子地図の軸ラベル、計算時間の区間（ユーザー指示・質問）

- `grid2d_to_png.py` の軸ラベルを `x(m)`・`y(m)` にして、0541・0546 の `png/` を作り直した。
- 区間（isaac_ros_nvblox の `nvblox_node.cpp`、nvblox の `projective_integrator_impl.cuh`・`esdf.cu`。名前は計測した CSV と一致）：
  - `ros/lidar`（`processLidarPointcloud` の先頭 〜 関数の終わり）：tick がキューから点群を 1 つ取り出してからの、TF の取得・PointCloud2 → GPU の変換・積み上げ・デバッグ出力。
    受け取り（`pointcloudCallback`、キューに入れるだけ、中央値 0.004 ms）からキューで待つ時間は入らない。
  - `tsdf/integrate`（`ProjectiveIntegrator::integrateFrameTemplate`。占有も同じ関数）：点群から作った距離画像を使い、見えるブロックを探す → ブロック確保 → GPU へ転送 → カーネルで更新し、`cuda_stream_->synchronize()` で終わりを待つまで。
    点群の受け取り・変換・距離画像の作成（`pointcloud/depth_image_from_pointcloud`）は入らない。
  - `ros/esdf`（`processEsdf`）：`ros/esdf/integrate`（ESDF の計算）＋ `ros/esdf/slice_output`（断面の切り出しと、購読者がいれば PointCloud2 を作って配信）。
- 0.05 m の 2 run で中央値を分けると、約 128 s の前後の差は配信側だった：`ros/static/esdf/output/pointcloud` 5.1 → 3.3 ms、ESDF の計算 `ros/esdf/integrate` は 1.6 ms のまま。下がる理由は未確認。

### 23. ESDF の断面を PNG にする、配信できるトピックと周期（ユーザー指示・質問）

- `tools/esdf_slice_to_png.py <run>`（ホストで実行）：`esdf_slice.csv`（最後に配信された断面、z = 12.44 m）から `png/esdf_<tsdf|occupancy>.png`・`.yaml`・`_figure.png` を作る。
  色は -0.5〜2 m の viridis（2 m は `esdf_integrator_max_distance_m`）。0541（TSDF）・0546（Log-odds）で作った。
  TSDF からの ESDF は 12 % のマスが負（障害物の内側）、Log-odds からの ESDF は負が無い（最小 0）。
- 配信できるトピック（`ros2 topic list` で 2 つの設定とも確認。違いは `tsdf_layer`・`tsdf_layer_marker` が static_occupancy に無いことだけ）と周期。
  どれも**購読者がいるときだけ**作って配信する（`get_subscription_count() > 0`）。tick は `tick_period_ms` = 10 ms で回り、各処理は下の周期が来た tick で走る。
  - 点群 1 個ごと（`integrate_lidar_rate_hz` 40 Hz が上限、bag は約 20 Hz）：`lidar_image`、`back_projected_depth/<frame>`（最初の点群で作られる。`back_projection_subsampling` = 1）。
  - `update_esdf_rate_hz` 5 Hz：`static_esdf_pointcloud`・`static_map_slice`・`static_occupancy_grid`、`pessimistic_static_esdf_pointcloud`・`pessimistic_static_map_slice`（`output_pessimistic_distance_map: true`）。
    `dynamic_occupancy_grid`・`combined_occupancy_grid` は宣言だけで、静的な地図では配信しない（動的・人の地図のときだけ）。
  - `publish_layer_rate_hz` 10 Hz：`mesh`、`tsdf_layer`・`tsdf_layer_marker`、`color_layer`・`color_layer_marker`（変わったブロックだけ、`layer_streamer_bandwidth_limit_mbps` 30 Mbps まで）。
  - `publish_debug_vis_rate_hz` 2 Hz：`esdf_slice_bounds`・`workspace_bounds`・`groundplane_estimator_ground_pointcloud`・`groundplane_estimator_estimated_plane`。
  - サービスを呼んだときだけ：`shapes_to_clear`（形の消去）、`esdf_service_pointcloud`（ESDF の問い合わせ）。
  - `update_mesh_rate_hz` は `nvblox_node.cpp` では使われていない（メッシュは層の配信のときに作る）。

### 24. 計算時間の図を点群 1 個・ESDF の更新で別の PNG にする（ユーザー指示）

- `plot_timings.py` が `png/timings.png`（3 段）に加えて `png/timings_lidar.png`・`png/timings_esdf.png` も書くようにし、0519・0541・0546 で作り直した。

### 25. ESDF の更新に時間がかかる理由（ユーザー質問）

- 0541（TSDF 0.05 m、RViz なし。購読は esdf_slice_recorder だけ）の `ros/esdf` の内訳（中央値）：ESDF の計算 `ros/esdf/integrate` 1.4〜1.6 ms、断面の点群の作成と配信 `ros/static/esdf/output/pointcloud` 2.7〜5.1 ms。
- 点群の配信が重いのは、毎回（5 Hz）**地図全体の断面**を PointCloud2 にするため（`esdf_slice_conversions.cu:111-166`：断面の画像の値のある画素をすべて点にし、GPU から CPU にコピー。`nvblox_node.cpp:836-846` で publish）。
  点の数は探索した広さとともに増え、20〜40 s の 9.6 万点から終わりの 67.8 万点（約 10.9 MB/回）になる（nsys の D2H コピーの量 ÷ 16 B）。それで時間が伸びる。
- nsys の CPU のサンプル（点群の配信の中、60〜128 s）：38 % が `copyDevicePointcloudToMsg` の `msg.data.resize`（`std::vector::_M_default_append`）の中のカーネル（ページフォールト）、残りがシリアライズ・publish・D2H コピー。130 s 以降はそのカーネルの分が 2 % に減る。
- 約 129.6 s で下がる理由：nvblox_node は TBB の malloc（`libtbbmalloc_proxy.so.2`、ldd で確認）を使う。TBB は 8 MiB 未満の大きな確保を 8 KB 刻み、8 MiB 以上を 1 MiB 刻みの箱でキャッシュする（oneTBB v2021.11 `large_objects.h:47-99,281-305`）。
  メッセージは毎回 2 万〜3 万 B 大きくなるので、8 MiB 未満では毎回別の箱になり、新しいメモリを確保してページフォールトが起きる。8 MiB を超えると同じ箱のメモリを使い回せる。下がったのはメッセージが 853 万 B（53.2 万点）になった時。
  - 確かめ：`tools/alloc_growth_test.cpp`（25 KB ずつ大きくなる vector を作って捨てる）。TBB では 8.45 MB を超えたところで 1 回 3.2 → 0.53 ms、ページフォールト 2,060 → 6 回に下がった。glibc の malloc では下がらない。
  - glibc の `MALLOC_MMAP_THRESHOLD_` を付けて走らせた run（2026_1214_0824）は 0541 と同じ形だった（TBB の malloc なので効かない）。

### 26. ESDF の求め方（ユーザー質問）

- 出典：nvblox の公開ソース（tree 5bd2d73）`nvblox/src/integrators/esdf_integrator.cu`（以下 e.cu）・`esdf_slicer.cu`。タイマーの名前は計測と一致するが、版が配布の 4.6.0 と完全に同じかは未確認。
- 2D（`esdf_mode: 2d`）：断面の各 (x, y) について、z が `esdf_slice_min_height`〜`max_height`（12.44〜13.24 m）の観測済みボクセルを 1 つにまとめる（e.cu:842-1006）。TSDF は距離の最小、占有は log-odds の最大。
- サイト（障害物）：TSDF は $d \le 0$ かつ $|d| \le$ `esdf_integrator_max_site_distance_vox`×ボクセル（0.05 m）、観測済みは $w \ge$ `esdf_integrator_min_weight`（e.cu:119-151）。占有は $L > \mathrm{logit}(0.5) = 0$（e.cu:153-187、`esdf_integrator.h:418`）で、内側はすべてサイト。
- 伝播（e.cu:1558-1589）：ブロック（8×8×8）の中で x・y・z の各軸に前後 2 回の掃引（e.cu:621-679）→ ブロックの面を越えて隣に渡す（e.cu:681-718）→ 変わったブロックだけでまた掃引、を変化が無くなるまで。値はボクセル単位の二乗距離と最寄りのサイトへの向き。上限 `esdf_integrator_max_distance_m` 2 m。
- 出力（esdf_slicer.cu:60-68）：$\text{距離} = s\sqrt{D}$（$s$ はボクセルの大きさ）、内側なら負。TSDF では内側でもサイトでない（$d < -0.05$ m）ボクセルが負になる。占有では内側はすべてサイト（0）なので負は出ない（項目 23 の 12 % と 0 %）。
- 未観測（`unobserved_esdf_policy: kIgnore`）は ESDF でも未観測のまま（e.cu:518-524）。

## 2026-12-17

### 27. 設定の yaml を分けて重ね、環境ごとの版と RViz の設定を 1 つにする（ユーザー指示）

- 目的：環境ごとの params.yaml（各 164 項目、6 つ）と RViz の設定（4 つ）をやめ、共通の yaml に場所・センサの差分を重ねる。
  比べると、6 つで違うのは 13 項目、全部で同じ 151 項目のうち 141 は nvblox の既定と同じだった。
- 構成（`config/nvblox/`）。ROS 2 の `--params-file` をこの順に渡し、後のファイルが前の値を上書きする。書いていない項目は nvblox の既定。
  - `mode.yaml`（mapping_type・voxel_size・esdf_mode・global_frame・map_clearing_radius_m・decay_tsdf_rate_hz）→ `rates.yaml`（周期 3）→ `mapper.yaml`（static_mapper の 4）
    → `publish.yaml`（表示の除外 2・print_timings_to_console）→ `sensor.yaml`（入力をすべて切る・use_lidar_motion_compensation）
    → `sensors/<センサ>.yaml`（vlp16_gazebo・vlp16・jt128_gazebo・realsense）→ `sites/<場所>.yaml`（gazebo・yc_bag・bldg10_bag）→ 引数（`-p`）。
  - `defaults_4.6.0.yaml`：全 163 項目と既定（参照用。読み込まない）。
  - 各ファイルの `nvblox_launch:` の節（センサのトピックの付け替え、場所のセンサ・RViz の視点・メッシュの表示）は `config/nvblox_config.py` だけが読む。
    その名前のノードは無いので、rcl は読み込んでも nvblox_node・rviz2 には付けない。
- `config/nvblox_config.py`：重ね方・付け替え・引数・RViz の設定を決める。`nvblox.launch.py` は import して、`tools/nvblox_record.sh` はコマンドとして使う（2 つの起動がずれない）。
  - 引数：`mapping_type:=`・`voxel_size:=`（nvblox_node に渡す。型を合わせ、voxel_size:=1 も 1.0 にする）、`sensors:=`・`view:=robot|map`・`mesh:=true|false`。
  - 2 つのセンサが同じトピック（例：camera_0）を付け替えるとエラーにする。
- RViz：`rviz/nvblox.rviz` だけにし、起動ごとに Fixed Frame（global_frame）・視点（robot：map_clearing_frame_id に付いて動く、map：場所の視点で固定）・
  メッシュの表示・TSDF のボクセルの表示（static_occupancy では tsdf_layer が無いので切る）を変えた写しを `/tmp/nvblox_rviz/<場所>.rviz`（記録では run の `nvblox.rviz`）に書いて使う。
- 起動：`nvblox <場所> [true|false] [引数 …]`（launch は `site:=<場所>`）、`nvblox_record <場所> <bag> [倍速] [rviz] [引数 …]`。
  記録の run には `params.yaml`（重ねた値。tools が mapping_type を読む）、`params_dump.yaml`（起動後の ros2 param dump。既定も入る）、`config/`（重ねた yaml の写し）、`nvblox.rviz` を残す。
- 古い環境との対応（HEAD の 6 つの params.yaml と、新しい構成で重ねた値＋既定を全 163 項目で比べた。違いは pose_frame だけで、use_topic_transforms: false なので効かない）：

  | 古い環境 | 新しい起動 |
  |---|---|
  | gazebo | `nvblox gazebo` |
  | yc_bag | `nvblox yc_bag` |
  | yc_bag_vox01 | `nvblox yc_bag true voxel_size:=0.1` |
  | bldg10_bag | `nvblox bldg10_bag true voxel_size:=0.1` |
  | bldg10_bag_tsdf_vox005 | `nvblox bldg10_bag` |
  | bldg10_bag_occ_vox005 | `nvblox bldg10_bag true mapping_type:=static_occupancy` |

- 確かめたこと（ホストの ROS 2 Jazzy）：
  - 同じ名前のノード（rclpy、渡された値をすべて宣言）に `ros-args` を渡すと、rcl が全 yaml を読み、重ねた値と一致した。`nvblox_launch:` の値はノードに入らない。付け替えも効く。
  - launch の `launch_nodes` が作るノードの設定、生成した RViz の設定（gazebo・bldg10_bag は古いものと同じ。yc_bag は視点の中心が base_footprint → velodyne。この bag に base_footprint は無い）。
  - `nvblox_record.sh` を ros2・nsys をスタブにして空回しし、引数・run のファイル・間違った場所名や引数のエラーを確かめた。
- コンテナで確かめたこと（`/root/nvblox` のまま。ros2_ws にはしない：ビルドするものが無く、ビルドしないコンテナは octomap・jt128 と同じ `/root/<名前>` にしている）：
  - `nvblox bldg10_bag false mapping_type:=static_occupancy voxel_size:=0.1`：`ros2 param get` で引数・センサ・場所の値が付いていること、点群を `/velodyne_points` から受けることを確かめた。
    出る WARN（`kInverseSquareWeight` などが not recognized）は前の run にも同じ 4 つが出ている（nvblox のもの）。
  - `nvblox_record bldg10_bag <10号館通路1周の bag> 1.0 false` → `maps/runs/2026_1217_1702`。同じ設定だった前の run（2026_1214_0541：bldg10_bag_tsdf_vox005）と比べた：
    - nvblox_node が起動時に書き出す設定 99 項目、`params_dump.yaml` と前の params.yaml の 163 項目：違い 0。
    - 受けた点群 5814・積分 5423・ESDF の更新 1425 回：同じ。1 回の時間（点群 1.135 ms、ESDF 4.73 ms）も前（1.140・4.90 ms）とほぼ同じ。
    - 最後の ESDF の断面：点の 92.2% が同じ距離、99% の点で差 0.107 m 以下。前の同じ設定の 2 回（0541 と 0824）どうしも 94.4%・0.100 m で、回すたびに出る違いと同じくらい。
  - `nvblox bldg10_bag`（RViz あり）：起動した直後の視点は Distance 95・Yaw 4.71・Pitch 1.2・Focal Point (45, 31, 12.4)、メッシュは切れ、ESDF の断面と TSDF のボクセルが出た。
- JT128 の上下の角度：nvblox の公開ソース `nvblox/include/nvblox/sensors/lidar.h` は「正の数で書く」、`internal/impl/lidar_impl.h` は負を渡しても符号を反転して使う。
  一番上 90.5° は 90° を超えるが、確かめの処理は無い（配布の 4.6 と同じかは未確認。試していない）。
- 未コミットの変更があった `config/param/bldg10_bag_tsdf_vox005`・`config/param/yc_bag_vox01` は消さずに残した（どう扱うかはユーザーが決める）。

### 28. 2D の占有格子地図の配信（ユーザー質問：占有や TSDF の壁のセルを 2D にして配信できるか）

- nvblox は `/nvblox_node/static_occupancy_grid`（nav_msgs/OccupancyGrid）として配信している（ESDF の更新ごと、5 Hz。購読者がいるときだけ。項目 23）。
  元は 2D の ESDF の断面で、TSDF・占有（log-odds）のどちらの地図からでも作られる（壁＝サイトの決め方は項目 26）。
- 値の決め方：動いている nvblox_node（`nvblox bldg10_bag`、TSDF 0.05 m）で `static_map_slice`（nvblox_msgs/DistanceMapSlice、セルごとの距離）と同時に受けて、セルごとに比べた。
  - 断面が不明（`unknown_value` 1000）→ **-1**、距離 ≤ 0 → **100**、距離 > 0 → **0**。4 つの格子（各 約 110 万セル）で外れるセルは 0。中間の値（0〜100 の間のコスト）は無い。
  - 格子は約 0.2 s 前（ESDF の更新 1 回前）の断面と一致した（同じ周の断面とは 256 セル違う）。
  - 格子の origin の z は 0（断面は z = 12.44）。RViz の Map 表示では z = 0 に出る（10 号館では床より 12 m 下）。
  - 距離のしきい値（≤ 0）を変える nvblox_node のパラメータは `node_params.hpp` に無い。
- bag を前より手前の時刻から流し直すと（Detected jump back in time）、その時刻を越えるまで `static_map_slice`・`static_occupancy_grid` が届かなかった（2 回）。流し直すときは nvblox を起動し直す。

## 2026-12-23

### 29. 走行 1 回の全体の地図を 3D ボクセルで持つ（ユーザー指示。ブランチ BIM-voxel3d）

- 目的：`map_saver.py` の保存地図（ロボットの周り約 20 m）を合成して、走行 1 回の全体の地図を 3D ボクセルのまま作る。形式は OpenVDB（`.vdb`）。2D のパッチ（`occupancy_patch.py`）はそのまま残す。
- 追加・変更したもの
  - `tools/voxel_vdb.py`：番号と座標の変換の決まりと `.vdb` の読み書き（変換はこのファイルだけに書く）。
  - `tools/voxel_merge.py <走行のフォルダ>`：`voxels/*.vdb`（無ければ `nvblx/*.nvblx`）を合成し、`voxel_map.vdb` と確認用の `voxel_map.ply`（占有のボクセルの中心、色 = 高さ）を書く。
  - `tools/voxel_compare.py <地図 A> <地図 B>`：占有・空き・未観測の混同行列、一致率、log-odds の差の分布。
  - `tools/map_saver.py`：保存ごとに `voxels/NNNN.vdb` も書く。`nvblx_occupancy_to_2d.py` の `convert()` が読んだ 3D の値も返すので、`.nvblx` を読み直さない（`map_saver.py:198`・`:207`）。
  - `Dockerfile` に `python3-openvdb`（Ubuntu 24.04 では 10.0.1、import 名は `pyopenvdb`）を追加。動いているコンテナには apt-get で入れた（新しく入ったのは 5 パッケージで、更新・削除は 0）。**イメージは作り直していない**。

**形式と座標**

- ブロックの番号を $\mathbf{b}$、ブロックの中の番号を $\mathbf{v}$（各軸 0〜7）、ボクセルの大きさを $s$ とすると、全体のボクセルの番号と中心の座標は

$$\mathbf{i} = 8\,\mathbf{b} + \mathbf{v}, \qquad \mathbf{x} = s\,(\mathbf{i} + 0.5)$$

- `.vdb` の transform は $s$ の拡大に $s/2$ の平行移動を足したもの（`voxel_vdb.py` の `make_transform`）。番号を `indexToWorld` に渡すと中心の座標になる。
- `.nvblx` のブロックの data は [x][y][z]（z が最速）の float32（`nvblx_occupancy_to_2d.py:73`）。
- グリッドは FloatGrid で background は 0。観測のあるボクセル（log-odds ≠ 0）だけが active。apt 版が扱えるのは FloatGrid・BoolGrid・Vec3SGrid だけ（`GridTypes` で確認）なので、`last_seq` も float で持つ。
  - `voxels/NNNN.vdb`：`log_odds`。メタデータは ros_time_s・robot・robot_xyz・robot_yaw・trigger・frame。
  - `voxel_map.vdb`：`log_odds` と `last_seq`。メタデータは frame・run・robot・saves（保存ごとの seq・ros_time_s・xyz・trigger の JSON）。

**合成の式**（`voxel_merge.py` の `merge`）

- 保存 $S_1, S_2, \dots$ を番号の順に処理し、$S_n \ne 0$（観測あり）のボクセルだけを変える。

$$\text{last\_seq} \leftarrow n \ \ (S_n \ne L \text{ のとき}), \qquad L \leftarrow S_n$$

- 最新の保存を優先し、未観測だけを過去の値で埋める。保存の値は、消去されずに残っている間の観測をすでに足した log-odds なので、保存どうしは足さない。

**検証**（再生はせず、保存済みの地図だけを使った。ユーザーの確認による）

1. `.nvblx` → `.vdb` → 読み直し（`2026_1221_124652` の 22 個）
   - 観測のあるボクセルの値と、それを持つブロックの番号は 22 個とも完全に一致。観測のあるボクセルが 1 つも無いブロック（1 個あたり 182〜644）は `.vdb` に残らない。
   - `indexToWorld` と nvblox の中心の式の差は最大 1.4e-14 m（保存ごとに 2,000 ボクセル）。
   - 大きさは平均 7.9 MB（`.nvblx` は 83.9 MB。ただし `.nvblx` には占有以外の層も入っている）、22 個で 173 MB。書き込みは平均 0.10 s・最大 0.12 s、読み込みは平均 0.05 s。書き込みが短いので、保存ごとに書く形にした。
2. 合成（同じ走行）：63,332 ブロック、観測 23,654,955、占有 2,220,082、空き 21,434,873 ボクセル。全部で 3.4 s、`voxel_map.vdb` 54.6 MB。
   - 別の書き方（後ろの保存から見て最初の観測を採る）で作った log-odds・last_seq と全ボクセルで一致し、書いたファイルとも一致した。
   - 事前の試算（この PC の外で行ったもの）の占有 2,219,711（371 少ない）は試算側の誤り：3 回以上訪問したブロックの過去の値に、前の版の式（足し合わせ）の結果を使っていた。
     同じ 22 個を今の式だけで計算し直すと、ブロック・観測・占有とも上の値と一致した（試算した側の報告による）。
   - 占有のうち 49,595 ボクセルは $0 < L \le 10^{-7}$（確率はほぼ 0.5）。nvblox の障害物の決め方（$L > 0$、項目 26）と同じなので占有に数えている。
3. 消去なしの地図との比較（参考値）：合成と `2026_1214_0546/map.nvblx`（どちらも同じ bag、static_occupancy、0.05 m、1 倍速、積分した点群 5,423）
   - 条件の違い：合成は部屋フィルタあり（margin 0.25 m）・消去の半径 20 m、0546 は部屋フィルタなし・消去なし（-1）。nvblox_node が起動時に書き出す設定 74 項目で違うのは `map_clearing_radius_m` だけ。
     合成の条件は `/tmp/patch_logs_R20` のログ（nvblox.log・filter.log・saver.log）で確かめた（コンテナの中だけにあり、作り直すと消える）。
   - 条件が違うので**正解との比較ではない**。また、同じ設定で流し直したときのばらつきは測っていないので、下の差がばらつきの範囲かどうかは分からない。

     | 合成 \ 0546 | 空き | 未観測 | 占有 |
     |---|---|---|---|
     | 空き | 21,327,491 | 16,826 | 90,556 |
     | 未観測 | 15,886,242 | （数えない） | 1,162,520 |
     | 占有 | 175,800 | 8,555 | 2,035,727 |

   - 両方で観測のある 23,629,574 ボクセルの占有・空きの一致率 98.87 %、占有の IoU 88.4 %。log-odds の差（合成 − 0546）は平均 0.155、平均絶対値 0.252、88.2 % が同じ値。
   - 保存の間に一度消えて（または未観測になって）また観測されたボクセルは値が同じ割合が低い：80.1 %・一致率 98.50 %（9,986,551 ボクセル）。それ以外は 94.1 %・99.14 %（13,643,023）。
     消去で前の観測が失われることと合うが、部屋フィルタの影響とは分けていない。
4. 合成した 3D を `map_layers.yaml` の 3 層に潰し（`layer_columns`）、`patch_overlay.py` の結果と比べた
   - 観測のあるマスは 3 層とも同じ。値が同じマスは 94.6・93.9・94.9 %。50 % をまたいで占有・空きが変わるマスは 773・948・972（0.24〜0.29 %）。
   - 違うマスはすべて次のどちらかで、どちらでもない違いは 0：(a) `patch_overlay.py` が、柱の観測が多い古いパッチを選んだ（17,334・19,683・16,764 マス）。
     (b) 同じ最新のパッチだが、3D の合成は未観測のボクセルを過去の値で補った（246・280・124 マス）。
   - つまり、`patch_overlay.py` は柱ごとに 1 つのパッチを選び（観測の多いもの。`patch_overlay.py:46`）、3D はボクセルごとに最新を選ぶ、という決め方の違い。
5. `map_saver.py`：保存の返事を受ける `on_saved()` を、ノードを作らずに既存の `.nvblx` 22 個の写しで呼んだ。`.vdb` の値は `.nvblx` と一致し、パッチは元のものと同じだった。2D・パッチ・`.vdb` で 0.16〜0.36 s（うち `.vdb` は平均 0.10 s）。

- 未確認：走行中（bag の再生・実機）の `map_saver.py` の動作と点群の取りこぼし、同じ設定での再生ごとのばらつき、`Dockerfile` からのイメージの作り直し、`.vdb` を他のソフト（Blender など）で開くこと。

### 30. 複数の走行を 3D の長期・短期の地図に統合する（ユーザー指示。ブランチ BIM-voxel3d）

- **この項目の更新式・定数・出力の名前（P_STM・P_nav・t_last）は、項目 31 で置き換えた。** 下は置き換える前（コミット c66d8c1）の記録。
- 目的：走行ごとの `voxel_map.vdb`（項目 29）を、ボクセルごとの占有の確率の長期 $P_{LTM}$ と短期 $P_{STM}$ に統合する。`tools/voxel_long_short.py [<走行のフォルダ> ...] [--time <ROS の時刻>] [--out-dir <フォルダ>]`（コンテナの中、オフライン）。2D の `patch_merge.py` は変えていない。

**式**（`voxel_long_short.py:62` の `update`・`:73` の `navigation`。1 走行に 1 回、観測 $z$ のあるボクセルだけ）

- 観測：走行の log-odds が $L > 0.1$ なら $z = 1$、$L < -0.1$ なら $z = 0$。間と未観測は更新しない。
- 初めて：$P_{STM} \leftarrow z$、$t_{last} \leftarrow t_z$（$P_{LTM}$ は $p_0$ のまま）。
- 2 回目以降（この順。長期には更新する前の短期を入れる）：

$$r = \exp\left(-\frac{t_z - t_{last}}{\tau_{STM}}\right)$$

$$P_{LTM} \leftarrow [1 - \alpha_{LTM}(1 - r)]\,P_{LTM} + \alpha_{LTM}(1 - r)\,P_{STM}$$

$$P_{STM} \leftarrow \alpha_{STM}\,r\,P_{STM} + (1 - \alpha_{STM}\,r)\,z, \qquad t_{last} \leftarrow t_z$$

- 使うとき（統合した地図には書き戻さない。未観測は $p_0$）：

$$P_{nav}(t) = (1 - r_{nav})\,P_{LTM} + r_{nav}\,P_{STM}, \qquad r_{nav} = \exp\left(-\frac{t - t_{last}}{\tau_{STM}}\right)$$

- 定数（`config/voxel_long_short.yaml`。**すべて仮**）：$p_0 = 0.5$、$\tau_{STM} = 86400$ s、$\alpha_{LTM} = 0.2$、$\alpha_{STM} = 0.5$、$z$ のしきい値 0.1。

**決めたことと根拠**（数値は `2026_1221_124652`）

- $z$ のしきい値 0.1：$0 < L \le 0.1$ なのに占有と数えていたのは 94,510 ボクセル（占有の 4.3 %）。その $|L|$ は最大 3.46e-6 で、次に小さい $|L|$ は 0.359 なので、0.1 はその間にある。負で 0 付近のものは無かった。
- $t_z$ は最後に観測のある保存の時刻：`voxel_merge.py` にグリッド `seen_seq` を加えた（`voxel_merge.py:67`）。`last_seq` は値が変わらなければ古いままで、2 つの時刻の差は中央値 36 s・最大 259 s（同じなのは 9.9 %）。
- $t_{last}$ は基準の時刻（最初に統合した走行の最初の保存）からの経過秒：float32 の刻みは UNIX 秒では 128 s、経過秒なら 1 年で 2 s。基準の時刻はメタデータに文字列で持ち、時刻の差は float64 で計算する。
- 観測の有無は $t_{last} \ge 0$ で見る（$P_{LTM}$ は初めは背景値 $p_0$ と同じで active にならない）。
- 次のときはエラーで止め、前のファイルは変えない：定数・voxel_size・frame の違い、統合済みの時刻より前から始まる走行、`seen_seq` の無い `voxel_map.vdb`、統合した最後の時刻より前の `--time`。統合済みの走行（フォルダの名前で見分ける）は飛ばす。

**検証**（bag の再生はしていない。保存済みの地図だけを使い、結果は /tmp に置いて消した。`maps/global/` には何も書いていない）

1. 観測 4 回（間隔 5, 1, 1、$\tau_{STM} = 5$、$\alpha_{STM} = 0.5$）が長期に与える重み（1 回目を 1 とした比）。$\alpha_{LTM} = 10^{-7}$ にし、観測を 1 つだけ 1 にした結果から求めた。

   | | 1 回目 | 2 回目 | 3 回目 | 4 回目 | 文書の値 |
   |---|---|---|---|---|---|
   | 4 回目の直後 | 1 | 0.307 | 0.158 | 0 | 1, 0.31, 0.16, 0 |
   | 十分な時間の後 | 1 | 0.486 | 0.491 | 0.832 | 1, 0.49, 0.49, 0.83 |

   初回・未観測（変わらない）・$\Delta t = 0$（$P_{LTM}$ は変わらず、$P_{STM}$ は 2 つの平均）も式のとおり。
2. 同じ bag の再生 2 回（083117 → 124652）を、間隔を仮に置いて 2 走行とみなした（両方に $z$ のある 23,514,596 ボクセル）
   - 式を別に計算した値との差は最大 3e-8（float32 の丸め）。
   - $z$ が食い違ったのは 10,040 ボクセル（0.043 %）。2 回目の $z$ は $P_{LTM}$ には次の走行で初めて入るので、この時点で動くのは $P_{STM}$ と $P_{nav}$ だけ。

     | 仮の間隔 | $r$ | 食い違い（空き → 占有）の $P_{STM}$ | 食い違いによる $P_{nav}$ の変化（直後、平均） | 次の走行で $P_{LTM}$ に出る差（平均） | 一致した占有の $P_{LTM}$ |
     |---|---|---|---|---|---|
     | 1 時間 | 0.959 | 0.520 | 0.520 | 0.004 | 0.504 |
     | 1 日 | 0.368 | 0.816 | 0.815 | 0.103 | 0.563 |
     | 1 週間 | 0.001 | 0.9995 | 0.998 | 0.200 | 0.600 |

   - 食い違った 10,040 ボクセルは、どの間隔でも直後の $P_{nav}$ の占有・空き（0.5 が境）が 2 回目の $z$ に変わる。
   - 2 走行で観測の時刻が仮の間隔とずれるボクセルは 0.57 %（最大 ±250 s）。$P_{LTM}$ への影響は最大 2.8e-4（1 時間）・1.1e-4（1 日）・2.8e-7（1 週間）。
   - 見なくなった後の $P_{nav}$（間隔 1 日、一致した占有）：直後 1.000 → 1 日後 0.724 → 30 日後 0.563。短期が薄れると $P_{LTM}$ に近づく。
3. 読み書き・コマンド
   - 書いて読み直した 3 つのグリッドはメモリの値と全ボクセルで一致（$P_{LTM} = p_0$ の観測済み 23,554,255 と、同じブロックの未観測 7,649,585 を含む）。
   - 3 走行（時刻をずらした写し）の一括と 1 走行ずつで、統合した地図も $P_{nav}$ も一致。渡す順を変えても時刻の順に入り、もう一度渡すと飛ばす。上のエラーの条件はすべて止まり、ファイルは変わらなかった。
   - `voxel_long_short.vdb` 34.6 MB・`voxel_nav.vdb` 15.8 MB・`voxel_nav.ply` 32.1 MB（3 走行）。1 走行の統合は 3.6〜4.5 s・メモリの最大 3.7 GB、3 走行の一括は 7.1 s・4.3 GB。
   - `voxel_vdb.py` の変更の後も、`voxel_merge.py`・`voxel_compare.py` の数と、`map_saver.py` の `on_saved()` の関数単位の確認は前と同じ。

**再生ごとのばらつき**（項目 29 の後に測った。083117 と 124652：同じ bag、消去の半径 20 m、間隔 10 m、部屋フィルタあり）

- 両方で観測のある 23,624,506 ボクセルの一致率 99.891 %（不一致 25,741）、占有の IoU 98.84 %、log-odds の差の平均絶対値 0.0246。$|L| < 10^{-3}$ を除くと一致率 99.957 %（不一致 10,040）、IoU 99.52 %。測ったのは 1 組だけ。
- 項目 29 の消去なしの地図（0546）との不一致 266,356 はこの約 10 倍なので、再生ごとのばらつきだけでは説明できない。消去の半径と部屋フィルタのどちらの影響かは分けていない。

- 未確認：別の日の走行での統合（手元の 10 号館の rosbag は 1 つだけ）、物が動いたときの効果、走行の間の位置のずれの影響、定数の良し悪し。

### 31. 長期・短期の更新式を文書「占有格子地図の更新式一覧」の式に置き換える（ユーザー指示）

- **文書の長期の式（$k \ge 2$）はこの後に変わり、項目 37 でコードも直した。** 下の長期の式と、検証の $P^{LTM}$・$P^{STM}$ の数値は直す前（コミット 56f7b17）の記録。
- 指示：項目 30 の式を https://claude.ai/artifact/F9ebQmDJhYSa5duWP6XcfM の式に変える（文書を読んで、下の式と同じことを確かめた）。`tools/voxel_long_short.py` と `config/voxel_long_short.yaml` を置き換え、前の式は残していない。

**式**（`update`・`short_term`。1 走行に 1 回、その走行で観測したボクセルだけ。未観測のボクセルは値も時刻も変えず、$k$ も増やさない）

- 保存する値：$P^{run}_k$（直近の 1 回分の占有率）、$P^{LTM}_k$、$t_k$（最後の観測の時刻）、$t_1$（最初の観測の時刻）。
- $k = 1$：$P^{LTM}_1 = P^{run}_1$
- $k \ge 2$：

$$g_k = \frac{1 - e^{-(t_k - t_{k-1})/\tau^{LTM}}}{1 - e^{-(t_k - t_1)/\tau^{LTM}}}, \qquad P^{LTM}_k = (1 - g_k)\,P^{LTM}_{k-1} + g_k\,\frac{P^{run}_{k-1} + P^{run}_k}{2}$$

- 使うとき（保存しない。$t \ge t_k$。未観測は $p_0$）：

$$P^{STM}(t) = r(t)\,P^{run}_k + (1 - r(t))\,P^{LTM}_k, \qquad r(t) = e^{-(t - t_k)/\tau^{STM}}$$

- 計算は float64、$1 - e^{x}$ は `expm1` で行う。

**前の式との違い**

- 長期は、観測の回数でなく時間で重みを付けた平均になった。短い間に何度見ても、長期への重みは増えない。$\alpha_{LTM}$・$\alpha_{STM}$ は無くなった。
- 1 回目の観測がすぐ長期に入る（前は $p_0$ から始まり、長期に入るのは次の走行から）。
- 短期は保存せず、使うときに直近の走行と長期から計算する。前の $P_{nav}$ に当たるので、出力を `voxel_stm.vdb`・`voxel_stm.ply` に改めた。直近の走行の値は前の短期と混ぜずにそのまま持つ。

**文書で決まっていないので仮に決めたこと**

- 定数：$p_0 = 0.5$、$\tau^{STM} = 86400$ s（項目 30 と同じ）、$\tau^{LTM} = 604800$ s（7 日。`patch_merge.py:38` の `TAU_L_S` と同じ仮の値）。文書の範囲 $\tau^{LTM} > \tau^{STM} > 0$ を起動時に確かめ、外れたら止める。
- $P^{run}$：既定は確率 $1/(1 + e^{-L})$（`p_run: probability`）。文書は「0〜1 の値、または占有 1・非占有 0」としている。観測が少なく不確かなボクセルを 0・1 に言い切らないため、確率にした。nvblox の $L$ の上下限のため 0.01〜0.99 になる。`p_run: binary` にすると 1・0 になる。
- $|L| \le 0.1$（`min_abs_log_odds`）は、占有とも空きとも言えないので未観測と同じに扱う。観測の時刻は `seen_seq` の保存の時刻（どちらも根拠は項目 30）。

**検証**（bag の再生はしていない。結果は /tmp に置いて消し、`maps/global/` には何も書いていない）

1. 式
   - 閉じた式 $\sum_{j=2}^{k} w_j (P_{j-1} + P_j)/2 \,/ \sum_{j=2}^{k} w_j$、$w_j = e^{-(t_k - t_j)/\tau^{LTM}} - e^{-(t_k - t_{j-1})/\tau^{LTM}}$ との差は最大 1.9e-14（観測 2〜12 回、間隔 100 s〜37 日の乱数を 200 組）。
   - $k = 1$（$P^{LTM} = P^{run}$）、$k = 2$（$g = 1$、2 回の平均）、同じ値が続けば $P^{LTM}$ も同じ、未観測で不変、$P^{STM}$ が $t = t_k$ で $P^{run}$・$t$ が大きいと $P^{LTM}$・未観測で $p_0$ になることを確かめた。
2. 毎日 1 回、30 回続けて空き（0.01）だったボクセルが、最後の観測から次の間隔の後に占有（0.99）になったとき

   | 間隔 | $P^{LTM}$ | $P^{STM}$ 直後 | 1 日後 | 2 日後 | 7 日後 | 0.5 を下回るまで |
   |---|---|---|---|---|---|---|
   | 1 時間 | 0.013 | 0.990 | 0.372 | 0.145 | 0.014 | 16.7 時間 |
   | 1 日 | 0.076 | 0.990 | 0.412 | 0.200 | 0.077 | 18.4 時間 |
   | 1 週間 | 0.322 | 0.990 | 0.568 | 0.412 | 0.322 | 31.7 時間 |

   新しく見つけた物も、見直さなければ $\tau^{STM}$ 程度で長期の値（空き）に戻る。「0.5 を下回るまで」は上の値から $r(t)$ の式で求めた。
3. 同じ bag の再生 2 回（083117 → 124652）を、仮の間隔（1 時間・1 日・1 週間）で 2 走行とみなした（両方で観測のある 23,514,596 ボクセル）
   - 別に書いた式との差は最大 1.2e-7（float32 の丸め）。
   - **2 走行では $g_2 = 1$ なので、$P^{LTM}$ は間隔によらず 2 回の平均になる**（3 つの間隔で同じ値だった）。間隔が効くのは 3 走行目から。
   - 占有・空きが食い違ったのは 10,040 ボクセル（0.043 %。空き → 占有 4,770、占有 → 空き 5,270）。空き → 占有の中央値は次のとおり。

     | `p_run` | $P^{run}$ | $P^{LTM}$ | $P^{STM}$ 直後 | 1 日後 |
     |---|---|---|---|---|
     | probability | 0.62 | 0.50 | 0.62 | 0.55 |
     | binary | 1 | 0.5 | 1.00 | 0.68 |

     食い違ったボクセルの多くは確率が 0.5 に近く、probability では変化が小さい。
   - probability と binary で占有の判定（$P^{STM} > 0.5$）が違うボクセルは、直後 0、1 日後 1,396、30 日後 5,668。
4. 読み書き・コマンド
   - 書いて読み直した 4 つのグリッドはメモリの値と全ボクセルで一致（観測済み 23,600,104、うち $P^{LTM}$ がちょうど $p_0$ の 676 と、同じブロックの未観測 7,618,072 を含む）。3 走行の一括と 1 走行ずつも一致。
   - エラーで止まり、前のファイルが変わらないことを確かめた条件：統合済みの時刻より前から始まる走行、voxel_size・frame・定数の違い、`seen_seq` の無い地図、統合した最後の時刻より前の `--time`、$\tau^{LTM} \le \tau^{STM}$、前の形式（c66d8c1）の `voxel_long_short.vdb`（定数の違いで止まる）。
   - `voxel_long_short.vdb` 93.8 MB・`voxel_stm.vdb` 36.2 MB・`voxel_stm.ply` 32.1 MB（3 走行。項目 30 の 34.6 MB より大きいのは、グリッドが 1 つ増え、値が 0・1 でなく確率になったため）。1 走行の統合は 4.6〜5.6 s・メモリの最大 3.7 GB、3 走行の一括は 8.3 s・4.0 GB。

- 未実装：文書の「BIM の恒久構造を、経路計画のときに通行不可として重ねる」処理。
- 未確認：別の日の走行での統合、物が動いたときの効果、走行の間の位置のずれの影響、定数の良し悪し。

## 2026-12-24

### 32. ボクセル 0.1 m で 3 つの条件の占有格子地図を作り、2D にして描き、3D で比べる（ユーザー指示。ブランチ BIM-voxel3d）

- 条件（同じ bag を 1 回・1 倍速で再生し、3 つの nvblox_node で同時に作った。`tools/occupancy_conditions_record.sh`）
  - ①（c1）：BIM による点群の除去なし・離れたボクセルの削除あり（R = 20 m、D = 10 m）・区間地図の合成（`voxel_merge.py`）
  - ②（c2）：BIM による点群の除去あり（`room_cloud_filter.py`、margin 0.25 m）・ほかは ① と同じ
  - ③（c3）：除去なし・削除なし（-1）・最後に 1 回保存
  - ros2 param dump で、nvblox_node の設定で違うのは `map_clearing_radius_m` だけ。積分した点群は 3 つとも 5,423 / 5,814（始めの 391 個は TF が遅れて届かず捨てられた。項目 15 と同じ）。
- 追加・変更：`tools/voxel_to_2d_grid.py`（3D → z の範囲の最大の 2D）、`tools/plot_occupancy_2d.py`（描画。ホスト）、`map_saver.py` に今の地図を保存する `~/save_now`（終わりの保存がなく、最後の区間が残らないため。①② とも 23 個目がこれ）、
  `voxel_compare.py` に全体一致率・F1 と「どちらかで観測」の範囲。走行中の `map_saver.py` の `.vdb` の保存はこれで確かめた。
- 出力：`maps/runs/occ_conditions_2026_1224_vox010/`

**2D（z 12.5〜14.0 m = 15 ボクセル、未観測を除いた確率の最大）**：① 観測 221,760 マス・最大 > 0.5 が 36,148。② 85,381 マス・12,822。

![①② の 2D](dev_log_images/bldg10_occ2d_c1_c2_z12.5-14.png)

- ① の x 47.5〜55.8・y 33.2〜36.5 m（廊下の中）に占有の線がある（286 ボクセル。値は保存 21〜23、ロボットが下の部屋にいる間のもの）。③ にもあり（249）、② にはほぼ無い（4）。原因は未確認。

**3D の比較（① と ③。占有 = log-odds > 0）**

| ① \ ③ | 空き | 未観測 | 占有 |
|---|---|---|---|
| 空き | 5,535,977 | 540 | 8,365 |
| 未観測 | 767 | （数えない） | 241 |
| 占有 | 11,188 | 174 | 542,810 |

| 範囲 | ボクセル | 全体一致率 | IoU | F1 |
|---|---|---|---|---|
| 両方で観測 | 6,098,340 | 99.68 % | 96.52 % | 98.23 % |
| どちらかで観測 | 6,100,062 | 99.65 % | 96.45 % | 98.19 % |

- 両方で観測の値は、別の書き方（番号の辞書）で計算したものとも一致した。③ は正解ではなく、2 つの地図がどれだけ同じかの値。

### 33. ② の戸口が占有になる理由と、部屋の外に観測が残る理由（ユーザー質問）

- bag の点群に `room_cloud_filter.py` と同じ判定（margin 0.25 m）を当て直し、② で占有・① で空きの戸口のボクセル（x 51.9〜55.0、474 個）に当たる点と、そこを通り抜ける光線を数えた（0.05 m 刻みの近似。nvblox の更新の計算そのものではない）。
- **戸口**：境目の点は部屋・廊下どちらの膨張した範囲にも入るので残るが、戸口を通り抜けて反対側に当たった点は消え、空きにする光線も一緒に無くなる。

  | bag の 246〜261 s（ロボットは部屋の中） | 除去前 | 除去後 |
  |---|---|---|
  | 戸口に当たった点 | 10,592 | 10,482 |
  | 戸口を通り抜けた光線 | 146,182 | 95 |

  戸口に当たった点が何か（扉・人・枠など）は未確認。
- **部屋の外（y < 23.5）**：そこに届く点が残るのは、LiDAR が番号 0 のマス（戸口）の上にいて素通しになったフレームだけ（243.07〜243.32 s の 6 個。始めの 14.4 s の 3 個は TF の遅れで積分されていない）。
  ② の保存でも 21 個目で初めて現れ（5,126 ボクセル、うち占有 68）、その後は値が変わらない。

### 34. 戸口の占有と部屋の外の観測をなくす方法を試す（ユーザー質問）

- `tools/voxel_room_mask.py`：点群でなく、除去なしの区間地図（① の 23 個）のボクセルを部屋（膨張 0.25 m）で切ってから合成する。bag は流していない。
  A（run）は走行でいた部屋すべて、B（section）はその区間でいた部屋だけを残す。z 12.5〜14.0 m のボクセルの数：

  | | 戸口（x 51.9〜55、y 30.5〜31.1）の占有 / 空き | 部屋の外（青） | 廊下の中の線（x 47.5〜55.8、y 33.2〜36.5）の占有 |
  |---|---|---|---|
  | ② 点群を除去 | 669 / 2,112 | 4,546 | 4 |
  | A | 194 / 2,596（① と同じ） | 0 | 145 |
  | B | 194 / 2,596（① と同じ） | 0 | 0 |

- B でも、廊下に x ≈ 55、y 31〜33 の短い線が残る。廊下の間の部屋番号の無い所（内側の枠の中）は未観測になる。積み上げ中の点群は減らないので、除去で計算やメモリを減らす効果は無い。

![② と A・B](dev_log_images/bldg10_occ2d_c2_vs_mask.png)
- 追記（ユーザーの指摘：入口横の線が残る）：B に残る線（x 54.5〜55.8、y 31.1〜32.7 の占有 367 個）はすべて保存 21 の値。この区間は廊下から部屋に移ったので両方の部屋を残し、部屋に入った後に廊下側に付いた占有も残る。
  保存したときの部屋だけを残す C（`voxel_room_mask.py … save`）では 0 個（戸口 192 / 2,598、青 0、廊下の中の線 0）。代わりに、保存 20 から部屋に入るまでの廊下の更新は捨てる（廊下の x 46〜56 の観測のあるボクセルの数は B と同じ 22,500）。
  部屋を移るときに保存すれば、この更新も捨てずに済む（未実装）。

![B と C](dev_log_images/bldg10_occ2d_mask_b_c.png)

### 35. ① と ③ の GPU の使用率と VRAM（ユーザー指示）

- `occupancy_conditions_record.sh` に条件を選ぶ引数を足し、① と ③ を 1 つずつ別々に再生して（ボクセル 0.1 m、1 倍速、RViz なし）、ホストの `nvidia-smi pmon` と `--query-gpu` で 1 s ごとに記録した。積分した点群はどちらも 5,423。`maps/runs/gpu_usage_2026_1224_vox010_c1`・`_c3`

  | | ① | ③ |
  |---|---|---|
  | nvblox_node の VRAM：再生の終わり（= 途中の最大） | 982 MiB | 1,052 MiB |
  | GPU 全体の使用率：再生の最後の 10 s の平均 / 再生中の平均 / 最大 | 2.0 / 2.0 / 5 % | 2.5 / 2.2 / 6 % |
  | GPU 全体の使用率：再生の前の平均（6 個） | 1.3 % | 1.3 % |

- ③ の VRAM は再生開始から 77 s で 1,016、133 s で 1,052 MiB に増え、後は一定。① は 25 s ごろから 982 MiB で一定。
- nvblox_node だけの使用率は、pmon がほとんどの時刻で「-」（値なし）、出た値も 0〜1 % で、数字にできない。GPU 全体の値にはデスクトップや VS Code などが入る。
- ③ の再生中に項目 34 の合成（CPU だけ）を動かした。
- VRAM の推移の図（`tools/plot_vram.py`。値は `maps/runs/vram_c1_c3_vox010.csv`）

![VRAM の推移](dev_log_images/bldg10_vram_c1_c3.png)

### 36. 地図の作成から更新・利用までのフロー（ユーザー指示。文書「占有格子地図の更新式一覧」を含む）

- 範囲は「bag の点群 → 走行 1 回の 3D の地図 → 長期・短期の地図 → 経路計画」と読んだ。式は https://claude.ai/artifact/F9ebQmDJhYSa5duWP6XcfM を 2026-12-24 に読み直したもの。コードは 7be9d4c（手順 5 の式だけは項目 37 で直した後）。何も動かさず、ソースと文書を読んで書いた。
- 文書の長期の式は項目 31 のときから変わっていて、コードと違っていた。項目 37 で文書に合わせた。

**走行中（ROS 2。点群が届くたび・1 s ごと）**

1. **占有の積み上げ**（nvblox_node）。入力は点群と TF（map → base_link → velodyne）。ボクセルごとに log-odds $L$ を足す（式は項目 11。確率は `defaults_4.6.0.yaml:126-131`）。

$$L \leftarrow \mathrm{clip}\bigl(L + \Delta,\ \mathrm{logit}(0.01),\ \mathrm{logit}(0.99)\bigr)$$

   - $\Delta$ は、当たった点の手前で $\mathrm{logit}(0.3)$、当たった点の ±0.1 m で $\mathrm{logit}(0.7)$、その奥で 0。積み上げるのは 10 m まで（`mapper.yaml:8`）。
   - 既定は TSDF・消去なし（`mode.yaml:7`・`:13`）なので、このフローでは `mapping_type:=static_occupancy`・`map_clearing_radius_m:=20.0` を付けて起動する（`occupancy_conditions_record.sh:15`・`:32`）。
2. **離れたボクセルの消去**（nvblox_node）。ロボットから $R = 20$ m より外を消す。$R \ge D + r$（$D$ = 保存の間隔 10 m、$r$ = 積み上げる距離 10 m）にするのは、次の保存の前に消えるのを防ぐため（`map_saver.py:4-8`）。
3. **区間地図の保存**（`map_saver.py`）。前回の保存から 10 m 離れる・最も遠い点から 3 m 戻る・600 s 経つ、のどれかで保存する（`:51-53`・`:153-159`）。
   - `~/save_map` で `nvblx/NNNN.nvblx` を書き、そこから `voxels/NNNN.vdb`（$L$）と 2D のパッチを作る（`:193`・`:216-227`）。
   - ノードの終わりには保存しない（`:239-246`）。最後の区間は `~/save_now` を呼んで残す（`:167-179`、`occupancy_conditions_record.sh:68`）。

**走行の後（オフライン。走行ごとに 1 回）**

4. **区間地図の合成**（`voxel_merge.py <走行のフォルダ>`）。保存 $S_n$ を番号の順に見て、観測のある（$S_n \ne 0$）ボクセルだけを $L \leftarrow S_n$ にする（`:61-68`）。最新を優先し、未観測だけが過去の値で残る。$S_n$ は足した後の値なので、保存どうしは足さない。
   - 出力は `voxel_map.vdb`：$L$、最後に観測のある保存の番号 `seen_seq`、値が最後に変わった保存の番号 `last_seq`。
5. **長期の地図の更新**（`voxel_long_short.py <走行のフォルダ> …`）。その走行で観測したボクセルだけを更新し、未観測のボクセルは値も時刻も $k$ も変えない。
   - 1 走行で得る値：$P^{run}_k = 1/(1 + e^{-L})$、$t_k$ = `seen_seq` の保存の時刻。$|L| \le 0.1$ は未観測とみなす（`to_p_run`・`add_run`）。
     $t_k$ は「地図に値が残っていた最後の保存」の時刻なので、実際に最後に見た時刻より後になることがある。
   - 保存する値：$P^{run}_k$（直近の 1 回分）・$P^{LTM}_k$・$t_k$・$t_1$ → `maps/global/voxel_long_short.vdb`
   - 初めての観測（$k = 1$）：$P^{LTM}_1 = P^{run}_1$
   - 2 回目以降（$k \ge 2$）。文書とコードは同じ式（`update`）：

$$P^{LTM}_k = (1 - g_k)\,P^{LTM}_{k-1} + g_k\,\bar{P}_k, \qquad \bar{P}_k = w_k\,P^{run}_{k-1} + (1 - w_k)\,P^{run}_k$$

$$g_k = \frac{1 - e^{-\Delta t_k/\tau^{LTM}}}{1 - e^{-(t_k - t_1)/\tau^{LTM}}}, \qquad w_k = \frac{1}{a_k} - \frac{1}{e^{a_k} - 1}, \qquad a_k = \frac{\Delta t_k}{\tau^{LTM}}, \qquad \Delta t_k = t_k - t_{k-1}$$

   - 直す前のコードは $w_k = 1/2$ に固定した $\bar{P}_k = (P^{run}_{k-1} + P^{run}_k)/2$ だった。$g_k$ は同じ。
     $w_k$ は、走行の間の占有率を直線で補間し、古いほど $e^{-(t_k - s)/\tau^{LTM}}$ で弱めて平均したときの前回の割合（積分を数値で計算して一致を確かめた）。
   - 違いは間隔が長いほど大きい（$\tau^{LTM}$ = 7 日、空き 0.01 → 占有 0.99、式だけの計算）：

     | 前回からの間隔 | $w_k$ | $P^{LTM}_2$（2 走行）今 / 直す前 | 毎日 30 回空きの後の $P^{LTM}$ 今 / 直す前 |
     |---|---|---|---|
     | 1 時間 | 0.4995 | 0.500 / 0.500 | 0.013 / 0.013 |
     | 1 日 | 0.488 | 0.512 / 0.500 | 0.078 / 0.076 |
     | 1 週間 | 0.418 | 0.580 / 0.500 | 0.373 / 0.322 |

     項目 31 の「2 走行では $P^{LTM}$ は間隔によらず 2 回の平均になる」は直す前の話で、今の式では間隔で変わる。

**使うとき（時刻 $t \ge t_k$）**

6. **短期の地図の計算**（同じ `voxel_long_short.py`、時刻は `--time`。省くと最後の走行の終わり）。文書とコード（`short_term`）は同じ式。統合した地図には書き戻さない。未観測は $p_0$。

$$P^{STM}(t) = r(t)\,P^{run}_k + \bigl(1 - r(t)\bigr)\,P^{LTM}_k, \qquad r(t) = e^{-(t - t_k)/\tau^{STM}}$$

   - 出力は `voxel_stm.vdb` と確認用の `voxel_stm.ply`（$P^{STM} > 0.5$）。
7. **経路計画**（**未実装**）。文書では、$P^{STM}$ を使い、BIM の恒久構造は更新に使わず、通行不可として重ねる。
   - $P^{STM}$ を 2D の通行可否の地図にする処理も無い。`voxel_to_2d_grid.py` が読むのは `log_odds` のグリッドだけ（`voxel_vdb.py:112-115`）で、`voxel_stm.vdb` は読めない。通行不可とする $P^{STM}$ のしきい値も文書に無い。

**定数**（`config/voxel_long_short.yaml`。文書は範囲だけを決めていて、値はすべて仮）：$p_0 = 0.5$、$\tau^{STM}$ = 1 日、$\tau^{LTM}$ = 7 日（$\tau^{LTM} > \tau^{STM} > 0$）。

**BIM で部屋の外を除く処理**（文書の更新式には無い。入れる場所が決まっていない）

- 実装済み（② の条件）：手順 1 の前に、`room_cloud_filter.py` で今いる部屋（膨張 0.25 m）の外の点を除く。戸口が占有のまま残る（項目 33）。
- 提案中（案 C。ユーザーの返事待ち）：点群は除かず、手順 3 と 4 の間で、保存したときにいた部屋のボクセルだけを残す（`voxel_room_mask.py … save`。項目 34）。

- 未確認：手順 1〜4 は bag で動かした（項目 32）。手順 5・6 は同じ bag の再生 2 回を 2 走行とみなした確認だけで（項目 31）、別の日の走行では動かしていない。手順 1〜6 を続けて動かす 1 つのコマンドは無い。

### 37. 長期の更新式を文書の今の式に合わせる（ユーザー指示）

- `tools/voxel_long_short.py` の `update` で、区間の平均を前後 2 回の平均から $\bar{P}_k = w_k P^{run}_{k-1} + (1 - w_k) P^{run}_k$ に変えた（式は項目 36 の手順 5）。$g_k$・短期の式・保存する値・定数・ファイルの形は変えていない。
- 検証（関数だけ。`.vdb` の読み書きは変えていないので動かしていない。保存済みの地図での統合もしていない）
  - 定義（直線で補間した占有率を $e^{-(t_k - s)/\tau^{LTM}}$ で弱めた時間平均）を数値積分した値との差は最大 6.1e-14（観測 2〜12 回、間隔 100 s〜37 日の乱数を 200 組）。
  - $k = 1$ で $P^{LTM} = P^{run}$、同じ値が続けば $P^{LTM}$ も同じ。
  - `add_run` に作った 3 走行（未観測・$|L| \le 0.1$ を含む 1,024 ボクセル）を入れ、数値積分との差は最大 4.4e-8（float32 の丸め）。
- 項目 31 の表（毎日 30 回空きの後に占有）を今の式で計算し直した値：

  | 間隔 | $P^{LTM}$ | $P^{STM}$ 直後 | 1 日後 | 2 日後 | 7 日後 | 0.5 を下回るまで |
  |---|---|---|---|---|---|---|
  | 1 時間 | 0.013 | 0.990 | 0.372 | 0.145 | 0.014 | 16.7 時間 |
  | 1 日 | 0.078 | 0.990 | 0.413 | 0.201 | 0.079 | 18.5 時間 |
  | 1 週間 | 0.373 | 0.990 | 0.600 | 0.456 | 0.373 | 37.9 時間 |

- 注意：前の式で作った `voxel_long_short.vdb` は定数も形も同じなので、続けて統合してもエラーにならず、2 つの式が混ざる。前の式の地図があれば消して作り直す。

### 38. ① と ③ の 3D の相互相関係数（ユーザー指示）

- `voxel_compare.py` に相互相関係数（ずらしなし、平均を引いて標準偏差で割る ZNCC = ピアソンの相関係数）を足した。条件と地図は項目 32 と同じ。片方だけで観測のあるボクセルの、もう片方の値は確率 0.5（log-odds 0）とした。

  | 範囲 | 占有の確率 | log-odds |
  |---|---|---|
  | 両方で観測 | 0.9845 | 0.9787 |
  | どちらかで観測 | 0.9844 | 0.9787 |

- 両方で観測の値は `np.corrcoef` で計算したものと一致した。

### 39. コンテナを root から一般ユーザーに変え、共有メモリ（SHM）を既定にする（ユーザー指示）

- 目的：Gazebo_JT128 のコンテナの設定（コミット 5fb5f34。共有メモリ・実行ユーザー）を nvblox にも入れる。SHM のファイルは作った側の UID の所有・0644 になるので、UID が違うと通信できない（Gazebo_JT128 の README）。
- 変えたこと：
  - 実行ユーザーを `ubuntu`（UID/GID はビルド引数 `HOST_UID`・`HOST_GID`、既定 1000）にし、`/root/…` を `/home/ubuntu/…` にした（compose・Dockerfile・aliases.txt・tools・config の説明）。
  - DDS の既定を `fastdds_localhost.xml`（UDP だけ）から `fastdds_localhost_shm.xml` にし、セグメントを 16 → 32 MB にした。探索は 127.0.0.1 の UDP のまま（`SUBNET`）。
  - ROS 2 の環境変数を compose にも書いた（`docker exec` の単発コマンドでも効く）。`privileged: true` を外した。
  - `maps/` などの root 所有の 2,052 個を UID 1000 に変え、ホストの `/dev/shm` に残っていた使われていない root 所有の Fast DDS のファイルを消した。
- 確かめたこと（作業ブランチ BIM-voxel3d のイメージ）：
  - bag（10 号館、30 s から）：コンテナ内で 397 / 397 個、ホストの ROS 2 で 10 秒分 199 個を連続で受信（最大の間隔 0.05 s）。
  - `jt128_sim`（UID 1000）の `/jt128_points`（1.84 MB、20 Hz）を domain 11 の既定のまま受信：13.77 s で 277 個、最大の間隔 0.05 s（欠落なし）。
  - `nvblox_record bldg10_bag`（run 2026_1224_1911）：地図・CSV を保存できた。同じ設定の 2026_1217_1702 と比べ、`params_dump.yaml` は同じ、積分 5417（前 5423）回、点群 1 回 1.102（前 1.135）ms。
  - RViz2 が起動する。nsys は「CPU profiling は使えない」と警告するが、使っている `-t cuda,nvtx` の CSV は出る。
- 注意：
  - 他の root のコンテナと SHM で通信すると届かない可能性がある（octomap の `octomap_bag_env` と同じ domain で動かすとき。試していない）。`20261002`・`test` は UDP だけの設定。これらとの通信は止まっているので試していない。
  - 戻すとき用に前のイメージを `nvblox_maehara:root_20261224` として残した。
