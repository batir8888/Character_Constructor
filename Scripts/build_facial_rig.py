"""Build Blender facial control rig + 52 ARKit blendshapes (RGB Mocap compatible)
on Character_Constructor.blend.

Run with:
  blender --background Character_Constructor.blend --python Scripts/build_facial_rig.py
"""
import math
import os
import shutil
import sys
from collections import deque

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
import meshkit as mk

# Canonical 52 Apple ARKit / MediaPipe / RGB Mocap blendshape names (exact spelling & order).
ARKIT_52 = [
    "browDownLeft", "browDownRight", "browInnerUp", "browOuterUpLeft", "browOuterUpRight",
    "cheekPuff", "cheekSquintLeft", "cheekSquintRight",
    "eyeBlinkLeft", "eyeBlinkRight",
    "eyeLookDownLeft", "eyeLookDownRight",
    "eyeLookInLeft", "eyeLookInRight",
    "eyeLookOutLeft", "eyeLookOutRight",
    "eyeLookUpLeft", "eyeLookUpRight",
    "eyeSquintLeft", "eyeSquintRight",
    "eyeWideLeft", "eyeWideRight",
    "jawForward", "jawLeft", "jawRight", "jawOpen",
    "mouthClose",
    "mouthDimpleLeft", "mouthDimpleRight",
    "mouthFrownLeft", "mouthFrownRight",
    "mouthFunnel",
    "mouthLeft", "mouthRight",
    "mouthLowerDownLeft", "mouthLowerDownRight",
    "mouthPressLeft", "mouthPressRight",
    "mouthPucker",
    "mouthRollLower", "mouthRollUpper",
    "mouthShrugLower", "mouthShrugUpper",
    "mouthSmileLeft", "mouthSmileRight",
    "mouthStretchLeft", "mouthStretchRight",
    "mouthUpperUpLeft", "mouthUpperUpRight",
    "noseSneerLeft", "noseSneerRight",
    "tongueOut",
]
assert len(ARKIT_52) == 52


def clamp01(x: float) -> float:
    return 0.0 if x < 0.0 else (1.0 if x > 1.0 else x)


def smoothstep(a: float, b: float, x: float) -> float:
    if abs(b - a) < 1e-9:
        return 1.0 if x >= b else 0.0
    t = clamp01((x - a) / (b - a))
    return t * t * (3.0 - 2.0 * t)


def gauss(dist: float, sigma: float) -> float:
    u = dist / max(sigma, 1e-6)
    if u > 4.0:
        return 0.0
    return math.exp(-0.5 * u * u)


def z_lip_curve(x: float) -> float:
    """Horizontal lip-parting height Z(x) on Тело."""
    return 0.8784 + 0.0007 * min(1.0, (abs(x) / 0.0105) ** 2)


def unweld_mouth_seam(body_obj):
    """Separate upper and lower lip/inner-mouth faces that were merged along the closed mouth seam.

    Idempotent: if already split, returns vertex masks cleanly.
    """
    me = body_obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    # Check if already unwelded (midline upper-to-lower graph distance >= 12)
    def bfs_face_dist(seeds, limit=40):
        dist = {v.index: 0 for v in seeds}
        q = deque(seeds)
        while q:
            cur = q.popleft()
            d = dist[cur.index]
            if d >= limit:
                continue
            for e in cur.link_edges:
                if not e.link_faces:
                    continue
                o = e.other_vert(cur)
                if o.index not in dist:
                    dist[o.index] = d + 1
                    q.append(o)
        return dist

    u_check = [v for v in bm.verts if abs(v.co.x) < 0.002 and v.co.y < -0.048 and 0.879 < v.co.z < 0.883]
    l_check = [v for v in bm.verts if abs(v.co.x) < 0.002 and v.co.y < -0.045 and 0.873 < v.co.z < 0.877]
    already_split = False
    if u_check and l_check:
        d_test = bfs_face_dist([min(u_check, key=lambda v: v.co.y)], 25)
        l0 = min(l_check, key=lambda v: v.co.y)
        if d_test.get(l0.index, 99) >= 16:
            already_split = True

    if not already_split:
        face_side = {}
        for f in bm.faces:
            c = f.calc_center_median()
            if abs(c.x) < 0.025 and c.y < 0.0 and 0.865 < c.z < 0.895:
                zl = z_lip_curve(c.x)
                if abs(c.z - zl) < 0.00045:
                    if f.normal.z < -0.1:
                        face_side[f.index] = +1
                    elif f.normal.z > 0.1:
                        face_side[f.index] = -1
                    else:
                        face_side[f.index] = +1 if c.z >= zl else -1
                else:
                    face_side[f.index] = +1 if c.z > zl else -1

        seam_verts = set()
        for v in bm.verts:
            if abs(v.co.x) < 0.0110 and -0.048 < v.co.y < -0.020 and 0.874 < v.co.z < 0.883:
                sides = {face_side.get(f.index, 0) for f in v.link_faces}
                if +1 in sides and -1 in sides:
                    seam_verts.add(v)

        sk_layers = list(bm.verts.layers.shape.values())
        deform_layer = bm.verts.layers.deform.active
        uv_layers = list(bm.loops.layers.uv.values())

        lower_map = {}
        for v in seam_verts:
            nv = bm.verts.new(v.co)
            nv.normal = v.normal
            for skl in sk_layers:
                nv[skl] = v[skl].copy()
            if deform_layer is not None:
                for k, w in v[deform_layer].items():
                    nv[deform_layer][k] = w
            lower_map[v] = nv

        faces_to_rebuild = {f for v in seam_verts for f in v.link_faces if face_side.get(f.index, 0) == -1}
        for f in list(faces_to_rebuild):
            if not f.is_valid:
                continue
            new_verts = [lower_map.get(v, v) for v in f.verts]
            if len(set(new_verts)) < len(new_verts):
                continue
            mi, sm = f.material_index, f.smooth
            luvs = [{uvl: l[uvl].uv.copy() for uvl in uv_layers} for l in f.loops]
            bm.faces.remove(f)
            try:
                nf = bm.faces.new(new_verts)
                nf.material_index = mi
                nf.smooth = sm
                for nl, uvd in zip(nf.loops, luvs):
                    for uvl, uv in uvd.items():
                        nl[uvl].uv = uv
            except ValueError:
                pass

        for e in [e for e in bm.edges if len(e.link_faces) == 0]:
            bm.edges.remove(e)
        for v in [v for v in bm.verts if len(v.link_faces) == 0]:
            bm.verts.remove(v)
        print(f"Unwelded mouth seam: split {len(seam_verts)} verts")
        bm.normal_update()
        bm.to_mesh(me)
        me.update()
    else:
        print("Mouth seam already unwelded.")
    bm.free()


def analyze_face_topology(body_obj):
    """Segment face vertices by anatomical part using material, islands, and topological distance."""
    me = body_obj.data
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    n_verts = len(bm.verts)
    mat_names = [m.name if m else "" for m in me.materials]

    # Per-vertex material flags
    vert_mats = [set() for _ in range(n_verts)]
    for f in bm.faces:
        mn = mat_names[f.material_index] if f.material_index < len(mat_names) else ""
        for v in f.verts:
            vert_mats[v.index].add(mn)

    # Connected components (via face-linked edges) in head region
    visited = set()
    comp_id = [-1] * n_verts
    comp_verts = []
    for v in bm.verts:
        if v.index in visited or v.co.z < 0.83:
            continue
        cid = len(comp_verts)
        st = [v]
        comp = []
        while st:
            cur = st.pop()
            if cur.index in visited:
                continue
            visited.add(cur.index)
            comp_id[cur.index] = cid
            comp.append(cur.index)
            for e in cur.link_edges:
                if not e.link_faces:
                    continue
                o = e.other_vert(cur)
                if o.index not in visited and o.co.z >= 0.82:
                    st.append(o)
        comp_verts.append(comp)

    # Identify anatomical sets
    iris_L, iris_R = set(), set()
    sclera_L, sclera_R = set(), set()
    brow_L, brow_R = set(), set()
    lash_L, lash_R = set(), set()
    lower_eye_bits_L, lower_eye_bits_R = set(), set()
    tongue = set()

    for cid, c in enumerate(comp_verts):
        if len(c) > 2000:
            continue  # main body/head skin shell
        xs = [bm.verts[i].co.x for i in c]
        ys = [bm.verts[i].co.y for i in c]
        zs = [bm.verts[i].co.z for i in c]
        cx = sum(xs) / len(xs)
        cz = sum(zs) / len(zs)
        cy = sum(ys) / len(ys)
        mats = set().union(*(vert_mats[i] for i in c))

        if "Mauve eyes" in mats:
            (iris_L if cx > 0 else iris_R).update(c)
        elif "Brow and lash color" in mats and cz > 0.935:
            (brow_L if cx > 0 else brow_R).update(c)
        elif abs(cx) < 0.005 and -0.043 < min(ys) and max(ys) < 0.002 and 0.875 < cz < 0.890 and 100 < len(c) < 400:
            tongue.update(c)
        elif cy < -0.025 and 0.892 < cz < 0.912 and abs(cx) > 0.015 and len(c) < 100:
            # Small skin/detail bits sitting on the lower eyelid / tear trough
            (lower_eye_bits_L if cx > 0 else lower_eye_bits_R).update(c)

    # Sclera and lashes are partly attached to the main shell — classify by material & Z
    for i in range(n_verts):
        co = bm.verts[i].co
        if co.z < 0.895:
            continue
        ms = vert_mats[i]
        if "Sclera" in ms:
            (sclera_L if co.x > 0 else sclera_R).add(i)
        if "Brow and lash color" in ms and co.z <= 0.935:
            (lash_L if co.x > 0 else lash_R).add(i)

    # Topological BFS from outer upper lip vs outer lower lip (strictly along face edges)
    def bfs_dist(seeds, limit=35):
        dist = {v.index: 0 for v in seeds}
        q = deque(seeds)
        while q:
            cur = q.popleft()
            d = dist[cur.index]
            if d >= limit:
                continue
            for e in cur.link_edges:
                if not e.link_faces:
                    continue
                o = e.other_vert(cur)
                if o.index not in dist and o.co.z > 0.83:
                    dist[o.index] = d + 1
                    q.append(o)
        return dist

    upper_lip_seeds = [
        v for v in bm.verts
        if abs(v.co.x) < 0.009 and v.co.y < -0.0465 and 0.8792 < v.co.z < 0.8855
        and v.index not in tongue
    ]
    lower_lip_seeds = [
        v for v in bm.verts
        if abs(v.co.x) < 0.009 and v.co.y < -0.0445 and 0.8720 < v.co.z < 0.8778
        and v.index not in tongue
    ]
    du = bfs_dist(upper_lip_seeds, 35)
    dl = bfs_dist(lower_lip_seeds, 35)

    # Per-vertex smooth upper-vs-lower mouth factor: +1 = upper mouth, -1 = lower mouth, 0 = neutral/corner
    # Using topological distance guarantees clean lip parting with zero bridge tearing!
    lip_lower_w = [0.0] * n_verts
    lip_upper_w = [0.0] * n_verts
    for i in range(n_verts):
        p = bm.verts[i].co
        if p.z < 0.835 or p.z > 0.915 or i in tongue:
            continue
        u_d = du.get(i, 99)
        l_d = dl.get(i, 99)
        if u_d < 20 or l_d < 20:
            # Topological separation near lips & inner mouth!
            # Taper smoothly at corners where u_d and l_d are close
            lw = smoothstep(-2.0, 2.0, float(u_d - l_d))
            uw = smoothstep(-2.0, 2.0, float(l_d - u_d))
            lip_lower_w[i] = lw
            lip_upper_w[i] = uw
        else:
            zl = z_lip_curve(p.x)
            lip_lower_w[i] = smoothstep(zl + 0.004, zl - 0.004, p.z)
            lip_upper_w[i] = smoothstep(zl - 0.004, zl + 0.004, p.z)

    # Eye centers (computed from Mauve eyes irises)
    def eye_center(iris_set, sign):
        xs = [bm.verts[i].co.x for i in iris_set]
        zs = [bm.verts[i].co.z for i in iris_set]
        return Vector((sum(xs) / len(xs), -0.0255, sum(zs) / len(zs)))

    eye_c_L = eye_center(iris_L, +1)
    eye_c_R = eye_center(iris_R, -1)

    # Eyelid topological separation: upper lid margin (skin touching lashes / upper sclera) vs lower lid margin
    def lid_masks(sign):
        # sign = +1 for Left (+X), -1 for Right (-X)
        u_lid_seeds = [
            v for v in bm.verts
            if v.co.x * sign > 0.013 and v.co.x * sign < 0.039
            and v.co.y < -0.032 and 0.918 < v.co.z < 0.930
            and "Porcelain skin" in vert_mats[v.index]
            and v.index not in sclera_L and v.index not in sclera_R
        ]
        l_lid_seeds = [
            v for v in bm.verts
            if v.co.x * sign > 0.013 and v.co.x * sign < 0.039
            and v.co.y < -0.032 and 0.903 < v.co.z < 0.912
            and "Porcelain skin" in vert_mats[v.index]
            and v.index not in sclera_L and v.index not in sclera_R
        ]
        du_e = bfs_dist(u_lid_seeds, 14)
        dl_e = bfs_dist(l_lid_seeds, 14)
        return du_e, dl_e

    du_eye_L, dl_eye_L = lid_masks(+1)
    du_eye_R, dl_eye_R = lid_masks(-1)

    normals = [bm.verts[i].normal.copy() for i in range(n_verts)]
    bm.free()

    print(
        f"Face topology: iris L/R={len(iris_L)}/{len(iris_R)}, "
        f"sclera L/R={len(sclera_L)}/{len(sclera_R)}, "
        f"brow L/R={len(brow_L)}/{len(brow_R)}, "
        f"lash L/R={len(lash_L)}/{len(lash_R)}, "
        f"tongue={len(tongue)}, eye_c_L={tuple(round(x,4) for x in eye_c_L)}"
    )

    return {
        "iris_L": iris_L, "iris_R": iris_R,
        "sclera_L": sclera_L, "sclera_R": sclera_R,
        "brow_L": brow_L, "brow_R": brow_R,
        "lash_L": lash_L, "lash_R": lash_R,
        "lower_eye_bits_L": lower_eye_bits_L, "lower_eye_bits_R": lower_eye_bits_R,
        "tongue": tongue,
        "lip_lower_w": lip_lower_w,
        "lip_upper_w": lip_upper_w,
        "du_mouth": du, "dl_mouth": dl,
        "eye_c_L": eye_c_L, "eye_c_R": eye_c_R,
        "du_eye_L": du_eye_L, "dl_eye_L": dl_eye_L,
        "du_eye_R": du_eye_R, "dl_eye_R": dl_eye_R,
        "normals": normals,
        "vert_mats": vert_mats,
    }


def build_arkit_shape_keys(body_obj, topo):
    """Create all 52 canonical ARKit shape keys on Тело."""
    me = body_obj.data
    if me.shape_keys is None:
        body_obj.shape_key_add(name="Basis", from_mix=False)

    # Clear existing ARKit drivers & keys if re-running
    sk_data = me.shape_keys
    if sk_data.animation_data:
        for fc in list(sk_data.animation_data.drivers):
            if any(f'["{name}"]' in fc.data_path for name in ARKIT_52):
                sk_data.animation_data.drivers.remove(fc)
    for name in ARKIT_52:
        if name in sk_data.key_blocks:
            body_obj.shape_key_remove(sk_data.key_blocks[name])

    basis = sk_data.key_blocks["Basis"]
    n_verts = len(basis.data)
    pts = [basis.data[i].co.copy() for i in range(n_verts)]
    normals = topo["normals"]

    iris_L, iris_R = topo["iris_L"], topo["iris_R"]
    sclera_L, sclera_R = topo["sclera_L"], topo["sclera_R"]
    brow_L, brow_R = topo["brow_L"], topo["brow_R"]
    lash_L, lash_R = topo["lash_L"], topo["lash_R"]
    low_bits_L, low_bits_R = topo["lower_eye_bits_L"], topo["lower_eye_bits_R"]
    tongue = topo["tongue"]
    eye_all = iris_L | iris_R | sclera_L | sclera_R
    brow_all = brow_L | brow_R
    lash_all = lash_L | lash_R
    lip_lower_w = topo["lip_lower_w"]
    lip_upper_w = topo["lip_upper_w"]
    eye_c_L, eye_c_R = topo["eye_c_L"], topo["eye_c_R"]

    # Shared anatomical landmarks
    jaw_pivot = Vector((0.0, 0.007, 0.892))
    mouth_z = 0.8784
    mouth_y = -0.0485
    corner_x = 0.0125

    def add_key(name, fn):
        kb = body_obj.shape_key_add(name=name, from_mix=False)
        kb.value = 0.0
        kb.slider_min = 0.0
        kb.slider_max = 1.0
        max_disp = 0.0
        for i in range(n_verts):
            p = pts[i]
            if p.z < 0.830:
                continue
            delta = fn(i, p)
            if delta is not None and (delta.x or delta.y or delta.z):
                kb.data[i].co = p + delta
                d = delta.length
                if d > max_disp:
                    max_disp = d
        return max_disp

    # --- Reusable anatomical falloff helpers ---
    def side_mask(x, side, center_blend=0.008):
        """side = +1 (Left/+X), -1 (Right/-X). Smoothly blends across x=0."""
        return smoothstep(-center_blend, center_blend, x * side)

    def jaw_weight(i, p):
        if i in eye_all or i in brow_all or i in lash_all:
            return 0.0
        if i in tongue:
            t_fwd = clamp01((-0.005 - p.y) / (-0.005 - (-0.0422)))
            return 0.72 + 0.14 * t_fwd
        if p.z > 0.898 or p.y > 0.018:
            return 0.0
        lw = lip_lower_w[i]
        fy = smoothstep(0.014, -0.036, p.y)
        fx = 1.0 - 0.62 * smoothstep(0.014, 0.052, abs(p.x))
        fz_neck = smoothstep(0.840, 0.860, p.z)
        base_w = lw * fy * fx * fz_neck
        # Smooth oval lip opening: taper lower-lip parting smoothly to the corner at |x|=0.0110
        # so the open mouth forms a soft rounded curve with zero corner notch!
        if p.y < -0.024 and 0.870 < p.z < 0.885:
            # Blend between lip-rim oval taper (at z~0.878) and broader chin movement (at z<0.871)
            rim_band = smoothstep(0.868, 0.8775, p.z)
            u_x = clamp01(abs(p.x) / 0.0110)
            oval = math.cos(0.5 * math.pi * u_x) ** 1.15
            # Allow corner itself (|x| ~ 0.011..0.015) to drop gently (~22%) so corners stretch smoothly
            corner_soft = 0.22 * gauss(abs(p.x) - 0.011, 0.0045)
            lip_scale = max(oval, corner_soft)
            # Only apply strong rim taper where we're near the lip parting
            base_w = base_w * (1.0 - rim_band * (1.0 - lip_scale))
            # Also gently pull upper-outer corner vertices (|x| in 0.010..0.015) slightly down so corners stay seamless
            if lw < 0.35 and 0.0095 < abs(p.x) < 0.0165 and 0.876 < p.z < 0.882:
                c_pull = 0.22 * gauss(abs(p.x) - 0.0115, 0.0030) * gauss(p.z - 0.8788, 0.0020) * fy
                base_w = max(base_w, c_pull)
        return base_w

    def mouth_front_weight(p, radius_x=0.020, radius_z=0.013):
        if p.y > -0.018:
            return 0.0
        fy = smoothstep(-0.018, -0.042, p.y)
        dx = abs(p.x) / radius_x
        dz = (p.z - mouth_z) / radius_z
        r = math.sqrt(dx * dx + dz * dz)
        return fy * gauss(r, 0.65)

    def eye_upper_lid_weight(i, p, side):
        """Weight [0..1] for upper eyelid & upper lashes on given side (+1=L, -1=R)."""
        sx = p.x * side
        if sx < 0.004 or sx > 0.054 or p.y > -0.022 or p.z < 0.905 or p.z > 0.940:
            return 0.0
        if i in eye_all or i in brow_all:
            return 0.0
        lashes = lash_L if side > 0 else lash_R
        if i in lashes:
            # Lashes follow upper lid smoothly across entire lash wing (0.012 .. 0.051)
            u = clamp01((sx - 0.0115) / (0.049 - 0.0115))
            arch = math.sin(math.pi * clamp01(u * 0.84 + 0.08))
            return 0.35 + 0.65 * (arch ** 0.65)
        if i in (low_bits_L if side > 0 else low_bits_R):
            return 0.0
        # Skin on upper eyelid: use topological distance from upper vs lower lid margin
        du_e = topo["du_eye_L"] if side > 0 else topo["du_eye_R"]
        dl_e = topo["dl_eye_L"] if side > 0 else topo["dl_eye_R"]
        ud, ld = du_e.get(i, 99), dl_e.get(i, 99)
        if ud >= 14:
            return 0.0
        # Exclude lower eyelid skin
        topo_u = smoothstep(-1.5, 1.5, float(ld - ud))
        # Lateral arch across eye opening (0.012 .. 0.040)
        u = clamp01((sx - 0.011) / (0.041 - 0.011))
        arch = math.sin(math.pi * u) ** 0.75
        # Vertical falloff from lid margin (z~0.924) up toward brow (z~0.937)
        z_margin = 0.916 + 0.009 * math.sin(math.pi * u)
        fz = gauss(max(0.0, p.z - z_margin), 0.0068) * smoothstep(0.909, 0.917, p.z)
        fy = smoothstep(-0.024, -0.036, p.y)
        return topo_u * arch * fz * fy

    def eye_lower_lid_weight(i, p, side):
        """Weight [0..1] for lower eyelid skin & lower eye detail bits on given side."""
        sx = p.x * side
        if sx < 0.006 or sx > 0.048 or p.y > -0.024 or p.z < 0.892 or p.z > 0.920:
            return 0.0
        if i in eye_all or i in brow_all or i in lash_all:
            return 0.0
        u = clamp01((sx - 0.012) / (0.039 - 0.012))
        arch = math.sin(math.pi * u) ** 0.8
        if i in (low_bits_L if side > 0 else low_bits_R):
            return 0.45 + 0.55 * arch
        du_e = topo["du_eye_L"] if side > 0 else topo["du_eye_R"]
        dl_e = topo["dl_eye_L"] if side > 0 else topo["dl_eye_R"]
        ud, ld = du_e.get(i, 99), dl_e.get(i, 99)
        if ld >= 12:
            return 0.0
        topo_l = smoothstep(-1.5, 1.5, float(ud - ld))
        z_margin = 0.9065 + 0.005 * ((2.0 * u - 1.0) ** 2)
        fz = gauss(p.z - z_margin, 0.0065) * smoothstep(0.918, 0.911, p.z)
        fy = smoothstep(-0.025, -0.036, p.y)
        return topo_l * arch * fz * fy

    def brow_region_weight(i, p, side, mode="full"):
        """Weight [0..1] for brow + underlying forehead skin. mode: 'inner', 'outer', 'full'."""
        sx = p.x * side
        if p.y > -0.024 or p.z < 0.922 or p.z > 0.968:
            return 0.0
        if i in eye_all or i in lash_all:
            return 0.0
        brows = brow_L if side > 0 else brow_R
        is_brow = i in brows
        if not is_brow and (i in brow_all):
            return 0.0
        if is_brow:
            t = clamp01((sx - 0.0115) / (0.0403 - 0.0115))
            if mode == "inner":
                w = (1.0 - t) ** 1.35
            elif mode == "outer":
                w = t ** 1.25
            else:
                w = 0.75 + 0.25 * (1.0 - abs(2.0 * t - 1.0))
            return w
        # Skin on brow ridge / forehead behind brow
        if sx < -0.004 or sx > 0.052:
            return 0.0
        if mode == "inner":
            fx = gauss(sx - 0.013, 0.011) * smoothstep(-0.004, 0.006, sx)
        elif mode == "outer":
            fx = gauss(sx - 0.036, 0.012) * smoothstep(0.016, 0.026, sx)
        else:
            fx = gauss(sx - 0.025, 0.016) * smoothstep(0.002, 0.012, sx)
        fz = gauss(p.z - 0.940, 0.0095) * smoothstep(0.924, 0.931, p.z)
        fy = smoothstep(-0.024, -0.038, p.y)
        return 0.82 * fx * fz * fy

    # =========================================================================
    # 1. BROWS (5)
    # =========================================================================
    for side, sfx in [(+1, "Left"), (-1, "Right")]:
        def make_brow_down(s=side):
            def fn(i, p):
                w = brow_region_weight(i, p, s, "full")
                if w < 1e-4:
                    return None
                # Furrow: inner drops more and pulls slightly inward toward glabella
                sx = p.x * s
                inner = 1.0 - clamp01((sx - 0.0115) / 0.029)
                dz = -0.0050 * w * (0.70 + 0.45 * inner)
                dx = -s * 0.0020 * w * inner
                dy = -0.0010 * w * inner
                return Vector((dx, dy, dz))
            return fn
        add_key(f"browDown{sfx}", make_brow_down())

    def fn_brow_inner_up(i, p):
        wL = brow_region_weight(i, p, +1, "inner")
        wR = brow_region_weight(i, p, -1, "inner")
        # Include glabella bridge skin at center
        wC = 0.0
        if i not in eye_all and i not in lash_all and i not in brow_all and p.y < -0.032:
            wC = 0.72 * gauss(abs(p.x), 0.010) * gauss(p.z - 0.939, 0.009) * smoothstep(0.925, 0.932, p.z)
        w = max(wL, wR, wC)
        if w < 1e-4:
            return None
        return Vector((0.0, -0.0008 * w, 0.0058 * w))
    add_key("browInnerUp", fn_brow_inner_up)

    for side, sfx in [(+1, "Left"), (-1, "Right")]:
        def make_brow_outer_up(s=side):
            def fn(i, p):
                w = brow_region_weight(i, p, s, "outer")
                if w < 1e-4:
                    return None
                return Vector((s * 0.0008 * w, -0.0005 * w, 0.0062 * w))
            return fn
        add_key(f"browOuterUp{sfx}", make_brow_outer_up())

    # =========================================================================
    # 2. CHEEKS (3)
    # =========================================================================
    def fn_cheek_puff(i, p):
        if i in eye_all or i in brow_all or i in lash_all or i in tongue:
            return None
        if p.y > -0.014 or p.z < 0.868 or p.z > 0.908 or abs(p.x) < 0.008:
            return None
        fx = gauss(abs(p.x) - 0.024, 0.0105) * smoothstep(0.010, 0.017, abs(p.x))
        fz = gauss(p.z - 0.886, 0.0095) * smoothstep(0.868, 0.876, p.z)
        fy = smoothstep(-0.016, -0.034, p.y)
        w = fx * fz * fy
        if w < 1e-4:
            return None
        sx = 1.0 if p.x >= 0 else -1.0
        n = normals[i]
        out = Vector((sx * 0.52 + n.x * 0.48, -0.65 + n.y * 0.35, 0.06)).normalized()
        return out * (0.0056 * w)
    add_key("cheekPuff", fn_cheek_puff)

    for side, sfx in [(+1, "Left"), (-1, "Right")]:
        def make_cheek_squint(s=side):
            def fn(i, p):
                if i in eye_all or i in brow_all or i in lash_all or i in tongue:
                    return None
                sx = p.x * s
                if sx < 0.006 or p.y > -0.016 or p.z < 0.880 or p.z > 0.916:
                    return None
                fx = gauss(sx - 0.026, 0.013) * smoothstep(0.008, 0.016, sx)
                fz = gauss(p.z - 0.898, 0.010) * smoothstep(0.916, 0.908, p.z)
                fy = smoothstep(-0.018, -0.036, p.y)
                w = fx * fz * fy
                if w < 1e-4:
                    return None
                return Vector((s * 0.0012 * w, -0.0022 * w, 0.0046 * w))
            return fn
        add_key(f"cheekSquint{sfx}", make_cheek_squint())

    # =========================================================================
    # 3. EYES (14): Blink, LookDown/In/Out/Up, Squint, Wide
    # =========================================================================
    for side, sfx in [(+1, "Left"), (-1, "Right")]:
        def make_eye_blink(s=side):
            def fn(i, p):
                wu = eye_upper_lid_weight(i, p, s)
                wl = eye_lower_lid_weight(i, p, s)
                if wu < 1e-4 and wl < 1e-4:
                    return None
                sx = p.x * s
                u = clamp01((sx - 0.012) / (0.040 - 0.012))
                # Target almond closure line z_close(u)
                z_close = 0.9095 + 0.0045 * ((2.0 * u - 1.0) ** 2)
                if wu >= wl:
                    # Upper lid & lashes sweep down to z_close, bulging forward cleanly over the curved iris!
                    # Actual upper margin at u: ~0.9248 at center, tapering to 0.915 at corners
                    z_u_margin = 0.9150 + 0.0100 * math.sin(math.pi * u)
                    drop = max(0.002, z_u_margin - z_close)
                    dz = -drop * wu
                    # Forward drape over eyeball curvature so iris NEVER pokes through!
                    dy = -0.0038 * wu * (math.sin(math.pi * u) ** 0.7)
                    return Vector((0.0, dy, dz))
                else:
                    # Lower lid lifts gently (~20% of gap) to meet upper lid cleanly
                    dz = 0.0034 * wl
                    dy = -0.0010 * wl
                    return Vector((0.0, dy, dz))
            return fn
        add_key(f"eyeBlink{sfx}", make_eye_blink())

    # Eye gaze rotations (irises + eye highlights rotate cleanly on eyeball sphere!)
    # +X is character Left, -Y is forward, +Z is up.
    # For Left eye (+X):
    #   LookIn  = look toward nose (-X) -> rotate around +Z by -angle!
    #             Check: vector (0, -r, 0) rotated around Z by theta: x' = +r*sin(theta), y' = -r*cos(theta).
    #             So theta < 0 gives x' < 0 (toward nose for Left eye!).
    #   LookOut = look away from nose (+X) -> theta > 0 gives x' > 0!
    # For Right eye (-X):
    #   LookIn  = look toward nose (+X) -> theta > 0!
    #   LookOut = look away from nose (-X) -> theta < 0!
    # For Up / Down (around X axis):
    #   vector (0, -r, 0) rotated around X by alpha: y' = -r*cos(alpha), z' = -r*sin(alpha).
    #   So alpha < 0 gives z' > 0 (LookUp!), alpha > 0 gives z' < 0 (LookDown!).
    gaze_h = math.radians(13.5)
    gaze_v = math.radians(11.0)

    def make_eye_look(side, axis, angle_rad):
        iris = iris_L if side > 0 else iris_R
        center = eye_c_L if side > 0 else eye_c_R
        rot = Matrix.Rotation(angle_rad, 3, axis)
        def fn(i, p):
            if i in iris:
                return (center + rot @ (p - center)) - p
            # Subtle eyelid follow on vertical gaze (realistic!)
            if axis == 'X':
                if angle_rad > 0:  # LookDown -> upper lid follows slightly down
                    wu = eye_upper_lid_weight(i, p, side)
                    if wu > 1e-4:
                        return Vector((0.0, -0.0006 * wu, -0.0032 * wu))
                else:  # LookUp -> upper lid lifts slightly
                    wu = eye_upper_lid_weight(i, p, side)
                    if wu > 1e-4:
                        return Vector((0.0, 0.0004 * wu, 0.0018 * wu))
            return None
        return fn

    add_key("eyeLookDownLeft",  make_eye_look(+1, 'X', +gaze_v))
    add_key("eyeLookDownRight", make_eye_look(-1, 'X', +gaze_v))
    add_key("eyeLookInLeft",    make_eye_look(+1, 'Z', -gaze_h))
    add_key("eyeLookInRight",   make_eye_look(-1, 'Z', +gaze_h))
    add_key("eyeLookOutLeft",   make_eye_look(+1, 'Z', +gaze_h))
    add_key("eyeLookOutRight",  make_eye_look(-1, 'Z', -gaze_h))
    add_key("eyeLookUpLeft",    make_eye_look(+1, 'X', -gaze_v))
    add_key("eyeLookUpRight",   make_eye_look(-1, 'X', -gaze_v))

    for side, sfx in [(+1, "Left"), (-1, "Right")]:
        def make_eye_squint(s=side):
            def fn(i, p):
                wl = eye_lower_lid_weight(i, p, s)
                wu = eye_upper_lid_weight(i, p, s)
                if wl > 1e-4 and wl >= wu:
                    return Vector((0.0, -0.0014 * wl, 0.0052 * wl))
                if wu > 1e-4:
                    return Vector((0.0, -0.0008 * wu, -0.0028 * wu))
                return None
            return fn
        add_key(f"eyeSquint{sfx}", make_eye_squint())

    for side, sfx in [(+1, "Left"), (-1, "Right")]:
        def make_eye_wide(s=side):
            def fn(i, p):
                wu = eye_upper_lid_weight(i, p, s)
                wl = eye_lower_lid_weight(i, p, s)
                if wu > 1e-4 and wu >= wl:
                    return Vector((0.0, 0.0008 * wu, 0.0044 * wu))
                if wl > 1e-4:
                    return Vector((0.0, 0.0004 * wl, -0.0016 * wl))
                return None
            return fn
        add_key(f"eyeWide{sfx}", make_eye_wide())

    # =========================================================================
    # 4. JAW (4): jawForward, jawLeft, jawRight, jawOpen
    # =========================================================================
    def fn_jaw_forward(i, p):
        w = jaw_weight(i, p)
        if w < 1e-4:
            return None
        if i in tongue:
            return Vector((0.0, -0.0032 * w, 0.0))
        return Vector((0.0, -0.0055 * w, 0.0))
    add_key("jawForward", fn_jaw_forward)

    for side, sfx in [(+1, "Left"), (-1, "Right")]:
        def make_jaw_side(s=side):
            def fn(i, p):
                w = jaw_weight(i, p)
                if w < 1e-4:
                    return None
                if i in tongue:
                    return Vector((s * 0.0040 * w, 0.0, -0.0004 * w))
                return Vector((s * 0.0068 * w, 0.0, -0.0006 * w))
            return fn
        add_key(f"jaw{sfx}", make_jaw_side())

    def fn_jaw_open(i, p):
        w = jaw_weight(i, p)
        if w < 1e-4:
            return None
        rot = Matrix.Rotation(0.30 * w, 3, 'X')
        delta = (jaw_pivot + rot @ (p - jaw_pivot)) - p
        if i in tongue:
            t_fwd = clamp01((-0.005 - p.y) / (-0.005 - (-0.0422)))
            delta.z -= 0.0045 * (0.55 + 0.45 * t_fwd)
            delta.y += 0.0018 * t_fwd
        return delta
    add_key("jawOpen", fn_jaw_open)

    # =========================================================================
    # 5. MOUTH & LIPS (23)
    # =========================================================================
    # mouthClose: corrective key that lifts lower lip & lower mouth rim back up to meet upper lip
    def fn_mouth_close(i, p):
        if i in eye_all or i in brow_all or i in lash_all or i in tongue:
            return None
        lw = lip_lower_w[i]
        uw = lip_upper_w[i]
        mw = mouth_front_weight(p, radius_x=0.019, radius_z=0.012)
        if mw < 1e-4:
            return None
        # Pull lower lip UP toward upper lip line, upper lip slightly DOWN to seal cleanly
        dz = (0.0105 * lw - 0.0015 * uw) * mw
        dy = -0.0015 * lw * mw
        return Vector((0.0, dy, dz))
    add_key("mouthClose", fn_mouth_close)

    # mouthDimpleLeft / Right
    for side, sfx in [(+1, "Left"), (-1, "Right")]:
        def make_dimple(s=side):
            def fn(i, p):
                if i in eye_all or i in brow_all or i in lash_all:
                    return None
                if i in tongue:
                    return Vector((0.0, 0.0014 * side_mask(p.x, s, 0.008), 0.0))
                if p.y > -0.018 or p.z < 0.864 or p.z > 0.896:
                    return None
                d = (p - Vector((s * corner_x, -0.0435, mouth_z))).length
                w = gauss(d, 0.011) * side_mask(p.x, s, 0.004)
                if w < 1e-4:
                    return None
                lat = 0.20 + 0.80 * smoothstep(0.004, 0.012, abs(p.x))
                return Vector((s * 0.0022 * w, 0.0038 * w * lat, 0.0005 * w))
            return fn
        add_key(f"mouthDimple{sfx}", make_dimple())

    # mouthFrownLeft / Right
    for side, sfx in [(+1, "Left"), (-1, "Right")]:
        def make_frown(s=side):
            def fn(i, p):
                if i in eye_all or i in brow_all or i in lash_all or i in tongue:
                    return None
                if p.y > -0.018 or p.z < 0.860 or p.z > 0.895:
                    return None
                d = (p - Vector((s * corner_x, -0.044, mouth_z))).length
                w = gauss(d, 0.0115) * side_mask(p.x, s, 0.004)
                if w < 1e-4:
                    return None
                return Vector((-s * 0.0010 * w, 0.0016 * w, -0.0058 * w))
            return fn
        add_key(f"mouthFrown{sfx}", make_frown())

    # mouthFunnel ("O" / "Woo" flared lips)
    def fn_mouth_funnel(i, p):
        if i in eye_all or i in brow_all or i in lash_all or i in tongue:
            return None
        mw = mouth_front_weight(p, radius_x=0.018, radius_z=0.013)
        if mw < 1e-4:
            return None
        lw, uw = lip_lower_w[i], lip_upper_w[i]
        u_x = clamp01(abs(p.x) / 0.0110)
        oval = math.cos(0.5 * math.pi * u_x) ** 1.15
        dx = -p.x * 0.32 * mw
        dy = -0.0065 * mw
        dz = (0.0022 * uw - 0.0024 * lw) * mw * oval
        return Vector((dx, dy, dz))
    add_key("mouthFunnel", fn_mouth_funnel)

    # mouthLeft / Right
    for side, sfx in [(+1, "Left"), (-1, "Right")]:
        def make_mouth_side(s=side):
            def fn(i, p):
                if i in eye_all or i in brow_all or i in lash_all or i in tongue:
                    return None
                mw = mouth_front_weight(p, radius_x=0.024, radius_z=0.015)
                if mw < 1e-4:
                    return None
                return Vector((s * 0.0068 * mw, 0.0, 0.0))
            return fn
        add_key(f"mouth{sfx}", make_mouth_side())

    # mouthLowerDownLeft / Right
    for side, sfx in [(+1, "Left"), (-1, "Right")]:
        def make_lower_down(s=side):
            def fn(i, p):
                if i in eye_all or i in brow_all or i in lash_all or i in tongue:
                    return None
                lw = lip_lower_w[i]
                if lw < 1e-4:
                    return None
                u_x = clamp01(abs(p.x) / 0.0112)
                oval = math.cos(0.5 * math.pi * u_x) ** 1.1
                mw = mouth_front_weight(p, radius_x=0.018, radius_z=0.012)
                w = lw * mw * side_mask(p.x, s, 0.004) * oval
                if w < 1e-4:
                    return None
                return Vector((0.0, -0.0016 * w, -0.0056 * w))
            return fn
        add_key(f"mouthLowerDown{sfx}", make_lower_down())

    # mouthPressLeft / Right
    for side, sfx in [(+1, "Left"), (-1, "Right")]:
        def make_press(s=side):
            def fn(i, p):
                if i in eye_all or i in brow_all or i in lash_all:
                    return None
                if i in tongue:
                    return Vector((0.0, 0.0014 * side_mask(p.x, s, 0.008), 0.0))
                mw = mouth_front_weight(p, radius_x=0.018, radius_z=0.010)
                w = mw * side_mask(p.x, s, 0.004)
                if w < 1e-4:
                    return None
                zl = z_lip_curve(p.x)
                dz = (zl - p.z) * 0.55 * w
                dy = 0.0014 * w
                return Vector((0.0, dy, dz))
            return fn
        add_key(f"mouthPress{sfx}", make_press())

    # mouthPucker (kiss / pursed lips)
    def fn_mouth_pucker(i, p):
        if i in eye_all or i in brow_all or i in lash_all or i in tongue:
            return None
        mw = mouth_front_weight(p, radius_x=0.022, radius_z=0.013)
        if mw < 1e-4:
            return None
        dx = -p.x * 0.42 * mw
        dy = -0.0078 * mw * gauss(abs(p.x), 0.011)
        zl = z_lip_curve(p.x)
        dz = (zl - p.z) * 0.22 * mw
        return Vector((dx, dy, dz))
    add_key("mouthPucker", fn_mouth_pucker)

    # mouthRollLower / mouthRollUpper
    def fn_roll_lower(i, p):
        if i in eye_all or i in brow_all or i in lash_all:
            return None
        if i in tongue:
            return Vector((0.0, 0.0022, -0.0006))
        lw = lip_lower_w[i]
        mw = mouth_front_weight(p, radius_x=0.016, radius_z=0.009)
        w = lw * mw
        if w < 1e-4:
            return None
        return Vector((0.0, 0.0022 * w, 0.0024 * w))
    add_key("mouthRollLower", fn_roll_lower)

    def fn_roll_upper(i, p):
        if i in eye_all or i in brow_all or i in lash_all or i in tongue:
            return None
        uw = lip_upper_w[i]
        mw = mouth_front_weight(p, radius_x=0.016, radius_z=0.009)
        w = uw * mw
        if w < 1e-4:
            return None
        return Vector((0.0, 0.0022 * w, -0.0024 * w))
    add_key("mouthRollUpper", fn_roll_upper)

    # mouthShrugLower / mouthShrugUpper
    def fn_shrug_lower(i, p):
        if i in eye_all or i in brow_all or i in lash_all or i in tongue:
            return None
        lw = lip_lower_w[i]
        mw = mouth_front_weight(p, radius_x=0.019, radius_z=0.014)
        w = lw * mw
        if w < 1e-4:
            return None
        return Vector((0.0, -0.0026 * w, 0.0048 * w))
    add_key("mouthShrugLower", fn_shrug_lower)

    def fn_shrug_upper(i, p):
        if i in eye_all or i in brow_all or i in lash_all or i in tongue:
            return None
        uw = lip_upper_w[i]
        mw = mouth_front_weight(p, radius_x=0.018, radius_z=0.012)
        w = uw * mw
        if w < 1e-4:
            return None
        return Vector((0.0, -0.0022 * w, 0.0040 * w))
    add_key("mouthShrugUpper", fn_shrug_upper)

    # mouthSmileLeft / Right
    for side, sfx in [(+1, "Left"), (-1, "Right")]:
        def make_smile(s=side):
            def fn(i, p):
                if i in eye_all or i in brow_all or i in lash_all:
                    return None
                if i in tongue:
                    return Vector((0.0, 0.0018 * side_mask(p.x, s, 0.008), 0.0004 * side_mask(p.x, s, 0.008)))
                if p.y > -0.016 or p.z < 0.864 or p.z > 0.906:
                    return None
                d = (p - Vector((s * corner_x, -0.0435, mouth_z))).length
                w = gauss(d, 0.0135) * side_mask(p.x, s, 0.0045)
                if w < 1e-4:
                    return None
                lat = 0.15 + 0.85 * smoothstep(0.004, 0.012, abs(p.x))
                # Corner sweeps UP, OUT, and slightly BACK along cheek contour while front glides over incisors
                return Vector((s * 0.0048 * w, 0.0036 * w * lat, 0.0062 * w))
            return fn
        add_key(f"mouthSmile{sfx}", make_smile())

    # mouthStretchLeft / Right
    for side, sfx in [(+1, "Left"), (-1, "Right")]:
        def make_stretch(s=side):
            def fn(i, p):
                if i in eye_all or i in brow_all or i in lash_all:
                    return None
                if i in tongue:
                    return Vector((0.0, 0.0014 * side_mask(p.x, s, 0.008), 0.0))
                if p.y > -0.016 or p.z < 0.862 or p.z > 0.896:
                    return None
                d = (p - Vector((s * corner_x, -0.0435, mouth_z))).length
                w = gauss(d, 0.013) * side_mask(p.x, s, 0.004)
                if w < 1e-4:
                    return None
                lat = 0.20 + 0.80 * smoothstep(0.004, 0.012, abs(p.x))
                return Vector((s * 0.0064 * w, 0.0026 * w * lat, -0.0018 * w))
            return fn
        add_key(f"mouthStretch{sfx}", make_stretch())

    # mouthUpperUpLeft / Right
    for side, sfx in [(+1, "Left"), (-1, "Right")]:
        def make_upper_up(s=side):
            def fn(i, p):
                if i in eye_all or i in brow_all or i in lash_all or i in tongue:
                    return None
                uw = lip_upper_w[i]
                if uw < 1e-4:
                    return None
                u_x = clamp01(abs(p.x) / 0.0112)
                oval = math.cos(0.5 * math.pi * u_x) ** 1.1
                mw = mouth_front_weight(p, radius_x=0.018, radius_z=0.012)
                w = uw * mw * side_mask(p.x, s, 0.004) * oval
                if w < 1e-4:
                    return None
                return Vector((0.0, -0.0016 * w, 0.0052 * w))
            return fn
        add_key(f"mouthUpperUp{sfx}", make_upper_up())

    # =========================================================================
    # 6. NOSE (2)
    # =========================================================================
    for side, sfx in [(+1, "Left"), (-1, "Right")]:
        def make_nose_sneer(s=side):
            def fn(i, p):
                if i in eye_all or i in brow_all or i in lash_all or i in tongue:
                    return None
                if p.y > -0.028 or p.z < 0.880 or p.z > 0.916:
                    return None
                d = (p - Vector((s * 0.009, -0.048, 0.895))).length
                w = gauss(d, 0.010) * side_mask(p.x, s, 0.003)
                if w < 1e-4:
                    return None
                return Vector((s * 0.0012 * w, -0.0010 * w, 0.0046 * w))
            return fn
        add_key(f"noseSneer{sfx}", make_nose_sneer())

    # =========================================================================
    # 7. TONGUE (1)
    # =========================================================================
    def fn_tongue_out(i, p):
        if i not in tongue:
            return None
        # Flatten the resting tongue into a sleek blade passing cleanly between upper teeth and lower lip,
        # curling gently downward only after clearing the front lower lip.
        t_front = clamp01((-0.005 - p.y) / (-0.005 - (-0.0422)))
        z_mid_t = 0.8832 - 0.0020 * t_front
        dz_flat = (z_mid_t - p.z) * (0.74 * (t_front ** 0.65))
        tip_drop = max(0.0, (t_front - 0.62) / 0.38) ** 2.0
        dz = dz_flat + 0.0036 * (t_front ** 0.72) - 0.0032 * tip_drop
        dy = -0.0220 * (0.18 + 0.82 * t_front)
        dx = -p.x * 0.32 * t_front
        return Vector((dx, dy, dz))
    add_key("tongueOut", fn_tongue_out)

    print(f"Created all {len(ARKIT_52)} ARKit shape keys on '{body_obj.name}' (total keys: {len(sk_data.key_blocks)})")


def build_facial_control_rig(arm_obj, body_obj):
    """Add a clean Blender Facial Control Rig (non-deform bones under Head) driving all 52 ARKit keys.

    Bones are placed in their own bone collection 'Лицевой риг (ARKit)' and marked use_deform=False
    so existing body skinning and RGB Mocap body retargeting remain 100% untouched.
    """
    ctrl_specs = [
        # (name, head, tail, scale_hint)
        ("Face_Root",          ( 0.000, -0.082, 0.905), ( 0.000, -0.082, 0.922)),
        ("CTRL_BrowInner.L",   ( 0.015, -0.068, 0.941), ( 0.015, -0.068, 0.950)),
        ("CTRL_BrowInner.R",   (-0.015, -0.068, 0.941), (-0.015, -0.068, 0.950)),
        ("CTRL_BrowOuter.L",   ( 0.036, -0.062, 0.941), ( 0.036, -0.062, 0.950)),
        ("CTRL_BrowOuter.R",   (-0.036, -0.062, 0.941), (-0.036, -0.062, 0.950)),
        ("CTRL_EyeLook.L",     ( 0.025, -0.095, 0.918), ( 0.025, -0.095, 0.927)),
        ("CTRL_EyeLook.R",     (-0.025, -0.095, 0.918), (-0.025, -0.095, 0.927)),
        ("CTRL_Eyelid.L",      ( 0.025, -0.066, 0.925), ( 0.025, -0.066, 0.933)),
        ("CTRL_Eyelid.R",      (-0.025, -0.066, 0.925), (-0.025, -0.066, 0.933)),
        ("CTRL_Cheek.L",       ( 0.034, -0.058, 0.893), ( 0.034, -0.058, 0.901)),
        ("CTRL_Cheek.R",       (-0.034, -0.058, 0.893), (-0.034, -0.058, 0.901)),
        ("CTRL_Nose.L",        ( 0.011, -0.068, 0.896), ( 0.011, -0.068, 0.903)),
        ("CTRL_Nose.R",        (-0.011, -0.068, 0.896), (-0.011, -0.068, 0.903)),
        ("CTRL_Jaw",           ( 0.000, -0.064, 0.860), ( 0.000, -0.064, 0.870)),
        ("CTRL_MouthCorner.L", ( 0.020, -0.065, 0.879), ( 0.020, -0.065, 0.887)),
        ("CTRL_MouthCorner.R", (-0.020, -0.065, 0.879), (-0.020, -0.065, 0.887)),
        ("CTRL_LipUpper",      ( 0.000, -0.068, 0.884), ( 0.000, -0.068, 0.890)),
        ("CTRL_LipLower",      ( 0.000, -0.068, 0.873), ( 0.000, -0.068, 0.867)),
        ("CTRL_MouthShape",    ( 0.000, -0.074, 0.878), ( 0.000, -0.074, 0.885)),
        ("CTRL_Tongue",        ( 0.000, -0.060, 0.878), ( 0.000, -0.070, 0.878)),
    ]
    ctrl_names = {c[0] for c in ctrl_specs}

    # Ensure arm_obj is visible & active to enter Edit Mode
    prev_hide_vp = arm_obj.hide_viewport
    arm_obj.hide_viewport = False
    arm_obj.hide_set(False)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode='EDIT')

    eb = arm_obj.data.edit_bones
    for name in list(ctrl_names):
        if name in eb:
            eb.remove(eb[name])

    head_bone = eb["Head"]
    root_eb = eb.new("Face_Root")
    root_eb.head = Vector(ctrl_specs[0][1])
    root_eb.tail = Vector(ctrl_specs[0][2])
    root_eb.parent = head_bone
    root_eb.use_deform = False

    for name, h, t in ctrl_specs[1:]:
        b = eb.new(name)
        b.head = Vector(h)
        b.tail = Vector(t)
        b.parent = root_eb
        b.use_deform = False

    bpy.ops.object.mode_set(mode='OBJECT')

    # Put facial control bones into their own bone collection
    coll_name = "Лицевой риг (ARKit)"
    coll = arm_obj.data.collections.get(coll_name) or arm_obj.data.collections.new(coll_name)
    for name in ctrl_names:
        bone = arm_obj.data.bones[name]
        for c in list(bone.collections):
            c.unassign(bone)
        coll.assign(bone)

    # Custom toggle property on armature so users/scripts can enable/disable rig driving cleanly
    arm_obj["face_rig_enabled"] = 1.0

    # Pose bone limits & custom properties for full 52-channel coverage
    for name in ctrl_names:
        pb = arm_obj.pose.bones[name]
        pb.rotation_mode = 'XYZ'
        if name != "Face_Root":
            # Add Limit Location constraint in local space so artists can't break the rig
            for c in list(pb.constraints):
                pb.constraints.remove(c)
            lim = pb.constraints.new('LIMIT_LOCATION')
            lim.owner_space = 'LOCAL'
            lim.use_min_x = lim.use_max_x = True
            lim.use_min_y = lim.use_max_y = True
            lim.use_min_z = lim.use_max_z = True
            lim.min_x, lim.max_x = -0.015, 0.015
            lim.min_y, lim.max_y = -0.015, 0.015
            lim.min_z, lim.max_z = -0.015, 0.015

    # Wire drivers from facial control bones -> all 52 ARKit shape keys!
    # Local bone Y is along tail-head (+Z world for vertical controls); local X is +X world; local Z is -Y/+Y.
    # Let's check exact bone local axes: for vertical bone head=(x,y,z0)->tail=(x,y,z0+dz),
    # local +Y = world +Z (UP), local +X = world +X (Character LEFT), local +Z = world +Y (BACK).
    sk_data = body_obj.data.shape_keys
    scale = 0.010  # 1 cm of control motion = 1.0 blendshape weight

    def add_driver(key_name, bone_name, transform_type, expr_template):
        kb = sk_data.key_blocks[key_name]
        kb.driver_remove("value")
        fc = kb.driver_add("value")
        drv = fc.driver
        drv.type = 'SCRIPTED'

        v = drv.variables.new()
        v.name = "v"
        v.type = 'TRANSFORMS'
        v.targets[0].id = arm_obj
        v.targets[0].bone_target = bone_name
        v.targets[0].transform_type = transform_type
        v.targets[0].transform_space = 'LOCAL_SPACE'

        en = drv.variables.new()
        en.name = "en"
        en.type = 'SINGLE_PROP'
        en.targets[0].id = arm_obj
        en.targets[0].data_path = '["face_rig_enabled"]'

        drv.expression = f"en * ({expr_template})"

    # Helper expressions (clamped 0..1)
    pos = f"max(0.0, min(1.0, v / {scale}))"
    neg = f"max(0.0, min(1.0, -v / {scale}))"

    # Brows (5)
    add_driver("browDownLeft",     "CTRL_BrowInner.L", "LOC_Y", neg)
    add_driver("browDownRight",    "CTRL_BrowInner.R", "LOC_Y", neg)
    # browInnerUp driven by average of both inner brow controls going UP
    kb_biu = sk_data.key_blocks["browInnerUp"]
    kb_biu.driver_remove("value")
    drv = kb_biu.driver_add("value").driver
    drv.type = 'SCRIPTED'
    for vn, bn in [("vl", "CTRL_BrowInner.L"), ("vr", "CTRL_BrowInner.R")]:
        v = drv.variables.new()
        v.name = vn
        v.type = 'TRANSFORMS'
        v.targets[0].id = arm_obj
        v.targets[0].bone_target = bn
        v.targets[0].transform_type = 'LOC_Y'
        v.targets[0].transform_space = 'LOCAL_SPACE'
    en = drv.variables.new()
    en.name = "en"
    en.type = 'SINGLE_PROP'
    en.targets[0].id = arm_obj
    en.targets[0].data_path = '["face_rig_enabled"]'
    drv.expression = f"en * max(0.0, min(1.0, (max(0.0, vl) + max(0.0, vr)) / (2.0 * {scale})))"

    add_driver("browOuterUpLeft",  "CTRL_BrowOuter.L", "LOC_Y", pos)
    add_driver("browOuterUpRight", "CTRL_BrowOuter.R", "LOC_Y", pos)

    # Cheeks (3)
    # cheekPuff driven by either cheek pulling forward (local -Z)
    kb_cp = sk_data.key_blocks["cheekPuff"]
    kb_cp.driver_remove("value")
    drv = kb_cp.driver_add("value").driver
    drv.type = 'SCRIPTED'
    for vn, bn in [("vl", "CTRL_Cheek.L"), ("vr", "CTRL_Cheek.R")]:
        v = drv.variables.new()
        v.name = vn
        v.type = 'TRANSFORMS'
        v.targets[0].id = arm_obj
        v.targets[0].bone_target = bn
        v.targets[0].transform_type = 'LOC_Z'
        v.targets[0].transform_space = 'LOCAL_SPACE'
    en = drv.variables.new()
    en.name = "en"; en.type = 'SINGLE_PROP'; en.targets[0].id = arm_obj; en.targets[0].data_path = '["face_rig_enabled"]'
    drv.expression = f"en * max(0.0, min(1.0, max(-vl, -vr) / {scale}))"

    add_driver("cheekSquintLeft",  "CTRL_Cheek.L", "LOC_Y", pos)
    add_driver("cheekSquintRight", "CTRL_Cheek.R", "LOC_Y", pos)

    # Eyes (14)
    add_driver("eyeBlinkLeft",     "CTRL_Eyelid.L",  "LOC_Y", neg)
    add_driver("eyeBlinkRight",    "CTRL_Eyelid.R",  "LOC_Y", neg)
    add_driver("eyeWideLeft",      "CTRL_Eyelid.L",  "LOC_Y", pos)
    add_driver("eyeWideRight",     "CTRL_Eyelid.R",  "LOC_Y", pos)
    add_driver("eyeSquintLeft",    "CTRL_Eyelid.L",  "LOC_Z", pos)
    add_driver("eyeSquintRight",   "CTRL_Eyelid.R",  "LOC_Z", pos)
    add_driver("eyeLookDownLeft",  "CTRL_EyeLook.L", "LOC_Y", neg)
    add_driver("eyeLookDownRight", "CTRL_EyeLook.R", "LOC_Y", neg)
    add_driver("eyeLookUpLeft",    "CTRL_EyeLook.L", "LOC_Y", pos)
    add_driver("eyeLookUpRight",   "CTRL_EyeLook.R", "LOC_Y", pos)
    add_driver("eyeLookInLeft",    "CTRL_EyeLook.L", "LOC_X", neg)
    add_driver("eyeLookOutLeft",   "CTRL_EyeLook.L", "LOC_X", pos)
    add_driver("eyeLookInRight",   "CTRL_EyeLook.R", "LOC_X", pos)
    add_driver("eyeLookOutRight",  "CTRL_EyeLook.R", "LOC_X", neg)

    # Jaw (4)
    add_driver("jawOpen",    "CTRL_Jaw", "LOC_Y", neg)
    add_driver("jawForward", "CTRL_Jaw", "LOC_Z", neg)
    add_driver("jawLeft",    "CTRL_Jaw", "LOC_X", pos)
    add_driver("jawRight",   "CTRL_Jaw", "LOC_X", neg)

    # Mouth (23)
    add_driver("mouthClose",          "CTRL_Jaw",           "LOC_Y", pos)
    add_driver("mouthSmileLeft",      "CTRL_MouthCorner.L", "LOC_Y", pos)
    add_driver("mouthSmileRight",     "CTRL_MouthCorner.R", "LOC_Y", pos)
    add_driver("mouthFrownLeft",      "CTRL_MouthCorner.L", "LOC_Y", neg)
    add_driver("mouthFrownRight",     "CTRL_MouthCorner.R", "LOC_Y", neg)
    add_driver("mouthStretchLeft",    "CTRL_MouthCorner.L", "LOC_X", pos)
    add_driver("mouthStretchRight",   "CTRL_MouthCorner.R", "LOC_X", neg)
    add_driver("mouthDimpleLeft",     "CTRL_MouthCorner.L", "LOC_Z", pos)
    add_driver("mouthDimpleRight",    "CTRL_MouthCorner.R", "LOC_Z", pos)
    add_driver("mouthPressLeft",      "CTRL_MouthCorner.L", "LOC_X", neg)
    add_driver("mouthPressRight",     "CTRL_MouthCorner.R", "LOC_X", pos)
    add_driver("mouthFunnel",         "CTRL_MouthShape",    "LOC_Y", pos)
    add_driver("mouthPucker",         "CTRL_MouthShape",    "LOC_Z", neg)
    add_driver("mouthLeft",           "CTRL_MouthShape",    "LOC_X", pos)
    add_driver("mouthRight",          "CTRL_MouthShape",    "LOC_X", neg)
    add_driver("mouthUpperUpLeft",    "CTRL_LipUpper",      "LOC_Y", pos)
    add_driver("mouthUpperUpRight",   "CTRL_LipUpper",      "LOC_Y", pos)
    add_driver("mouthShrugUpper",     "CTRL_LipUpper",      "LOC_Z", neg)
    add_driver("mouthRollUpper",      "CTRL_LipUpper",      "LOC_Z", pos)
    add_driver("mouthLowerDownLeft",  "CTRL_LipLower",      "LOC_Y", pos)
    add_driver("mouthLowerDownRight", "CTRL_LipLower",      "LOC_Y", pos)
    add_driver("mouthShrugLower",     "CTRL_LipLower",      "LOC_Z", neg)
    add_driver("mouthRollLower",      "CTRL_LipLower",      "LOC_Z", pos)

    # Nose (2)
    add_driver("noseSneerLeft",  "CTRL_Nose.L", "LOC_Y", pos)
    add_driver("noseSneerRight", "CTRL_Nose.R", "LOC_Y", pos)

    # Tongue (1)
    add_driver("tongueOut", "CTRL_Tongue", "LOC_Y", pos)

    arm_obj.hide_viewport = prev_hide_vp
    print(f"Built facial control rig '{coll_name}' ({len(ctrl_names)} controls) wired to all 52 ARKit keys.")


def main():
    root_dir = os.path.dirname(bpy.data.filepath)
    backup_path = os.path.join(root_dir, "Versions", "Character_Constructor_Before_FaceRig.blend")
    if not os.path.exists(backup_path):
        os.makedirs(os.path.dirname(backup_path), exist_ok=True)
        shutil.copy2(bpy.data.filepath, backup_path)
        print(f"Backed up original .blend to {backup_path}")

    body = bpy.data.objects["Тело"]
    arm = bpy.data.objects["Скелет"]

    snap = mk.snapshot(body)
    unweld_mouth_seam(body)
    topo = analyze_face_topology(body)
    build_arkit_shape_keys(body, topo)
    build_facial_control_rig(arm, body)

    print("=== mk.compare after unweld + ARKit 52 shape keys ===")
    mk.compare(body, snap, same_topology=False)

    # Save updated Character_Constructor.blend
    bpy.ops.wm.save_mainfile()
    print(f"Saved {bpy.data.filepath}")

    # Export RGB Mocap-ready FBX (mute drivers and reset keys to 0 for clean export!)
    sk_data = body.data.shape_keys
    muted = []
    if sk_data.animation_data:
        for fc in sk_data.animation_data.drivers:
            muted.append((fc, fc.mute))
            fc.mute = True
    for kb in sk_data.key_blocks[1:]:
        kb.value = 0.0

    # Temporarily select rig + body + default visible hair/clothes?
    # For RGB Mocap / Face tracking, export clean rig + body (and keep existing scene state unchanged after export!)
    fbx_path = os.path.join(root_dir, "Exports", "Character_Facial_ARKit.fbx")
    os.makedirs(os.path.dirname(fbx_path), exist_ok=True)
    bpy.ops.object.select_all(action='DESELECT')
    arm_h, body_h = arm.hide_viewport, body.hide_viewport
    arm.hide_viewport = False
    body.hide_viewport = False
    arm.select_set(True)
    body.select_set(True)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.export_scene.fbx(
        filepath=fbx_path,
        use_selection=True,
        object_types={'ARMATURE', 'MESH'},
        use_mesh_modifiers=False,  # preserves shape keys in Blender FBX exporter!
        add_leaf_bones=False,
        bake_anim=False,
        path_mode='AUTO',
    )
    arm.hide_viewport = arm_h
    body.hide_viewport = body_h
    for fc, was_muted in muted:
        fc.mute = was_muted
    print(f"Exported RGB Mocap-ready FBX: {fbx_path}")


if __name__ == "__main__":
    main()
