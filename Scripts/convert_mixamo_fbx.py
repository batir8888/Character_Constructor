#!/usr/bin/env python3
"""Convert a Mixamo FBX animation onto the Character / Anime glTF skeletons as animation-only GLB clips."""
import bisect
import json
import math
import pathlib
import struct
import sys
import zlib

# Mixamo bone name -> target glTF bone name
MIXAMO_TO_TARGET = {
    "Spine": "Spine",
    "Spine1": "Chest",
    "Spine2": "UpperChest",
    "Neck": "Neck",
    "Head": "Head",
    "LeftShoulder": "Clavicle.L",
    "LeftArm": "UpperArm.L",
    "LeftForeArm": "Forearm.L",
    "LeftHand": "Hand.L",
    "LeftHandThumb1": "Thumb1.L",
    "LeftHandThumb2": "Thumb2.L",
    "LeftHandThumb3": "Thumb3.L",
    "LeftHandIndex1": "Index1.L",
    "LeftHandIndex2": "Index2.L",
    "LeftHandIndex3": "Index3.L",
    "LeftHandMiddle1": "Middle1.L",
    "LeftHandMiddle2": "Middle2.L",
    "LeftHandMiddle3": "Middle3.L",
    "LeftHandRing1": "Ring1.L",
    "LeftHandRing2": "Ring2.L",
    "LeftHandRing3": "Ring3.L",
    "LeftHandPinky1": "Little1.L",
    "LeftHandPinky2": "Little2.L",
    "LeftHandPinky3": "Little3.L",
    "RightShoulder": "Clavicle.R",
    "RightArm": "UpperArm.R",
    "RightForeArm": "Forearm.R",
    "RightHand": "Hand.R",
    "RightHandThumb1": "Thumb1.R",
    "RightHandThumb2": "Thumb2.R",
    "RightHandThumb3": "Thumb3.R",
    "RightHandIndex1": "Index1.R",
    "RightHandIndex2": "Index2.R",
    "RightHandIndex3": "Index3.R",
    "RightHandMiddle1": "Middle1.R",
    "RightHandMiddle2": "Middle2.R",
    "RightHandMiddle3": "Middle3.R",
    "RightHandRing1": "Ring1.R",
    "RightHandRing2": "Ring2.R",
    "RightHandRing3": "Ring3.R",
    "RightHandPinky1": "Little1.R",
    "RightHandPinky2": "Little2.R",
    "RightHandPinky3": "Little3.R",
    "LeftUpLeg": "Thigh.L",
    "LeftLeg": "Shin.L",
    "LeftFoot": "Foot.L",
    "LeftToeBase": "Toe.L",
    "RightUpLeg": "Thigh.R",
    "RightLeg": "Shin.R",
    "RightFoot": "Foot.R",
    "RightToeBase": "Toe.R",
}
TARGET_TO_MIXAMO = {v: k for k, v in MIXAMO_TO_TARGET.items()}

FBX_KTIME_PER_SEC = 46186158000.0


# ---- Math helpers (matrices are 3x3 row-major tuples, quaternions are (x, y, z, w)) ----

def euler_xyz_to_mat(rx, ry, rz):
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    return (
        (cy * cz, cz * sx * sy - cx * sz, cx * cz * sy + sx * sz),
        (cy * sz, cx * cz + sx * sy * sz, cx * sy * sz - cz * sx),
        (-sy, cy * sx, cx * cy),
    )


def quat_to_mat(q):
    x, y, z, w = q
    return (
        (1.0 - 2.0 * (y * y + z * z), 2.0 * (x * y - z * w), 2.0 * (x * z + y * w)),
        (2.0 * (x * y + z * w), 1.0 - 2.0 * (x * x + z * z), 2.0 * (y * z - x * w)),
        (2.0 * (x * z - y * w), 2.0 * (y * z + x * w), 1.0 - 2.0 * (x * x + y * y)),
    )


def mat_to_quat(m):
    m00, m01, m02 = m[0]
    m10, m11, m12 = m[1]
    m20, m21, m22 = m[2]
    tr = m00 + m11 + m22
    if tr > 0.0:
        s = math.sqrt(tr + 1.0) * 2.0
        w = 0.25 * s
        x = (m21 - m12) / s
        y = (m02 - m20) / s
        z = (m10 - m01) / s
    elif m00 > m11 and m00 > m22:
        s = math.sqrt(1.0 + m00 - m11 - m22) * 2.0
        w = (m21 - m12) / s
        x = 0.25 * s
        y = (m01 + m10) / s
        z = (m02 + m20) / s
    elif m11 > m22:
        s = math.sqrt(1.0 + m11 - m00 - m22) * 2.0
        w = (m02 - m20) / s
        x = (m01 + m10) / s
        y = 0.25 * s
        z = (m12 + m21) / s
    else:
        s = math.sqrt(1.0 + m22 - m00 - m11) * 2.0
        w = (m10 - m01) / s
        x = (m02 + m20) / s
        y = (m12 + m21) / s
        z = 0.25 * s
    n = math.sqrt(x * x + y * y + z * z + w * w)
    return (x / n, y / n, z / n, w / n)


def mT(A):
    return (
        (A[0][0], A[1][0], A[2][0]),
        (A[0][1], A[1][1], A[2][1]),
        (A[0][2], A[1][2], A[2][2]),
    )


def mmul(A, B):
    return (
        (
            A[0][0] * B[0][0] + A[0][1] * B[1][0] + A[0][2] * B[2][0],
            A[0][0] * B[0][1] + A[0][1] * B[1][1] + A[0][2] * B[2][1],
            A[0][0] * B[0][2] + A[0][1] * B[1][2] + A[0][2] * B[2][2],
        ),
        (
            A[1][0] * B[0][0] + A[1][1] * B[1][0] + A[1][2] * B[2][0],
            A[1][0] * B[0][1] + A[1][1] * B[1][1] + A[1][2] * B[2][1],
            A[1][0] * B[0][2] + A[1][1] * B[1][2] + A[1][2] * B[2][2],
        ),
        (
            A[2][0] * B[0][0] + A[2][1] * B[1][0] + A[2][2] * B[2][0],
            A[2][0] * B[0][1] + A[2][1] * B[1][1] + A[2][2] * B[2][1],
            A[2][0] * B[0][2] + A[2][1] * B[1][2] + A[2][2] * B[2][2],
        ),
    )


def mvec(A, v):
    return (
        A[0][0] * v[0] + A[0][1] * v[1] + A[0][2] * v[2],
        A[1][0] * v[0] + A[1][1] * v[1] + A[1][2] * v[2],
        A[2][0] * v[0] + A[2][1] * v[1] + A[2][2] * v[2],
    )


def vadd(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def vsub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def qmul(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
        aw * bw - ax * bx - ay * by - az * bz,
    )


def qconj(q):
    return (-q[0], -q[1], -q[2], q[3])


def qnorm(q):
    n = math.sqrt(q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3])
    return (q[0] / n, q[1] / n, q[2] / n, q[3] / n) if n > 1e-12 else (0.0, 0.0, 0.0, 1.0)


def qslerp(a, b, t):
    dot = a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3]
    if dot < 0.0:
        b = (-b[0], -b[1], -b[2], -b[3])
        dot = -dot
    if dot > 0.9995:
        return qnorm((
            a[0] + t * (b[0] - a[0]),
            a[1] + t * (b[1] - a[1]),
            a[2] + t * (b[2] - a[2]),
            a[3] + t * (b[3] - a[3]),
        ))
    theta = math.acos(min(1.0, dot))
    sin_t = math.sin(theta)
    wa = math.sin((1.0 - t) * theta) / sin_t
    wb = math.sin(t * theta) / sin_t
    return qnorm((
        wa * a[0] + wb * b[0],
        wa * a[1] + wb * b[1],
        wa * a[2] + wb * b[2],
        wa * a[3] + wb * b[3],
    ))


def q_swing_twist_y(q):
    """Decompose q = swing * twist where twist is rotation around local Y."""
    twist = qnorm((0.0, q[1], 0.0, q[3]))
    swing = qnorm(qmul(q, qconj(twist)))
    return swing, twist


# ---- Binary FBX Parser ----

def parse_fbx(path: pathlib.Path):
    data = path.read_bytes()
    if not data.startswith(b"Kaydara FBX Binary  \x00"):
        raise ValueError(f"{path} is not a binary FBX file")
    ver = struct.unpack_from("<I", data, 23)[0]
    is64 = ver >= 7500
    pos = 27

    def read_prop(p):
        t = chr(data[p])
        p += 1
        if t == "Y":
            return struct.unpack_from("<h", data, p)[0], p + 2
        if t == "C":
            return bool(data[p]), p + 1
        if t == "I":
            return struct.unpack_from("<i", data, p)[0], p + 4
        if t == "F":
            return struct.unpack_from("<f", data, p)[0], p + 4
        if t == "D":
            return struct.unpack_from("<d", data, p)[0], p + 8
        if t == "L":
            return struct.unpack_from("<q", data, p)[0], p + 8
        if t in ("S", "R"):
            ln = struct.unpack_from("<I", data, p)[0]
            p += 4
            raw = data[p : p + ln]
            return (raw.decode("utf-8", "ignore") if t == "S" else raw), p + ln
        if t in ("f", "d", "l", "i", "b"):
            arr_len, enc, comp_len = struct.unpack_from("<III", data, p)
            p += 12
            raw = data[p : p + comp_len]
            p += comp_len
            if enc == 1:
                raw = zlib.decompress(raw)
            return (t, arr_len, raw), p
        raise ValueError(f"Unsupported FBX property type {t!r}")

    def read_node(p):
        if is64:
            end_off, num_props, prop_len = struct.unpack_from("<QQQ", data, p)
            p += 24
            sent = 25
        else:
            end_off, num_props, prop_len = struct.unpack_from("<III", data, p)
            p += 12
            sent = 13
        name_len = data[p]
        p += 1
        if end_off == 0 and num_props == 0 and prop_len == 0 and name_len == 0:
            return None, p
        name = data[p : p + name_len].decode("utf-8", "ignore")
        p += name_len
        props = []
        for _ in range(num_props):
            v, p = read_prop(p)
            props.append(v)
        children = []
        if p < end_off:
            while p < end_off - sent:
                ch, p = read_node(p)
                if ch is None:
                    break
                children.append(ch)
            p = end_off
        return (name, props, children), p

    top = []
    while pos < len(data) - 25:
        nd, pos = read_node(pos)
        if nd is None:
            break
        top.append(nd)

    objs = {}
    conns = []
    for n in top:
        if n[0] == "Objects":
            for c in n[2]:
                if c[0] in ("Model", "AnimationCurveNode", "AnimationCurve"):
                    oid = c[1][0]
                    oname = c[1][1].split("\x00")[0] if len(c[1]) > 1 else ""
                    objs[oid] = (c[0], oname, c[2])
        elif n[0] == "Connections":
            conns = [(c[1][0], c[1][1], c[1][2], c[1][3] if len(c[1]) > 3 else "") for c in n[2]]

    fparent = {}
    model_cnodes = {}
    cnode_curves = {}
    for ct, ch, pa, pr in conns:
        if ct == "OO" and ch in objs and objs[ch][0] == "Model" and pa in objs:
            fparent[ch] = pa
        elif ct == "OP" and ch in objs and pa in objs:
            if objs[ch][0] == "AnimationCurveNode" and objs[pa][0] == "Model":
                model_cnodes.setdefault(pa, {})[pr] = ch
            elif objs[ch][0] == "AnimationCurve" and objs[pa][0] == "AnimationCurveNode":
                cnode_curves.setdefault(pa, {})[pr] = ch

    rest = {}
    curve_times = None
    curve_vals = {}
    for oid, (tp, nm, chs) in objs.items():
        if tp == "Model":
            t, r = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
            for c in chs:
                if c[0] == "Properties70":
                    for p in c[2]:
                        if p[1] and p[1][0] == "Lcl Translation":
                            t = list(p[1][4:7])
                        elif p[1] and p[1][0] == "Lcl Rotation":
                            r = list(p[1][4:7])
            rest[oid] = (t, r)
        elif tp == "AnimationCurve":
            for c in chs:
                if c[0] == "KeyTime" and curve_times is None:
                    _, n, raw = c[1][0]
                    ks = struct.unpack(f"<{n}q", raw)
                    t0 = ks[0]
                    curve_times = [(k - t0) / FBX_KTIME_PER_SEC for k in ks]
                elif c[0] == "KeyValueFloat":
                    _, n, raw = c[1][0]
                    curve_vals[oid] = struct.unpack(f"<{n}f", raw)

    by_name = {v[1]: oid for oid, v in objs.items() if v[0] == "Model"}
    return objs, fparent, model_cnodes, cnode_curves, rest, curve_times, curve_vals, by_name


def extract_target_skeleton(gltf_path: pathlib.Path):
    g = json.loads(gltf_path.read_text(encoding="utf-8"))
    nodes = g["nodes"]
    skin_set = set(g["skins"][0]["joints"])

    # Keep only Rig and the 100 skeleton joint nodes, preserving exact hierarchy & names
    rig_idx = next(i for i, n in enumerate(nodes) if n.get("name") == "Rig")
    keep = {rig_idx} | skin_set

    old_to_new = {}
    out_nodes = []

    def clone(old_i):
        new_i = len(out_nodes)
        old_to_new[old_i] = new_i
        n = nodes[old_i]
        entry = {"name": n["name"]}
        if "translation" in n:
            entry["translation"] = [float(x) for x in n["translation"]]
        if "rotation" in n:
            entry["rotation"] = [float(x) for x in n["rotation"]]
        if "scale" in n:
            entry["scale"] = [float(x) for x in n["scale"]]
        out_nodes.append(entry)
        chs = [clone(c) for c in n.get("children", []) if c in keep]
        if chs:
            entry["children"] = chs
        return new_i

    root_new = clone(rig_idx)
    return out_nodes, root_new


def vscale(v, s):
    return tuple(x * s for x in v)


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def unit(v):
    return vscale(v, 1 / math.sqrt(dot(v, v)))


def turn_between(a, b):
    """Shortest rotation from one segment direction to another."""
    a, b = unit(a), unit(b)
    cross = (a[1]*b[2] - a[2]*b[1], a[2]*b[0] - a[0]*b[2], a[0]*b[1] - a[1]*b[0])
    return qnorm((*cross, 1 + dot(a, b)))


def solve_knee(hip, knee, ankle, new_hip, foot_forward):
    """Two rigid segments, the original ankle, and the original knee bend plane."""
    femur, shin = vsub(knee, hip), vsub(ankle, knee)
    axis = unit(vsub(ankle, hip))
    pole = vsub(femur, vscale(axis, dot(femur, axis)))
    if dot(pole, pole) < 1e-14:
        # A straight leg has no bend plane. Point the knee towards its toes.
        pole = vsub(foot_forward, vscale(axis, dot(foot_forward, axis)))
        if dot(pole, pole) < 1e-14:
            lateral = min(((1, 0, 0), (0, 1, 0), (0, 0, 1)), key=lambda a: abs(dot(a, axis)))
            pole = vsub(lateral, vscale(axis, dot(lateral, axis)))
    axis_new = unit(vsub(ankle, new_hip))
    pole = mvec(quat_to_mat(turn_between(axis, axis_new)), unit(pole))
    distance = math.dist(ankle, new_hip)
    along = (dot(femur, femur) - dot(shin, shin) + distance**2) / (2 * distance)
    height = math.sqrt(max(0.0, dot(femur, femur) - along**2))
    return vadd(new_hip, vadd(vscale(axis_new, along), vscale(pole, height)))


def apply_pelvis_detail(profile, times, nodes, parents, rot_tracks, pos_tracks, size, facing):
    """Layer the reference belt motion on the existing pose, before writing the GLB.

    The rigs have no pelvis joint. Move the hip sockets around their midpoint,
    feather the correction up the lumbar spine and leave both ankle targets in place.
    The glute springs inherit their moving anchors from Bend_Hip on each side.
    """
    by_name = {n["name"]: i for i, n in enumerate(nodes)}
    original_rot, original_pos = rot_tracks.copy(), pos_tracks.copy()
    keys, fps = profile["keys"], profile["fps"]
    frames = [k[0] for k in keys]
    if frames[0] != 0 or abs(frames[-1] / fps - times[-1]) > 1e-4:
        raise ValueError("Pelvis reference keys and FBX clip have different durations")
    trunk = ("Spine", "Chest", "UpperChest")
    legs = ("Thigh", "Shin", "Foot", "Bend_Knee", "Bend_Hip", "Glute")
    sides = ("L", "R")
    for name in (*trunk, *(f"{bone}.{s}" for s in sides for bone in legs)):
        rot_tracks[by_name[name]] = []
    for name in (*trunk, *(f"{bone}.{s}" for s in sides for bone in ("Thigh", "Bend_Hip"))):
        pos_tracks[by_name[name]] = []

    for frame, time in enumerate(times):
        sample = time * fps
        i = min(len(keys) - 2, max(0, bisect.bisect_right(frames, sample) - 1))
        blend = (sample - frames[i]) / (frames[i+1] - frames[i])
        dx, dy, yaw, tilt = (a + (b-a)*blend for a, b in zip(keys[i][1:], keys[i+1][1:]))
        # Keys are measured in the front-view reference, where +X points screen right.
        move = mvec(facing, (dx * size / 100, dy * size / 100, 0))
        reference_delta = euler_xyz_to_mat(0, math.radians(yaw), math.radians(tilt))
        delta = mat_to_quat(mmul(facing, mmul(reference_delta, mT(facing))))
        old, new = {}, {}

        def rest_or_key(tracks, idx, path, default):
            return tracks[idx][frame] if idx in tracks else nodes[idx].get(path, default)

        def world(idx):
            if idx not in old:
                loc = rest_or_key(original_pos, idx, "translation", (0, 0, 0))
                rot = rest_or_key(original_rot, idx, "rotation", (0, 0, 0, 1))
                if idx in parents:
                    p, q = world(parents[idx])
                    loc, rot = vadd(p, mvec(quat_to_mat(q), loc)), qnorm(qmul(q, rot))
                old[idx] = loc, rot
            return old[idx]

        def write(idx, pos, rot, translate=False):
            parent = parents[idx]
            p, q = new.get(parent) or world(parent)
            inv = qconj(q)
            local = qnorm(qmul(inv, rot))
            track = rot_tracks[idx]
            if track and dot(track[-1], local) < 0:
                local = vscale(local, -1)
            track.append(local)
            if translate:
                pos_tracks[idx].append(mvec(quat_to_mat(inv), vsub(pos, p)))
            new[idx] = pos, rot

        center = vscale(vadd(*(world(by_name["Thigh."+s])[0] for s in sides)), .5)

        def moved(pos, rotation=delta, weight=1.0):
            return vadd(vadd(center, vscale(move, weight)), mvec(quat_to_mat(rotation), vsub(pos, center)))

        # Keep the pelvis within reach of both original ankles, including the nearly
        # straight support leg. Lowering the sockets together preserves pelvis width.
        for side in sides:
            hip, knee, ankle = (world(by_name[f"{bone}.{side}"])[0] for bone in ("Thigh", "Shin", "Foot"))
            reach = math.dist(hip, knee) + math.dist(knee, ankle)
            vx, vy, vz = vsub(moved(hip), ankle)
            max_y = math.sqrt(max(0.0, reach**2 - vx*vx - vz*vz))
            if vy > max_y:
                move = vadd(move, (0, max_y - vy, 0))

        for bone, weight in zip(trunk, (1.0, .45, 0.0)):
            idx = by_name[bone]
            p, q = world(idx)
            partial = qslerp((0, 0, 0, 1), delta, weight)
            write(idx, moved(p, partial, weight), qmul(partial, q), translate=True)

        for side in sides:
            thigh, shin, foot, bend_knee, bend_hip, glute = (by_name[f"{bone}.{side}"] for bone in legs)
            (h, hq), (k, kq), (a, aq) = (world(idx) for idx in (thigh, shin, foot))
            h_new = moved(h)
            forward = vsub(world(by_name[f"Toe.{side}"])[0], a)
            k_new = solve_knee(h, k, a, h_new, forward)
            femur_turn = turn_between(vsub(k, h), vsub(k_new, h_new))
            shin_turn = turn_between(vsub(a, k), vsub(a, k_new))
            write(thigh, h_new, qmul(femur_turn, hq), translate=True)
            write(shin, k_new, qmul(shin_turn, kq))
            write(foot, a, aq)

            p, q = world(bend_hip)
            write(bend_hip, moved(p), qmul(delta, q), translate=True)
            for idx, turn in ((glute, qslerp(femur_turn, delta, .65)),
                              (bend_knee, qslerp(femur_turn, shin_turn, .5))):
                p, q = world(idx)
                thigh_child = vadd(h_new, mvec(quat_to_mat(femur_turn), vsub(p, h)))
                write(idx, thigh_child, qmul(turn, q))


def level_head_pitch(out_nodes, t_parent, t_byname, t_rest_world, rot_tracks, target_pitch_deg: float = 0.0):
    """Remove systematic downward mocap head/neck droop while preserving all nodding, turns and tilts.

    Splits the pitch-up correction anatomically across Neck and Head around each bone's own
    rest left-axis (+X in glTF rest space) so the lift always acts in the character's sagittal
    plane regardless of body yaw or spins.
    """
    if not all(k in t_byname for k in ("UpperChest", "Neck", "Head")):
        return 0.0, 0.0
    uc_i, neck_i, head_i = t_byname["UpperChest"], t_byname["Neck"], t_byname["Head"]
    if neck_i not in rot_tracks or head_i not in rot_tracks:
        return 0.0, 0.0
    num_frames = len(rot_tracks[head_i])
    if num_frames == 0:
        return 0.0, 0.0

    def axis_angle_q(axis, rad):
        ax, ay, az = unit(axis)
        h = 0.5 * rad
        s, c = math.sin(h), math.cos(h)
        return qnorm((ax * s, ay * s, az * s, c))

    def rest_q(ni):
        return tuple(out_nodes[ni].get("rotation", (0.0, 0.0, 0.0, 1.0)))

    def eval_wq(ni, fr, cache):
        if ni in cache:
            return cache[ni]
        q = rot_tracks[ni][fr] if ni in rot_tracks else rest_q(ni)
        res = qnorm(qmul(eval_wq(t_parent[ni], fr, cache), q)) if ni in t_parent else qnorm(q)
        cache[ni] = res
        return res

    local_fwd = {bi: mvec(mT(t_rest_world[bi][0]), (0.0, 0.0, 1.0)) for bi in (uc_i, neck_i, head_i)}
    local_left = {bi: mvec(mT(t_rest_world[bi][0]), (1.0, 0.0, 0.0)) for bi in (neck_i, head_i)}
    sample_frames = list(range(0, num_frames, max(1, num_frames // 240)))

    def pitch_percentiles(bi):
        vals = []
        for fr in sample_frames:
            cache = {}
            R = quat_to_mat(eval_wq(bi, fr, cache))
            fwd = mvec(R, local_fwd[bi])
            vals.append(math.degrees(math.asin(max(-1.0, min(1.0, fwd[1])))))
        vals.sort()
        m = len(vals)
        def pct(q):
            idx = q * (m - 1)
            lo = int(math.floor(idx))
            hi = min(m - 1, lo + 1)
            return vals[lo] + (vals[hi] - vals[lo]) * (idx - lo)
        return pct(0.50), pct(0.75)

    def apply_pitch_up(bi, deg):
        if abs(deg) < 1e-4:
            return
        # In glTF Y-up (+Z forward, +X left), rotating by -theta around +X pitches forward UP.
        q_up = axis_angle_q(local_left[bi], -math.radians(deg))
        track = rot_tracks[bi]
        out = []
        for q in track:
            qn = qnorm(qmul(q, q_up))
            if out and dot(out[-1], qn) < 0.0:
                qn = vscale(qn, -1.0)
            out.append(qn)
        rot_tracks[bi] = out

    u_med, _ = pitch_percentiles(uc_i)
    n_med, _ = pitch_percentiles(neck_i)
    h_med, h_p75 = pitch_percentiles(head_i)
    if h_med >= target_pitch_deg - 3.0:
        return 0.0, 0.0

    # Level the median gaze to target_pitch_deg, while preventing over-lifting clips with wide
    # downward head-bobs (like Booging) so upright moments never tilt the chin at the ceiling.
    total_lift = min(target_pitch_deg - h_med, (target_pitch_deg + 6.0) - h_p75, 30.0)
    if total_lift <= 1.0:
        return 0.0, 0.0
    desired_head = h_med + total_lift
    # Keep Neck naturally aligned between UpperChest lean and level gaze (no goose-neck)
    target_neck = max(-6.0, min(target_pitch_deg, u_med + 3.0))
    neck_lift = max(0.0, min(total_lift, target_neck - n_med))
    head_lift = total_lift - neck_lift

    apply_pitch_up(neck_i, neck_lift)
    apply_pitch_up(head_i, head_lift)

    # One residual pass on Head to cancel small 3D non-commutativity error
    h_after, _ = pitch_percentiles(head_i)
    residual = desired_head - h_after
    if abs(residual) > 0.25:
        apply_pitch_up(head_i, residual)
        head_lift += residual
        h_after, _ = pitch_percentiles(head_i)
    n_after, _ = pitch_percentiles(neck_i)
    print(f"  Head-pitch level: Neck {n_med:+.1f}->{n_after:+.1f} deg (+{neck_lift:.1f}), "
          f"Head {h_med:+.1f}->{h_after:+.1f} deg (+{head_lift:.1f})")
    return neck_lift, head_lift


def convert_fbx_to_glb(
    fbx_path: pathlib.Path,
    target_gltf: pathlib.Path,
    out_glb: pathlib.Path,
    clip_name: str,
    face_camera: bool = True,
    center_xz: bool = True,
    ground_feet: bool = True,
    level_head: bool = True,
):
    objs, fparent, model_cnodes, cnode_curves, frest, times, curve_vals, fbyname = parse_fbx(fbx_path)
    out_nodes, rig_idx = extract_target_skeleton(target_gltf)

    # Build parent map & name map on target skeleton
    t_parent = {}
    t_byname = {}
    for i, n in enumerate(out_nodes):
        t_byname[n["name"]] = i
        for c in n.get("children", []):
            t_parent[c] = i

    def t_rest_local(i):
        n = out_nodes[i]
        t = tuple(n.get("translation", (0.0, 0.0, 0.0)))
        r = tuple(n.get("rotation", (0.0, 0.0, 0.0, 1.0)))
        return t, r

    # Evaluate target skeleton rest world transforms (glTF Y-up)
    t_rest_world = {}

    def eval_t_rest(i):
        if i in t_rest_world:
            return t_rest_world[i]
        t, q = t_rest_local(i)
        R = quat_to_mat(q)
        if i in t_parent:
            pR, pt = eval_t_rest(t_parent[i])
            res = (mmul(pR, R), vadd(pt, mvec(pR, t)))
        else:
            res = (R, t)
        t_rest_world[i] = res
        return res

    for i in range(len(out_nodes)):
        eval_t_rest(i)

    # Evaluate FBX world transforms in glTF Y-up (skipping Character_Mixamo scale=100 & translation)
    R_zup_to_yup = euler_xyz_to_mat(math.radians(-90.0), 0.0, 0.0)

    def eval_fbx_world(oid, fr, cache):
        if oid in cache:
            return cache[oid]
        if objs[oid][1] == "Character_Mixamo" or oid not in fparent:
            cache[oid] = (R_zup_to_yup, (0.0, 0.0, 0.0))
            return cache[oid]
        t, r = list(frest[oid][0]), list(frest[oid][1])
        if fr is not None and oid in model_cnodes:
            for prop, cnid in model_cnodes[oid].items():
                curves = cnode_curves.get(cnid, {})
                if prop == "Lcl Translation":
                    for k, ax in enumerate(("d|X", "d|Y", "d|Z")):
                        if ax in curves:
                            t[k] = curve_vals[curves[ax]][fr]
                elif prop == "Lcl Rotation":
                    for k, ax in enumerate(("d|X", "d|Y", "d|Z")):
                        if ax in curves:
                            r[k] = curve_vals[curves[ax]][fr]
        R = euler_xyz_to_mat(math.radians(r[0]), math.radians(r[1]), math.radians(r[2]))
        pR, pt = eval_fbx_world(fparent[oid], fr, cache)
        res = (mmul(pR, R), vadd(pt, mvec(pR, t)))
        cache[oid] = res
        return res

    # Source rest world transforms
    fbx_rest_cache = {}
    for oid in fbyname.values():
        eval_fbx_world(oid, None, fbx_rest_cache)

    num_frames = len(times)
    hips_oid = fbyname["Hips"]
    ltoe_oid = fbyname["LeftToeBase"]
    rtoe_oid = fbyname["RightToeBase"]

    # First pass: inspect facing direction, horizontal center, and minimum foot height
    fwd_z_sum = 0.0
    hips_x_sum = 0.0
    hips_z_sum = 0.0
    min_toe_y = 1e9
    for fr in range(num_frames):
        c = {}
        Rh, th = eval_fbx_world(hips_oid, fr, c)
        fwd = mvec(Rh, (0.0, 0.0, 1.0))
        fwd_z_sum += fwd[2]
        hips_x_sum += th[0]
        hips_z_sum += th[2]
        _, lt = eval_fbx_world(ltoe_oid, fr, c)
        _, rt = eval_fbx_world(rtoe_oid, fr, c)
        min_toe_y = min(min_toe_y, lt[1], rt[1])

    # Rotate 180 deg around world Y if average facing direction is -Z (away from camera)
    yaw = math.pi if (face_camera and fwd_z_sum < 0.0) else 0.0
    R_yaw = euler_xyz_to_mat(0.0, yaw, 0.0)

    # Target vs source pelvis height ratio (for proportion-matched root motion on Anime rig)
    src_hips_rest_y = fbx_rest_cache[hips_oid][1][1]
    tgt_thigh_l_y = t_rest_world[t_byname["Thigh.L"]][1][1]
    height_scale = tgt_thigh_l_y / src_hips_rest_y if src_hips_rest_y > 1e-4 else 1.0

    # Ground offset so lowest toe meets target rest toe Y
    tgt_toe_rest_y = t_rest_world[t_byname["Toe.L"]][1][1]
    ground_dy = (tgt_toe_rest_y - min_toe_y * height_scale) if ground_feet else 0.0

    mean_x = (hips_x_sum / num_frames) if center_xz else 0.0
    mean_z = (hips_z_sum / num_frames) if center_xz else 0.0

    # Target Root world transform (stays fixed at rest, just like built-in clips)
    root_idx = t_byname["Root"]
    R_root_w, t_root_w = t_rest_world[root_idx]
    R_root_w_T = mT(R_root_w)

    # Target Hips rest frame: use source Hips rest orientation at target pelvis center
    # (between Thigh.L and Thigh.R in target rest pose).
    tgt_pelvis_rest_w = (
        0.5 * (t_rest_world[t_byname["Thigh.L"]][1][0] + t_rest_world[t_byname["Thigh.R"]][1][0]),
        0.5 * (t_rest_world[t_byname["Thigh.L"]][1][1] + t_rest_world[t_byname["Thigh.R"]][1][1]),
        0.5 * (t_rest_world[t_byname["Thigh.L"]][1][2] + t_rest_world[t_byname["Thigh.R"]][1][2]),
    )
    R_hips_rest_w = fbx_rest_cache[hips_oid][0]
    R_hips_rest_w_T = mT(R_hips_rest_w)

    # Offsets from target pelvis center to its direct Root-children in rest Hips-local space
    pelvis_children = ["Spine", "Thigh.L", "Thigh.R", "Bend_Hip.L", "Bend_Hip.R"]
    pelvis_child_offsets = {}
    for bn in pelvis_children:
        bi = t_byname[bn]
        pelvis_child_offsets[bn] = mvec(R_hips_rest_w_T, vsub(t_rest_world[bi][1], tgt_pelvis_rest_w))

    # Rest rotations of Bend_Hip relative to Hips and relative to Thigh
    bend_hip_in_hips = {}
    bend_hip_in_thigh = {}
    for side in ("L", "R"):
        bh_i = t_byname[f"Bend_Hip.{side}"]
        th_i = t_byname[f"Thigh.{side}"]
        bend_hip_in_hips[side] = mmul(R_hips_rest_w_T, t_rest_world[bh_i][0])
        bend_hip_in_thigh[side] = mmul(mT(t_rest_world[th_i][0]), t_rest_world[bh_i][0])

    # Pre-allocate animation tracks for every node that changes
    # Track storage: node_idx -> {"translation": [...], "rotation": [...]}
    anim_bones = set(TARGET_TO_MIXAMO.keys()) | {
        "Bend_Hip.L", "Bend_Hip.R",
        "Bend_Knee.L", "Bend_Knee.R",
        "Bend_Elbow.L", "Bend_Elbow.R",
        "Bend_Shoulder.L", "Bend_Shoulder.R",
        "Deltoid.L", "Deltoid.R",
        "ArmTwist.L", "ArmTwist.R",
        "ForearmTwist.L", "ForearmTwist.R",
    }
    pos_bones = set(pelvis_children)

    rot_tracks = {t_byname[bn]: [] for bn in anim_bones}
    pos_tracks = {t_byname[bn]: [] for bn in pos_bones}

    # Build topological order of target bones (parents before children)
    topo = list(range(len(out_nodes)))

    # Keep previous quaternion per bone for sign continuity (shortest-arc slerp)
    prev_q = {}

    def push_q(ni, q):
        q = qnorm(q)
        if ni in prev_q:
            pq = prev_q[ni]
            if q[0] * pq[0] + q[1] * pq[1] + q[2] * pq[2] + q[3] * pq[3] < 0.0:
                q = (-q[0], -q[1], -q[2], -q[3])
        prev_q[ni] = q
        rot_tracks[ni].append(q)

    for fr in range(num_frames):
        fcache = {}

        def src_world(bn):
            R, t = eval_fbx_world(fbyname[bn], fr, fcache)
            return mmul(R_yaw, R), mvec(R_yaw, t)

        # Animated Hips world transform (with yaw, centering, height scaling & grounding)
        R_hips_raw, t_hips_raw = eval_fbx_world(hips_oid, fr, fcache)
        R_hips_w = mmul(R_yaw, R_hips_raw)
        centered = (
            (t_hips_raw[0] - mean_x) * height_scale,
            t_hips_raw[1] * height_scale + ground_dy,
            (t_hips_raw[2] - mean_z) * height_scale,
        )
        t_hips_w = mvec(R_yaw, centered)
        t_hips_w = (t_hips_w[0], centered[1], t_hips_w[2])

        # Compute animated world rotations for all mapped humanoid bones
        anim_w_rot = {rig_idx: t_rest_world[rig_idx][0], root_idx: R_root_w}
        local_q_frame = {}

        for bi in topo:
            if bi in (rig_idx, root_idx):
                continue
            bn = out_nodes[bi]["name"]
            if bn in TARGET_TO_MIXAMO:
                R_w, _ = src_world(TARGET_TO_MIXAMO[bn])
                anim_w_rot[bi] = R_w
                pR_w = anim_w_rot[t_parent[bi]]
                R_loc = mmul(mT(pR_w), R_w)
                q_loc = mat_to_quat(R_loc)
                local_q_frame[bn] = q_loc
                push_q(bi, q_loc)
            else:
                # Non-humanoid bone: compute world rotation from parent (correctives overridden below)
                _, q_rest = t_rest_local(bi)
                pR_w = anim_w_rot[t_parent[bi]]
                anim_w_rot[bi] = mmul(pR_w, quat_to_mat(q_rest))

        # Pelvis direct children translations in Root-local space
        for bn in pelvis_children:
            bi = t_byname[bn]
            child_w = vadd(t_hips_w, mvec(R_hips_w, pelvis_child_offsets[bn]))
            child_in_root = mvec(R_root_w_T, vsub(child_w, t_root_w))
            pos_tracks[bi].append(child_in_root)

        # Corrective bones
        for side in ("L", "R"):
            # Bend_Hip: 42% blend between Hips orientation and Thigh orientation (in Root space)
            bh_i = t_byname[f"Bend_Hip.{side}"]
            th_i = t_byname[f"Thigh.{side}"]
            q_from_hips = mat_to_quat(mmul(R_root_w_T, mmul(R_hips_w, bend_hip_in_hips[side])))
            q_from_thigh = mat_to_quat(mmul(R_root_w_T, mmul(anim_w_rot[th_i], bend_hip_in_thigh[side])))
            push_q(bh_i, qslerp(q_from_hips, q_from_thigh, 0.42))

            # Helper for sibling corrective driven by delta of a sibling bone
            def sibling_corrective(corr_name, drv_name, weight):
                ci = t_byname[corr_name]
                di = t_byname[drv_name]
                _, qc_rest = t_rest_local(ci)
                _, qd_rest = t_rest_local(di)
                qd_anim = local_q_frame[drv_name]
                # Delta in parent space: d = qd_anim * conj(qd_rest)
                delta = qnorm(qmul(qd_anim, qconj(qd_rest)))
                partial = qslerp((0.0, 0.0, 0.0, 1.0), delta, weight)
                push_q(ci, qmul(partial, qc_rest))

            sibling_corrective(f"Bend_Knee.{side}", f"Shin.{side}", 0.50)
            sibling_corrective(f"Bend_Elbow.{side}", f"Forearm.{side}", 0.50)
            sibling_corrective(f"Bend_Shoulder.{side}", f"UpperArm.{side}", 0.46)
            sibling_corrective(f"Deltoid.{side}", f"UpperArm.{side}", 0.63)

            # ArmTwist: follow UpperArm swing 100% + local-Y twist 50%
            at_i = t_byname[f"ArmTwist.{side}"]
            ua_i = t_byname[f"UpperArm.{side}"]
            _, q_at_rest = t_rest_local(at_i)
            _, q_ua_rest = t_rest_local(ua_i)
            q_ua_anim = local_q_frame[f"UpperArm.{side}"]
            # Local delta of UpperArm in its own bone frame
            q_ua_local_delta = qnorm(qmul(qconj(q_ua_rest), q_ua_anim))
            swing, twist = q_swing_twist_y(q_ua_local_delta)
            half_twist = qslerp((0.0, 0.0, 0.0, 1.0), twist, 0.50)
            # Apply swing + half_twist in ArmTwist's frame
            q_at_anim = qmul(q_ua_rest, qmul(swing, half_twist))
            # Preserve tiny rest offset between ArmTwist and UpperArm
            q_at_offset = qmul(qconj(q_ua_rest), q_at_rest)
            push_q(at_i, qmul(q_at_anim, q_at_offset))

            # ForearmTwist: follow Hand local-Y twist 50%
            ft_i = t_byname[f"ForearmTwist.{side}"]
            hd_i = t_byname[f"Hand.{side}"]
            _, q_ft_rest = t_rest_local(ft_i)
            _, q_hd_rest = t_rest_local(hd_i)
            q_hd_anim = local_q_frame[f"Hand.{side}"]
            q_hd_local_delta = qnorm(qmul(qconj(q_hd_rest), q_hd_anim))
            _, hd_twist = q_swing_twist_y(q_hd_local_delta)
            half_hd_twist = qslerp((0.0, 0.0, 0.0, 1.0), hd_twist, 0.50)
            push_q(ft_i, qmul(q_ft_rest, half_hd_twist))

    profile = pathlib.Path(__file__).with_name(f"{fbx_path.stem}.pelvis.json")
    if profile.is_file():
        reference_yaw = math.pi if fwd_z_sum < 0.0 else 0.0
        facing = euler_xyz_to_mat(0, yaw - reference_yaw, 0)
        apply_pelvis_detail(json.loads(profile.read_text(encoding="utf-8")), times, out_nodes, t_parent,
                            rot_tracks, pos_tracks, height_scale, facing)

    if level_head:
        level_head_pitch(out_nodes, t_parent, t_byname, t_rest_world, rot_tracks)

    # ---- Pack glTF 2.0 Binary (GLB) ----
    bin_chunks = bytearray()
    buffer_views = []
    accessors = []

    def add_accessor(raw_bytes, count, comp_type, acc_type, min_max=None):
        while len(bin_chunks) % 4 != 0:
            bin_chunks.append(0)
        offset = len(bin_chunks)
        bin_chunks.extend(raw_bytes)
        bv_idx = len(buffer_views)
        buffer_views.append({
            "buffer": 0,
            "byteOffset": offset,
            "byteLength": len(raw_bytes),
        })
        acc = {
            "bufferView": bv_idx,
            "componentType": comp_type,
            "count": count,
            "type": acc_type,
        }
        if min_max is not None:
            acc["min"] = min_max[0]
            acc["max"] = min_max[1]
        acc_idx = len(accessors)
        accessors.append(acc)
        return acc_idx

    # Shared time accessor
    t_bytes = struct.pack(f"<{num_frames}f", *times)
    time_acc = add_accessor(t_bytes, num_frames, 5126, "SCALAR", ([float(times[0])], [float(times[-1])]))

    channels = []
    samplers = []

    for ni in sorted(pos_tracks.keys()):
        vals = pos_tracks[ni]
        flat = [c for v in vals for c in v]
        raw = struct.pack(f"<{len(flat)}f", *flat)
        acc = add_accessor(raw, num_frames, 5126, "VEC3")
        s_idx = len(samplers)
        samplers.append({"input": time_acc, "interpolation": "LINEAR", "output": acc})
        channels.append({"sampler": s_idx, "target": {"node": ni, "path": "translation"}})

    for ni in sorted(rot_tracks.keys()):
        vals = rot_tracks[ni]
        flat = [c for v in vals for c in v]
        raw = struct.pack(f"<{len(flat)}f", *flat)
        acc = add_accessor(raw, num_frames, 5126, "VEC4")
        s_idx = len(samplers)
        samplers.append({"input": time_acc, "interpolation": "LINEAR", "output": acc})
        channels.append({"sampler": s_idx, "target": {"node": ni, "path": "rotation"}})

    while len(bin_chunks) % 4 != 0:
        bin_chunks.append(0)

    gltf_doc = {
        "asset": {"version": "2.0", "generator": "convert_mixamo_fbx.py"},
        "scene": 0,
        "scenes": [{"name": "Scene", "nodes": [rig_idx]}],
        "nodes": out_nodes,
        "animations": [{"name": clip_name, "channels": channels, "samplers": samplers}],
        "accessors": accessors,
        "bufferViews": buffer_views,
        "buffers": [{"byteLength": len(bin_chunks)}],
    }

    json_bytes = json.dumps(gltf_doc, separators=(",", ":")).encode("utf-8")
    while len(json_bytes) % 4 != 0:
        json_bytes += b" "

    total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_chunks)
    out_glb.parent.mkdir(parents=True, exist_ok=True)
    with out_glb.open("wb") as f:
        f.write(struct.pack("<III", 0x46546C67, 2, total_len))
        f.write(struct.pack("<II", len(json_bytes), 0x4E4F534A))
        f.write(json_bytes)
        f.write(struct.pack("<II", len(bin_chunks), 0x004E4942))
        f.write(bin_chunks)

    print(
        f"Wrote {out_glb} ({total_len / 1024:.1f} KB): {num_frames} frames "
        f"({times[-1]:.2f}s), {len(channels)} channels, yaw={math.degrees(yaw):.0f} deg, "
        f"scale={height_scale:.4f}, ground_dy={ground_dy:+.4f}"
    )


if __name__ == "__main__":
    root = pathlib.Path(__file__).resolve().parent.parent
    fbx = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else root / "ZEngine/Assets/Animations/Bidiba.fbx"
    clip = sys.argv[2] if len(sys.argv) > 2 else fbx.stem
    convert_fbx_to_glb(
        fbx,
        root / "ZEngine/Assets/Character/Character.gltf",
        fbx.with_suffix(".glb"),
        clip,
    )
    convert_fbx_to_glb(
        fbx,
        root / "ZEngine/Assets/Characters/Anime/Anime.gltf",
        fbx.with_name(f"{fbx.stem}_Anime.glb"),
        clip,
    )
