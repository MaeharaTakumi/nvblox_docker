"""nvblox の ~/mesh（更新されたブロックだけが届く）をブロックごとに CPU で持ち、PLY（binary）に書く。
nvblox_node の save_ply は地図全体のメッシュを GPU で作り直すので、大きな地図で GPU のメモリが足りず落ちた。その代わり。
使い方：python3 mesh_recorder.py <出力.ply>。SIGINT・SIGTERM で書いて終わる。/tmp/mesh_save があれば書く（途中の保存）。5 分ごとにも書く。"""
import os, sys, signal, struct, time, numpy as np, rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy
from nvblox_msgs.msg import Mesh
OUT = sys.argv[1]
blocks = {}
stat = {'msgs': 0, 'clear': 0}

def parse(b):
    o = 4  # CDR のカプセル化の頭
    def al(o, n): return (o + n - 1) // n * n if n > 1 else o
    def u32(o):
        o = al(o - 4, 4) + 4; return struct.unpack_from('<I', b, o)[0], o + 4
    def arr(o, dt, n):
        o = al(o - 4, 4) + 4; a = np.frombuffer(b, dt, n, o); return a, o + a.nbytes
    o += 8  # stamp
    n, o = u32(o); o += n  # frame_id
    o = al(o - 4, 4) + 4; o += 4  # block_size
    nb, o = u32(o); idx, o = arr(o, '<i4', nb * 3); idx = idx.reshape(-1, 3)
    nm, o = u32(o); out = []
    for _ in range(nm):
        n, o = u32(o); v, o = arr(o, '<f4', n * 3)
        n, o = u32(o); _, o = arr(o, '<f4', n * 3)  # normals
        n, o = u32(o); c, o = arr(o, '<f4', n * 4)
        n, o = u32(o); t, o = arr(o, '<i4', n)
        out.append((v.reshape(-1, 3).copy(), c.reshape(-1, 4).copy(), t.copy()))
    clear = b[o] != 0 if o < len(b) else False
    return idx, out, clear

def cb(raw):
    idx, mb, clear = parse(raw)
    stat['msgs'] += 1
    if clear: blocks.clear(); stat['clear'] += 1
    for i, (v, c, t) in zip(map(tuple, idx), mb):
        if len(v) == 0 or len(t) == 0: blocks.pop(i, None)
        else: blocks[i] = (v, c, t)

def write(path):
    vs, cs, ts, off = [], [], [], 0
    for v, c, t in blocks.values():
        vs.append(v); cs.append(c); ts.append(t.reshape(-1, 3) + off); off += len(v)
    if not vs: return 0, 0
    V = np.concatenate(vs); C = np.concatenate(cs); T = np.concatenate(ts)
    col = (np.clip(C[:, :3], 0, 1) * 255).astype(np.uint8)
    vert = np.empty(len(V), dtype=[('x','<f4'),('y','<f4'),('z','<f4'),('r','u1'),('g','u1'),('b','u1')])
    vert['x'], vert['y'], vert['z'] = V[:, 0], V[:, 1], V[:, 2]
    vert['r'], vert['g'], vert['b'] = col[:, 0], col[:, 1], col[:, 2]
    face = np.empty(len(T), dtype=[('n','u1'),('i','<i4',(3,))]); face['n'] = 3; face['i'] = T
    tmp = path + '.tmp'
    with open(tmp, 'wb') as f:
        f.write((f'ply\nformat binary_little_endian 1.0\nelement vertex {len(V)}\n'
                 'property float x\nproperty float y\nproperty float z\n'
                 'property uchar red\nproperty uchar green\nproperty uchar blue\n'
                 f'element face {len(T)}\nproperty list uchar int vertex_indices\nend_header\n').encode())
        f.write(vert.tobytes()); f.write(face.tobytes())
    os.replace(tmp, path)
    return len(V), len(T)

rclpy.init(); n = Node('mesh_recorder')
n.create_subscription(Mesh, '/nvblox_node/mesh', cb, QoSProfile(depth=100, reliability=ReliabilityPolicy.RELIABLE), raw=True)
last = [time.time()]
def tick():
    n.get_logger().info(f"msgs {stat['msgs']} blocks {len(blocks)} clear {stat['clear']}")
    if os.path.exists('/tmp/mesh_save') or time.time() - last[0] > 300:
        r = write(OUT); last[0] = time.time()
        if os.path.exists('/tmp/mesh_save'): os.remove('/tmp/mesh_save')
        n.get_logger().info(f'wrote {OUT}: vertices {r[0]} faces {r[1]}')
n.create_timer(10.0, tick)
def stop(*_):
    r = write(OUT); print(f'wrote {OUT}: vertices {r[0]} faces {r[1]}', flush=True); os._exit(0)
signal.signal(signal.SIGINT, stop); signal.signal(signal.SIGTERM, stop)
rclpy.spin(n)
