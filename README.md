# nvblox_docker

nvblox（NVIDIA Isaac ROS の GPU による 3D 再構成）で、走行しながら地図（メッシュ）を作って RViz2 で表示するコンテナ。
点群と TF は Gazebo（コンテナ `20261002`）と自己位置推定（コンテナ `test`）が出すものを使う。

- Isaac ROS 4.6（Ubuntu 24.04・ROS 2 Jazzy・CUDA 13.2）。他のコンテナ（Humble）とは DDS で通信する。
- 自分でビルドするコードは無い。設定（launch・パラメータ・RViz）はホストの `config/` をコンテナの `/home/ubuntu/nvblox/config` に割り当てる。
- コンテナの中は root ではなく `ubuntu`（既定 UID/GID 1000）で動く。ホストの UID が 1000 以外なら `HOST_UID=$(id -u) HOST_GID=$(id -g) docker compose build` でビルドする。`apt install` などは `docker compose exec -u root nvblox bash` で入って行う。
- DDS は既定で共有メモリ（32 MB）と 127.0.0.1 の UDP を使う（`src/fastdds_localhost_shm.xml`）。共有メモリで通信する相手も同じ UID で動かす。

（作成中。使い方は段階 3 で書く）
