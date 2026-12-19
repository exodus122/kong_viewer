"""Crouch gap search: places where crouching Diddy fits but a standing Kong does not.

Diddy's crouch animations (0xCC/0xCD/0xCF) switch his wall sphere set to 2 (sphere #2, r 6.5, same
centre as #1); standing he uses #1 (r 9.0, like Lanky; Tiny 9.6, DK/Chunky 12). Crouching on a
slippery floor keeps him in the crouch while sliding (func_global_asm_806D61B8, unkE0 != 0), so any
opening between 13 and 18 units wide at body height is one only crouching Diddy can slide through.

Map walls (walls.bin, func_global_asm_806734E4): a wall triangle is tested only when the sphere centre
height h is within (ylo - 2, yhi + 10) (80673240; the margins from 80672C70); then it is a 3D sphere vs
triangle test, the wall always pushes (80673324 sets mode 1), from one side only: the feet on the world
origin's side of its plane when byte +0x14 is set, else the other side (80673D48), and only for the
actors its byte +0x15 lets through (80672CBC; DIDDY_WALL_CODES). Sphere centre height h = floor + 9.375
(results/logs); the feet (the broad-phase centre, ledge_info +0..+8) at the floor, FEET_OFFSET from the
sphere. Actor collision walls (setup actors / spawner enemies, actors/<model>.bin) are tested like prop
walls (8066EE50 builds them the same way; 80676ED0 -> 80673708); only the clam has any.

Prop walls (every placed model prop's collision walls: prop file +0x4C, scale * Rx * Ry * Rz + position,
js/dk64_setup.js placeProp) are tested as the game does (dk64 src/global_asm/code_77B90.s, hand-written):
3D sphere vs triangle (func_global_asm_80673708: 8067457C plane distance <= r, then inside / edges /
corners); a hit pushes (80673B78 / 80673D48) only when the feet are on the wall's front side (taken as
the winding normal's side) and, by the wall's mode (func_global_asm_8066D2F4, from the normal's
elevation above horizontal): < 10 deg always, 10-45 deg only with the feet >= 0x15/8 = 2.625 from the
wall's plane, >= 45 deg never. Walls flagged touch-only (+0x12 & 2 with +0x13 != 0) never push.
Floors are floors.bin (world x6) plus the props' floors (+0x50).

Crossings: a hit that counts intersects the allowed heading window with the half-plane facing away from
the wall (80674330 -> actor unkF4 / unkF6, hit flag unkFC), which the next update's movement applies
(80665160: heading turned to the window's edge, 80672134 speed cap, 0 head-on), and, with the feet
closer than 6.25 to the plane (806717FC), puts the Kong back in front of it at the start of the next
update (806713E4 -> ledge_info +0x1C/+0x20, 80672B1C; logs 20261028_153946: snaps back 5-7). The
collision pass runs after the move, so once the sphere overlaps a wall in an update where the hit
doesn't count, nothing stops him. A hit counts only with the feet in front of the plane (map
walls) or 2.625+ in front (10-45 deg mode 2 prop walls). The sphere centre is h = 9.375 above the
feet, so on a wall leaning back by e it first touches with the feet r - h sin(e) from the plane:
the stretch where a hit counts is (r - h sin e - gate) / cos e of horizontal travel. Crouching Diddy's
sphere #2 has r 6.5 instead of 9 at the same centre, which takes 2.5 / cos e off that stretch, so a
crouch slide step (3.47 slowing by 0.125 per update) jumps it where a standing walk (3.47) can't:
prop mode 2 walls from 10 deg (crouch 2.28 / stand 4.82), none at all for crouching from 24.4 deg;
map walls from about 20 deg (3.50 / 6.17). The Fungi jugs stump clip: logged slide steps 2.0-3.2 vs
2.0-2.25 needed. For every mode 2 prop wall and every map wall leaning back MAP_LEAN or more the search
slides a sphere straight at it (wall_samples, CROSS_STEP resolution, following the floor) and reports
the longest pushed stretch before the centre is past the plane, per radius: the step per update needed
to get through; then simulates the slide update by update (crossing_odds).

Gap search (opt-in, --gaps; not clips: every wall there still pushes): every pair of walls closer than 18 at some body height gives a gap centre m (midway between
the closest points of their slices) on a floor; it is kept when the clearance at m (distance to every
tested wall) is >= 6.5 and m really is the narrowest point (no third wall nearer than the pair), and
when probing perpendicular to the gap both ways (1-unit steps over the floor) crouching Diddy gets
more than PROBE_MIN units on each side, or reaches standing room (clearance >= 9) first. Kinds:
  passage   standing room on both sides within PROBE units
  pocket    standing room on one side only (the other side stays crouch-only, or ends)
  corridor  crouch-only on both sides
Spots closer than 8 units are merged (narrowest kept). Pushes are treated as blocking; their exact
direction and how far they move the Kong are not modelled.

  python crouch_gaps.py [map ...] [--gaps] [--png] [--offset=dx,dz]   maps as index (0x30) or dir name; default all
  --offset: Diddy's measured feet-minus-sphere world offset (sphere_logger: broad= minus the active sphere,
  less 0.3 along his facing), e.g. --offset=0,1.25 for the Fungi stump savestates; default none
Writes results/crouch_gaps/<map dir>.txt (+ summary.txt on a full run) and 3d_model_viewer's
models/DK64/<map dir>/crouch_gaps.json, which the viewer draws as the "Crouch gaps" row (rings at
body height sized to the gap, the two walls; crossings as arrows); --png also draws a top-down picture
per map. Without --gaps only the crossings (and the stump check) are searched and written.
Fungi Forest's jugs stump (prop 0x80 at 1280.3, 291.5, 4594.5, scale 0.66) is checked explicitly
(local flood fill at both radii), see check_prop.
"""
import json, math, os, re, struct, sys, zlib
from collections import deque, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
VIEWER = os.path.normpath(os.path.join(HERE, '..', '..', '..', '..', '3d_model_viewer'))
MODELS = os.path.join(VIEWER, 'models', 'DK64')
OUT = os.path.join(HERE, '..', 'results', 'crouch_gaps')

R_CROUCH = 6.5                     # Diddy sphere #2
R_STAND = 9.0                      # Diddy / Lanky sphere #1 (Tiny 9.6, DK / Chunky 12)
BODY_H = 9.375                     # Diddy's sphere centre above the floor (logs)
# standing Kongs: name, wall sphere #1 radius, its centre above the feet (kong_data.js sphere #1 y x 0.15, less
# the 0.1 Diddy's logs show below his model value: Diddy / Lanky / Tiny 63.16, DK 78.95, Chunky 99.16)
KONGS = (('Diddy/Lanky', 9.0, BODY_H), ('Tiny', 9.6, BODY_H), ('DK', 12.0, BODY_H + (78.95 - 63.16) * 0.15),
         ('Chunky', 12.0, BODY_H + (99.16 - 63.16) * 0.15))
KONG_R = tuple((n, r) for n, r, _ in KONGS)
CROUCH = 'Diddy crouching'
WMAX = 2 * R_STAND                 # gaps narrower than this block standing Diddy
WMIN = 2 * R_CROUCH
PROBE = 24.0                       # probe distance either side of a gap
PROBE_MIN = 4.0                    # crouching Diddy must get this far on both sides
CELL = 32.0                        # spatial hash cell
BURIED_ROOM = 30.0                 # a floor with another standable floor less than this above it is buried
MERGE = 8.0

# surface type -> (divisor, maxDeg in a slide, maxDeg): js/dk64_map.js DK64_SURFACES (D_80748D40)
SURFACES = {0: (1, 90, 90), 1: (32, 70, 53), 2: (32, 60, 45), 3: (32, 60, 45), 4: (32, 70, 53), 5: (32, 60, 45),
            6: (1024, 0, 90), 7: (1024, 0, 90), 8: (1024, 0, 90), 9: (32, 70, 53), 10: (8, 85, 75), 11: (16, 75, 75),
            12: (4, 90, 80), 13: (16, 0, 0), 14: (1024, 0, 0), 15: (32, 30, 20), 16: (32, 35, 25), 17: (8, 85, 75),
            18: (8, 85, 75)}


def prop_names():
    names = {}
    try:
        src = open(os.path.join(VIEWER, 'js', 'dk64_object_list.js'), encoding='utf8').read()
        body = src[src.index('const DK64_Prop_Info'):]
        body = body[:body.index('};')]
        for m in re.finditer(r'^\s*(\d+):\s*\[\s*\d+\s*,\s*"([^"]*)"', body, re.M):
            names[int(m.group(1))] = m.group(2)
    except (OSError, ValueError):
        pass
    return names


PROP_NAMES = prop_names()

# ---------------------------------------------------------------- loading


def read_cells(buf):
    """walls.bin / floors.bin: u32 count, then per grid cell [u32 end][0x18 tris]; copies dropped."""
    seen, out = set(), []
    pos = 4
    while pos + 4 <= len(buf):
        end = struct.unpack_from('>I', buf, pos)[0]
        if end <= pos or end > len(buf): break
        for o in range(pos + 4, end - 0x17, 0x18):
            rec = buf[o:o + 0x18]
            if rec in seen: continue
            seen.add(rec)
            out.append(rec)
        pos = end
    return out


def elevation(p, q, r):
    """func_80666AF8: floor normal elevation in 4096ths (flat 0x400), None for a ceiling."""
    u = [q[i] - p[i] for i in range(3)]; v = [r[i] - p[i] for i in range(3)]
    n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
    if n[1] < 0: return None
    h = math.hypot(n[0], n[2])
    if h < 1e-6: return 0x400
    return int(math.atan2(abs(n[1]), h) / math.pi * 2048)


def slippery(el, surface):
    if surface in (0xFE, 0xFF): surface = 0
    row = SURFACES.get(surface)
    return bool(row) and el is not None and el < 0x400 and el <= (row[2] << 12) // 360


FEET_GATE = 0x15 / 8                # func_global_asm_80673B78: mode 2 pushes only if the feet are this far from the plane


# walls.bin +0x15 (wall record +0x50) actor filter, func_global_asm_80672CBC: the codes that push Diddy
# (actor 3) in his normal state. 0 only actor 0xBC, 3 small Tiny, 4 Rambi, 6 Diddy with PaaD +0x1A3 set
# (a special state, func_global_asm_80681E18), 7 Chunky, 8 Enguarde.
DIDDY_WALL_CODES = (0xFF, 1, 2, 5)


class Wall:
    """A collision wall, tested as the game does:
    map walls (walls.bin, func_global_asm_806734E4): sphere centre height within (ylo - 2, yhi + 10)
      (80673240), 3D sphere vs triangle, always pushes (80673324 sets mode 1) from one side: the feet on the
      world origin's side of the plane when byte +0x14 is set, else the other side (80673D48), and only
      for the actors byte +0x15 lets through (DIDDY_WALL_CODES);
    prop and actor walls (80673708, records from 8066CEE4 / 8066EE50): 3D sphere vs triangle, mode from the
      normal's elevation (8066D2F4: < 10 deg push, < 45 deg push only with the feet >= FEET_GATE from the
      plane, else never), pushing from the winding normal's side (8066D4DC + 80673D48)."""
    __slots__ = ('P', 'ylo', 'yhi', 'x0', 'x1', 'z0', 'z1', 'src', 'idx', 'kind', 'prop', 'mode', 'touch',
                 'n', 'pd', 'elev', 'side', 'code', 'active', 'fs')

    def __init__(self, P, src, kind='map', flags=0, value=0, side=0, code=0xFF):
        self.P = P; self.src = src; self.kind = kind
        ys = [p[1] for p in P]; xs = [p[0] for p in P]; zs = [p[2] for p in P]
        self.ylo, self.yhi = min(ys), max(ys)
        self.x0, self.x1, self.z0, self.z1 = min(xs), max(xs), min(zs), max(zs)
        self.prop = kind != 'map'
        self.side, self.code = side, code
        self.active = code in DIDDY_WALL_CODES
        # props: flags (+0x12) 2 = touch only (+0x4F = value +0x13: no push when non-zero); 8 sets +0x50 = 5,
        # which 80672CBC lets every actor through
        self.touch = kind == 'prop' and bool(flags & 2) and value != 0
        Q = [tuple(int(c) for c in p) for p in P]
        u = [Q[1][i] - Q[0][i] for i in range(3)]; v = [Q[2][i] - Q[0][i] for i in range(3)]
        nq = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        h = math.hypot(nq[0], nq[2])
        self.elev = 90.0 if h < 0.01 else math.degrees(math.atan2(abs(nq[1]), h))
        self.mode = 1 if kind == 'map' else 1 if self.elev < 10 else 2 if self.elev < 45 else 0
        u = [P[1][i] - P[0][i] for i in range(3)]; v = [P[2][i] - P[0][i] for i in range(3)]
        n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        L = math.sqrt(sum(c * c for c in n))
        if L < 1e-9:
            self.mode, self.n, self.pd, self.fs = 0, (0.0, 0.0, 0.0), 0.0, 1
            return
        self.n = tuple(c / L for c in n)
        self.pd = -sum(self.n[i] * P[0][i] for i in range(3))
        # front side (the one it pushes from): props the winding normal's, map walls by byte +0x14 (push_side)
        origin = 1 if self.pd >= 0 else -1
        self.fs = 1 if kind != 'map' else origin if side else -origin

    def plane(self, x, y, z):
        return self.n[0] * x + self.n[1] * y + self.n[2] * z + self.pd

    def fplane(self, x, y, z):
        """signed distance from the plane, > 0 on the front side"""
        return self.fs * self.plane(x, y, z)

    def crossed_inside(self, a, b, tol=0.25):
        """does the step from point a (front side) to point b (behind) cross the plane inside the triangle? Passing
        the plane beyond the triangle's edges (e.g. walking over the top of a sloped wall) enters nothing."""
        fa, fb = self.fplane(*a), self.fplane(*b)
        if not (fa >= 0 > fb): return False
        t = fa / (fa - fb)
        p = tuple(a[i] + t * (b[i] - a[i]) for i in range(3))
        A, B, C = self.P
        v0 = [B[i] - A[i] for i in range(3)]; v1 = [C[i] - A[i] for i in range(3)]; v2 = [p[i] - A[i] for i in range(3)]
        dot = lambda u, v: u[0] * v[0] + u[1] * v[1] + u[2] * v[2]
        d00, d01, d11, d20, d21 = dot(v0, v0), dot(v0, v1), dot(v1, v1), dot(v2, v0), dot(v2, v1)
        den = d00 * d11 - d01 * d01
        if abs(den) < 1e-9: return False
        v = (d11 * d20 - d01 * d21) / den; w = (d00 * d21 - d01 * d20) / den
        e = tol / max(math.sqrt(d00), math.sqrt(d11), 1e-6)
        return v >= -e and w >= -e and v + w <= 1 + e

    @property
    def fn(self):
        """the front side's normal"""
        return tuple(self.fs * c for c in self.n)

    def pushes(self, x, z, fy, r):
        """does it push a sphere of radius r centred BODY_H above the feet (x, fy, z)?"""
        return self.push_dist(x, z, fy, r) <= r

    def push_side(self, fx, fy, fz):
        """are the feet on the side this wall pushes from?"""
        b = self.plane(fx, fy, fz)
        if self.kind != 'map': return b > 0
        same = b > 0 if self.pd > 0 else b < 0        # on the world origin's side (sign of the plane at 0)
        return same == (self.side != 0)

    def push_dist(self, x, z, fy, cap, feet=None, body=BODY_H):
        """3D distance from the sphere centre (BODY_H above (x, fy, z)) to the triangle when the wall would push
        there, else inf. feet: the Kong's position (broad-phase centre) when not under the sphere."""
        if self.mode == 0 or self.touch or not self.active: return math.inf
        fx, fz = feet if feet else (x, z)
        C = (x, fy + body, z)
        if self.kind == 'map':
            if not self.tested(C[1]) or not self.push_side(fx, fy, fz): return math.inf
        else:
            pf = self.plane(fx, fy, fz)
            if pf <= 0 or (self.mode == 2 and pf < FEET_GATE): return math.inf
        if abs(self.plane(*C)) > cap: return math.inf
        return tri_dist(C, self.P)

    def tested(self, h):
        return self.ylo - 2 < h < self.yhi + 10

    def slice(self, h):
        """2D segments of the wall at height h (skip_search2.slice_walls), [] when not tested: seeds for the
        pair search (clearance() does the real 3D test). Map walls that don't push Diddy give none; prop /
        actor walls only the near-vertical (mode 1) ones, within r of their height range."""
        if not self.active: return []
        if self.prop:
            if self.mode != 1 or self.touch or not (self.ylo - R_STAND < h < self.yhi + R_STAND): return []
        elif not self.tested(h): return []
        P, ylo, yhi = self.P, self.ylo, self.yhi
        if yhi - ylo < 2e-3:
            return [((P[i][0], P[i][2]), (P[(i + 1) % 3][0], P[(i + 1) % 3][2])) for i in range(3)]
        hh = min(max(h, ylo + 1e-3), yhi - 1e-3)
        cut = []
        for i in range(3):
            a, b = P[i], P[(i + 1) % 3]
            if (a[1] - hh) * (b[1] - hh) <= 0 and a[1] != b[1]:
                t = (hh - a[1]) / (b[1] - a[1])
                cut.append((a[0] + t * (b[0] - a[0]), a[2] + t * (b[2] - a[2])))
        return [(cut[0], cut[1])] if len(cut) >= 2 else []


class Floor:
    __slots__ = ('P', 'el', 'surface', 'src', 'x0', 'x1', 'z0', 'z1', 'n', 'd')

    def __init__(self, P, surface, src):
        self.P = P; self.surface = surface; self.src = src
        self.el = elevation(*P)
        xs = [p[0] for p in P]; zs = [p[2] for p in P]
        self.x0, self.x1, self.z0, self.z1 = min(xs), max(xs), min(zs), max(zs)
        u = [P[1][i] - P[0][i] for i in range(3)]; v = [P[2][i] - P[0][i] for i in range(3)]
        self.n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        self.d = sum(self.n[i] * P[0][i] for i in range(3))

    def height(self, x, z):
        P = self.P
        (ax, _, az), (bx, _, bz), (cx, _, cz) = P
        den = (bz - cz) * (ax - cx) + (cx - bx) * (az - cz)
        if abs(den) < 1e-9: return None
        l1 = ((bz - cz) * (x - cx) + (cx - bx) * (z - cz)) / den
        l2 = ((cz - az) * (x - cx) + (ax - cx) * (z - cz)) / den
        if l1 < -1e-6 or l2 < -1e-6 or l1 + l2 > 1 + 1e-6: return None
        if abs(self.n[1]) < 1e-9: return None
        return (self.d - self.n[0] * x - self.n[2] * z) / self.n[1]

    @property
    def slippery(self):
        return slippery(self.el, self.surface)


def rot_matrix(rx, ry, rz):
    """v' = Rz Ry Rx v (three.js Euler 'ZYX', as placeProp)."""
    cx, sx = math.cos(rx), math.sin(rx); cy, sy = math.cos(ry), math.sin(ry); cz, sz = math.cos(rz), math.sin(rz)
    Rx = ((1, 0, 0), (0, cx, -sx), (0, sx, cx))
    Ry = ((cy, 0, sy), (0, 1, 0), (-sy, 0, cy))
    Rz = ((cz, -sz, 0), (sz, cz, 0), (0, 0, 1))
    mul = lambda A, B: tuple(tuple(sum(A[i][k] * B[k][j] for k in range(3)) for j in range(3)) for i in range(3))
    return mul(Rz, mul(Ry, Rx))


_prop_cache = {}


def prop_collision(ptype):
    """props/<type>.bin -> (walls, floors) in model units: [(corners, flags +0x12, value +0x13)], [(corners, surface)]."""
    if ptype in _prop_cache: return _prop_cache[ptype]
    walls, floors = [], []
    path = os.path.join(MODELS, 'props', '%04X.bin' % ptype)
    if os.path.exists(path):
        b = open(path, 'rb').read()
        if len(b) >= 0x58 and b[0x1C] == 1:
            def table(off, header, size):
                if off + 4 > len(b): return []
                n = min(struct.unpack_from('>I', b, off)[0], (len(b) - off - header) // size)
                return [off + header + i * size for i in range(max(0, n))]
            wt, ft = struct.unpack_from('>II', b, 0x4C)
            for o in table(wt, 4, 0x16):
                v = struct.unpack_from('>9h', b, o)
                walls.append((tuple(tuple(v[3 * k:3 * k + 3]) for k in range(3)), b[o + 0x12], b[o + 0x13]))
            for o in table(ft, 16, 0x18):
                v = struct.unpack_from('>9h', b, o)
                floors.append((tuple(tuple(v[3 * k:3 * k + 3]) for k in range(3)), b[o + 0x12]))
    _prop_cache[ptype] = (walls, floors)
    return walls, floors


def parse_props(setup):
    props = []
    if len(setup) < 4: return props
    for i in range(struct.unpack_from('>I', setup, 0)[0]):
        o = 4 + 0x30 * i
        if o + 0x30 > len(setup): break
        x, y, z, s = struct.unpack_from('>4f', setup, o)
        rx, ry, rz = struct.unpack_from('>3f', setup, o + 0x18)
        ptype, pid = struct.unpack_from('>hH', setup, o + 0x28)
        props.append(dict(index=i, pos=(x, y, z), scale=s, rot=(rx, ry, rz), type=ptype, id=pid))
    return props


def prop_label(p):
    name = PROP_NAMES.get(p['type'])
    return 'prop 0x%x%s #%d' % (p['type'], ' (%s)' % name if name else '', p['index'])


def load_map(mapdir):
    d = os.path.join(MODELS, mapdir)
    walls, floors = [], []
    if os.path.exists(os.path.join(d, 'walls.bin')):
        for k, rec in enumerate(read_cells(open(os.path.join(d, 'walls.bin'), 'rb').read())):
            v = struct.unpack_from('>9h', rec, 0)
            walls.append(Wall(tuple(tuple(map(float, v[3 * i:3 * i + 3])) for i in range(3)), 'map wall %d' % k,
                              side=rec[0x14], code=rec[0x15]))
    if os.path.exists(os.path.join(d, 'floors.bin')):
        for k, rec in enumerate(read_cells(open(os.path.join(d, 'floors.bin'), 'rb').read())):
            v = struct.unpack_from('>9h', rec, 0)
            P = tuple((v[i] / 6, v[3 + i] / 6, v[6 + i] / 6) for i in range(3))
            floors.append(Floor(P, rec[0x14], 'map floor %d' % k))
    props = parse_props(open(os.path.join(d, 'setup.bin'), 'rb').read()) if os.path.exists(os.path.join(d, 'setup.bin')) else []
    for p in props:
        pw, pf = prop_collision(p['type'])
        if not pw and not pf: continue
        R = rot_matrix(*(math.radians(a) for a in p['rot'])); s = p['scale']; T = p['pos']
        place = lambda c: tuple(sum(R[i][k] * c[k] * s for k in range(3)) + T[i] for i in range(3))
        lab = prop_label(p)
        for k, (c, flags, value) in enumerate(pw):
            walls.append(Wall(tuple(place(q) for q in c), '%s wall %d' % (lab, k), 'prop', flags, value))
        for k, (c, surf) in enumerate(pf):
            floors.append(Floor(tuple(place(q) for q in c), surf, '%s floor %d' % (lab, k)))
    # actors (setup.bin) and enemies (spawners.bin) whose models have collision walls, in the rest pose
    placed = []
    if os.path.exists(os.path.join(d, 'setup.bin')):
        for a in parse_setup_actors(open(os.path.join(d, 'setup.bin'), 'rb').read()):
            model = SETUP_ACTOR_MODELS.get(a['actor'])
            if model is not None:
                placed.append((model, a['pos'], a['yaw'], ACTOR_SCALE * (a['scale'] or 1),
                               '%s #%d' % (ACTOR_NAMES.get(a['actor'], 'actor %d' % a['actor']), a['index'])))
    if os.path.exists(os.path.join(d, 'spawners.bin')):
        for e in parse_spawners(open(os.path.join(d, 'spawners.bin'), 'rb').read()):
            actor, model = ENEMY_TYPES[e['type']] if e['type'] < len(ENEMY_TYPES) else (0, 0)
            if model:
                placed.append((model, e['pos'], e['yaw'] & 0xFFF, ACTOR_SCALE * ((e['scale'] or ENEMY_SCALE_ONE) / ENEMY_SCALE_ONE),
                               'enemy %s #%d' % (ACTOR_NAMES.get(actor, 'type %d' % e['type']), e['index'])))
    for model, pos, yaw, s, lab in placed:
        aw = actor_walls(model)
        if not aw: continue
        a = yaw / 4096 * 2 * math.pi
        ca, sa = math.cos(a), math.sin(a)
        place = lambda c: (pos[0] + s * (ca * c[0] + sa * c[2]), pos[1] + s * c[1], pos[2] + s * (-sa * c[0] + ca * c[2]))
        for k, c in enumerate(aw):
            walls.append(Wall(tuple(place(q) for q in c), 'actor %s wall %d' % (lab, k), 'actor'))
    for i, w in enumerate(walls): w.idx = i
    return walls, floors, props


ACTOR_SCALE = 0.15                 # js/dk64_setup.js placeActor / placeEnemy
ENEMY_SCALE_ONE = 50


def js_table(name, pattern):
    try:
        src = open(os.path.join(VIEWER, 'js', 'dk64_object_list.js'), encoding='utf8').read()
        body = src[src.index('const ' + name):]
        return re.findall(pattern, body[:body.index('};' if pattern.startswith(r'^\s*(\d+):') else '];')], re.M)
    except (OSError, ValueError):
        return []


SETUP_ACTOR_MODELS = {int(a): int(m) for a, m in js_table('DK64_Setup_Actor_Models', r'^\s*(\d+):\s*(\d+)')}
ENEMY_TYPES = [(int(a), int(m)) for a, m in js_table('DK64_Enemy_Types', r'\[\s*(\d+)\s*,\s*(\d+)\s*\]')]
ACTOR_NAMES = {i: n for i, n in enumerate(js_table('DK64_Actor_Names', r'^\s*"([^"]*)",'))}


def parse_setup_actors(setup):
    """setup.bin actors (js/dk64_setup.js parseDK64Setup): 0x38 records after the props and a 0x24 list."""
    out = []
    if len(setup) < 4: return out
    o = 4 + 0x30 * struct.unpack_from('>I', setup, 0)[0]
    if o + 4 > len(setup): return out
    o += 4 + 0x24 * struct.unpack_from('>I', setup, o)[0]
    if o + 4 > len(setup): return out
    for i in range(struct.unpack_from('>I', setup, o)[0]):
        a = o + 4 + 0x38 * i
        if a + 0x38 > len(setup): break
        x, y, z, s = struct.unpack_from('>4f', setup, a)
        yaw, actor = struct.unpack_from('>hh', setup, a + 0x30)
        out.append(dict(index=i, pos=(x, y, z), scale=s, yaw=yaw, actor=actor + 0x10))
    return out


def parse_spawners(buf):
    """spawners.bin enemies (js/dk64_setup.js parseDK64Spawners; fences skipped)."""
    out = []
    if len(buf) < 2: return out
    o = 2
    for _ in range(struct.unpack_from('>H', buf, 0)[0]):
        o += 2 + 6 * struct.unpack_from('>H', buf, o)[0]
        o += 2 + 10 * struct.unpack_from('>H', buf, o)[0]
        o += 4
    if o + 2 > len(buf): return out
    count = struct.unpack_from('>H', buf, o)[0]; o += 2
    for i in range(count):
        if o + 0x16 > len(buf): break
        out.append(dict(index=i, type=buf[o], yaw=struct.unpack_from('>H', buf, o + 2)[0],
                        pos=struct.unpack_from('>3h', buf, o + 4), scale=buf[o + 0xF]))
        o += 0x16 + 2 * buf[o + 0x11]
    return out


_actor_cache = {}


def actor_walls(model):
    """actors/<model>.bin collision walls (js/dk64_map.js parseDK64ActorCollision): header +0x0C list,
    f32 (x, y, z)[3], u32 group, s32 bone (+ the bone's rest offset); the game copies them transposed
    (func_global_asm_8066E2C0) and builds them like prop walls (8066EE50)."""
    if model in _actor_cache: return _actor_cache[model]
    out = []
    path = os.path.join(MODELS, 'actors', '%04X.bin' % model)
    if os.path.exists(path):
        b = open(path, 'rb').read()
        try:
            base, off_c, off_e = struct.unpack_from('>I', b, 0)[0], struct.unpack_from('>I', b, 0xC)[0], struct.unpack_from('>I', b, 0x10)[0]
            if off_c:
                start = off_c - base + 0x28
                end = off_e - base + 0x28 if off_e else len(b)
                # bones: rest offsets summed down the parent chain
                bones, nb, bp = [], b[0x20], struct.unpack_from('>I', b, 8)[0]
                if bp:
                    bb = bp - base + 0x28
                    for i in range(nb):
                        q = bb + 0x10 * i
                        if q + 0x10 > len(b): break
                        par = b[q]; p = bones[par] if par < i else (0.0, 0.0, 0.0)
                        bones.append(tuple(p[k] + struct.unpack_from('>f', b, q + 4 + 4 * k)[0] for k in range(3)))
                o = start + 8
                def count(size):
                    nonlocal o
                    if o + 4 > end: return 0
                    n = min(struct.unpack_from('>I', b, o)[0], (end - o - 4) // size); o += 4
                    return n
                o += 0x14 * count(0x14)          # hit spheres
                o += 0x10 * count(0x10)          # points
                for i in range(count(0x2C)):
                    f = struct.unpack_from('>9f', b, o)
                    bone = struct.unpack_from('>i', b, o + 0x28)[0]
                    off = bones[bone >> 6] if bone >= 0 and (bone >> 6) < len(bones) else (0.0, 0.0, 0.0)
                    out.append(tuple(tuple(f[3 * k + j] + off[j] for j in range(3)) for k in range(3)))
                    o += 0x2C
        except struct.error:
            out = []
    _actor_cache[model] = out
    return out


class Grid:
    def __init__(self, items):
        self.cells = defaultdict(list)
        for it in items:
            for cx in range(int(math.floor(it.x0 / CELL)), int(math.floor(it.x1 / CELL)) + 1):
                for cz in range(int(math.floor(it.z0 / CELL)), int(math.floor(it.z1 / CELL)) + 1):
                    self.cells[(cx, cz)].append(it)

    def near(self, x0, z0, x1, z1):
        out = {}
        for cx in range(int(math.floor(x0 / CELL)), int(math.floor(x1 / CELL)) + 1):
            for cz in range(int(math.floor(z0 / CELL)), int(math.floor(z1 / CELL)) + 1):
                for it in self.cells.get((cx, cz), ()):
                    out[id(it)] = it
        return out.values()


# ---------------------------------------------------------------- geometry

def pt_seg(px, pz, a, b):
    ex, ez = b[0] - a[0], b[1] - a[1]
    L2 = ex * ex + ez * ez
    t = 0.0 if L2 < 1e-12 else max(0.0, min(1.0, ((px - a[0]) * ex + (pz - a[1]) * ez) / L2))
    qx, qz = a[0] + t * ex, a[1] + t * ez
    return math.hypot(px - qx, pz - qz), (qx, qz)


def tri_dist(P, T):
    """3D distance from point P to triangle T (closest point by Voronoi region)."""
    a, b, c = T
    ab = (b[0] - a[0], b[1] - a[1], b[2] - a[2]); ac = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
    ap = (P[0] - a[0], P[1] - a[1], P[2] - a[2])
    dot = lambda u, v: u[0] * v[0] + u[1] * v[1] + u[2] * v[2]
    d1, d2 = dot(ab, ap), dot(ac, ap)
    if d1 <= 0 and d2 <= 0: return math.dist(P, a)
    bp = (P[0] - b[0], P[1] - b[1], P[2] - b[2])
    d3, d4 = dot(ab, bp), dot(ac, bp)
    if d3 >= 0 and d4 <= d3: return math.dist(P, b)
    vc = d1 * d4 - d3 * d2
    if vc <= 0 and d1 >= 0 and d3 <= 0:
        t = d1 / (d1 - d3); return math.dist(P, (a[0] + t * ab[0], a[1] + t * ab[1], a[2] + t * ab[2]))
    cp = (P[0] - c[0], P[1] - c[1], P[2] - c[2])
    d5, d6 = dot(ab, cp), dot(ac, cp)
    if d6 >= 0 and d5 <= d6: return math.dist(P, c)
    vb = d5 * d2 - d1 * d6
    if vb <= 0 and d2 >= 0 and d6 <= 0:
        t = d2 / (d2 - d6); return math.dist(P, (a[0] + t * ac[0], a[1] + t * ac[1], a[2] + t * ac[2]))
    va = d3 * d6 - d5 * d4
    if va <= 0 and d4 - d3 >= 0 and d5 - d6 >= 0:
        t = (d4 - d3) / ((d4 - d3) + (d5 - d6))
        return math.dist(P, (b[0] + t * (c[0] - b[0]), b[1] + t * (c[1] - b[1]), b[2] + t * (c[2] - b[2])))
    den = 1 / (va + vb + vc); v_ = vb * den; w_ = vc * den
    return math.dist(P, (a[0] + ab[0] * v_ + ac[0] * w_, a[1] + ab[1] * v_ + ac[1] * w_, a[2] + ab[2] * v_ + ac[2] * w_))


def seg_seg(s1, s2):
    """distance and closest points of two 2D segments (0 when they cross)."""
    (a, b), (c, d) = s1, s2
    def cross(o, p, q): return (p[0] - o[0]) * (q[1] - o[1]) - (p[1] - o[1]) * (q[0] - o[0])
    d1, d2, d3, d4 = cross(c, d, a), cross(c, d, b), cross(a, b, c), cross(a, b, d)
    if ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0)) and d1 and d2 and d3 and d4:
        return 0.0, a, a
    best = None
    for p, (u, v), first in ((a, s2, True), (b, s2, True), (c, s1, False), (d, s1, False)):
        dist, q = pt_seg(p[0], p[1], u, v)
        if best is None or dist < best[0]:
            best = (dist, p, q) if first else (dist, q, p)
    return best


class Scene:
    def __init__(self, walls, floors):
        self.walls, self.floors = walls, floors
        self.wgrid, self.fgrid = Grid(walls), Grid(floors)

    def floors_at(self, x, z):
        out = []
        for f in self.fgrid.near(x, z, x, z):
            if f.el is None: continue
            y = f.height(x, z)
            if y is not None: out.append((y, f))
        return out

    def buried(self, x, z, y, room=BURIED_ROOM):
        """is a floor at height y covered by another standable floor less than `room` above it? (e.g. DK Isles
        prop 0x286 #26's floor 13 under map floor 527: no Kong stands there, the floor finder takes the upper one)"""
        return any(y + 1 < fy < y + room and not steep(f) for fy, f in self.floors_at(x, z))

    def floor_near(self, x, z, y, up=6.0, down=12.0, skip=None):
        """the floor Diddy would be on at (x, z) coming from height y: highest at most `up` above y."""
        best = None
        for fy, f in self.floors_at(x, z):
            if skip and skip(f): continue
            if y - down <= fy <= y + up and (best is None or fy > best[0]): best = (fy, f)
        return best

    def floor_choice(self, x, z, y):
        """The floor a Kong at height y lands on at (x, z) (func_global_asm_80667180): the highest map floor
        and the highest prop floor no more than 10 above y + 4 (80666FC8); with both, the prop floor wins
        when it is at least as close to y + 4. -> (height, Floor) or None."""
        ref = y + 4.0
        best_map = best_prop = None
        for fy, f in self.floors_at(x, z):
            if fy > ref + 10 or fy < y - 60: continue
            if f.src.startswith('map'):
                if best_map is None or fy > best_map[0]: best_map = (fy, f)
            elif best_prop is None or fy > best_prop[0]: best_prop = (fy, f)
        if best_map and best_prop:
            return best_prop if abs(best_prop[0] - ref) <= abs(best_map[0] - ref) else best_map
        return best_map or best_prop

    def clearance(self, x, z, h, cap=R_STAND + 1, skip=(), feet=None, body=BODY_H):
        """how big a sphere centred at height h over (x, z) can be without a push (capped), and the nearest
        wall: every wall by 3D distance when it would push there (Wall.push_dist). The feet are at
        h - body, FEET_OFFSET from the sphere unless given."""
        if feet is None: feet = (x + FEET_OFFSET[0], z + FEET_OFFSET[1])   # (no facing here: SPHERE_FWD left out)
        best, who = cap, None
        for w in self.wgrid.near(x - cap, z - cap, x + cap, z + cap):
            if w.idx in skip: continue
            if w.x0 - best > x or w.x1 + best < x or w.z0 - best > z or w.z1 + best < z: continue
            if w.ylo - best > h or w.yhi + best < h: continue
            dd = w.push_dist(x, z, h - body, best, feet, body)
            if dd < best: best, who = dd, w
        return best, who


def pair_gap(A, B, h):
    best = None
    for s1 in A.slice(h):
        for s2 in B.slice(h):
            r = seg_seg(s1, s2)
            if best is None or r[0] < best[0]: best = r
    return best


def probe(scene, mx, mz, y, nx, nz):
    """walk from the gap along (nx, nz) in 1-unit steps, following the floor:
    -> (status, units, slippery floor seen); status 'stand' (standing room reached), 'crouch' (crouch-only
    for all PROBE units) or 'blocked' (no floor, or clearance below the crouch radius)."""
    slip = False
    t = 1.0
    while t <= PROBE:
        x, z = mx + nx * t, mz + nz * t
        fl = scene.floor_near(x, z, y)
        if fl is None: return 'blocked', t, slip
        y = fl[0]
        c, _ = scene.clearance(x, z, y + BODY_H, cap=R_STAND + 0.5)
        if c < R_CROUCH: return 'blocked', t, slip
        slip = slip or fl[1].slippery
        if c >= R_STAND: return 'stand', t, slip
        t += 1.0
    return 'crouch', PROBE, slip


def find_gaps(scene):
    walls = scene.walls
    spots = []
    for A in walls:
        for B in scene.wgrid.near(A.x0 - WMAX, A.z0 - WMAX, A.x1 + WMAX, A.z1 + WMAX):
            if B.idx <= A.idx: continue
            if B.x0 - A.x1 >= WMAX or A.x0 - B.x1 >= WMAX or B.z0 - A.z1 >= WMAX or A.z0 - B.z1 >= WMAX: continue
            lo, hi = max(A.ylo, B.ylo) - 2, min(A.yhi, B.yhi) + 10
            if lo >= hi: continue
            n = max(2, min(40, int((hi - lo) / 3) + 1))
            tried = set()
            for k in range(n):
                hs = lo + (hi - lo) * (k + 0.5) / n
                g = pair_gap(A, B, hs)
                if g is None or not (WMIN - 1.5 <= g[0] < WMAX + 1.5): continue
                mx, mz = (g[1][0] + g[2][0]) / 2, (g[1][1] + g[2][1]) / 2
                for fy, f in scene.floors_at(mx, mz):
                    if abs(fy + BODY_H - hs) > (hi - lo) / n + 3: continue
                    # settle on the floor under the gap centre
                    h = fy + BODY_H
                    for _ in range(3):
                        g = pair_gap(A, B, h)
                        if g is None: break
                        mx, mz = (g[1][0] + g[2][0]) / 2, (g[1][1] + g[2][1]) / 2
                        fl = scene.floor_near(mx, mz, h - BODY_H, up=2.0, down=2.0)
                        if fl is None: g = None; break
                        h, f = fl[0] + BODY_H, fl[1]
                    if g is None: continue
                    key = (round(mx), round(mz), round(h))
                    if key in tried: continue
                    tried.add(key)
                    w = g[0]
                    if not (WMIN <= w < WMAX): continue
                    c, who = scene.clearance(mx, mz, h, cap=R_STAND + 1)
                    # crouching fits, standing does not, and both walls of the pair push here (3D, side, filter)
                    if c < R_CROUCH or c >= R_STAND or not (w / 2 - 0.25 <= c <= w / 2 + 0.5): continue
                    ex, ez = g[2][0] - g[1][0], g[2][1] - g[1][1]
                    L = math.hypot(ex, ez)
                    nx, nz = -ez / L, ex / L
                    side1 = probe(scene, mx, mz, h - BODY_H, nx, nz)
                    side2 = probe(scene, mx, mz, h - BODY_H, -nx, -nz)
                    if any(sd[0] == 'blocked' and sd[1] <= PROBE_MIN for sd in (side1, side2)): continue
                    stand = (side1[0] == 'stand') + (side2[0] == 'stand')
                    kind = ('corridor', 'pocket', 'passage')[stand]
                    spots.append(dict(x=mx, y=h - BODY_H, z=mz, width=w, kind=kind, walls=(A, B),
                                      floor=f, slip=f.slippery or side1[2] or side2[2],
                                      sides=(side1, side2), dir=(nx, nz)))
    # merge: narrowest spot of each cluster
    spots.sort(key=lambda s: s['width'])
    kept = []
    for s in spots:
        if any(abs(s['x'] - k['x']) < MERGE and abs(s['z'] - k['z']) < MERGE and abs(s['y'] - k['y']) < 6 for k in kept):
            for k in kept:
                if abs(s['x'] - k['x']) < MERGE and abs(s['z'] - k['z']) < MERGE and abs(s['y'] - k['y']) < 6:
                    k['merged'] = k.get('merged', 1) + 1
                    break
            continue
        kept.append(s)
    kept.sort(key=lambda s: -s['width'])
    return kept


# ---------------------------------------------------------------- leaning prop walls

CROSS_STEP = 0.25                  # sampling along an approach line
CROSS_OUT = 14.0                   # start this far out from the wall sample (horizontally)
CROSS_IN = 12.0                    # and walk this far past it
STEEP = 60.0                       # floors steeper than this (deg) aren't followed (the stump's sides are 79)
CROUCH_STEP = 3.5                  # max crouch-slide step per update kept (logged slides: 2.0-3.2 at the stump)
WALK_STEP = 3.47                   # standing walk/run step per update (logs)
CROSS_KONGS = ((CROUCH, R_CROUCH, BODY_H),) + KONGS
MAP_LEAN = 15.0                    # map walls leaning back less than this (deg) aren't tried (crouch band > 4.2)
CROSS_MERGE = 12.0                 # map wall crossings starting closer than this are one spot


def steep(f):
    return f.el is not None and (0x400 - f.el) * 360 / 4096 > STEEP


def cross_line(scene, w, q):
    """Walk a sphere at the wall w along the horizontal through wall point q, from its front side inwards,
    following the floor. -> (start, end, {Kong: longest run of pushed samples before the centre is past the
    wall's plane, i.e. the distance one update must cover to get through; inf if it never gets through})
    or None without a floor to start from."""
    mx, mz = w.fn[0], w.fn[2]
    L = math.hypot(mx, mz)
    if L < 1e-6: return None
    mx, mz = mx / L, mz / L
    sx, sz = q[0] + mx * CROSS_OUT, q[2] + mz * CROSS_OUT
    want = q[1] - BODY_H
    cand = [(abs(fy - want), fy) for fy, f in scene.floors_at(sx, sz)
            if not steep(f) and abs(fy - want) < 8 and not scene.buried(sx, sz, fy)]
    if not cand: return None
    fy = min(cand)[1]
    samples = []                    # (horizontal distance, clearance, centre past the plane through the triangle)
    prev, crossed = {}, {}
    t = 0.0
    while t <= CROSS_OUT + CROSS_IN:
        x, z = sx - mx * t, sz - mz * t
        fl = scene.floor_near(x, z, fy, up=6 * CROSS_STEP + 0.5, down=4.0, skip=steep)
        if fl is None: break
        fy = fl[0]
        cl = {}
        for body in {k[2] for k in CROSS_KONGS}:
            cx, cy, cz = sphere_at(fl, x, z, mx, mz, body)
            c, _ = scene.clearance(cx, cz, cy, cap=max(k[1] for k in CROSS_KONGS) + 0.5, body=cy - fy, feet=(x, z))
            if body in prev and w.crossed_inside(prev[body], (cx, cy, cz)): crossed[body] = True
            prev[body] = (cx, cy, cz)
            cl[body] = (c, crossed.get(body, False) and w.fplane(cx, cy, cz) < -1.0)
        samples.append((t, cl, (x, fy, z)))
        t += CROSS_STEP
    if not samples: return None
    need = {}
    for name, r, body in CROSS_KONGS:
        if samples[0][1][body][0] < r: need[name] = None; continue      # can't even stand at the start
        run = longest = 0.0
        through = False
        for t, cl, _ in samples:
            c, past = cl[body]
            if c < r:
                run += CROSS_STEP; longest = max(longest, run)
            else:
                run = 0.0
                if past: through = True; break
        need[name] = longest if through else math.inf
    end = next((p for t, cl, p in samples if cl[BODY_H][1] and cl[BODY_H][0] >= R_CROUCH), samples[-1][2])
    return samples[0][2], end, need


SLIDE_START = 3.47                 # crouch slide: starts at the run speed (per update; logs)
SLIDE_DECEL = 0.125                # and loses this much per update (logged slide steps 2.63, 2.51, 2.38, 2.26...)
# The wall spheres follow the drawn model (func_global_asm_80671880: model-space sphere x the actor's model matrix,
# rebuilt every update by 80665FB4), the feet gate uses the actor position. Normally the sphere is SPHERE_FWD ahead
# of the feet along the facing (kong_data sphere z 2.02 x 0.15; walk log 20261027_171159). The model can also be
# tilted to the floor's slope (sphere_at), and its spheres sometimes go a few updates without being recomputed
# (ledge_info +0x7C behind +0x80; logs 20261027_163253 / _172738), leaving them behind the feet - not modelled.
# FEET_OFFSET: an extra feet-minus-sphere offset to try, 0 unless given with --offset=dx,dz.
SPHERE_FWD = 0.3


def sphere_at(fl, fx, fz, mx, mz, body):
    """Where a Kong's wall sphere is with the feet at (fx, floor, fz) moving -(mx, mz): the model is tilted to the
    floor (renderActor's slope tilt), so the sphere sits `body` up the floor normal, not straight up: on a slope
    it is body * sin(slope) towards downhill (logs: Fungi stump ground 7.4 deg -> (0, -1.2); Japes building #82
    roof 24.7 deg -> (-1.9, -3.1); flat ground 0; median error 0.06-0.3). Plus SPHERE_FWD ahead and FEET_OFFSET.
    -> (sphere x, sphere centre y, sphere z)"""
    n = fl[1].n
    L = math.sqrt(n[0] * n[0] + n[1] * n[1] + n[2] * n[2]) or 1.0
    k = body / L if n[1] >= 0 else -body / L
    return (fx + k * n[0] - mx * SPHERE_FWD - FEET_OFFSET[0], fl[0] + k * n[1],
            fz + k * n[2] - mz * SPHERE_FWD - FEET_OFFSET[1])
FEET_OFFSET = next((tuple(float(v) for v in a.split('=', 1)[1].split(',')) for a in sys.argv if a.startswith('--offset=')),
                   (0.0, 0.0))
START_SPACING = 0.25               # crouch start positions swept along the approach


def slide(scene, w, sx, sz, mx, mz, y, steps, r, body=BODY_H):
    """Move a Kong from (sx, y, sz) in the direction -(mx, mz) by `steps` (one per update): floor choice as the
    game, the sphere (radius r) placed by sphere_at. -> 'in' (centre through the triangle and past its plane),
    'climb' (lands on a steep floor of the wall's prop), 'buried' (on a floor under another, Scene.buried),
    'pushed', 'fall' or 'stopped'."""
    key = w.src.split(' wall')[0] + ' floor'
    t = 0.0
    prev, crossed = None, False
    for s in steps:
        t += s
        fx, fz = sx - mx * t, sz - mz * t
        fl = scene.floor_choice(fx, fz, y)
        if fl is None: return 'fall'
        if fl[1].src.startswith(key) and steep(fl[1]): return 'climb'
        y = fl[0]
        # still in front of the wall: on a floor no Kong can be on (once inside a prop, its top is above him)
        if w.fplane(fx, y, fz) > 0 and scene.buried(fx, fz, y): return 'buried'
        cx, cy, cz = sphere_at(fl, fx, fz, mx, mz, body)
        c, _ = scene.clearance(cx, cz, cy, cap=r + 0.5, feet=(fx, fz), body=cy - y)
        if c < r: return 'pushed'
        crossed = crossed or (prev is not None and w.crossed_inside(prev, (cx, cy, cz)))
        prev = (cx, cy, cz)
        if crossed and w.fplane(cx, cy, cz) < -1.0: return 'in'
    return 'stopped'


def crossing_odds(scene, w, start, mx, mz):
    """Sweep where the slide / walk starts: the fraction of starts that get through, crouch-sliding (r 6.5,
    SLIDE_START slowing by SLIDE_DECEL) and walking at WALK_STEP for each standing Kong (KONGS)."""
    sx, fy0, sz = start
    # standing Kongs walk in from the start up to where their sphere is pushed; the crouch may begin anywhere there
    reach = 0.0
    while reach < CROSS_OUT:
        fx, fz = sx - mx * reach, sz - mz * reach
        fl = scene.floor_choice(fx, fz, fy0)
        if fl is None: break
        cx, cy, cz = sphere_at(fl, fx, fz, mx, mz, BODY_H)
        c, _ = scene.clearance(cx, cz, cy, cap=R_STAND + 0.5, feet=(fx, fz), body=cy - fl[0])
        if c < R_STAND: break
        reach += START_SPACING
    starts = [k * START_SPACING for k in range(max(1, int(reach / START_SPACING)))]
    slide_steps = [SLIDE_START - SLIDE_DECEL * k for k in range(int(SLIDE_START / SLIDE_DECEL))]
    odds, outcome = {}, defaultdict(int)
    def run(t0, steps, r, body):
        fx, fz = sx - mx * t0, sz - mz * t0
        fl = scene.floor_choice(fx, fz, fy0)
        return slide(scene, w, fx, fz, mx, mz, fl[0] if fl else fy0, steps, r, body) if fl else 'fall'
    res = [run(t0, slide_steps, R_CROUCH, BODY_H) for t0 in starts]
    for x in res: outcome[x] += 1
    odds[CROUCH] = res.count('in') / len(res)
    walk = [WALK_STEP] * 12
    for name, r, body in KONGS:
        res = [run(k * START_SPACING, walk, r, body) for k in range(int(WALK_STEP / START_SPACING) + 1)]
        odds[name] = res.count('in') / len(res)
    return odds, dict(outcome), len(starts)


def leaning_map_wall(w):
    """a map wall leaning back (front normal pointing up) at least MAP_LEAN: candidates for a map wall crossing"""
    return w.kind == 'map' and w.active and w.mode == 1 and w.fn[1] > 0 and w.elev >= MAP_LEAN


def wall_samples(w):
    """points on the wall to aim a crossing at: prop walls their centroid and three inner points; map walls (often
    tall cliffs) three points along horizontal slices at body height above the bottom and a few heights above it"""
    a, b, c = w.P
    if w.kind != 'map':
        return [tuple(wa * a[i] + wb * b[i] + wc * c[i] for i in range(3))
                for wa, wb, wc in ((1 / 3, 1 / 3, 1 / 3), (2 / 3, 1 / 6, 1 / 6), (1 / 6, 2 / 3, 1 / 6), (1 / 6, 1 / 6, 2 / 3))]
    out = []
    h = w.ylo + BODY_H
    while h < w.yhi + BODY_H and len(out) < 12:
        for (p, q) in w.slice(h):
            out += [(p[0] + t * (q[0] - p[0]), h, p[1] + t * (q[1] - p[1])) for t in (0.2, 0.5, 0.8)]
        h += 8.0
    return out


def find_crossings(scene):
    """Leaning walls a crouch slide gets through: mode 2 prop / actor walls and leaning map walls (leaning_map_wall)
    whose push band (cross_line) is short enough for the crouch sphere, then the slide simulated update by update
    (crossing_odds). Map wall crossings closer than CROSS_MERGE are merged. Sorted: Diddy-only first, then by the
    crouch odds."""
    best = {}
    # walkable floors with the same corners as a wall (a slope listed in floors.bin and walls.bin, e.g. DK Isles
    # wall 1002 / floor 1085): Diddy can end up standing on them rather than going in, so crossings name them.
    # Steeper twins (the jugs stump's sides, 79 deg) are left to the slide's floor choice ('climb').
    corners = lambda P: tuple(sorted(tuple(round(c) for c in p) for p in P))
    floor_twins = defaultdict(list)
    for f in scene.floors:
        if f.el is not None and not steep(f): floor_twins[corners(f.P)].append(f)
    for w in scene.walls:
        if not (w.prop and w.mode == 2 and not w.touch) and not leaning_map_wall(w): continue
        mx, mz = w.fn[0], w.fn[2]
        L = math.hypot(mx, mz)
        if L < 1e-6: continue
        mx, mz = mx / L, mz / L
        for q in wall_samples(w):
            res = cross_line(scene, w, q)
            if res is None: continue
            start, end, need = res
            if need[CROUCH] is None or need[CROUCH] > CROUCH_STEP: continue
            odds, outcome, n = crossing_odds(scene, w, start, mx, mz)
            if odds[CROUCH] <= 0: continue
            key = w.src if w.kind == 'map' else w.src.split(' wall')[0]
            spot = dict(wall=w, start=start, end=end, need=need, odds=odds, outcome=outcome, starts=n, prop=key,
                        twins=floor_twins.get(corners(w.P), []))
            rank = lambda s: (not diddy_only(s), -s['odds'][CROUCH])
            if key not in best or rank(spot) < rank(best[key]):
                best[key] = spot
    out = []
    for s in sorted(best.values(), key=lambda s: (not diddy_only(s), -s['odds'][CROUCH])):
        if s['wall'].kind == 'map' and any(o['wall'].kind == 'map' and math.dist(o['start'], s['start']) < CROSS_MERGE
                                           for o in out):
            continue
        out.append(s)
    return out


def fmt_need(v):
    return 'never' if v is None or v == math.inf else '%.2f' % v


def diddy_only(s):
    return max(s['odds'][n] for n, _, _ in KONGS) == 0


def describe_crossing(s):
    w = s['wall']; need = s['need']; odds = s['odds']
    return (('UNDERWATER (surface y %d): ' % s['water'] if s.get('water') is not None else '') + '%s  crouch slide gets in from %d%% of %d starts (%s) | walking in: %s  %s\n'
            '      push band to jump: crouch %s | %s\n'
            '      wall: %s (normal %.1f deg above horizontal, %s)\n'
            '      from (%.1f, %.1f, %.1f) to (%.1f, %.1f, %.1f)'
            % (s['prop'], round(100 * odds[CROUCH]), s['starts'],
               ', '.join('%s %d' % kv for kv in sorted(s['outcome'].items())),
               ', '.join('%s %d%%' % (n, round(100 * odds[n])) for n, _, _ in KONGS),
               'DIDDY-ONLY' if diddy_only(s) else '(a standing Kong gets in too)',
               fmt_need(need[CROUCH]), ', '.join('%s %s' % (n, fmt_need(need[n])) for n, _, _ in KONGS),
               w.src, w.elev, 'map wall: blocks only with the feet in front of its plane' if w.kind == 'map'
               else 'mode 2: blocks only with the feet 2.625+ in front of its plane', *s['start'], *s['end'])
            + ''.join('\n      CHECK: the wall is also %s (same triangle, %.0f deg slope): a Kong may stand on it instead'
                      % (f.src, (0x400 - f.el) * 360 / 4096 if f.el is not None else 90) for f in s.get('twins', ())))


# ---------------------------------------------------------------- explicit prop check

def check_prop(scene, props, ptype, pos, scale, tol=1.0):
    """Local flood fill around one placed prop at both radii: can a sphere get from outside into its footprint?"""
    lines = []
    p = next((q for q in props if q['type'] == ptype and abs(q['pos'][0] - pos[0]) < tol and abs(q['pos'][2] - pos[2]) < tol), None)
    if p is None:
        return ['prop 0x%x near (%.1f, %.1f, %.1f): not in this map\'s setup' % (ptype, *pos)]
    lab = prop_label(p)
    mine = [w for w in scene.walls if w.src.startswith(lab + ' ')]
    lines.append('%s at (%.1f, %.1f, %.1f) scale %.2f rot (%.0f, %.0f, %.0f): %d walls, height %.1f..%.1f'
                 % (lab, *p['pos'], p['scale'], *p['rot'], len(mine),
                    min(w.ylo for w in mine) if mine else 0, max(w.yhi for w in mine) if mine else 0))
    if not mine: return lines
    x0 = min(w.x0 for w in mine); x1 = max(w.x1 for w in mine); z0 = min(w.z0 for w in mine); z1 = max(w.z1 for w in mine)
    cx, cz = (x0 + x1) / 2, (z0 + z1) / 2
    base = min(w.ylo for w in mine); top = max(w.yhi for w in mine)
    not_prop = lambda f: f.src.startswith(lab + ' ')
    # terrain (not the prop's own floors) under and around the prop
    under = [fy for xx in (x0, cx, x1) for zz in (z0, cz, z1)
             for fy, f in scene.floors_at(xx, zz) if not not_prop(f) and abs(fy - base) < 40]
    if under:
        lines.append('  terrain under the footprint: y %.1f..%.1f (prop base %.1f, top %.1f)' % (min(under), max(under), base, top))
    STEP, PAD = 0.5, 24.0
    nx_, nz_ = int((x1 - x0 + 2 * PAD) / STEP) + 1, int((z1 - z0 + 2 * PAD) / STEP) + 1
    gx = lambda i: x0 - PAD + i * STEP
    gz = lambda j: z0 - PAD + j * STEP
    # footprint: inside every wall's slice ring = inside the convex hull of the base corners
    pts = sorted({(round(q[0], 3), round(q[2], 3)) for w in mine for q in w.P})
    def hull(P):
        def half(seq):
            h = []
            for q in seq:
                while len(h) >= 2 and (h[-1][0] - h[-2][0]) * (q[1] - h[-2][1]) - (h[-1][1] - h[-2][1]) * (q[0] - h[-2][0]) <= 0: h.pop()
                h.append(q)
            return h
        lo, up = half(P), half(P[::-1])
        return lo[:-1] + up[:-1]
    H = hull(pts)
    def inside(x, z, shrink=0.0):
        for i in range(len(H)):
            a, b = H[i], H[(i + 1) % len(H)]
            ex, ez = b[0] - a[0], b[1] - a[1]
            if (ex * (z - a[1]) - ez * (x - a[0])) / math.hypot(ex, ez) < shrink: return False
        return True
    floor_y, clear = {}, {}
    for i in range(nx_):
        for j in range(nz_):
            x, z = gx(i), gz(j)
            # the terrain nearest the prop's base (rising ground can be above its top)
            cand = [(abs(fy - base), fy, f) for fy, f in scene.floors_at(x, z) if not not_prop(f) and abs(fy - base) < 40]
            if not cand: continue
            fl = min(cand, key=lambda c: c[0])[1:]
            floor_y[(i, j)] = fl[0]
            for body in {k[2] for k in CROSS_KONGS}:
                clear[(i, j, body)] = scene.clearance(x, z, fl[0] + body, cap=13.0, body=body)[0]
    modes = defaultdict(int)
    for w in mine: modes[w.mode] += 1
    lines.append('  wall modes (func_global_asm_8066D2F4): ' + ', '.join(
        '%d x mode %d' % (n, m) for m, n in sorted(modes.items())) +
        '; normals %.1f..%.1f deg above horizontal' % (min(w.elev for w in mine), max(w.elev for w in mine)))
    # sliding straight at each wall: the longest stretch where it pushes = the step that gets through
    worst = {}
    for w in mine:
        if w.mode != 2: continue
        a, b, c = w.P
        q = tuple((a[i] + b[i] + c[i]) / 3 for i in range(3))
        res = cross_line(scene, w, q)
        if res is None: continue
        for name, v in res[2].items():
            if v is not None: worst.setdefault(name, []).append(v)
    if worst:
        lines.append('  step per update needed to slide through a wall (median over its walls): ' + ', '.join(
            '%s %s' % (n, fmt_need(sorted(worst[n])[len(worst[n]) // 2])) for n, _, _ in CROSS_KONGS if n in worst) +
            '  (logged crouch slide steps 2.0-3.2, standing walk 3.47)')
    lines.append('  static flood fill (no step):')
    inner = [k for k in floor_y if inside(gx(k[0]), gz(k[1]), 0.5)]
    if inner:
        lines.append('  inside the footprint: %d floor cells, best clearance %.2f (capped at 13)'
                     % (len(inner), max(clear[k + (BODY_H,)] for k in inner)))
    for name, r, body in CROSS_KONGS:
        seen = set(); dq = deque()
        for k in floor_y:
            if (k[0] in (0, nx_ - 1) or k[1] in (0, nz_ - 1)) and clear[k + (body,)] >= r:
                seen.add(k); dq.append(k)
        while dq:
            i, j = dq.popleft()
            for k in ((i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1)):
                if k in floor_y and k not in seen and clear[k + (body,)] >= r and abs(floor_y[k] - floor_y[(i, j)]) < 3:
                    seen.add(k); dq.append(k)
        got = [k for k in inner if k in seen]
        closest = min((math.hypot(gx(k[0]) - cx, gz(k[1]) - cz) for k in seen), default=float('nan'))
        lines.append('  %-22s r %.1f: %s (closest reachable centre %.1f from the prop axis)'
                     % (name, r, 'REACHES the inside (%d cells)' % len(got) if got else 'cannot get inside', closest))
    return lines


# ---------------------------------------------------------------- picture

def write_png(path, w, h, rgb):
    raw = b''.join(b'\x00' + bytes(rgb[y * w * 3:(y + 1) * w * 3]) for y in range(h))
    def chunk(t, d): return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
    with open(path, 'wb') as fh:
        fh.write(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0))
                 + chunk(b'IDAT', zlib.compress(raw, 6)) + chunk(b'IEND', b''))


KIND_COL = {'passage': (229, 72, 77), 'pocket': (247, 160, 30), 'corridor': (62, 142, 247)}


def draw_map(path, scene, spots, mark=None):
    xs = [v for w in scene.walls for v in (w.x0, w.x1)] + [v for f in scene.floors for v in (f.x0, f.x1)]
    zs = [v for w in scene.walls for v in (w.z0, w.z1)] + [v for f in scene.floors for v in (f.z0, f.z1)]
    if not xs: return
    x0, x1, z0, z1 = min(xs) - 20, max(xs) + 20, min(zs) - 20, max(zs) + 20
    S = 1400.0 / max(x1 - x0, z1 - z0, 1)
    W, Hh = int((x1 - x0) * S) + 1, int((z1 - z0) * S) + 1
    img = bytearray([250, 250, 250]) * (W * Hh)
    def px(x, y, c):
        if 0 <= x < W and 0 <= y < Hh:
            o = (y * W + x) * 3; img[o:o + 3] = bytes(c)
    def line(a, b, c):
        ax, ay = (a[0] - x0) * S, (a[1] - z0) * S; bx, by = (b[0] - x0) * S, (b[1] - z0) * S
        n = int(max(abs(bx - ax), abs(by - ay))) + 1
        for k in range(n + 1):
            t = k / n; px(int(ax + t * (bx - ax)), int(ay + t * (by - ay)), c)
    def circle(x, z, r, c, thick=2):
        cx, cy = (x - x0) * S, (z - z0) * S
        for k in range(int(2 * math.pi * r) + 8):
            a = 2 * math.pi * k / (int(2 * math.pi * r) + 8)
            for d in range(thick): px(int(cx + (r + d) * math.cos(a)), int(cy + (r + d) * math.sin(a)), c)
    for f in scene.floors:
        if f.el is None: continue
        c = (215, 225, 240) if f.slippery else (232, 232, 232)
        for i in range(3): line((f.P[i][0], f.P[i][2]), (f.P[(i + 1) % 3][0], f.P[(i + 1) % 3][2]), c)
    for w in scene.walls:
        c = (150, 110, 60) if w.src.startswith('prop') else (110, 110, 110)
        for i in range(3):
            a, b = w.P[i], w.P[(i + 1) % 3]
            if abs(a[0] - b[0]) + abs(a[2] - b[2]) > 1e-6: line((a[0], a[2]), (b[0], b[2]), c)
    for s in spots:
        r = max(4.0, s['width'] / 2 * S)
        circle(s['x'], s['z'], r, KIND_COL[s['kind']])
        circle(s['x'], s['z'], r + 6, KIND_COL[s['kind']], 1)
    if mark:
        circle(mark[0], mark[1], 14, (40, 170, 70), 3)
    write_png(path, W, Hh, img)


# ---------------------------------------------------------------- driver

STUMP = (0x80, (1280.3, 291.5, 4594.5), 0.66)   # Fungi Forest jugs stump


def map_dirs(args):
    all_dirs = sorted(d for d in os.listdir(MODELS) if re.match(r'^[0-9A-F]{3}_', d))
    if not args: return all_dirs
    out = []
    for a in args:
        if re.match(r'^(0x)?[0-9a-fA-F]+$', a):
            n = int(a, 16) if a.lower().startswith('0x') else int(a, 16 if len(a) == 3 else 10)
            out += [d for d in all_dirs if int(d[:3], 16) == n]
        else:
            out += [d for d in all_dirs if d == a or a.upper() in d]
    return out


def describe(s):
    A, B = s['walls']
    side = lambda sd: {'stand': 'standing room at %.0f', 'crouch': 'crouch-only %.0f+',
                       'blocked': 'crouch-only, ends at %.0f'}[sd[0]] % sd[1]
    return ('(%8.1f, %7.1f, %8.1f)  width %5.2f  %-8s  sides: %s / %s%s%s\n'
            '      walls: %s  |  %s%s'
            % (s['x'], s['y'], s['z'], s['width'], s['kind'], side(s['sides'][0]), side(s['sides'][1]),
               '  slippery' if s['slip'] else '', '  (x%d merged)' % s['merged'] if s.get('merged') else '',
               A.src, B.src, '\n      floor: %s, surface %d, slope %.1f deg' % (
                   s['floor'].src, s['floor'].surface, (0x400 - (s['floor'].el or 0)) * 360 / 4096)))


def load_water(mapdir):
    """geometry.bin water surfaces (js/dk64_map.js parseDK64Water): header +0x4C -> u32 count, 0x6C-byte records,
    x / z rectangle s16 at +0x46..+0x4C, height +0x4E (the stored one; some move, e.g. Galleon's tide)."""
    path = os.path.join(MODELS, mapdir, 'geometry.bin')
    out = []
    if not os.path.exists(path): return out
    b = open(path, 'rb').read()
    try:
        table = struct.unpack_from('>I', b, 0x4C)[0]
        for i in range(struct.unpack_from('>I', b, table)[0]):
            r = table + 4 + i * 0x6C
            x0, z0, x1, z1, y = struct.unpack_from('>5h', b, r + 0x46)
            out.append((min(x0, x1), min(z0, z1), max(x0, x1), max(z0, z1), y))
    except struct.error:
        pass
    return out


UNDERWATER_MAPS = {0x2C: 99999}    # whole map underwater, no surface record (Galleon treasure chest; assumed, not checked)


def underwater(water, p):
    """the water surface above Diddy's sphere centre with the feet at p, or None"""
    hs = [y for x0, z0, x1, z1, y in water if x0 <= p[0] <= x1 and z0 <= p[2] <= z1 and y > p[1] + BODY_H]
    return max(hs) if hs else None


def run_map(mapdir):
    walls, floors, props = load_map(mapdir)
    scene = Scene(walls, floors)
    spots = find_gaps(scene) if GAPS else []
    crossings = find_crossings(scene)
    water = load_water(mapdir)
    if int(mapdir[:3], 16) in UNDERWATER_MAPS: water.append((-1e9, -1e9, 1e9, 1e9, UNDERWATER_MAPS[int(mapdir[:3], 16)]))
    for c in crossings:
        c['water'] = underwater(water, c['start']) or underwater(water, c['end'])
    crossings.sort(key=lambda c: c['water'] is not None)        # underwater ones last (no crouch-slide there)
    head = ['%s: %d walls (%d prop, %d actor), %d floors; crouch r %.1f / stand r %.1f, body at floor + %.3f'
            % (mapdir, len(walls), sum(w.kind == 'prop' for w in walls), sum(w.kind == 'actor' for w in walls),
               len(floors), R_CROUCH, R_STAND, BODY_H),
            'walls are tested as the game does (3D; map walls one-sided with their actor filter; prop / actor walls'
            ' by mode, front side and feet gate); crossings = leaning prop / actor walls a crouch slide gets through']
    if GAPS:
        head.append('gap width in [%.0f, %.0f): crouching Diddy fits, standing Diddy/Lanky (18), Tiny (19.2), '
                    'DK/Chunky (24) do not' % (WMIN, WMAX))
    if PNG:
        head.append('PNG: top-down, x right, z down; grey map walls, brown prop walls, faint floor edges (blue-ish ='
                    ' slippery); spots red = passage, orange = pocket, blue = corridor; green ring = jugs stump')
    head.append('')
    stump = None
    if int(mapdir[:3], 16) == 0x30:
        stump = check_prop(scene, props, *STUMP)
        mine = [s for s in spots if any(w.src.startswith('prop 0x80') and abs(w.P[0][0] - STUMP[1][0]) < 40
                                        and abs(w.P[0][2] - STUMP[1][2]) < 40 for w in s['walls'])]
        if GAPS: stump.append('  gap search spots on the stump\'s walls: %d' % len(mine) + ''.join('\n    ' + describe(s) for s in mine))
        hit = [s for s in crossings if s['prop'].startswith('prop 0x80 (jugs) #')
               and math.dist(s['wall'].P[0][::2], STUMP[1][::2]) < 40]
        stump.append('  crossing search: ' + ('\n    ' + describe_crossing(hit[0]) if hit else 'not listed'))
        head += ['Jugs stump check:'] + stump + ['']
    body = (['%d leaning prop wall crossings (Diddy-only first, then by crouch step):' % len(crossings)]
            + ['  ' + describe_crossing(s) for s in crossings] + ['']
            + (['%d candidate gap spots (widest first):' % len(spots)] + ['  ' + describe(s) for s in spots]
               if GAPS else []))
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, mapdir + '.txt'), 'w', newline='\n') as fh:
        fh.write('\n'.join(head + body) + '\n')
    # the viewer's "Crouch gaps" row (3d_model_viewer js/dk64_crouch_gaps.js)
    r1 = lambda v: round(v, 1)
    data = {'crouchRadius': R_CROUCH, 'standRadius': R_STAND, 'bodyHeight': BODY_H, 'spots': [dict(
        x=r1(s['x']), y=r1(s['y']), z=r1(s['z']), width=round(s['width'], 2), kind=s['kind'], slippery=s['slip'],
        merged=s.get('merged', 1), dir=[round(v, 3) for v in s['dir']],
        sides=[[sd[0], sd[1]] for sd in s['sides']], text=describe(s).replace('\n      ', '\n'),
        walls=[{'src': w.src, 'corners': [[r1(v) for v in p] for p in w.P]} for w in s['walls']]) for s in spots]}
    jn = lambda v: None if v is None or v == math.inf else round(v, 2)
    data['crossings'] = [dict(
        prop=s['prop'], start=[r1(v) for v in s['start']], end=[r1(v) for v in s['end']],
        need={n: jn(v) for n, v in s['need'].items()},
        underwater=s.get('water') is not None, diddyOnly=diddy_only(s), odds={n: round(v, 2) for n, v in s['odds'].items()},
        text=describe_crossing(s).replace('\n      ', '\n'),
        wall={'src': s['wall'].src, 'corners': [[r1(v) for v in p] for p in s['wall'].P]}) for s in crossings]
    if stump is not None:
        data['stump'] = {'pos': list(STUMP[1]), 'text': '\n'.join(l.strip() for l in stump)}
    with open(os.path.join(MODELS, mapdir, 'crouch_gaps.json'), 'w', newline='\n') as fh:
        json.dump(data, fh, separators=(',', ':'))
    if PNG:
        draw_map(os.path.join(OUT, mapdir + '.png'), scene, spots,
                 mark=(STUMP[1][0], STUMP[1][2]) if stump is not None else None)
    kinds = defaultdict(int)
    for s in spots: kinds[s['kind']] += 1
    kinds['crossing'] = len(crossings)
    kinds['diddy-only crossing'] = sum(diddy_only(s) and s.get('water') is None for s in crossings)
    kinds['underwater crossing'] = sum(s.get('water') is not None for s in crossings)
    top = spots[0] if spots else None
    return mapdir, len(spots), dict(kinds), (describe(top).split('\n')[0] if top else ''), stump


PNG = '--png' in sys.argv
GAPS = '--gaps' in sys.argv
FLAGS = ('--png', '--gaps')
is_flag = lambda a: a in FLAGS or a.startswith('--offset=')


def main():
    dirs = map_dirs([a for a in sys.argv[1:] if not is_flag(a)])
    jobs = int(os.environ.get('JOBS', os.cpu_count() or 1))
    if jobs > 1 and len(dirs) > 1:
        from multiprocessing import Pool
        with Pool(jobs) as pool:
            res = list(pool.imap_unordered(run_map, dirs))
    else:
        res = [run_map(d) for d in dirs]
    res.sort()
    lines = ['crouch gaps (crouching Diddy r 6.5 fits, standing r 9.0 does not); per-map details in <map>.txt', '']
    for mapdir, n, kinds, top, stump in res:
        print('%-45s %4d  %s' % (mapdir, n, ' '.join('%s %d' % kv for kv in sorted(kinds.items()))), flush=True)
        lines.append('%-45s %4d  %-40s %s' % (mapdir, n, ' '.join('%s %d' % kv for kv in sorted(kinds.items())), top.strip()))
        if stump:
            print('\n'.join(stump))
    for mapdir, n, kinds, top, stump in res:
        if stump: lines += ['', 'Jugs stump check (%s):' % mapdir] + stump
    if not [a for a in sys.argv[1:] if not is_flag(a)]:
        with open(os.path.join(OUT, 'summary.txt'), 'w', newline='\n') as fh:
            fh.write('\n'.join(lines) + '\n')


if __name__ == '__main__':
    main()
