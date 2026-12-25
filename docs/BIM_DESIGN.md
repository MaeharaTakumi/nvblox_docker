# BIM を使った点群の絞り込みと地図の保存（構想）

> **2026-12-20 に書いた時点の構想**（2026-12-25 に `claude/bim-design-doc` から取り込み。本文は当時のまま）。その後にこのブランチで作ったもの：
> - 「まだ push していない」とある room_cloud_filter：`tools/room_cloud_filter.py`
> - 4.2 の地図保存ノード：`tools/map_saver.py`、4.3 のパッチの合成：`tools/patch_merge.py`・`tools/patch_overlay.py`
> - 3D ボクセルでの合成と長期・短期の統合：`tools/voxel_merge.py`・`tools/voxel_long_short.py`
>
> 今の方式と決めた値（保存の間隔 D・消去の半径 R・更新式など）は `dev_log.md` の 29〜39 と各道具の先頭の説明が正しい。

BIM ブランチで進めている作業の、できたものとこれからの構想をまとめる。まだ実装していないものも含む。
推測や未確認のことは、そう書いてある。経緯の細かいところは `dev_log.md`。

## 1. 目的

- 建物内を自律移動するロボットで、BIM から作った 2D 格子地図を使い、**ロボットのいる部屋の外の点群を nvblox に入れる前に除く**。
- nvblox の地図は、セルごとの時刻を付けて**区間ごとに保存**し、あとで統合・更新する。将来は同じネットワークのサーバーに送って統合する。
- 前提
  - nvblox：Isaac ROS 4.6（ROS 2 Jazzy、apt 版でソースは無い）。GPU があるのは PC student-vechle-sip だけなので、動かすのはそこ。
  - センサ：3D LiDAR（`/velodyne_points`）。動的な物は別の処理で認識するので、地図は静的な物だけを扱う。
  - 制御：ESDF を勾配を使う MPC と、サンプルベースの MCMPC で使う。
  - 地図の種類は `static_occupancy`（Log-odds の占有）を推す（静的な物だけ・3D LiDAR・ESDF を使うため）。

## 2. 全体の流れ

```mermaid
flowchart LR
  subgraph offline[オフライン（事前に 1 回）]
    BIM[BIM の 2D 格子地図<br>pgm + yaml] --> SEG[room_segmentation.py]
    SEG --> ROOMS[部屋番号の画像<br>16 bit png + yaml]
  end
  subgraph online[走行中]
    PC[/velodyne_points/] --> FILT[room_cloud_filter]
    TF[TF map→LiDAR] --> FILT
    ROOMS --> FILT
    FILT -->|/room_filtered_points| NV[nvblox_node]
    NV -->|ESDF| CTRL[MPC・MCMPC]
    NV -->|static_occupancy_grid| SAVE[地図保存ノード（未）]
    SAVE --> PATCH[区間のパッチ<br>値・セル時刻つき]
  end
  PATCH --> MERGE[パッチの合成（未）]
  PATCH -.->|送信（構想）| SERVER[サーバーで統合・更新]
```

## 3. できたもの

### 3.1 部屋分け（`tools/room_segmentation.py`、BIM ブランチにある）

- 入力：BIM から作った map_server 形式の地図（`<地図>.pgm` と同じ名前の `<地図>.yaml`）。10 号館 4 階の地図は 2275 × 1102 マス、0.05 m。
- 処理：空きセルを 4 近傍でつながりごとに分ける。面積が `MIN_ROOM_AREA_M2`（4.0 m²）より小さい空間と、幅（内接円の直径）が `MIN_ROOM_WIDTH_M`（0.6 m）より狭い空間は部屋にしない。地図のドアは閉じてある前提。
- 出力（`<地図のフォルダ>/rooms/`）：部屋番号の 16 bit PNG（0 = 部屋でない）と yaml（解像度・原点・部屋ごとの面積と中心）、確認用の色分け画像と図。10 号館 4 階では 76 部屋。
- **膨張はしないで保存する**。膨張の量は走行中のノードのパラメータで決める。`PREVIEW_MARGIN_M`（0.25 m）は確認用の図の輪郭だけに使う。
- 地図のファイルは git に入れない（`.gitignore` の `maps/`）。

### 3.2 room_cloud_filter（Python ノード）

PC 側でコミット済み（`87380b3`）で、**まだ push していない**（このブランチには無い）。

- 入力：`/velodyne_points`、TF（map → LiDAR）、部屋番号の画像と yaml（パラメータ `rooms_yaml`。起動時に 1 回読む）。
- 処理：
  - LiDAR の位置のセルの部屋番号を引く。0（ドアの上・地図の外）なら点群をそのまま通す。
  - 番号があれば、その部屋を `margin_m`（0.25 m）膨張した範囲の中の点だけ残す（膨張した範囲は部屋ごとにキャッシュ）。
  - 高さ（z）での除外はしない。
  - TF は待ち行列で待つ（`queue_length` = 10）。TF が引けない点群は捨てる。
- 出力：`/room_filtered_points`（元のフレーム・時刻・全フィールドのまま）、`/current_room`（0 = 素通し）、確認用の OccupancyGrid。
- 確認（10 号館の通路 1 周の bag）：平均 0.71 ms/フレーム、99% で 1.01 ms。別の計算と 271 組で一致。TF が引けずに捨てた点群は 391。
- RViz の設定：`config/rviz/room_cloud_filter.rviz`。

## 4. まだ実装していないもの

### 4.1 launch への組み込み

- `config/nvblox.launch.py` に引数 `enable_room_filter` を足し、true なら room_cloud_filter を起動して、nvblox_node の点群の入力（`pointcloud`）を `/room_filtered_points` に付け替える。
- 今の付け替えは `config/nvblox/sensors/<センサ>.yaml` の `nvblox_launch: remappings` で決めている（vlp16 は `pointcloud:=/velodyne_points`）。ここをどう上書きするかは組み込むときに決める。

### 4.2 地図保存ノード

- nvblox の地図は制御にも使うので、保存のために消したり作り直したりはしない。
- メモリは `map_clearing_radius_m`（R）で抑える。**今の `config/nvblox/mode.yaml` は -1.0（消さない）**なので、使うときに R を決めて変える。
- 保存のきっかけ：前回保存した位置から距離 D 進んだか、時間 T たったかの早いほう。終了時にも保存する。
- 保存する範囲：ロボット中心の一辺 2R の正方形を `/nvblox_node/static_occupancy_grid` から切り出す。
  - セルごとの最終観測時刻は、点群の光線が通った・当たったセルに自分で付ける（nvblox の格子には時刻が無い）。
  - `static_occupancy_grid` は購読者がいるときだけ、ESDF の更新ごと（5 Hz）に配信される。値は -1（不明）・0（空き）・100（占有）だけで、origin の z は 0（`dev_log.md` の 28）。
- 条件：D ≤ R − r（r は点群を統合する最大距離）。保存の間に見た範囲が R の外に出て消える前に保存するため。
- 部屋番号は点群の絞り込みにだけ使い、保存の区切りには使わない。
- パッチは 1 ファイルで完結させる：値・セルごとの時刻・原点・解像度・ロボット名。

### 4.3 パッチの合成

- 重なったセルは、時刻の新しいほうを使う。

## 5. 構想：サーバーでの統合

- ロボット側：パッチを保存 → 送信待ちの置き場に入れる → rsync か HTTP で同じネットワークのサーバーへ送る（切れたら再送）。
- サーバー側：受け取ったパッチを、セルごとに時刻の新しいほうを優先して合成・更新する。
- 要るもの：ロボットとサーバーの時計の同期（chrony など）、map 座標の統一。
- 開発中は、同じ PC にサーバー役のコンテナを立てて HTTP で試せる（送り先の URL はパラメータにする、`tc netem` で切断を試す）。

## 6. フォルダ構成の案（未実施）

今：リポジトリをコンテナの `/root/nvblox` に割り当てている。launch は `config/nvblox.launch.py`、設定の yaml は `config/nvblox/`（`mode`・`rates`・`mapper`・`publish`・`sensor` と `sensors/<センサ>`・`sites/<場所>` を重ねる）、道具は `tools/`。`dev_log.md` の 27 では「ビルドするものが無いので ros2_ws にはしない」としていた。

room_cloud_filter などのノードができたので、ROS 2 で一般的な形にする案：

```
/root/ros2_ws/                 ← リポジトリ
├── src/nvblox_bringup/        ← ament_python のパッケージ 1 つ
│   ├── nvblox_bringup/        ← 走行中のノード（room_cloud_filter、地図保存ノード）
│   ├── scripts/               ← オフライン処理（room_segmentation.py など）
│   ├── launch/
│   ├── config/                ← base/・sensors/・sites/ を --params-file で重ねる
│   └── rviz/
├── docker/                    ← Dockerfile
└── maps/                      ← git に入れない
```

- bag は今と同じく別に割り当てる（`/root/data`）。`build/`・`install/`・`log/` は git に入れない。
- 移すのは launch への組み込みと一緒に、という案。

## 7. nvblox 4.6 で確かめたこと

- `layer_visualization_exclusion_height_m`（既定 2.0）・`layer_visualization_exclusion_radius_m`（既定 5.0）は**配信（表示）だけ**に効く。地図は消えない。
- `map_clearing_radius_m`（既定 5.0、中心は `map_clearing_frame_id` = base_link）は**地図そのもの**を消す。
- `static_mapper.workspace_bounds_type`（unbounded・height_bounds・bounding_box）は**カメラの深度画像だけ**に効き、LiDAR には効かない（bag で確かめた）。
- params.yaml の `kUnbounded`・`kInverseSquareWeight` の形の値は認識されず、既定に戻る（起動時に not recognized の WARN が出る）。
- 例の設定にある `layer_streamer_exclusion_*` は 4.6 には無い。
- LiDAR で xyz の箱の範囲にしたいときは、入力の前に点群を切るか、出力の側で切り出す（`get_esdf_and_gradient` など）。

## 8. 決まっていないこと

- 部屋分け
  - バルコニーが部屋として残る。
  - 廊下と小部屋 2 つがつながる所がある（x ≈ 47〜52 m）。
  - L 字の空間が 1 部屋になる所がある。
  - 狭さの閾値（`MIN_ROOM_WIDTH_M`）がこれでよいか。
  - これらの番号は 76 部屋の版で付け直しているので、図で確かめ直す。
- 地図保存ノードの R・D・T の値、送り方（rsync か HTTP か）。
- ガラス・鏡への対策は今回は見送り（部屋の外を除くのを先にする）。
