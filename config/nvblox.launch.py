"""nvblox で地図を作って表示する（nvblox_node と rviz2）。

起動：ros2 launch /home/ubuntu/nvblox/config/nvblox.launch.py site:=<場所> [rviz:=true|false] [mapping_type:=…] [voxel_size:=…] [sensors:=…] [view:=robot|map] [mesh:=true|false]
  site ：場所（config/nvblox/sites/<site>.yaml。既定 gazebo）。
  rviz ：rviz2 を起動するか（既定 true）。
  ほかの引数と、設定の yaml の重ね方は nvblox_config.py の先頭（tools/nvblox_record.sh も同じものを使う）。
nvblox_node には config/nvblox/ の yaml を順に --params-file で渡し、後のファイルの値が前の値を上書きする。
rviz2 には sites/<site>.yaml（use_sim_time）を渡す。RViz の設定は rviz/nvblox.rviz を元に、場所と引数で視点・メッシュの表示を変えて
/tmp/nvblox_rviz/<site>.rviz に書いたものを使う（RViz で保存するとそちらに書かれる。残すときは rviz/nvblox.rviz を直す）。
"""
import os
import sys

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, LogInfo, OpaqueFunction
from launch.conditions import IfCondition
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node

# ---------- 定数 ----------
CONFIG_DIR = os.path.dirname(os.path.realpath(__file__))   # このファイルの場所（/home/ubuntu/nvblox/config）
sys.path.insert(0, CONFIG_DIR)
import nvblox_config  # noqa: E402  設定の重ね方（このファイルと同じフォルダ）

DEFAULT_SITE = 'gazebo'                                    # 場所の既定
DEFAULT_RVIZ = 'true'                                      # rviz2 を起動するかの既定
RVIZ_OUT_DIR = '/tmp/nvblox_rviz'                          # 起動ごとに作る RViz の設定の置き場所
NVBLOX_PKG = 'nvblox_ros'
NVBLOX_EXEC = 'nvblox_node'
RVIZ_NODE = 'rviz2'


def launch_nodes(context):
    """起動するノードを返す。入力：launch の context（引数 site・rviz と nvblox_config の引数を読む）。
    出力：設定の説明、nvblox_node と（rviz:=true なら）rviz2。"""
    def arg(name):
        return LaunchConfiguration(name).perform(context)

    cfg = nvblox_config.Config(arg('site'), {k: arg(k) for k in nvblox_config.OVERRIDE_KEYS})
    rviz_path = cfg.write_rviz(os.path.join(RVIZ_OUT_DIR, cfg.site + '.rviz'))
    params = cfg.param_files() + ([cfg.node_overrides] if cfg.node_overrides else [])
    return [
        LogInfo(msg=cfg.summary()),
        Node(package=NVBLOX_PKG, executable=NVBLOX_EXEC, name=nvblox_config.NODE_NAME,
             parameters=params, remappings=cfg.remap_rules, output='screen'),
        Node(package='rviz2', executable='rviz2', name=RVIZ_NODE,
             arguments=['-d', rviz_path], parameters=[cfg.site_path], output='screen',
             condition=IfCondition(LaunchConfiguration('rviz'))),
    ]


def generate_launch_description():
    """launch の記述を返す。入力：launch 引数。出力：nvblox_node と（rviz:=true なら）rviz2 を起動する LaunchDescription。"""
    args = [
        DeclareLaunchArgument('site', default_value=DEFAULT_SITE,
                              description='場所（config/nvblox/sites/<site>.yaml）'),
        DeclareLaunchArgument('rviz', default_value=DEFAULT_RVIZ, description='rviz2 を起動するか'),
    ]
    args += [DeclareLaunchArgument(k, default_value='', description='nvblox_config.py の先頭を参照（空なら yaml のまま）')
             for k in nvblox_config.OVERRIDE_KEYS]
    return LaunchDescription(args + [OpaqueFunction(function=launch_nodes)])
