"""nvblox の設定（config/nvblox/ の yaml）を重ねて、nvblox_node と rviz2 の起動に使う形にする。
nvblox.launch.py（import して使う）と tools/nvblox_record.sh（コマンドとして使う）の両方がこれを使うので、2 つの起動はずれない。

重ねる順（後のファイルの値が前の値を上書きする。ROS 2 の --params-file をこの順に並べて渡す）：
  mode.yaml → rates.yaml → mapper.yaml → publish.yaml → sensor.yaml
  → sensors/<名前>.yaml（場所の sensors の順）→ sites/<場所>.yaml → 引数（mapping_type:=・voxel_size:=。最後に -p で渡す）
書いていない項目は nvblox_ros 4.6.0 の既定のまま（全項目と既定は nvblox/defaults_4.6.0.yaml。読み込まない）。
各ファイルの nvblox_launch: の節は、ここだけが読む（その名前のノードは無いので、nvblox_node・rviz2 には効かない）。

引数（launch では site:=<場所> と並べる。nvblox_record.sh では 5 番目から）：
  mapping_type:=static_occupancy   地図の種類（mode.yaml の値を上書き）
  voxel_size:=0.1                  ボクセルの大きさ [m]（mode.yaml の値を上書き）
  sensors:=vlp16,realsense         重ねるセンサ（場所の sensors を置き換える）
  view:=robot|map                  RViz の視点（場所の rviz_view を置き換える）
  mesh:=true|false                 RViz でメッシュを表示するか（場所の rviz_mesh を置き換える）

コマンドとして使う（コンテナの中で。一覧は 1 行に 1 つ）：
  python3 nvblox_config.py sites                           場所の一覧
  python3 nvblox_config.py ros-args <場所> [引数 ...]       nvblox_node の --ros-args の後ろに付けるもの（--params-file・-r・-p）
  python3 nvblox_config.py files <場所> [引数 ...]          重ねる yaml の場所
  python3 nvblox_config.py site-file <場所>                sites/<場所>.yaml の場所（rviz2 に渡す）
  python3 nvblox_config.py summary <場所> [引数 ...]        何を重ねるかの説明
  python3 nvblox_config.py merged <場所> <出力> [引数 ...]   重ねた nvblox_node の値を 1 つの yaml に書く（run の記録用）
  python3 nvblox_config.py rviz <場所> <出力> [引数 ...]     RViz の設定を書く（rviz/nvblox.rviz を元に視点とメッシュの表示を変える）
"""
import copy
import os
import sys

import yaml

# ---------- 定数 ----------
CONFIG_DIR = os.path.dirname(os.path.realpath(__file__))     # このファイルの場所（/home/ubuntu/nvblox/config）
PARAM_DIR = os.path.join(CONFIG_DIR, 'nvblox')                # 設定の yaml の場所
BASE_FILES = ('mode.yaml', 'rates.yaml', 'mapper.yaml', 'publish.yaml', 'sensor.yaml')   # 最初に重ねる順
SENSOR_DIR = os.path.join(PARAM_DIR, 'sensors')
SITE_DIR = os.path.join(PARAM_DIR, 'sites')
RVIZ_TEMPLATE = os.path.join(CONFIG_DIR, 'rviz', 'nvblox.rviz')
LAUNCH_SECTION = 'nvblox_launch'      # launch だけが読む節の名前
NODE_NAME = 'nvblox_node'             # nvblox_node のノード名（配信は /nvblox_node/…）
ALL_NODES = '/**'                     # どのノードにも効く節の名前
NODE_OVERRIDES = {'mapping_type': str, 'voxel_size': float}   # 引数で nvblox_node に渡す項目と型（型を合わせないと nvblox_node が落ちる）
LAUNCH_OVERRIDES = ('sensors', 'view', 'mesh')                 # 引数で変える launch の項目
OVERRIDE_KEYS = tuple(NODE_OVERRIDES) + LAUNCH_OVERRIDES
VIEWS = ('robot', 'map')              # rviz_view の値
DEFAULT_VIEW = 'robot'
DEFAULT_ROBOT_FRAME = 'base_link'     # map_clearing_frame_id の nvblox の既定
DEFAULT_GLOBAL_FRAME = 'odom'         # global_frame の nvblox の既定
DEFAULT_VOXEL_SIZE = 0.05             # voxel_size の nvblox の既定 [m]
NO_TSDF_LAYER = ('static_occupancy',)  # tsdf_layer を配信しない mapping_type（dev_log.md の 23）
MESH_DISPLAY = 'NvbloxMesh'           # rviz/nvblox.rviz の表示の名前
TSDF_DISPLAY = 'NvbloxTsdfVoxels'
ESDF_DISPLAY = 'NvbloxEsdfSlice'
FIXED_FRAME = '<Fixed Frame>'         # RViz の Target Frame を Fixed Frame（map）にする値
TRUE_WORDS = ('true', '1', 'yes')
FALSE_WORDS = ('false', '0', 'no')


def load_yaml(path):
    """yaml を読む。入力：場所。出力：中身（空なら {}）。"""
    with open(path) as f:
        return yaml.safe_load(f) or {}


def section(doc, name):
    """yaml の <name>: ros__parameters: の中身を返す。入力：yaml の中身、節の名前。出力：辞書（無ければ {}）。"""
    return (doc.get(name) or {}).get('ros__parameters') or {}


def deep_merge(dst, src):
    """src の値を dst に重ねる（入れ子の辞書は中まで）。入力：重ねられる辞書、重ねる辞書。出力：dst。"""
    for key, value in src.items():
        if isinstance(value, dict) and isinstance(dst.get(key), dict):
            deep_merge(dst[key], value)
        else:
            dst[key] = copy.deepcopy(value)
    return dst


def node_params(doc):
    """yaml のうち nvblox_node に効く値（/** と nvblox_node の節）を返す。入力：yaml の中身。出力：辞書。"""
    out = {}
    for name in (ALL_NODES, NODE_NAME, '/' + NODE_NAME):
        deep_merge(out, section(doc, name))
    return out


def to_bool(value):
    """true・false の文字列や bool を bool にする。入力：値。出力：bool（読めなければ ValueError）。"""
    if isinstance(value, bool):
        return value
    word = str(value).strip().lower()
    if word in TRUE_WORDS:
        return True
    if word in FALSE_WORDS:
        return False
    raise ValueError(f'not true/false: "{value}"')


def names_in(folder):
    """フォルダの yaml の名前（.yaml を除く）の一覧を返す。入力：フォルダ。出力：名前のリスト。"""
    return sorted(f[:-5] for f in os.listdir(folder) if f.endswith('.yaml'))


def parse_overrides(words):
    """引数の「名前:=値」の並びを辞書にする。入力：文字列のリスト。出力：辞書（形が違えば ValueError）。"""
    out = {}
    for word in words:
        key, sep, value = word.partition(':=')
        if not sep:
            raise ValueError(f'argument must be name:=value: "{word}"')
        out[key] = value
    return out


class Config:
    """1 回の起動の設定（場所と引数から、重ねる yaml・付け替え・引数の値・RViz の表示を決める）。"""

    def __init__(self, site, overrides=None):
        """入力：場所の名前、引数の辞書（値が空の項目は無視する）。場所・センサ・引数が違えば ValueError。"""
        self.site = site
        self.overrides = {k: v for k, v in (overrides or {}).items() if v not in (None, '')}
        unknown = sorted(set(self.overrides) - set(OVERRIDE_KEYS))
        if unknown:
            raise ValueError(f'unknown argument(s) {unknown}. Available: {list(OVERRIDE_KEYS)}')
        self.site_path = os.path.join(SITE_DIR, site + '.yaml')
        if not os.path.isfile(self.site_path):
            raise ValueError(f'no site "{site}". Available: {names_in(SITE_DIR)}')
        self.site_launch = section(load_yaml(self.site_path), LAUNCH_SECTION)

        sensors = self.overrides.get('sensors', self.site_launch.get('sensors', []))
        if isinstance(sensors, str):
            sensors = [s.strip() for s in sensors.split(',') if s.strip()]
        self.sensors = list(sensors)
        self.sensor_paths = [os.path.join(SENSOR_DIR, s + '.yaml') for s in self.sensors]
        for name, path in zip(self.sensors, self.sensor_paths):
            if not os.path.isfile(path):
                raise ValueError(f'no sensor "{name}". Available: {names_in(SENSOR_DIR)}')

        self.view = self.overrides.get('view', self.site_launch.get('rviz_view', DEFAULT_VIEW))
        if self.view not in VIEWS:
            raise ValueError(f'view must be one of {list(VIEWS)}: "{self.view}"')
        self.mesh = to_bool(self.overrides.get('mesh', self.site_launch.get('rviz_mesh', False)))
        self.node_overrides = {k: t(self.overrides[k]) for k, t in NODE_OVERRIDES.items()
                               if k in self.overrides}
        self.remap_rules = self._remappings()

    def _remappings(self):
        """センサの nvblox_launch: の remappings を集める。出力：(付け替える前, 後) のリスト。同じ名前が 2 つなら ValueError。"""
        out, owner = [], {}
        for name, path in zip(self.sensors, self.sensor_paths):
            for rule in section(load_yaml(path), LAUNCH_SECTION).get('remappings', []):
                src, sep, dst = rule.partition(':=')
                if not sep or not src or not dst:
                    raise ValueError(f'{name}: remapping must be from:=to: "{rule}"')
                if src in owner:
                    raise ValueError(f'"{src}" is remapped by both sensors "{owner[src]}" and "{name}"')
                owner[src] = name
                out.append((src, dst))
        return out

    def param_files(self):
        """重ねる yaml の場所を順に返す。出力：場所のリスト。"""
        return [os.path.join(PARAM_DIR, f) for f in BASE_FILES] + self.sensor_paths + [self.site_path]

    def merged(self):
        """重ねた nvblox_node の値（書いた項目だけ。既定は入らない）を返す。出力：辞書。"""
        out = {}
        for path in self.param_files():
            deep_merge(out, node_params(load_yaml(path)))
        return deep_merge(out, self.node_overrides)

    def ros_args(self):
        """nvblox_node の --ros-args の後ろに付ける引数を返す（-r __node:= は含まない）。出力：文字列のリスト。"""
        args = []
        for path in self.param_files():
            args += ['--params-file', path]
        for src, dst in self.remap_rules:
            args += ['-r', f'{src}:={dst}']
        for key, value in self.node_overrides.items():
            args += ['-p', f'{key}:={value!r}' if isinstance(value, float) else f'{key}:={value}']
        return args

    def summary(self):
        """何を重ねるかの説明を返す。出力：複数行の文字列。"""
        rel = [os.path.relpath(p, PARAM_DIR) for p in self.param_files()]
        lines = [f'nvblox site: {self.site}',
                 f'  params (later overrides earlier): {" -> ".join(rel)}',
                 f'  arguments: {self.node_overrides or "none"}',
                 f'  remappings: {", ".join(f"{s} -> {d}" for s, d in self.remap_rules) or "none"}',
                 f'  rviz: view={self.view}, mesh={str(self.mesh).lower()}']
        return '\n'.join(lines)

    def rviz_doc(self):
        """RViz の設定を作る（rviz/nvblox.rviz を元に Fixed Frame・視点・メッシュと TSDF の表示・ESDF の断面の正方形の大きさを変える）。出力：yaml の中身。"""
        doc = load_yaml(RVIZ_TEMPLATE)
        manager = doc['Visualization Manager']
        params = self.merged()
        manager['Global Options']['Fixed Frame'] = params.get('global_frame', DEFAULT_GLOBAL_FRAME)
        show_tsdf = params.get('mapping_type') not in NO_TSDF_LAYER
        for display in manager['Displays']:
            if display.get('Name') == MESH_DISPLAY:
                display['Enabled'] = display['Value'] = self.mesh
            elif display.get('Name') == TSDF_DISPLAY:
                display['Enabled'] = display['Value'] = show_tsdf
            elif display.get('Name') == ESDF_DISPLAY:
                # Tiles の一辺をボクセルに合わせる（小さいと隙間が出る）
                display['Size (m)'] = params.get('voxel_size', DEFAULT_VOXEL_SIZE)
        view = manager['Views']['Current']
        if self.view == 'robot':
            view['Target Frame'] = params.get('map_clearing_frame_id', DEFAULT_ROBOT_FRAME)
        else:
            view['Target Frame'] = FIXED_FRAME
            map_view = self.site_launch.get('rviz_map_view') or {}
            if 'focal_point' in map_view:
                x, y, z = map_view['focal_point']
                view['Focal Point'] = {'X': x, 'Y': y, 'Z': z}
            for key, name in (('distance', 'Distance'), ('pitch', 'Pitch'), ('yaw', 'Yaw')):
                if key in map_view:
                    view[name] = map_view[key]
        return doc

    def write_rviz(self, path):
        """RViz の設定を書く。入力：出力の場所。出力：その場所。"""
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, 'w') as f:
            f.write('# nvblox_config.py が rviz/nvblox.rviz から作ったもの（起動ごとに書き直す。'
                    '表示を変えて残すときは rviz/nvblox.rviz を直す）\n')
            f.write('# ' + self.summary().replace('\n', '\n# ') + '\n')
            yaml.safe_dump(self.rviz_doc(), f, sort_keys=False, allow_unicode=True)
        return path

    def write_merged(self, path):
        """重ねた nvblox_node の値を 1 つの yaml に書く。入力：出力の場所。出力：その場所。"""
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, 'w') as f:
            f.write('# nvblox_config.py が重ねた nvblox_node の値（書いた項目だけ。ほかは nvblox の既定）\n')
            f.write('# ' + self.summary().replace('\n', '\n# ') + '\n')
            yaml.safe_dump({NODE_NAME: {'ros__parameters': self.merged()}}, f,
                           sort_keys=False, allow_unicode=True)
        return path


def main(argv):
    """コマンドとして使う（使い方はこのファイルの先頭）。入力：引数。出力：終了コード。"""
    if not argv or argv[0] in ('-h', '--help'):
        print(__doc__)
        return 0
    command, rest = argv[0], argv[1:]
    try:
        if command == 'sites':
            print('\n'.join(names_in(SITE_DIR)))
            return 0
        if not rest:
            raise ValueError(f'{command}: site name is missing')
        site, rest = rest[0], rest[1:]
        needs_out = command in ('merged', 'rviz')
        if needs_out and not rest:
            raise ValueError(f'{command}: output path is missing')
        out, rest = (rest[0], rest[1:]) if needs_out else (None, rest)
        cfg = Config(site, parse_overrides(rest))
        if command == 'ros-args':
            print('\n'.join(cfg.ros_args()))
        elif command == 'files':
            print('\n'.join(cfg.param_files()))
        elif command == 'site-file':
            print(cfg.site_path)
        elif command == 'summary':
            print(cfg.summary())
        elif command == 'merged':
            cfg.write_merged(out)
        elif command == 'rviz':
            cfg.write_rviz(out)
        else:
            raise ValueError(f'unknown command "{command}"')
    except ValueError as e:
        print(f'Error: {e}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
