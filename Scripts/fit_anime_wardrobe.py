"""Fit Main character's 6 garments (Tee, Shirt, CanvasShorts, Jeans, Skirt, LeatherPants)
and tearable Stockings (Stocking_L, Stocking_R) onto the Anime character.

Run inside Blender:
  blender --background --factory-startup --python Scripts/fit_anime_wardrobe.py -- [--preview] [--export]
"""
import json
import math
import os
import struct
import sys
from collections import defaultdict, deque
from pathlib import Path

import bpy
import bmesh
import numpy as np
from mathutils import Matrix, Vector, Quaternion
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

ROOT = Path(__file__).resolve().parent.parent
MAIN_GLTF = ROOT / "ZEngine" / "Assets" / "Character" / "Character.gltf"
MAIN_BIN = ROOT / "ZEngine" / "Assets" / "Character" / "Character.bin"
MAIN_STOCKINGS_BIN = ROOT / "ZEngine" / "Assets" / "Character" / "Stockings.bin"
ANIME_GLTF = ROOT / "ZEngine" / "Assets" / "Characters" / "Anime" / "Anime.gltf"
ANIME_BIN = ROOT / "ZEngine" / "Assets" / "Characters" / "Anime" / "Anime.bin"
ANIME_BLEND = ROOT / "Assets" / "Characters" / "Anime" / "Anime_Character_model.blend"
ANIME_PREVIEWS = ROOT / "Previews"

COMP_FMT = {5120: "b", 5121: "B", 5122: "h", 5123: "H", 5125: "I", 5126: "f"}
TYPE_CNT = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}

# 6 garments transferred from Main to Anime (Main node name -> Anime node name)
TRANSFER_GARMENTS = [
    ("Tee", "Tee"),
    ("Shirt", "Shirt"),
    ("Shorts", "CanvasShorts"),
    ("Jeans", "Jeans"),
    ("Skirt", "Skirt"),
    ("LeatherPants", "LeatherPants"),
]

# Bone group classification for region-aware fitting and weight transfer (matched against all 100 bones!)
ARM_BONE_PREFIXES = (
    "UpperArm", "ArmTwist", "Forearm", "ForearmTwist", "Hand",
    "Bend_Elbow", "Deltoid", "Biceps", "Triceps", "Flexor",
    "Thumb", "Index", "Middle", "Ring", "Little", "Thenar",
)
LEG_BONE_PREFIXES = (
    "Thigh", "ThighTwist", "Shin", "Foot", "Toe", "Bend_Knee",
    "Patella", "Calf", "Quad", "Hamstring", "Ankle",
)
TORSO_BONE_PREFIXES = (
    "Root", "Spine", "Chest", "UpperChest", "Neck", "Head",
    "Clavicle", "Pectoral", "Lat", "Trapezius", "Abdomen", "Erector",
    "Jiggle_Breast", "Jiggle_Glute", "Glute", "Bend_Hip", "Bend_Shoulder",
    "Hair",
)


def read_accessor_np(doc, buf, acc_idx):
    acc = doc["accessors"][acc_idx]
    comp = acc["componentType"]
    atype = acc["type"]
    cnt = TYPE_CNT[atype]
    n = acc["count"]
    np_dtype = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}[comp]
    elem_sz = np.dtype(np_dtype).itemsize * cnt
    if "bufferView" in acc:
        bv = doc["bufferViews"][acc["bufferView"]]
        off = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
        stride = bv.get("byteStride", elem_sz)
        if stride == elem_sz:
            arr = np.frombuffer(buf, dtype=np_dtype, count=n * cnt, offset=off).copy()
        else:
            arr = np.empty(n * cnt, dtype=np_dtype)
            for i in range(n):
                arr[i * cnt : (i + 1) * cnt] = np.frombuffer(buf, dtype=np_dtype, count=cnt, offset=off + i * stride)
    else:
        arr = np.zeros(n * cnt, dtype=np_dtype)
    if cnt > 1:
        arr = arr.reshape((n, cnt))
    if "sparse" in acc:
        sp = acc["sparse"]
        ibv = doc["bufferViews"][sp["indices"]["bufferView"]]
        ioff = ibv.get("byteOffset", 0) + sp["indices"].get("byteOffset", 0)
        idtype = {5121: np.uint8, 5123: np.uint16, 5125: np.uint32}[sp["indices"]["componentType"]]
        idxs = np.frombuffer(buf, dtype=idtype, count=sp["count"], offset=ioff)
        vbv = doc["bufferViews"][sp["values"]["bufferView"]]
        voff = vbv.get("byteOffset", 0) + sp["values"].get("byteOffset", 0)
        vals = np.frombuffer(buf, dtype=np_dtype, count=sp["count"] * cnt, offset=voff)
        if cnt > 1:
            vals = vals.reshape((sp["count"], cnt))
        arr[idxs] = vals
    return arr


def load_gltf(gltf_path, bin_path):
    doc = json.loads(Path(gltf_path).read_text(encoding="utf-8"))
    buf = Path(bin_path).read_bytes()
    return doc, buf


def compute_bone_world_matrices(doc):
    """Return dict: bone_name -> 4x4 numpy row-major world matrix in glTF Y-up space,
    plus ordered list of joint names matching skin 0.
    """
    nodes = doc["nodes"]
    parent = {}
    for i, n in enumerate(nodes):
        for c in n.get("children", []):
            parent[c] = i

    def local_mat(n):
        t = n.get("translation", [0.0, 0.0, 0.0])
        x, y, z, w = n.get("rotation", [0.0, 0.0, 0.0, 1.0])
        s = n.get("scale", [1.0, 1.0, 1.0])
        R = np.array([
            [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
        ], dtype=np.float64)
        M = np.eye(4, dtype=np.float64)
        M[:3, :3] = R * np.array(s, dtype=np.float64)[None, :]
        M[:3, 3] = t
        return M

    cache = {}
    def world_mat(i):
        if i in cache:
            return cache[i]
        M = local_mat(nodes[i])
        if i in parent:
            M = world_mat(parent[i]) @ M
        cache[i] = M
        return M

    jnames = [nodes[j]["name"] for j in doc["skins"][0]["joints"]]
    mats = {nodes[j]["name"]: world_mat(j) for j in doc["skins"][0]["joints"]}
    return jnames, mats


def compute_bone_retarget_matrices(jnames, mc_mats, an_mats):
    """Build per-joint 4x4 retargeting matrices T_j = A_j @ S_j @ inv(M_j)
    mapping Main's rest T-pose into Anime's rest A-pose with matched limb lengths.
    """
    # Segment pairs to compute longitudinal Y-scale along bone axis
    seg_children = {
        "UpperArm.L": "Forearm.L", "UpperArm.R": "Forearm.R",
        "ArmTwist.L": "Forearm.L", "ArmTwist.R": "Forearm.R",
        "Forearm.L": "Hand.L", "Forearm.R": "Hand.R",
        "ForearmTwist.L": "Hand.L", "ForearmTwist.R": "Hand.R",
        "Thigh.L": "Shin.L", "Thigh.R": "Shin.R",
        "ThighTwist.L": "Shin.L", "ThighTwist.R": "Shin.R",
        "Shin.L": "Foot.L", "Shin.R": "Foot.R",
        "Foot.L": "Toe.L", "Foot.R": "Toe.R",
    }
    T_list = []
    R_list = []
    for name in jnames:
        M = mc_mats[name]
        A = an_mats[name]
        S = np.eye(4, dtype=np.float64)
        if name in seg_children:
            ch = seg_children[name]
            lm = np.linalg.norm(mc_mats[ch][:3, 3] - M[:3, 3])
            la = np.linalg.norm(an_mats[ch][:3, 3] - A[:3, 3])
            if lm > 1e-4:
                S[1, 1] = np.clip(la / lm, 0.80, 1.25)
        T = A @ S @ np.linalg.inv(M)
        T_list.append(T)
        # Pure rotation part for transforming normals & shape key deltas
        R_list.append(A[:3, :3] @ M[:3, :3].T)
    return np.array(T_list, dtype=np.float64), np.array(R_list, dtype=np.float64)


def apply_lbs(pts, joints, weights, T_mats):
    """Apply Linear Blend Skinning to (N, 3) points using per-joint 4x4 matrices T_mats."""
    n = len(pts)
    ones = np.ones((n, 1), dtype=np.float64)
    p4 = np.hstack([pts.astype(np.float64), ones])  # (N, 4)
    out = np.zeros((n, 3), dtype=np.float64)
    for k in range(4):
        w = weights[:, k : k + 1].astype(np.float64)
        j = joints[:, k]
        # (N, 4, 4) @ (N, 4, 1) -> (N, 3)
        M = T_mats[j]  # (N, 4, 4)
        tp = np.einsum("nij,nj->ni", M[:, :3, :], p4)
        out += w * tp
    return out


def apply_lbs_vec(vecs, joints, weights, R_mats):
    """Rotate (N, 3) delta/normal vectors using per-joint 3x3 rotations R_mats."""
    out = np.zeros((len(vecs), 3), dtype=np.float64)
    v = vecs.astype(np.float64)
    for k in range(4):
        w = weights[:, k : k + 1].astype(np.float64)
        R = R_mats[joints[:, k]]
        out += w * np.einsum("nij,nj->ni", R, v)
    return out


def extract_body_mesh(doc, buf, jnames, T_mats=None):
    """Extract combined body vertices, triangles, joints, weights, and region masks (glTF Y-up)."""
    mesh = doc["meshes"][0]
    all_pts = []
    all_tris = []
    all_j = []
    all_w = []
    v_off = 0
    for prim in mesh["primitives"]:
        pts = read_accessor_np(doc, buf, prim["attributes"]["POSITION"]).astype(np.float64)
        js = read_accessor_np(doc, buf, prim["attributes"]["JOINTS_0"]).astype(np.int32)
        ws = read_accessor_np(doc, buf, prim["attributes"]["WEIGHTS_0"]).astype(np.float64)
        idx = read_accessor_np(doc, buf, prim["indices"]).astype(np.int32).reshape(-1, 3)
        if T_mats is not None:
            pts = apply_lbs(pts, js, ws, T_mats)
        all_pts.append(pts)
        all_j.append(js)
        all_w.append(ws)
        all_tris.append(idx + v_off)
        v_off += len(pts)
    pts = np.vstack(all_pts)
    tris = np.vstack(all_tris)
    js = np.vstack(all_j)
    ws = np.vstack(all_w)

    # Classify each vertex into anatomical region using its bone weights
    arm_l_idx = {i for i, n in enumerate(jnames) if n.endswith(".L") and n.startswith(ARM_BONE_PREFIXES)}
    arm_r_idx = {i for i, n in enumerate(jnames) if n.endswith(".R") and n.startswith(ARM_BONE_PREFIXES)}
    leg_l_idx = {i for i, n in enumerate(jnames) if n.endswith(".L") and n.startswith(LEG_BONE_PREFIXES)}
    leg_r_idx = {i for i, n in enumerate(jnames) if n.endswith(".R") and n.startswith(LEG_BONE_PREFIXES)}

    def group_weight(idx_set):
        mask = np.isin(js, list(idx_set))
        return np.sum(ws * mask, axis=1)

    w_arm_l = group_weight(arm_l_idx)
    w_arm_r = group_weight(arm_r_idx)
    w_leg_l = group_weight(leg_l_idx)
    w_leg_r = group_weight(leg_r_idx)

    return {
        "pts": pts,
        "tris": tris,
        "joints": js,
        "weights": ws,
        "w_arm_l": w_arm_l,
        "w_arm_r": w_arm_r,
        "w_leg_l": w_leg_l,
        "w_leg_r": w_leg_r,
    }


def make_bvh(pts, tris):
    verts = [Vector((float(p[0]), float(p[1]), float(p[2]))) for p in pts]
    polys = [(int(t[0]), int(t[1]), int(t[2])) for t in tris]
    return BVHTree.FromPolygons(verts, polys)


def gaussian_smooth_1d(arr, sigma=1.5, circular=False):
    if sigma <= 0:
        return arr.copy()
    r = max(1, int(math.ceil(3.0 * sigma)))
    x = np.arange(-r, r + 1, dtype=np.float64)
    k = np.exp(-0.5 * (x / sigma) ** 2)
    k /= k.sum()
    if circular:
        pad = np.concatenate([arr[-r:], arr, arr[:r]])
    else:
        pad = np.pad(arr, r, mode="edge")
    return np.convolve(pad, k, mode="valid")


def gaussian_smooth_2d(grid, sigma_y=1.2, sigma_t=1.2, circular_t=True):
    out = grid.copy()
    for i in range(out.shape[0]):
        out[i, :] = gaussian_smooth_1d(out[i, :], sigma=sigma_t, circular=circular_t)
    for j in range(out.shape[1]):
        out[:, j] = gaussian_smooth_1d(out[:, j], sigma=sigma_y, circular=False)
    return out


class TorsoProfile:
    """Cylindrical radial profile R(y, theta) of a body's torso (excluding arms & below-crotch gap)."""

    def __init__(self, body, bone_mats, y_min=0.44, y_max=0.87, ny=96, nt=96):
        self.y_min = y_min
        self.y_max = y_max
        self.ny = ny
        self.nt = nt
        self.ys = np.linspace(y_min, y_max, ny)
        self.thetas = np.linspace(-math.pi, math.pi, nt, endpoint=False)

        # Spine Z centerline as a function of Y
        spine_bones = ["Thigh.L", "Spine", "Chest", "UpperChest", "Neck", "Head"]
        sy = []
        sz = []
        for b in spine_bones:
            p = bone_mats[b][:3, 3]
            sy.append(p[1])
            sz.append(p[2])
        # Sort by Y
        order = np.argsort(sy)
        self.spine_y = np.array(sy)[order]
        self.spine_z = np.array(sz)[order]
        # Store thigh Y and crotch height estimate
        self.thigh_y = float(bone_mats["Thigh.L"][1, 3])
        self.spine_y_pos = float(bone_mats["Spine"][1, 3])

        # Filter to torso + pelvis + upper thigh TRIANGLES (exclude arms/hands completely!)
        pts = body["pts"]
        tris = body["tris"]
        is_arm = (body["w_arm_l"] + body["w_arm_r"]) > 0.15
        far_arm = (pts[:, 1] < 0.78) & (np.abs(pts[:, 0]) > 0.145)
        keep_v = (~is_arm) & (~far_arm) & (pts[:, 1] >= y_min - 0.04) & (pts[:, 1] <= y_max + 0.04)
        tpts = pts[keep_v]

        # Build continuous torso-only BVH for exact outside-in silhouette raycasting (zero sparse-vertex holes!)
        keep_tri = np.all(keep_v[tris], axis=1)
        torso_bvh = make_bvh(pts, tris[keep_tri])

        # Empirical Z centerline per Y slice
        dy = (y_max - y_min) / (ny - 1)
        emp_z = np.empty(ny, dtype=np.float64)
        for yi in range(ny):
            y0 = self.ys[yi]
            in_y = np.abs(tpts[:, 1] - y0) <= dy * 2.5
            if np.any(in_y):
                zs_y = tpts[in_y, 2]
                emp_z[yi] = 0.5 * (float(np.percentile(zs_y, 3)) + float(np.percentile(zs_y, 97)))
            else:
                emp_z[yi] = float(np.interp(y0, self.spine_y, self.spine_z))
        self.center_z_grid = gaussian_smooth_1d(emp_z, sigma=3.5, circular=False)

        # Estimate crotch height: lowest point near midline (|x| < 0.015) in pelvis region
        mid_pelvis = tpts[(np.abs(tpts[:, 0]) < 0.014) & (tpts[:, 1] > 0.42) & (tpts[:, 1] < 0.56)]
        self.crotch_y = float(np.percentile(mid_pelvis[:, 1], 5)) if len(mid_pelvis) else 0.49

        # Exact outside-in raycast radial silhouette R(y, theta)
        R = np.full((ny, nt), np.nan, dtype=np.float64)
        R_START = 0.32
        cos_t = np.cos(self.thetas)
        sin_t = np.sin(self.thetas)
        for yi in range(ny):
            y0 = float(self.ys[yi])
            zc = float(self.center_z_grid[yi])
            for ti in range(nt):
                sx = float(sin_t[ti])
                cz = float(cos_t[ti])
                origin = Vector((R_START * sx, y0, zc + R_START * cz))
                direction = Vector((-sx, 0.0, -cz))
                loc, nrm, _, dist = torso_bvh.ray_cast(origin, direction, R_START)
                if loc is not None:
                    r_hit = R_START - float(dist)
                    if r_hit > 0.005:
                        R[yi, ti] = r_hit

        # Fill missing bins along theta (circular linear interpolation), then along Y
        for yi in range(ny):
            row = R[yi]
            valid = ~np.isnan(row)
            if not np.any(valid):
                continue
            if not np.all(valid):
                idx = np.where(valid)[0]
                ext_x = np.concatenate([idx - nt, idx, idx + nt])
                ext_v = np.concatenate([row[idx], row[idx], row[idx]])
                R[yi] = np.interp(np.arange(nt), ext_x, ext_v)
        for ti in range(nt):
            col = R[:, ti]
            valid = ~np.isnan(col)
            if np.any(valid) and not np.all(valid):
                idx = np.where(valid)[0]
                R[:, ti] = np.interp(np.arange(ny), idx, col[idx])

        self.R_raw = gaussian_smooth_2d(R, sigma_y=1.1, sigma_t=1.2, circular_t=True)

        # Build bust-bridged radial grid for Tops (bridges smoothly across cleavage between breasts!)
        R_br = self.R_raw.copy()
        for yi in range(ny):
            y0 = self.ys[yi]
            if 0.66 <= y0 <= 0.82:
                # Convert front arc (|theta| < 1.15) to (x, z)
                front = np.abs(self.thetas) < 1.15
                fi = np.where(front)[0]
                xs = R_br[yi, fi] * np.sin(self.thetas[fi])
                zs = R_br[yi, fi] * np.cos(self.thetas[fi])
                # Left peak (x > 0.01) and right peak (x < -0.01)
                l_mask = xs > 0.012
                r_mask = xs < -0.012
                if np.any(l_mask) and np.any(r_mask):
                    li = fi[l_mask][np.argmax(zs[l_mask])]
                    ri = fi[r_mask][np.argmax(zs[r_mask])]
                    xL = R_br[yi, li] * math.sin(self.thetas[li])
                    zL = R_br[yi, li] * math.cos(self.thetas[li])
                    xR = R_br[yi, ri] * math.sin(self.thetas[ri])
                    zR = R_br[yi, ri] * math.cos(self.thetas[ri])
                    # Bridge smoothly between xR and xL (slight 15% natural dip so it doesn't look flat-board)
                    for k in fi:
                        xk = R_br[yi, k] * math.sin(self.thetas[k])
                        if xR < xk < xL:
                            t = (xk - xR) / max(xL - xR, 1e-6)
                            z_chord = zR * (1.0 - t) + zL * t
                            zk = R_br[yi, k] * math.cos(self.thetas[k])
                            z_target = max(zk, z_chord - 0.12 * max(0.0, z_chord - zk))
                            if z_target > zk:
                                R_br[yi, k] = math.hypot(xk, z_target)
        self.R_bridge = gaussian_smooth_2d(R_br, sigma_y=1.8, sigma_t=1.8, circular_t=True)

    def center_z(self, y):
        return np.interp(y, self.ys, self.center_z_grid)

    def sample(self, y, theta, bridged=False):
        grid = self.R_bridge if bridged else self.R_raw
        fy = np.clip((y - self.y_min) / (self.y_max - self.y_min) * (self.ny - 1), 0.0, self.ny - 1.0001)
        iy0 = np.floor(fy).astype(np.int32)
        wy = fy - iy0
        iy1 = np.minimum(iy0 + 1, self.ny - 1)

        ft = ((theta + math.pi) % (2.0 * math.pi)) / (2.0 * math.pi) * self.nt
        it0 = np.floor(ft).astype(np.int32) % self.nt
        wt = ft - np.floor(ft)
        it1 = (it0 + 1) % self.nt

        v00 = grid[iy0, it0]
        v01 = grid[iy0, it1]
        v10 = grid[iy1, it0]
        v11 = grid[iy1, it1]
        return (v00 * (1 - wt) + v01 * wt) * (1 - wy) + (v10 * (1 - wt) + v11 * wt) * wy


class LimbProfile:
    """Piecewise cylindrical radial profile along a limb chain (e.g. Thigh->Shin->Foot or UpperArm->Forearm->Hand)."""

    def __init__(self, pts, bone_chain_pts, bone_mat_ref, ns=64, nt=48):
        self.chain = np.array(bone_chain_pts, dtype=np.float64)  # (K, 3)
        self.segs = self.chain[1:] - self.chain[:-1]
        self.seg_lens = np.linalg.norm(self.segs, axis=1)
        self.cum_s = np.concatenate([[0.0], np.cumsum(self.seg_lens)])
        self.total_len = float(self.cum_s[-1])
        self.ns = ns
        self.nt = nt

        # Build consistent parallel-transport frame (u, v) perpendicular to limb axis at each joint
        self.axes = self.segs / np.maximum(self.seg_lens[:, None], 1e-8)
        ref_x = bone_mat_ref[:3, 0]
        self.us = []
        self.vs = []
        for ax in self.axes:
            u = ref_x - np.dot(ref_x, ax) * ax
            if np.linalg.norm(u) < 1e-4:
                u = np.array([0.0, 0.0, 1.0]) - np.dot([0.0, 0.0, 1.0], ax) * ax
            u = u / np.linalg.norm(u)
            v = np.cross(ax, u)
            v = v / np.linalg.norm(v)
            self.us.append(u)
            self.vs.append(v)
        self.us = np.array(self.us)
        self.vs = np.array(self.vs)

        # Project limb vertices onto piecewise bone axis first to compute empirical limb centerline C(s)!
        s_raw, _, _, foot_raw, u_raw, v_raw = self._project_raw(pts)
        self.s_grid = np.linspace(0.0, self.total_len, ns)
        ds = self.total_len / (ns - 1)
        dt = 2.0 * math.pi / nt

        # Empirical cross-section offset (du, dv) of this body's actual flesh center from the bone axis!
        # Only trust cross-sections past the open hip/shoulder junction (s >= 0.16 * total_len) where the limb is a closed tube.
        du_grid = np.zeros(ns, dtype=np.float64)
        dv_grid = np.zeros(ns, dtype=np.float64)
        valid_c = np.zeros(ns, dtype=bool)
        diff_raw = pts - foot_raw
        cu_all = np.sum(diff_raw * u_raw, axis=1)
        cv_all = np.sum(diff_raw * v_raw, axis=1)
        min_tube_s = 0.16 * self.total_len
        for si in range(ns):
            s0 = self.s_grid[si]
            if s0 < min_tube_s:
                continue
            m = np.abs(s_raw - s0) <= ds * 1.8
            if np.sum(m) >= 8:
                du_grid[si] = 0.5 * (float(np.percentile(cu_all[m], 5)) + float(np.percentile(cu_all[m], 95)))
                dv_grid[si] = 0.5 * (float(np.percentile(cv_all[m], 5)) + float(np.percentile(cv_all[m], 95)))
                valid_c[si] = True
        if np.any(valid_c) and not np.all(valid_c):
            idx = np.where(valid_c)[0]
            du_grid = np.interp(np.arange(ns), idx, du_grid[idx])
            dv_grid = np.interp(np.arange(ns), idx, dv_grid[idx])
        self.du_grid = gaussian_smooth_1d(du_grid, sigma=3.0, circular=False)
        self.dv_grid = gaussian_smooth_1d(dv_grid, sigma=3.0, circular=False)

        # Now compute cylindrical coordinates (s, phi, r) relative to THIS body's empirical centerline!
        s_vals, phi_vals, r_vals = self.project(pts)
        R = np.full((ns, nt), np.nan, dtype=np.float64)

        for si in range(ns):
            s0 = self.s_grid[si]
            m = np.abs(s_vals - s0) <= ds * 1.6
            if not np.any(m):
                continue
            ph = phi_vals[m]
            rr = r_vals[m]
            ti_arr = np.floor((ph + math.pi) / dt).astype(np.int32) % nt
            for ti in range(nt):
                mm = ti_arr == ti
                if np.any(mm):
                    R[si, ti] = float(np.percentile(rr[mm], 95))

        for si in range(ns):
            row = R[si]
            valid = ~np.isnan(row)
            if not np.any(valid):
                continue
            if not np.all(valid):
                idx = np.where(valid)[0]
                ext_x = np.concatenate([idx - nt, idx, idx + nt])
                ext_v = np.concatenate([row[idx], row[idx], row[idx]])
                R[si] = np.interp(np.arange(nt), ext_x, ext_v)
        for ti in range(nt):
            col = R[:, ti]
            valid = ~np.isnan(col)
            if np.any(valid) and not np.all(valid):
                idx = np.where(valid)[0]
                R[:, ti] = np.interp(np.arange(ns), idx, col[idx])
        R = np.nan_to_num(R, nan=0.03)
        self.R = gaussian_smooth_2d(R, sigma_y=1.4, sigma_t=1.4, circular_t=True)

    def _project_raw(self, pts):
        n = len(pts)
        best_d2 = np.full(n, 1e18, dtype=np.float64)
        best_s = np.zeros(n, dtype=np.float64)
        best_foot = np.zeros((n, 3), dtype=np.float64)
        best_u = np.zeros((n, 3), dtype=np.float64)
        best_v = np.zeros((n, 3), dtype=np.float64)
        for k in range(len(self.segs)):
            p0 = self.chain[k]
            ax = self.axes[k]
            L = self.seg_lens[k]
            rel = pts - p0[None, :]
            t = np.clip(rel @ ax, 0.0, L)
            foot = p0[None, :] + t[:, None] * ax[None, :]
            diff = pts - foot
            d2 = np.sum(diff * diff, axis=1)
            better = d2 < best_d2
            if np.any(better):
                best_d2[better] = d2[better]
                best_s[better] = self.cum_s[k] + t[better]
                best_foot[better] = foot[better]
                best_u[better] = self.us[k]
                best_v[better] = self.vs[k]
        return best_s, None, None, best_foot, best_u, best_v

    def project(self, pts):
        """Project (N, 3) points onto empirical centerline -> (s, phi, r)."""
        s, _, _, foot, u, v = self._project_raw(pts)
        du = np.interp(s, self.s_grid, self.du_grid)
        dv = np.interp(s, self.s_grid, self.dv_grid)
        center = foot + du[:, None] * u + dv[:, None] * v
        diff = pts - center
        cu = np.sum(diff * u, axis=1)
        cv = np.sum(diff * v, axis=1)
        phi = np.arctan2(cv, cu)
        r = np.sqrt(cu * cu + cv * cv)
        return s, phi, r

    def map_point_to(self, pts, target_limb):
        """Map (N, 3) points from THIS limb's empirical centerline/radius to `target_limb`'s centerline/radius!"""
        s, _, _, foot, u, v = self._project_raw(pts)
        du_m = np.interp(s, self.s_grid, self.du_grid)
        dv_m = np.interp(s, self.s_grid, self.dv_grid)
        center_m = foot + du_m[:, None] * u + dv_m[:, None] * v
        diff = pts - center_m
        cu = np.sum(diff * u, axis=1)
        cv = np.sum(diff * v, axis=1)
        phi = np.arctan2(cv, cu)
        r = np.sqrt(cu * cu + cv * cv)

        # Target centerline at normalized progress along limb
        s_t = np.clip(s / max(self.total_len, 1e-6) * target_limb.total_len, 0.0, target_limb.total_len)
        du_a = np.interp(s_t, target_limb.s_grid, target_limb.du_grid)
        dv_a = np.interp(s_t, target_limb.s_grid, target_limb.dv_grid)
        center_a = foot + du_a[:, None] * u + dv_a[:, None] * v

        # Preserve fabric clearance (r - R_M) around target R_A!
        r_m = self.sample(s, phi)
        r_a = target_limb.sample(s_t, phi)
        r_new = np.maximum(r + (r_a - r_m), r_a + 0.0020)
        rdir = (cu[:, None] * u + cv[:, None] * v) / np.maximum(r[:, None], 1e-8)
        target_pos = center_a + rdir * r_new[:, None]
        return target_pos - pts

    def sample(self, s, phi):
        fs = np.clip(s / max(self.total_len, 1e-6) * (self.ns - 1), 0.0, self.ns - 1.0001)
        is0 = np.floor(fs).astype(np.int32)
        ws = fs - is0
        is1 = np.minimum(is0 + 1, self.ns - 1)

        ft = ((phi + math.pi) % (2.0 * math.pi)) / (2.0 * math.pi) * self.nt
        it0 = np.floor(ft).astype(np.int32) % self.nt
        wt = ft - np.floor(ft)
        it1 = (it0 + 1) % self.nt

        v00 = self.R[is0, it0]
        v01 = self.R[is0, it1]
        v10 = self.R[is1, it0]
        v11 = self.R[is1, it1]
        return (v00 * (1 - wt) + v01 * wt) * (1 - ws) + (v10 * (1 - wt) + v11 * wt) * ws


def build_vertex_adjacency(n_verts, tris, pts=None):
    """Build edge arrays (e_src, e_dst, deg) and UV-seam weld groups for vectorized NumPy smoothing."""
    t = np.asarray(tris, dtype=np.int32)
    u = np.concatenate([t[:, 0], t[:, 1], t[:, 2], t[:, 1], t[:, 2], t[:, 0]])
    v = np.concatenate([t[:, 1], t[:, 2], t[:, 0], t[:, 0], t[:, 1], t[:, 2]])
    # Deduplicate directed edges
    keys = u.astype(np.int64) * n_verts + v.astype(np.int64)
    _, uniq = np.unique(keys, return_index=True)
    e_src = u[uniq]
    e_dst = v[uniq]
    deg = np.bincount(e_src, minlength=n_verts).astype(np.float64)
    weld_groups = []
    if pts is not None:
        pmap = defaultdict(list)
        for i, p in enumerate(pts):
            k = (round(float(p[0]), 5), round(float(p[1]), 5), round(float(p[2]), 5))
            pmap[k].append(i)
        weld_groups = [np.array(g, dtype=np.int32) for g in pmap.values() if len(g) > 1]
    return (e_src, e_dst, deg), weld_groups


def smooth_deltas(deltas, adj, weld_groups, iters=4, alpha=0.5, lock_mask=None):
    """Vectorized Laplacian smoothing of (N, ...) arrays across mesh edges (preserving UV seam welds)."""
    e_src, e_dst, deg = adj
    d = deltas.copy()
    has_nb = deg > 0
    inv_deg = np.zeros_like(deg)
    inv_deg[has_nb] = 1.0 / deg[has_nb]
    is_1d = (d.ndim == 1)
    if is_1d:
        d = d[:, None]
    for _ in range(iters):
        acc = np.zeros_like(d)
        np.add.at(acc, e_src, d[e_dst])
        avg = acc * inv_deg[:, None]
        nxt = np.where(has_nb[:, None], d * (1.0 - alpha) + avg * alpha, d)
        if lock_mask is not None:
            nxt[lock_mask] = d[lock_mask]
        for g in weld_groups:
            nxt[g] = nxt[g].mean(axis=0)
        d = nxt
    return d[:, 0] if is_1d else d


def push_out_from_bvh(pts, bvh, min_clear, adj, weld_groups, smooth_iters=5, max_push=0.045, mask=None):
    """Ensure every vertex (where mask is True) stays at least `min_clear` outside `bvh`, smoothly."""
    p = pts.copy()
    n = len(p)
    push = np.zeros((n, 3), dtype=np.float64)
    for i in range(n):
        if mask is not None and not mask[i]:
            continue
        loc, nrm, _, dist = bvh.find_nearest(Vector((p[i, 0], p[i, 1], p[i, 2])))
        if loc is None:
            continue
        diff = Vector((p[i, 0] - loc.x, p[i, 1] - loc.y, p[i, 2] - loc.z))
        signed = diff.dot(nrm)
        if signed < min_clear:
            need = min(min_clear - signed, max_push)
            push[i] = np.array([nrm.x, nrm.y, nrm.z], dtype=np.float64) * need

    # Smooth the push-out field so cloth flows over the bump smoothly instead of creasing
    if np.any(push != 0):
        push_s = smooth_deltas(push, adj, weld_groups, iters=smooth_iters, alpha=0.55)
        # Keep the larger of smoothed push and hard-minimum push along normal
        p = p + push_s
        for _ in range(2):
            hard = np.zeros((n, 3), dtype=np.float64)
            any_hard = False
            for i in range(n):
                if mask is not None and not mask[i]:
                    continue
                loc, nrm, _, _ = bvh.find_nearest(Vector((p[i, 0], p[i, 1], p[i, 2])))
                if loc is None:
                    continue
                diff = Vector((p[i, 0] - loc.x, p[i, 1] - loc.y, p[i, 2] - loc.z))
                signed = diff.dot(nrm)
                if signed < min_clear * 0.92:
                    need = min(min_clear - signed, max_push)
                    hard[i] = np.array([nrm.x, nrm.y, nrm.z], dtype=np.float64) * need
                    any_hard = True
            if not any_hard:
                break
            hard = smooth_deltas(hard, adj, weld_groups, iters=2, alpha=0.35)
            p = p + hard
            # Final strict clamp without breaking seam welds
            for i in range(n):
                if mask is not None and not mask[i]:
                    continue
                loc, nrm, _, _ = bvh.find_nearest(Vector((p[i, 0], p[i, 1], p[i, 2])))
                if loc is None:
                    continue
                diff = Vector((p[i, 0] - loc.x, p[i, 1] - loc.y, p[i, 2] - loc.z))
                signed = diff.dot(nrm)
                if signed < min_clear * 0.85:
                    need = min(min_clear * 0.95 - signed, max_push)
                    p[i] += np.array([nrm.x, nrm.y, nrm.z], dtype=np.float64) * need
            for g in weld_groups:
                p[g] = p[g].mean(axis=0)
    return p


def recompute_normals(pts, tris, orig_normals=None):
    """Recompute smooth vertex normals (area-weighted), preserving position-welded smoothness where original normals matched."""
    n = len(pts)
    nrms = np.zeros((n, 3), dtype=np.float64)
    v0 = pts[tris[:, 0]]
    v1 = pts[tris[:, 1]]
    v2 = pts[tris[:, 2]]
    fn = np.cross(v1 - v0, v2 - v0)
    np.add.at(nrms, tris[:, 0], fn)
    np.add.at(nrms, tris[:, 1], fn)
    np.add.at(nrms, tris[:, 2], fn)

    # Weld smooth normals across UV seams (only where original normals agreed, dot > 0.7)
    pmap = defaultdict(list)
    for i, p in enumerate(pts):
        k = (round(float(p[0]), 5), round(float(p[1]), 5), round(float(p[2]), 5))
        pmap[k].append(i)
    for g in pmap.values():
        if len(g) <= 1:
            continue
        if orig_normals is None:
            s = nrms[g].sum(axis=0)
            nrms[g] = s
        else:
            # Cluster by original normal agreement
            used = [False] * len(g)
            for a_idx in range(len(g)):
                if used[a_idx]:
                    continue
                cluster = [g[a_idx]]
                used[a_idx] = True
                na = orig_normals[g[a_idx]]
                for b_idx in range(a_idx + 1, len(g)):
                    if not used[b_idx] and np.dot(na, orig_normals[g[b_idx]]) > 0.7:
                        cluster.append(g[b_idx])
                        used[b_idx] = True
                if len(cluster) > 1:
                    nrms[cluster] = nrms[cluster].sum(axis=0)

    lens = np.linalg.norm(nrms, axis=1, keepdims=True)
    nrms = nrms / np.maximum(lens, 1e-8)
    return nrms.astype(np.float32)


def find_connected_islands(n_verts, tris):
    adj = [[] for _ in range(n_verts)]
    for a, b, c in tris:
        adj[a].append(b); adj[a].append(c)
        adj[b].append(a); adj[b].append(c)
        adj[c].append(a); adj[c].append(b)
    vis = np.zeros(n_verts, dtype=bool)
    islands = []
    for i in range(n_verts):
        if vis[i]:
            continue
        q = deque([i])
        vis[i] = True
        comp = []
        while q:
            u = q.popleft()
            comp.append(u)
            for nb in adj[u]:
                if not vis[nb]:
                    vis[nb] = True
                    q.append(nb)
        islands.append(comp)
    return islands


def tri_frame(a, b, c):
    """Orthonormal right-handed 3x3 frame (columns: T, B, N) and centroid of triangle (a, b, c)."""
    cent = (a + b + c) / 3.0
    e1 = b - a
    e2 = c - a
    n = np.cross(e1, e2)
    nl = np.linalg.norm(n)
    n = n / max(nl, 1e-10)
    t = e1 / max(np.linalg.norm(e1), 1e-10)
    bvec = np.cross(n, t)
    bvec = bvec / max(np.linalg.norm(bvec), 1e-10)
    return cent, np.column_stack([t, bvec, n])


def transfer_rigid_islands(island_pts_pre, island_tris, anchor_pts_pre, anchor_pts_post, anchor_tris,
                           anchor_joints=None, anchor_weights=None):
    """Move each connected island rigidly with its nearest anchor triangle on the cloth mesh."""
    bvh = make_bvh(anchor_pts_pre, anchor_tris)
    islands = find_connected_islands(len(island_pts_pre), island_tris)
    out_pts = island_pts_pre.copy()
    out_j = np.zeros((len(island_pts_pre), 4), dtype=np.int32) if anchor_joints is not None else None
    out_w = np.zeros((len(island_pts_pre), 4), dtype=np.float32) if anchor_weights is not None else None

    for comp in islands:
        c_arr = np.array(comp, dtype=np.int32)
        center = island_pts_pre[c_arr].mean(axis=0)
        loc, _, tri_idx, _ = bvh.find_nearest(Vector((center[0], center[1], center[2])))
        if tri_idx is None:
            continue
        i0, i1, i2 = anchor_tris[tri_idx]
        c_pre, F_pre = tri_frame(anchor_pts_pre[i0], anchor_pts_pre[i1], anchor_pts_pre[i2])
        c_post, F_post = tri_frame(anchor_pts_post[i0], anchor_pts_post[i1], anchor_pts_post[i2])
        R = F_post @ F_pre.T
        rel = island_pts_pre[c_arr] - c_pre[None, :]
        out_pts[c_arr] = c_post[None, :] + (rel @ R.T)
        if out_j is not None:
            # Copy bone weights from nearest vertex of anchor triangle
            dists = [np.linalg.norm(center - anchor_pts_pre[vi]) for vi in (i0, i1, i2)]
            best_v = (i0, i1, i2)[int(np.argmin(dists))]
            out_j[c_arr] = anchor_joints[best_v]
            out_w[c_arr] = anchor_weights[best_v]
    return out_pts, out_j, out_w


def transfer_weights_from_body(pts, body, jnames, region_filter=None, k_neighbors=6, smooth_adj=None,
                               smooth_weld=None, smooth_iters=3, exclude_bones=None):
    """Transfer smooth normalized 4-bone skinning weights from Anime's body to garment vertices."""
    bpts = body["pts"]
    bjs = body["joints"]
    bws = body["weights"]
    if region_filter is not None:
        idxs = np.where(region_filter)[0]
    else:
        idxs = np.arange(len(bpts))

    kd = KDTree(len(idxs))
    for k, bi in enumerate(idxs):
        p = bpts[bi]
        kd.insert(Vector((float(p[0]), float(p[1]), float(p[2]))), k)
    kd.balance()

    excl = set(exclude_bones or [])
    n = len(pts)
    n_bones = len(jnames)
    # Dense (N, n_bones) float32 weight matrix for blazing-fast vectorized smoothing!
    W = np.zeros((n, n_bones), dtype=np.float32)
    excl_mask = np.array([name in excl for name in jnames], dtype=bool)
    for i in range(n):
        p = Vector((float(pts[i, 0]), float(pts[i, 1]), float(pts[i, 2])))
        found = kd.find_n(p, k_neighbors)
        row = W[i]
        for co, k_idx, dist in found:
            bi = idxs[k_idx]
            inv_d = 1.0 / ((dist + 0.0025) ** 2)
            for s in range(4):
                w = float(bws[bi, s])
                if w <= 1e-6:
                    continue
                ji = int(bjs[bi, s])
                if not excl_mask[ji]:
                    row[ji] += w * inv_d
    rs = W.sum(axis=1, keepdims=True)
    W = np.divide(W, np.maximum(rs, 1e-8))

    if smooth_adj is not None and smooth_iters > 0:
        e_src, e_dst, deg = smooth_adj
        has_nb = deg > 0
        inv_deg = np.zeros_like(deg, dtype=np.float32)
        inv_deg[has_nb] = 1.0 / deg[has_nb]
        for _ in range(smooth_iters):
            acc = np.zeros_like(W)
            np.add.at(acc, e_src, W[e_dst])
            avg = acc * inv_deg[:, None]
            W = np.where(has_nb[:, None], W * 0.55 + avg * 0.45, W)
            if smooth_weld:
                for g in smooth_weld:
                    W[g] = W[g].mean(axis=0)

    # Top-4 bone influences per vertex (vectorized via argpartition!)
    top4_idx = np.argpartition(-W, 4, axis=1)[:, :4]
    top4_w = np.take_along_axis(W, top4_idx, axis=1)
    order = np.argsort(-top4_w, axis=1)
    out_j = np.take_along_axis(top4_idx, order, axis=1).astype(np.int32)
    out_w = np.take_along_axis(top4_w, order, axis=1).astype(np.float32)
    tot = out_w.sum(axis=1, keepdims=True)
    zero_rows = tot[:, 0] <= 1e-8
    out_w = np.divide(out_w, np.maximum(tot, 1e-8))
    if np.any(zero_rows):
        out_j[zero_rows, 0] = 0
        out_w[zero_rows, 0] = 1.0
    return out_j, out_w


def fit_all_garments(mc_doc, mc_buf, an_doc, an_buf):
    """Fit all 6 Main garments + 2 Stockings onto Anime and return structured mesh data."""
    jnames, mc_mats = compute_bone_world_matrices(mc_doc)
    an_jnames, an_mats = compute_bone_world_matrices(an_doc)
    assert jnames == an_jnames, "Bone lists differ!"

    T_mats, R_mats = compute_bone_retarget_matrices(jnames, mc_mats, an_mats)

    print("Building posed Main body and Anime body profiles...")
    mc_body = extract_body_mesh(mc_doc, mc_buf, jnames, T_mats=T_mats)
    an_body = extract_body_mesh(an_doc, an_buf, jnames, T_mats=None)
    an_bvh = make_bvh(an_body["pts"], an_body["tris"])

    # Build torso profiles
    mc_torso = TorsoProfile(mc_body, an_mats)  # mc_body is now posed to an_mats!
    an_torso = TorsoProfile(an_body, an_mats)
    print(f"  Crotch Y: Main_posed={mc_torso.crotch_y:.4f}, Anime={an_torso.crotch_y:.4f}")

    # Build limb profiles (using Anime bone chains since mc_body is posed to Anime bones!)
    def limb_chain(names):
        return [an_mats[b][:3, 3] for b in names]

    arm_l_pts_mc = mc_body["pts"][mc_body["w_arm_l"] > 0.35]
    arm_l_pts_an = an_body["pts"][an_body["w_arm_l"] > 0.35]
    arm_r_pts_mc = mc_body["pts"][mc_body["w_arm_r"] > 0.35]
    arm_r_pts_an = an_body["pts"][an_body["w_arm_r"] > 0.35]

    leg_l_pts_mc = mc_body["pts"][(mc_body["w_leg_l"] > 0.45) & (mc_body["pts"][:, 1] < 0.58)]
    leg_l_pts_an = an_body["pts"][(an_body["w_leg_l"] > 0.45) & (an_body["pts"][:, 1] < 0.58)]
    leg_r_pts_mc = mc_body["pts"][(mc_body["w_leg_r"] > 0.45) & (mc_body["pts"][:, 1] < 0.58)]
    leg_r_pts_an = an_body["pts"][(an_body["w_leg_r"] > 0.45) & (an_body["pts"][:, 1] < 0.58)]

    mc_arm_l = LimbProfile(arm_l_pts_mc, limb_chain(["UpperArm.L", "Forearm.L", "Hand.L"]), an_mats["UpperArm.L"])
    an_arm_l = LimbProfile(arm_l_pts_an, limb_chain(["UpperArm.L", "Forearm.L", "Hand.L"]), an_mats["UpperArm.L"])
    mc_arm_r = LimbProfile(arm_r_pts_mc, limb_chain(["UpperArm.R", "Forearm.R", "Hand.R"]), an_mats["UpperArm.R"])
    an_arm_r = LimbProfile(arm_r_pts_an, limb_chain(["UpperArm.R", "Forearm.R", "Hand.R"]), an_mats["UpperArm.R"])

    mc_leg_l = LimbProfile(leg_l_pts_mc, limb_chain(["Thigh.L", "Shin.L", "Foot.L"]), an_mats["Thigh.L"])
    an_leg_l = LimbProfile(leg_l_pts_an, limb_chain(["Thigh.L", "Shin.L", "Foot.L"]), an_mats["Thigh.L"])
    mc_leg_r = LimbProfile(leg_r_pts_mc, limb_chain(["Thigh.R", "Shin.R", "Foot.R"]), an_mats["Thigh.R"])
    an_leg_r = LimbProfile(leg_r_pts_an, limb_chain(["Thigh.R", "Shin.R", "Foot.R"]), an_mats["Thigh.R"])

    # Anime body region masks for clean weight transfer (zero arm<->torso or leg<->arm bleed!)
    an_is_arm_l = an_body["w_arm_l"] > 0.30
    an_is_arm_r = an_body["w_arm_r"] > 0.30
    an_is_torso = (an_body["w_arm_l"] + an_body["w_arm_r"]) < 0.25
    an_is_leg_l = (an_body["w_leg_l"] > 0.30) & (an_body["w_arm_l"] < 0.15)
    an_is_leg_r = (an_body["w_leg_r"] > 0.30) & (an_body["w_arm_r"] < 0.15)
    an_is_lower = (an_body["w_arm_l"] + an_body["w_arm_r"]) < 0.15

    # Bone index sets on Main garments to recognize sleeves vs torso vs legs
    arm_l_idx = {i for i, n in enumerate(jnames) if n.endswith(".L") and n.startswith(ARM_BONE_PREFIXES)}
    arm_r_idx = {i for i, n in enumerate(jnames) if n.endswith(".R") and n.startswith(ARM_BONE_PREFIXES)}
    leg_l_idx = {i for i, n in enumerate(jnames) if n.endswith(".L") and n.startswith(LEG_BONE_PREFIXES)}
    leg_r_idx = {i for i, n in enumerate(jnames) if n.endswith(".R") and n.startswith(LEG_BONE_PREFIXES)}

    def group_w(js, ws, idx_set):
        return np.sum(ws * np.isin(js, list(idx_set)), axis=1)

    def smoothstep(a, b, x):
        if abs(b - a) < 1e-8:
            return np.where(x >= b, 1.0, 0.0)
        t = np.clip((x - a) / (b - a), 0.0, 1.0)
        return t * t * (3.0 - 2.0 * t)

    def torso_radial_delta(pts, bridged=False, ease_below_waist=0.0):
        """Compute radial (x, 0, z) displacement from Main_posed torso centerline/profile to Anime torso centerline/profile."""
        y = pts[:, 1]
        zc_m = mc_torso.center_z(y)
        zc_a = an_torso.center_z(y)
        dx = pts[:, 0]
        dz = pts[:, 2] - zc_m
        r = np.sqrt(dx * dx + dz * dz)
        th = np.arctan2(dx, dz)
        r_m = mc_torso.sample(y, th, bridged=bridged)
        r_a = an_torso.sample(y, th, bridged=bridged)
        dr = r_a - r_m
        # For tops below the bust/waist, don't suck inward too aggressively over Anime's narrow waist
        if ease_below_waist > 0.0:
            below = smoothstep(0.70, 0.61, y)
            dr = np.where(dr < 0.0, dr * (1.0 - ease_below_waist * below), dr)
        dir_x = dx / np.maximum(r, 1e-6)
        dir_z = dz / np.maximum(r, 1e-6)
        out = np.zeros_like(pts)
        out[:, 0] = dir_x * dr
        out[:, 2] = (zc_a - zc_m) + dir_z * dr
        return out

    def limb_radial_delta(pts, mc_limb, an_limb):
        return mc_limb.map_point_to(pts, an_limb)

    # Helper to load a Main garment mesh (with Свобода посадки = 0.3 baked in!)
    def load_main_garment(main_name):
        m = next(x for x in mc_doc["meshes"] if x["name"] == main_name + "Surface")
        tnames = m.get("extras", {}).get("targetNames", [])
        fdrivers = m.get("extras", {}).get("foldDrivers", [])
        keep_keys = [k for k in tnames if k.startswith("Fold.") or k.startswith("Подъём низа над бедром")]
        ease_idx = tnames.index("Свобода посадки") if "Свобода посадки" in tnames else -1

        prims = []
        for prim in m["primitives"]:
            pts = read_accessor_np(mc_doc, mc_buf, prim["attributes"]["POSITION"]).astype(np.float64)
            nrm = read_accessor_np(mc_doc, mc_buf, prim["attributes"]["NORMAL"]).astype(np.float64)
            uv0 = read_accessor_np(mc_doc, mc_buf, prim["attributes"]["TEXCOORD_0"]).astype(np.float32)
            uv1 = read_accessor_np(mc_doc, mc_buf, prim["attributes"]["TEXCOORD_1"]).astype(np.float32) if "TEXCOORD_1" in prim["attributes"] else None
            js = read_accessor_np(mc_doc, mc_buf, prim["attributes"]["JOINTS_0"]).astype(np.int32)
            ws = read_accessor_np(mc_doc, mc_buf, prim["attributes"]["WEIGHTS_0"]).astype(np.float64)
            tris = read_accessor_np(mc_doc, mc_buf, prim["indices"]).astype(np.int32).reshape(-1, 3)
            mat_name = mc_doc["materials"][prim["material"]]["name"]

            # Bake default Свобода посадки = 0.3
            targets = prim.get("targets", [])
            if ease_idx >= 0 and ease_idx < len(targets):
                d_ease = read_accessor_np(mc_doc, mc_buf, targets[ease_idx]["POSITION"]).astype(np.float64)
                pts = pts + 0.3 * d_ease

            # Extract kept shape keys
            sk = {}
            for kname in keep_keys:
                ki = tnames.index(kname)
                if ki < len(targets):
                    dp = read_accessor_np(mc_doc, mc_buf, targets[ki]["POSITION"]).astype(np.float64)
                    dn = read_accessor_np(mc_doc, mc_buf, targets[ki]["NORMAL"]).astype(np.float64) if "NORMAL" in targets[ki] else np.zeros_like(dp)
                    sk[kname] = (dp, dn)

            prims.append({
                "mat_name": mat_name,
                "pts": pts,
                "nrm": nrm,
                "uv0": uv0,
                "uv1": uv1,
                "joints": js,
                "weights": ws,
                "tris": tris,
                "shape_keys": sk,
            })
        return prims, keep_keys, fdrivers

    fitted = {}
    bottom_waist_pts = []

    # Process BOTTOMS first so Tops can clear waistbands cleanly!
    # Also include Anime's native Shorts points for top hem clearance!
    an_shorts_mesh = next(x for x in an_doc["meshes"] if x["name"] == "ShortsSurface")
    an_sh_pts = read_accessor_np(an_doc, an_buf, an_shorts_mesh["primitives"][0]["attributes"]["POSITION"]).astype(np.float64)
    an_sh_tris = read_accessor_np(an_doc, an_buf, an_shorts_mesh["primitives"][0]["indices"]).astype(np.int32).reshape(-1, 3)
    bottom_waist_pts.append((an_sh_pts, an_sh_tris))
    bottom_waist_env = None

    order = [
        ("Shorts", "CanvasShorts"),
        ("Jeans", "Jeans"),
        ("LeatherPants", "LeatherPants"),
        ("Skirt", "Skirt"),
        ("Tee", "Tee"),
        ("Shirt", "Shirt"),
    ]

    for main_name, anime_name in order:
        print(f"\nFitting {main_name} -> Anime:{anime_name}...")
        prims, keep_keys, fdrivers = load_main_garment(main_name)

        # Identify which primitives are cloth vs rigid hardware (buttons, leather metal)
        rigid_mats = {"Пуговицы • тёмный перламутр", "Отверстия пуговиц", "Нить пуговиц", "Штаны • металл"}
        cloth_idxs = [i for i, p in enumerate(prims) if p["mat_name"] not in rigid_mats]
        rigid_idxs = [i for i, p in enumerate(prims) if p["mat_name"] in rigid_mats]

        # Combine cloth primitives for unified deformation & smoothing across material boundaries!
        c_pts_orig = np.vstack([prims[i]["pts"] for i in cloth_idxs])
        c_nrm_orig = np.vstack([prims[i]["nrm"] for i in cloth_idxs])
        c_js_orig = np.vstack([prims[i]["joints"] for i in cloth_idxs])
        c_ws_orig = np.vstack([prims[i]["weights"] for i in cloth_idxs])
        c_tris_list = []
        c_slices = []
        off = 0
        for i in cloth_idxs:
            nv = len(prims[i]["pts"])
            c_slices.append((i, off, off + nv))
            c_tris_list.append(prims[i]["tris"] + off)
            off += nv
        c_tris = np.vstack(c_tris_list)

        # Stage 1: Exact Bone-Space Retargeting (T-pose -> Anime A-pose!)
        c_pts_s1 = apply_lbs(c_pts_orig, c_js_orig, c_ws_orig, T_mats)
        c_nrm_s1 = apply_lbs_vec(c_nrm_orig, c_js_orig, c_ws_orig, R_mats)

        adj, weld_groups = build_vertex_adjacency(len(c_pts_s1), c_tris, pts=c_pts_s1)

        # Stage 2: Anatomy-Aware Body-to-Body Volumetric Warp
        if main_name in ("Shorts", "Jeans", "LeatherPants"):
            # Lower garments: blend Torso pelvis/hips -> Left/Right Leg cylindrical profiles BELOW crotch!
            y = c_pts_s1[:, 1]
            # Above Y=0.525 pure Torso (smooth waist/hips/glutes); below Y=0.435 pure per-leg cylinder!
            leg_blend = smoothstep(0.525, 0.435, y)
            d_torso = torso_radial_delta(c_pts_s1, bridged=False, ease_below_waist=0.0)
            d_leg_l = limb_radial_delta(c_pts_s1, mc_leg_l, an_leg_l)
            d_leg_r = limb_radial_delta(c_pts_s1, mc_leg_r, an_leg_r)
            lr_mix = smoothstep(-0.015, 0.015, c_pts_s1[:, 0])[:, None]
            d_leg = lr_mix * d_leg_l + (1.0 - lr_mix) * d_leg_r

            delta = (1.0 - leg_blend[:, None]) * d_torso + leg_blend[:, None] * d_leg
            # Gentle crotch vertical alignment (only near midline right under pelvis)
            crotch_dy = np.clip(an_torso.crotch_y - mc_torso.crotch_y, -0.025, 0.025)
            crotch_w = smoothstep(0.055, 0.012, np.abs(c_pts_s1[:, 0])) * smoothstep(0.56, 0.50, y) * smoothstep(0.41, 0.47, y)
            delta[:, 1] += crotch_dy * crotch_w * 0.6

            delta = smooth_deltas(delta, adj, weld_groups, iters=10, alpha=0.5)
            c_pts_s2 = c_pts_s1 + delta
            # Ensure clean clearance from Anime body
            min_clr = 0.0028 if main_name != "LeatherPants" else 0.0025
            c_pts_s3 = push_out_from_bvh(c_pts_s2, an_bvh, min_clear=min_clr, adj=adj, weld_groups=weld_groups, smooth_iters=6)
            # Final strict clearance check for any remaining tight seam vertices
            c_pts_s3 = push_out_from_bvh(c_pts_s3, an_bvh, min_clear=min_clr * 0.9, adj=adj, weld_groups=weld_groups, smooth_iters=2)

            # Transfer weights cleanly from Anime lower body (never touching arms!)
            new_j, new_w = transfer_weights_from_body(
                c_pts_s3, an_body, jnames, region_filter=an_is_lower, k_neighbors=6,
                smooth_adj=adj, smooth_weld=weld_groups, smooth_iters=3,
                exclude_bones=[n for n in jnames if n.startswith(ARM_BONE_PREFIXES)]
            )
            bottom_waist_pts.append((c_pts_s3, c_tris))

        elif main_name == "Skirt":
            # Pleated skirt: preserve razor-crisp knife pleats while expanding base cone over Anime's hips!
            y = c_pts_s1[:, 1]
            zc = an_torso.center_z(y)
            dx = c_pts_s1[:, 0]
            dz = c_pts_s1[:, 2] - zc
            r = np.sqrt(dx * dx + dz * dz)
            th = np.arctan2(dx, dz)

            # Decompose radius into smooth base envelope (vectorized!) + pleat_delta!
            r_smooth = smooth_deltas(r, adj, weld_groups, iters=22, alpha=0.55)
            pleat_delta = r - r_smooth

            # Target torso radius difference + Anime body safety envelope
            r_m = mc_torso.sample(y, th, bridged=False)
            r_a = an_torso.sample(y, th, bridged=False)
            # Waistband (y > 0.605): hug Anime waist; pleated skirt (y <= 0.605): expand over hips/glutes smoothly
            dr_body = r_a - r_m
            # Also ensure inner pleat valley clears Anime body by >= 4mm at hem, 2.5mm at waist
            waist_t = smoothstep(0.60, 0.625, y)
            min_env_clr = 0.0028 * waist_t + 0.0085 * (1.0 - waist_t)
            target_r_base = np.maximum(r_smooth + dr_body, r_a + min_env_clr - np.minimum(pleat_delta, 0.0))
            # Smooth target_r_base so flare is graceful and continuous from waist to hem
            target_r_base = smooth_deltas(target_r_base, adj, weld_groups, iters=10, alpha=0.50)

            new_r = target_r_base + pleat_delta
            dir_x = dx / np.maximum(r, 1e-6)
            dir_z = dz / np.maximum(r, 1e-6)
            c_pts_s2 = c_pts_s1.copy()
            c_pts_s2[:, 0] = dir_x * new_r
            c_pts_s2[:, 2] = zc + dir_z * new_r

            c_pts_s3 = push_out_from_bvh(c_pts_s2, an_bvh, min_clear=0.0032, adj=adj, weld_groups=weld_groups, smooth_iters=5)

            # Skirt weights: smooth lower-body weights (mostly Spine + Thigh.L/R + Jiggle_Glute) so MeshCloth works cleanly!
            new_j, new_w = transfer_weights_from_body(
                c_pts_s3, an_body, jnames, region_filter=an_is_lower, k_neighbors=10,
                smooth_adj=adj, smooth_weld=weld_groups, smooth_iters=8,
                exclude_bones=[n for n in jnames if n.startswith(ARM_BONE_PREFIXES)]
            )
            bottom_waist_pts.append((c_pts_s3, c_tris))

        elif main_name in ("Tee", "Shirt"):
            if bottom_waist_env is None and bottom_waist_pts:
                # Build combined outer radial envelope of all bottoms (above y=0.56) so tops clear waistbands cleanly!
                bw_pts_list = []
                bw_tris_list = []
                boff = 0
                for bpts, btris in bottom_waist_pts:
                    bw_pts_list.append(bpts)
                    bw_tris_list.append(btris + boff)
                    boff += len(bpts)
                bw_pts = np.vstack(bw_pts_list)
                bw_tris = np.vstack(bw_tris_list)
                bw_body = {"pts": bw_pts, "tris": bw_tris, "w_arm_l": np.zeros(len(bw_pts)), "w_arm_r": np.zeros(len(bw_pts))}
                bottom_waist_env = TorsoProfile(bw_body, an_mats, y_min=0.56, y_max=0.69, ny=32, nt=96)
                bottom_waist_env.center_z_grid = an_torso.center_z(bottom_waist_env.ys)
            # Upper garments: bust-bridged Torso map + Arm_L / Arm_R sleeve maps + crisp collar + hem over waistbands!
            w_al = group_w(c_js_orig, c_ws_orig, arm_l_idx)
            w_ar = group_w(c_js_orig, c_ws_orig, arm_r_idx)
            w_arm = np.clip(w_al + w_ar, 0.0, 1.0)
            # Smooth transition from torso to sleeves
            arm_blend = smoothstep(0.20, 0.70, w_arm)
            al_share = w_al / np.maximum(w_arm, 1e-6)
            ar_share = w_ar / np.maximum(w_arm, 1e-6)

            d_torso = torso_radial_delta(c_pts_s1, bridged=True, ease_below_waist=0.55)
            d_al = limb_radial_delta(c_pts_s1, mc_arm_l, an_arm_l)
            d_ar = limb_radial_delta(c_pts_s1, mc_arm_r, an_arm_r)
            d_arm = al_share[:, None] * d_al + ar_share[:, None] * d_ar

            # Collar / neckline (y > 0.815, torso): preserve crisp collar form with gentle radial follow
            y = c_pts_s1[:, 1]
            if main_name == "Shirt":
                collar_t = smoothstep(0.805, 0.835, y) * (1.0 - arm_blend)
                d_torso = d_torso * (1.0 - 0.35 * collar_t[:, None])

            delta = (1.0 - arm_blend[:, None]) * d_torso + arm_blend[:, None] * d_arm
            delta = smooth_deltas(delta, adj, weld_groups, iters=10, alpha=0.5)
            c_pts_s2 = c_pts_s1 + delta

            # Clear Anime's body smoothly
            min_clr = 0.0026 if main_name == "Tee" else 0.0028
            c_pts_s3 = push_out_from_bvh(c_pts_s2, an_bvh, min_clear=min_clr, adj=adj, weld_groups=weld_groups, smooth_iters=6)

            # Ensure lower hem (y < 0.68, torso only) clears all fitted bottom waistbands smoothly outward!
            # Use outward radial clearance from spine centerline (never BVH on solidified double-walled pants!)
            hem_mask = (c_pts_s3[:, 1] < 0.680) & (arm_blend < 0.25)
            if np.any(hem_mask) and bottom_waist_env is not None:
                hy = c_pts_s3[:, 1]
                hzc = an_torso.center_z(hy)
                hdx = c_pts_s3[:, 0]
                hdz = c_pts_s3[:, 2] - hzc
                hr = np.sqrt(hdx * hdx + hdz * hdz)
                hth = np.arctan2(hdx, hdz)
                # Sample maximum outer radius of all bottoms at each (y, theta)
                r_bot = bottom_waist_env.sample(hy, hth, bridged=False)
                need_r = np.where(hem_mask & (hr < r_bot + 0.0025), (r_bot + 0.0025) - hr, 0.0)
                if np.any(need_r > 0):
                    hpush = np.zeros_like(c_pts_s3)
                    hpush[:, 0] = (hdx / np.maximum(hr, 1e-6)) * need_r
                    hpush[:, 2] = (hdz / np.maximum(hr, 1e-6)) * need_r
                    hpush = smooth_deltas(hpush, adj, weld_groups, iters=6, alpha=0.50)
                    c_pts_s3 = c_pts_s3 + hpush

            # Region-separated weight transfer (Torso -> Anime torso; Sleeve L -> Anime Arm L; Sleeve R -> Anime Arm R)
            # This guarantees ZERO arm<->torso or cuff<->thigh weight bleeding in A-pose!
            j_torso, w_torso = transfer_weights_from_body(
                c_pts_s3, an_body, jnames, region_filter=an_is_torso, k_neighbors=6,
                smooth_adj=adj, smooth_weld=weld_groups, smooth_iters=2,
                exclude_bones=[n for n in jnames if n.startswith(ARM_BONE_PREFIXES)]
            )
            j_al, w_al_t = transfer_weights_from_body(
                c_pts_s3, an_body, jnames, region_filter=an_is_arm_l, k_neighbors=6,
                smooth_adj=adj, smooth_weld=weld_groups, smooth_iters=2
            )
            j_ar, w_ar_t = transfer_weights_from_body(
                c_pts_s3, an_body, jnames, region_filter=an_is_arm_r, k_neighbors=6,
                smooth_adj=adj, smooth_weld=weld_groups, smooth_iters=2
            )

            # Blend weights smoothly across shoulder seam using arm_blend
            n = len(c_pts_s3)
            new_j = np.zeros((n, 4), dtype=np.int32)
            new_w = np.zeros((n, 4), dtype=np.float32)
            for i in range(n):
                ab = float(arm_blend[i])
                if ab < 0.02:
                    new_j[i] = j_torso[i]; new_w[i] = w_torso[i]
                elif ab > 0.98:
                    if w_al[i] >= w_ar[i]:
                        new_j[i] = j_al[i]; new_w[i] = w_al_t[i]
                    else:
                        new_j[i] = j_ar[i]; new_w[i] = w_ar_t[i]
                else:
                    acc = defaultdict(float)
                    for s in range(4):
                        if w_torso[i, s] > 0:
                            acc[int(j_torso[i, s])] += float(w_torso[i, s]) * (1.0 - ab)
                    ja, wa = (j_al[i], w_al_t[i]) if w_al[i] >= w_ar[i] else (j_ar[i], w_ar_t[i])
                    for s in range(4):
                        if wa[s] > 0:
                            acc[int(ja[s])] += float(wa[s]) * ab
                    top4 = sorted(acc.items(), key=lambda kv: -kv[1])[:4]
                    tot = sum(v for _, v in top4)
                    for s, (ji, wv) in enumerate(top4):
                        new_j[i, s] = ji; new_w[i, s] = wv / max(tot, 1e-8)

        # Recompute smooth normals for cloth
        c_nrm_final = recompute_normals(c_pts_s3, c_tris, orig_normals=c_nrm_s1)

        # Verify zero penetration stats
        min_signed = 1e9
        pen_cnt = 0
        for p in c_pts_s3:
            loc, nrm, _, _ = an_bvh.find_nearest(Vector((p[0], p[1], p[2])))
            if loc is not None:
                sd = Vector((p[0] - loc.x, p[1] - loc.y, p[2] - loc.z)).dot(nrm)
                if sd < min_signed:
                    min_signed = sd
                if sd < 0.0:
                    pen_cnt += 1
        print(f"  {anime_name} cloth: verts={len(c_pts_s3)}, min_clearance={min_signed*1000:.2f} mm, penetrating={pen_cnt}")

        # Slice cloth results back into per-primitive dicts + transform shape keys!
        out_prims = [None] * len(prims)
        for pi, s0, s1 in c_slices:
            p_src = prims[pi]
            p_pts = c_pts_s3[s0:s1]
            p_nrm = c_nrm_final[s0:s1]
            p_js = new_j[s0:s1]
            p_ws = new_w[s0:s1]
            p_sk = {}
            for kname in keep_keys:
                if kname in p_src["shape_keys"]:
                    dp_orig, dn_orig = p_src["shape_keys"][kname]
                    dp = apply_lbs_vec(dp_orig, p_src["joints"], p_src["weights"], R_mats)
                    dn = apply_lbs_vec(dn_orig, p_src["joints"], p_src["weights"], R_mats)
                    # Clamp target position so activating the shape key doesn't clip into Anime body
                    if np.max(np.abs(dp)) > 1e-6:
                        moved = p_pts + dp
                        for vi in range(len(moved)):
                            if np.dot(dp[vi], dp[vi]) < 1e-10:
                                continue
                            loc, nrm, _, _ = an_bvh.find_nearest(Vector((moved[vi, 0], moved[vi, 1], moved[vi, 2])))
                            if loc is not None:
                                sd = Vector((moved[vi, 0] - loc.x, moved[vi, 1] - loc.y, moved[vi, 2] - loc.z)).dot(nrm)
                                if sd < 0.0016:
                                    need = 0.0018 - sd
                                    dp[vi] += np.array([nrm.x, nrm.y, nrm.z]) * need
                    p_sk[kname] = (dp.astype(np.float32), dn.astype(np.float32))
            out_prims[pi] = {
                "mat_name": p_src["mat_name"],
                "pts": p_pts.astype(np.float32),
                "nrm": p_nrm.astype(np.float32),
                "uv0": p_src["uv0"],
                "uv1": p_src["uv1"],
                "joints": p_js.astype(np.uint8),
                "weights": p_ws.astype(np.float32),
                "tris": p_src["tris"],
                "shape_keys": p_sk,
            }

        # Rigidly transfer buttons / buttonholes / button threads / leather metal hardware!
        for pi in rigid_idxs:
            p_src = prims[pi]
            r_pts_s1 = apply_lbs(p_src["pts"], p_src["joints"], p_src["weights"], T_mats)
            r_nrm_s1 = apply_lbs_vec(p_src["nrm"], p_src["joints"], p_src["weights"], R_mats)
            r_pts_post, r_js, r_ws = transfer_rigid_islands(
                r_pts_s1, p_src["tris"], c_pts_s1, c_pts_s3, c_tris,
                anchor_joints=new_j, anchor_weights=new_w
            )
            r_nrm_post = recompute_normals(r_pts_post, p_src["tris"], orig_normals=r_nrm_s1)
            r_sk = {}
            for kname in keep_keys:
                if kname in p_src["shape_keys"]:
                    dp_orig, dn_orig = p_src["shape_keys"][kname]
                    dp = apply_lbs_vec(dp_orig, p_src["joints"], p_src["weights"], R_mats)
                    dn = apply_lbs_vec(dn_orig, p_src["joints"], p_src["weights"], R_mats)
                    r_sk[kname] = (dp.astype(np.float32), dn.astype(np.float32))
            out_prims[pi] = {
                "mat_name": p_src["mat_name"],
                "pts": r_pts_post.astype(np.float32),
                "nrm": r_nrm_post.astype(np.float32),
                "uv0": p_src["uv0"],
                "uv1": p_src["uv1"],
                "joints": r_js.astype(np.uint8),
                "weights": r_ws.astype(np.float32),
                "tris": p_src["tris"],
                "shape_keys": r_sk,
            }
            print(f"  {anime_name} rigid [{p_src['mat_name']}]: verts={len(r_pts_post)}")

        fitted[anime_name] = {
            "main_name": main_name,
            "prims": out_prims,
            "target_names": keep_keys,
            "fold_drivers": fdrivers,
        }

    # =========================================================================
    # Fit Stockings (Stocking_L, Stocking_R) preserving exact (ring, sector) grid!
    # =========================================================================
    print("\nFitting Stocking_L and Stocking_R onto Anime legs...")
    stocking_data = fit_stockings(
        mc_doc, mc_buf, an_body, an_bvh, jnames, mc_mats, an_mats, T_mats,
        mc_leg_l, an_leg_l, mc_leg_r, an_leg_r, an_is_leg_l, an_is_leg_r,
        fitted, an_sh_pts, an_sh_tris
    )

    return fitted, stocking_data, an_body, jnames


def read_main_stockings_bin(path):
    with open(path, "rb") as f:
        magic = struct.unpack("<I", f.read(4))[0]
        assert magic == 0x324B5453
        def rstr():
            s = 0; l = 0
            while True:
                b = f.read(1)[0]; l |= (b & 0x7F) << s
                if not (b & 0x80): break
                s += 7
            return f.read(l).decode("utf-8")
        ng = struct.unpack("<i", f.read(4))[0]
        garments = [rstr() for _ in range(ng)]
        nl = struct.unpack("<i", f.read(4))[0]
        legs = []
        for _ in range(nl):
            name = rstr()
            rings, sectors, n = struct.unpack("<iii", f.read(12))
            basis = np.empty((n, 3), dtype=np.float64)
            joints = np.empty((n, 4), dtype=np.int32)
            weights = np.empty((n, 4), dtype=np.float64)
            ring = np.empty(n, dtype=np.int16)
            sector = np.empty(n, dtype=np.int16)
            for v in range(n):
                x, y, z = struct.unpack("<fff", f.read(12))
                # Convert ZEngine X-flipped back to glTF Y-up space!
                basis[v] = (-x, y, z)
                joints[v] = struct.unpack("<4B", f.read(4))
                weights[v] = struct.unpack("<4f", f.read(16))
                ring[v], sector[v] = struct.unpack("<hh", f.read(4))
            t = struct.unpack("<i", f.read(4))[0]
            corners = np.empty((t, 3), dtype=np.int32)
            for i in range(t):
                corners[i] = struct.unpack("<3i", f.read(12))
                f.read(8)
            nk = struct.unpack("<i", f.read(4))[0]
            for _ in range(nk):
                rstr()
                cnt = struct.unpack("<i", f.read(4))[0]
                f.read(cnt * 16)
            legs.append({
                "name": name, "rings": rings, "sectors": sectors,
                "basis": basis, "joints": joints, "weights": weights,
                "ring": ring, "sector": sector, "corners": corners,
            })
        return garments, legs


def fit_stockings(mc_doc, mc_buf, an_body, an_bvh, jnames, mc_mats, an_mats, T_mats,
                  mc_leg_l, an_leg_l, mc_leg_r, an_leg_r, an_is_leg_l, an_is_leg_r,
                  fitted, an_sh_pts, an_sh_tris):
    """Fit both stockings (exact 133x72 grid) onto Anime's legs & compute Cover/Under masks."""
    _, src_legs = read_main_stockings_bin(MAIN_STOCKINGS_BIN)

    # Also build foot+leg BVHs for each side of Anime so stockings wrap toes & feet cleanly
    leg_l_tris_mask = np.all(an_is_leg_l[an_body["tris"]], axis=1)
    leg_r_tris_mask = np.all(an_is_leg_r[an_body["tris"]], axis=1)
    bvh_leg_l = make_bvh(an_body["pts"], an_body["tris"][leg_l_tris_mask])
    bvh_leg_r = make_bvh(an_body["pts"], an_body["tris"][leg_r_tris_mask])

    # Garment list for Cover/Under masks in Anime's Stockings.bin
    cover_garment_names = ["Shorts", "CanvasShorts", "Jeans", "Skirt", "LeatherPants"]
    garment_bvhs = {}
    garment_bvhs["Shorts"] = make_bvh(an_sh_pts, an_sh_tris)
    for gname in ("CanvasShorts", "Jeans", "Skirt", "LeatherPants"):
        g_pts = np.vstack([p["pts"].astype(np.float64) for p in fitted[gname]["prims"]])
        g_tris_l = []
        off = 0
        for p in fitted[gname]["prims"]:
            g_tris_l.append(p["tris"] + off)
            off += len(p["pts"])
        garment_bvhs[gname] = make_bvh(g_pts, np.vstack(g_tris_l))

    out_legs = []
    for leg in src_legs:
        is_left = leg["name"].endswith("_L")
        mc_limb = mc_leg_l if is_left else mc_leg_r
        an_limb = an_leg_l if is_left else an_leg_r
        leg_bvh = bvh_leg_l if is_left else bvh_leg_r
        leg_filter = an_is_leg_l if is_left else an_is_leg_r

        # Read UVs from Main's Stocking_L/R glTF primitive (3 unshared verts per triangle!)
        src_mesh = next(x for x in mc_doc["meshes"] if x["name"] == leg["name"] + "Surface")
        src_uv = read_accessor_np(mc_doc, mc_buf, src_mesh["primitives"][0]["attributes"]["TEXCOORD_0"]).astype(np.float32)

        # Stage 1: Retarget via LBS from Main to Anime bones
        pts_s1 = apply_lbs(leg["basis"], leg["joints"], leg["weights"], T_mats)

        # Stage 2: Smooth radial fit on leg + shrinkwrap projection onto Anime leg/foot with clean clearance!
        d_leg = mc_limb.map_point_to(pts_s1, an_limb)
        y_s1 = pts_s1[:, 1]
        above_ankle = np.clip((y_s1 - 0.055) / 0.045, 0.0, 1.0)
        pts_s2 = pts_s1 + d_leg * above_ankle[:, None]

        # Build a toes-only convex hull (Z > 0.012, Y < 0.045) so nylon bridges smoothly across the 5 toes
        # without ever flattening or cutting into the instep/ankle!
        foot_mask_an = leg_filter & (an_body["pts"][:, 1] < 0.075)
        foot_pts_an = an_body["pts"][foot_mask_an]
        toe_pts_an = foot_pts_an[(foot_pts_an[:, 2] > 0.010) & (foot_pts_an[:, 1] < 0.048)]
        bm_hull = bmesh.new()
        for fp in toe_pts_an:
            bm_hull.verts.new((float(fp[0]), float(fp[1]), float(fp[2])))
        bm_hull.verts.ensure_lookup_table()
        bmesh.ops.convex_hull(bm_hull, input=list(bm_hull.verts))
        bmesh.ops.triangulate(bm_hull, faces=list(bm_hull.faces))
        bmesh.ops.recalc_face_normals(bm_hull, faces=list(bm_hull.faces))
        hull_verts = [v.co.copy() for v in bm_hull.verts]
        hull_polys = [[v.index for v in f.verts] for f in bm_hull.faces]
        bm_hull.free()
        toe_hull_bvh = BVHTree.FromPolygons(hull_verts, hull_polys)

        # True foot rings (toes + instep + heel, up to ankle Y ~ 0.070)
        is_toe_v = leg["ring"] < 14
        is_foot_v = pts_s2[:, 1] < 0.072

        adj, _ = build_vertex_adjacency(len(pts_s2), leg["corners"], pts=None)
        pts_proj = np.empty_like(pts_s2)
        for i in range(len(pts_s2)):
            bvh_use = toe_hull_bvh if is_toe_v[i] else leg_bvh
            loc, nrm, _, _ = bvh_use.find_nearest(Vector((pts_s2[i, 0], pts_s2[i, 1], pts_s2[i, 2])))
            if loc is not None:
                clr = 0.0020 if is_toe_v[i] else (0.0018 if is_foot_v[i] else 0.0014)
                p_new = np.array([loc.x + nrm.x * clr, loc.y + nrm.y * clr, loc.z + nrm.z * clr], dtype=np.float64)
                if is_foot_v[i] and p_new[1] < -0.0012:
                    p_new[1] = -0.0012
                pts_proj[i] = p_new
            else:
                pts_proj[i] = pts_s2[i]

        # Smooth across rings/sectors (vectorized!) while ALWAYS keeping every vertex strictly outside leg_bvh!
        e_src, e_dst, deg = adj
        has_nb = deg > 0
        inv_deg = np.zeros_like(deg)
        inv_deg[has_nb] = 1.0 / deg[has_nb]
        alpha_arr = np.where(is_toe_v, 0.40, 0.30)[:, None]
        for it in range(6):
            acc = np.zeros_like(pts_proj)
            np.add.at(acc, e_src, pts_proj[e_dst])
            avg = acc * inv_deg[:, None]
            pts_proj = np.where(has_nb[:, None], pts_proj * (1.0 - alpha_arr) + avg * alpha_arr, pts_proj)
            for i in range(len(pts_proj)):
                # Enforce clearance against leg_bvh EVERYWHERE (and also toe_hull_bvh on toes!)
                loc, nrm, _, _ = leg_bvh.find_nearest(Vector((pts_proj[i, 0], pts_proj[i, 1], pts_proj[i, 2])))
                if loc is not None:
                    sd = Vector((pts_proj[i, 0] - loc.x, pts_proj[i, 1] - loc.y, pts_proj[i, 2] - loc.z)).dot(nrm)
                    top_band = leg["ring"][i] >= leg["rings"] - 8
                    min_c = 0.0018 if is_foot_v[i] else (0.0020 if top_band else 0.0014)
                    if sd < min_c:
                        pts_proj[i] += np.array([nrm.x, nrm.y, nrm.z]) * (min_c - sd)
                    elif not is_foot_v[i] and not top_band and sd > 0.0020:
                        pts_proj[i] -= np.array([nrm.x, nrm.y, nrm.z]) * (sd - 0.0016)
                if is_toe_v[i]:
                    loc2, nrm2, _, _ = toe_hull_bvh.find_nearest(Vector((pts_proj[i, 0], pts_proj[i, 1], pts_proj[i, 2])))
                    if loc2 is not None:
                        sd2 = Vector((pts_proj[i, 0] - loc2.x, pts_proj[i, 1] - loc2.y, pts_proj[i, 2] - loc2.z)).dot(nrm2)
                        if sd2 < 0.0018:
                            pts_proj[i] += np.array([nrm2.x, nrm2.y, nrm2.z]) * (0.0018 - sd2)
                if is_foot_v[i] and pts_proj[i, 1] < -0.0012:
                    pts_proj[i, 1] = -0.0012

        # Final inverse check: verify ZERO Anime foot vertices poke outside the stocking mesh!
        # Take the MAX single push per stocking vertex (capped at 5mm) — never sum duplicates!
        corners = leg["corners"]
        for _ in range(3):
            st_bvh = make_bvh(pts_proj, corners)
            best_need = np.zeros(len(pts_proj), dtype=np.float64)
            best_dir = np.zeros((len(pts_proj), 3), dtype=np.float64)
            for fp in foot_pts_an:
                loc, nrm, tri_idx, _ = st_bvh.find_nearest(Vector((float(fp[0]), float(fp[1]), float(fp[2]))))
                if loc is None or tri_idx is None:
                    continue
                sd = Vector((float(fp[0]) - loc.x, float(fp[1]) - loc.y, float(fp[2]) - loc.z)).dot(nrm)
                if sd > -0.0010:
                    need = min(sd + 0.0016, 0.0050)
                    nv = np.array([nrm.x, nrm.y, nrm.z], dtype=np.float64)
                    for vi in corners[tri_idx]:
                        if need > best_need[vi]:
                            best_need[vi] = need
                            best_dir[vi] = nv
            if not np.any(best_need > 0):
                break
            pts_proj += best_dir * best_need[:, None]
            # Light 1-iter smooth on foot vertices only so push blends cleanly
            acc = np.zeros_like(pts_proj)
            np.add.at(acc, e_src, pts_proj[e_dst])
            avg = acc * inv_deg[:, None]
            foot_sm = (is_foot_v & has_nb)[:, None]
            pts_proj = np.where(foot_sm, pts_proj * 0.7 + avg * 0.3, pts_proj)
            pts_proj[is_foot_v, 1] = np.maximum(pts_proj[is_foot_v, 1], -0.0012)

        # Ensure stocking rings above ankle have monotonically increasing mean Y (required by StockingSqueeze.Axis!)
        # and upper edge sits cleanly around Y ~ 0.455 (mid-upper thigh of Anime, right below Anime's short hems!)
        rings = leg["rings"]
        sectors = leg["sectors"]
        # Check top Y
        top_verts = np.where(leg["ring"] == rings - 1)[0]
        top_y = float(pts_proj[top_verts, 1].mean())
        print(f"  {leg['name']}: verts={len(pts_proj)}, Y=[{pts_proj[:,1].min():.4f}, {pts_proj[:,1].max():.4f}], top_ring_mean_Y={top_y:.4f}")

        # Transfer weights from Anime's matching leg!
        st_j, st_w = transfer_weights_from_body(
            pts_proj, an_body, jnames, region_filter=leg_filter, k_neighbors=6,
            smooth_adj=adj, smooth_weld=None, smooth_iters=3,
            exclude_bones=[n for n in jnames if n.startswith(ARM_BONE_PREFIXES)]
        )

        # Compute Cover and Under bitmasks for every triangle against Anime's bottom garments!
        # Use outward raycast along stocking triangle normal so both single-walled and solidified garments match cleanly!
        corners = leg["corners"]
        n_tris = len(corners)
        tri_centers = pts_proj[corners].mean(axis=1)
        shared_nrm_tmp = recompute_normals(pts_proj, corners).astype(np.float64)
        tri_nrms = shared_nrm_tmp[corners].mean(axis=1)
        tri_nrms /= np.maximum(np.linalg.norm(tri_nrms, axis=1, keepdims=True), 1e-8)
        cover = np.zeros(n_tris, dtype=np.uint32)
        under = np.zeros(n_tris, dtype=np.uint32)

        for gi, gname in enumerate(cover_garment_names):
            gbvh = garment_bvhs[gname]
            bit = np.uint32(1 << gi)
            is_skirt = (gname == "Skirt")
            g_pts_y = an_sh_pts[:, 1] if gname == "Shorts" else np.concatenate([p["pts"][:, 1] for p in fitted[gname]["prims"]])
            g_ymin = float(g_pts_y.min())
            g_ymax = float(g_pts_y.max())

            for ti in range(n_tris):
                c = tri_centers[ti]
                if c[1] < g_ymin - 0.010 or c[1] > g_ymax + 0.010:
                    continue
                n = tri_nrms[ti]
                orig = Vector((float(c[0] - n[0] * 0.002), float(c[1] - n[1] * 0.002), float(c[2] - n[2] * 0.002)))
                ray_d = Vector((float(n[0]), float(n[1]), float(n[2])))
                hit, _, _, dist = gbvh.ray_cast(orig, ray_d, 0.055)
                if hit is not None:
                    if not is_skirt and c[1] > g_ymin + 0.014:
                        cover[ti] |= bit
                    under[ti] |= bit

        # Build unshared 3*T vertex arrays for glTF (matching Stockings.cs exact order!)
        flat_idx = corners.reshape(-1)
        drawn_pts = pts_proj[flat_idx].astype(np.float32)
        drawn_tris = np.arange(len(flat_idx), dtype=np.int32).reshape(-1, 3)
        # Compute smooth shared normals first, then expand to 3*T
        shared_nrm = recompute_normals(pts_proj, corners)
        drawn_nrm = shared_nrm[flat_idx].astype(np.float32)
        drawn_j = st_j[flat_idx].astype(np.uint8)
        drawn_w = st_w[flat_idx].astype(np.float32)

        out_legs.append({
            "name": leg["name"],
            "rings": rings,
            "sectors": sectors,
            "basis": pts_proj,          # glTF Y-up (flip X when writing Stockings.bin!)
            "joints": st_j.astype(np.uint8),
            "weights": st_w.astype(np.float32),
            "ring": leg["ring"],
            "sector": leg["sector"],
            "corners": corners,
            "cover": cover,
            "under": under,
            # glTF unshared primitive data:
            "gltf_pts": drawn_pts,
            "gltf_nrm": drawn_nrm,
            "gltf_uv0": src_uv,
            "gltf_joints": drawn_j,
            "gltf_weights": drawn_w,
            "gltf_tris": drawn_tris,
        })

    return {"garments": cover_garment_names, "legs": out_legs}


def render_verification_sheet(fitted, stocking_data, an_body, out_path):
    """Build a quick Blender scene showing Anime wearing every transferred garment + stockings,
    both in rest pose and in Squat/Wave poses, and render a clear contact sheet for visual inspection.
    """
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_EEVEE"
    scene.render.resolution_x = 1920
    scene.render.resolution_y = 1200
    scene.render.image_settings.file_format = "JPEG"
    scene.render.image_settings.quality = 92

    # Dark studio background
    world = bpy.data.worlds.new("Studio")
    scene.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs[0].default_value = (0.14, 0.16, 0.20, 1.0)
        bg.inputs[1].default_value = 0.8

    # Lights
    for name, loc, rot, energy, size in [
        ("Key", (-2.0, -3.5, 2.8), (1.0, 0.0, -0.5), 350.0, 1.5),
        ("Fill", (2.5, -2.5, 1.8), (1.2, 0.0, 0.7), 160.0, 2.0),
        ("Rim", (0.0, 3.0, 2.5), (-1.1, 0.0, 0.0), 220.0, 1.5),
    ]:
        ldata = bpy.data.lights.new(name, "AREA")
        ldata.energy = energy
        ldata.size = size
        lobj = bpy.data.objects.new(name, ldata)
        lobj.location = loc
        lobj.rotation_euler = rot
        scene.collection.objects.link(lobj)

    def make_mat(name, rgba, rough=0.65, metal=0.0):
        m = bpy.data.materials.new(name)
        m.use_nodes = True
        bsdf = m.node_tree.nodes.get("Principled BSDF")
        bsdf.inputs["Base Color"].default_value = rgba
        bsdf.inputs["Roughness"].default_value = rough
        bsdf.inputs["Metallic"].default_value = metal
        return m

    mat_colors = {
        "Body": (0.85, 0.68, 0.60, 1.0),
        "Tee": (0.24, 0.50, 0.54, 1.0),
        "Shirt": (0.90, 0.90, 0.92, 1.0),
        "CanvasShorts": (0.68, 0.60, 0.48, 1.0),
        "Jeans": (0.16, 0.24, 0.38, 1.0),
        "Skirt": (0.36, 0.16, 0.28, 1.0),
        "LeatherPants": (0.06, 0.06, 0.07, 1.0),
        "Stockings": (0.14, 0.12, 0.15, 1.0),
        "Metal": (0.75, 0.75, 0.78, 1.0),
    }
    mats = {k: make_mat(k, v, rough=0.28 if k == "LeatherPants" else 0.72, metal=0.85 if k == "Metal" else 0.0) for k, v in mat_colors.items()}

    # Convert glTF Y-up (x, y, z) -> Blender Z-up (x, -z, y)
    def to_bl(pts):
        return [(float(p[0]), float(-p[2]), float(p[1])) for p in pts]

    def spawn_mesh(name, pts, tris, mat, loc=(0, 0, 0), rot_z=0.0):
        me = bpy.data.meshes.new(name)
        me.from_pydata(to_bl(pts), [], [(int(a), int(b), int(c)) for a, b, c in tris])
        me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
        me.materials.append(mat)
        obj = bpy.data.objects.new(name, me)
        obj.location = loc
        obj.rotation_euler = (0.0, 0.0, rot_z)
        scene.collection.objects.link(obj)
        return obj

    def spawn_garment(gname, loc, rot_z):
        g = fitted[gname]
        for pi, p in enumerate(g["prims"]):
            is_metal = p["mat_name"] in ("Пуговицы • тёмный перламутр", "Штаны • металл")
            m = mats["Metal"] if is_metal else mats[gname]
            spawn_mesh(f"{gname}_{pi}", p["pts"], p["tris"], m, loc=loc, rot_z=rot_z)

    # Row 1 (top, z=+0.55): 6 outfits front view
    # Row 2 (bottom, z=-0.55): same 6 outfits 3/4 back view!
    outfits = [
        ("Tee + CanvasShorts + Stockings", ["Tee", "CanvasShorts"], True),
        ("Shirt + Jeans", ["Shirt", "Jeans"], False),
        ("Tee + Skirt + Stockings", ["Tee", "Skirt"], True),
        ("Shirt + LeatherPants", ["Shirt", "LeatherPants"], False),
        ("Shirt + Skirt + Stockings", ["Shirt", "Skirt"], True),
        ("Tee + Jeans (Hem Raised)", ["Tee", "Jeans"], False),
    ]
    xs = np.linspace(-1.75, 1.75, len(outfits))
    for col, (label, items, wear_st) in enumerate(outfits):
        for row, (z_off, rot_z) in enumerate([(0.54, 0.0), (-0.54, math.radians(150.0))]):
            loc = (float(xs[col]), 0.0, z_off)
            spawn_mesh(f"Body_{col}_{row}", an_body["pts"], an_body["tris"], mats["Body"], loc=loc, rot_z=rot_z)
            for item in items:
                spawn_garment(item, loc, rot_z)
            if wear_st:
                for leg in stocking_data["legs"]:
                    spawn_mesh(f"{leg['name']}_{col}_{row}", leg["basis"], leg["corners"], mats["Stockings"], loc=loc, rot_z=rot_z)

    # Orthographic camera framing all 12 figures
    cdata = bpy.data.cameras.new("Cam")
    cdata.type = "ORTHO"
    cdata.ortho_scale = 4.25
    cam = bpy.data.objects.new("Cam", cdata)
    cam.location = (0.0, -4.0, 0.48)
    cam.rotation_euler = (math.radians(90.0), 0.0, 0.0)
    scene.collection.objects.link(cam)
    scene.camera = cam

    scene.render.filepath = str(out_path)
    bpy.ops.render.render(write_still=True)
    print(f"Saved preview sheet: {out_path}")


if __name__ == "__main__":
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    mc_doc, mc_buf = load_gltf(MAIN_GLTF, MAIN_BIN)
    an_doc, an_buf = load_gltf(ANIME_GLTF, ANIME_BIN)
    fitted, stocking_data, an_body, jnames = fit_all_garments(mc_doc, mc_buf, an_doc, an_buf)
    if "--preview" in argv or not argv:
        render_verification_sheet(fitted, stocking_data, an_body, ANIME_PREVIEWS / "Anime_Wardrobe_Fit_Check.jpg")
