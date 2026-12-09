"""Export all 6 transferred Main garments + tearable Stockings onto Anime:
  1) ZEngine/Assets/Characters/Anime/Anime.gltf + Anime.bin
     (preserves all 52 ARKit blendshapes, repainted lips, teeth/tongue, native Top/Shorts/Bra/Briefs, animations;
      adds Tee, Shirt, CanvasShorts, Jeans, Skirt, LeatherPants, Stocking_L, Stocking_R,
      extras.clothBones, foldDrivers, targetNames, and coveredBy skin sub-primitives)
  2) ZEngine/Assets/Characters/Anime/Stockings.bin (exact 0x324B5453 format)
  3) ZEngine/Assets/Characters/Anime/Wardrobe.json
  4) ZEngine/Assets/Characters/Anime/Anime.gltf.meta (Fabric PBR material GUID remaps)
  5) ZEngine/Assets/Scenes/Main.scene (adds all new Anime child SkinnedMeshRenderers)
  6) Assets/Characters/Anime/Anime_Character_model.blend (adds rigged garments & stockings in Blender)

Run with Blender:
  blender --background --factory-startup --python Scripts/export_anime_wardrobe.py
"""
import copy
import json
import math
import shutil
import struct
import sys
from collections import defaultdict
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import fit_anime_wardrobe as F

ROOT = F.ROOT
BACKUP_DIR = ROOT / "Versions" / "Anime_Wardrobe_Before"
ANIME_DIR = ROOT / "ZEngine" / "Assets" / "Characters" / "Anime"
MAIN_META = ROOT / "ZEngine" / "Assets" / "Character" / "Character.gltf.meta"
ANIME_META = ANIME_DIR / "Anime.gltf.meta"
ANIME_WARDROBE_JSON = ANIME_DIR / "Wardrobe.json"
ANIME_STOCKINGS_BIN = ANIME_DIR / "Stockings.bin"
MAIN_SCENE = ROOT / "ZEngine" / "Assets" / "Scenes" / "Main.scene"
MAIN_MODEL_BLEND = ROOT / "Character_Constructor_model.blend"
ANIME_MODEL_BLEND = ROOT / "Assets" / "Characters" / "Anime" / "Anime_Character_model.blend"

# Material names transferred from Main that should be remapped via Anime.gltf.meta to Character/Fabric/*.mat
FABRIC_MAT_NAMES = [
    "poplin",
    "cuff",
    "placket",
    "collar",
    "Деним • индиго",
    "Пуговицы • тёмный перламутр",
    "Отверстия пуговиц",
    "Нить пуговиц",
    "Шорты • хлопковая саржа",
    "Джерси • основа",
    "Кашкорсе • горловина",
    "Юбка • сливовая саржа",
    "Чулки • капрон",
    "Штаны • чёрная кожа",
    "Штаны • металл",
]

# Ordered garments for Anime Wardrobe.json
ANIME_WARDROBE = {
    "garments": [
        {"id": "Top", "label": "Топ", "slot": "top", "order": 0, "dye": "animeTopColor"},
        {"id": "Tee", "label": "Футболка", "slot": "top", "order": 1, "dye": "animeTeeColor"},
        {"id": "Shirt", "label": "Рубашка", "slot": "top", "order": 2, "dye": "animeShirtColor"},
        {"id": "Shorts", "label": "Спорт. шорты", "slot": "bottom", "order": 0, "dye": "animeShortsColor"},
        {"id": "CanvasShorts", "label": "Шорты", "slot": "bottom", "order": 1, "dye": "animeCanvasShortsColor"},
        {"id": "Jeans", "label": "Джинсы", "slot": "bottom", "order": 2, "dye": "animeJeansColor"},
        {"id": "Skirt", "label": "Юбка в складку · 23 см", "slot": "bottom", "order": 3, "dye": "animeSkirtColor", "showBriefs": True},
        {"id": "LeatherPants", "label": "Кожаные штаны", "slot": "bottom", "order": 4, "dye": "animeLeatherPantsColor"},
    ]
}

NEW_NODE_ORDER = [
    "CanvasShorts",
    "Jeans",
    "Skirt",
    "LeatherPants",
    "Tee",
    "Shirt",
    "Stocking_L",
    "Stocking_R",
]


def ensure_backups():
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    for src in (F.ANIME_GLTF, F.ANIME_BIN, ANIME_META, ANIME_MODEL_BLEND):
        dst = BACKUP_DIR / src.name
        if not dst.exists():
            shutil.copy2(src, dst)
            print(f"Backed up {src.name} -> {dst}")


def append_bv(doc, bin_buf: bytearray, raw: bytes, target=None):
    pad = (-len(bin_buf)) % 4
    if pad:
        bin_buf.extend(b"\x00" * pad)
    off = len(bin_buf)
    bin_buf.extend(raw)
    bv = {"buffer": 0, "byteOffset": off, "byteLength": len(raw)}
    if target is not None:
        bv["target"] = target
    idx = len(doc["bufferViews"])
    doc["bufferViews"].append(bv)
    return idx


def append_acc(doc, bin_buf: bytearray, raw: bytes, comp_type: int, acc_type: str, count: int,
               target=None, min_v=None, max_v=None):
    bv_idx = append_bv(doc, bin_buf, raw, target=target)
    acc = {"bufferView": bv_idx, "componentType": comp_type, "count": count, "type": acc_type}
    if min_v is not None:
        acc["min"] = [float(x) for x in min_v]
    if max_v is not None:
        acc["max"] = [float(x) for x in max_v]
    idx = len(doc["accessors"])
    doc["accessors"].append(acc)
    return idx


def pack_arr(arr: np.ndarray, dtype):
    a = np.ascontiguousarray(arr, dtype=dtype)
    return a.tobytes()


def slice_prim_for_tris(doc, bin_buf: bytearray, src_prim, keep_tris, mat_idx: int, zero_targets: bool = False):
    """Build a compacted glTF primitive from `keep_tris` of `src_prim`, preserving all attributes and morph targets."""
    used_verts = sorted({int(v) for tri in keep_tris for v in tri})
    remap = {old_v: new_i for new_i, old_v in enumerate(used_verts)}
    uv_arr = np.array(used_verts, dtype=np.int32)
    new_n = len(used_verts)

    def slice_acc(acc_idx, target=None, keep_minmax=False):
        acc = doc["accessors"][acc_idx]
        comp = acc["componentType"]
        atype = acc["type"]
        np_dt = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}[comp]
        vals = F.read_accessor_np(doc, bytes(bin_buf), acc_idx)
        sub = np.ascontiguousarray(vals[uv_arr], dtype=np_dt)
        mn = mx = None
        if keep_minmax and len(sub) > 0:
            mn = sub.min(axis=0).tolist()
            mx = sub.max(axis=0).tolist()
        return append_acc(doc, bin_buf, sub.tobytes(), comp, atype, new_n, target=target, min_v=mn, max_v=mx)

    new_attrs = {}
    for attr_name, acc_idx in src_prim["attributes"].items():
        new_attrs[attr_name] = slice_acc(acc_idx, target=34962, keep_minmax=(attr_name == "POSITION"))

    src_targets = src_prim.get("targets", [])
    new_targets = []
    if src_targets:
        if zero_targets:
            # Share ONE zero VEC3 accessor across all 52 morph targets (tiny .bin footprint & 100% glTF spec compliant!)
            z_raw = np.zeros((new_n, 3), dtype=np.float32).tobytes()
            z_pos_acc = append_acc(doc, bin_buf, z_raw, 5126, "VEC3", new_n, target=None, min_v=[0.0, 0.0, 0.0], max_v=[0.0, 0.0, 0.0])
            z_nrm_acc = append_acc(doc, bin_buf, z_raw, 5126, "VEC3", new_n, target=None)
            for t in src_targets:
                nt = {}
                for k in t:
                    nt[k] = z_pos_acc if k == "POSITION" else z_nrm_acc
                new_targets.append(nt)
        else:
            for t in src_targets:
                nt = {}
                for k, acc_idx in t.items():
                    nt[k] = slice_acc(acc_idx, target=None, keep_minmax=(k == "POSITION"))
                new_targets.append(nt)

    idx_comp = 5123 if new_n < 65535 else 5125
    idx_dt = np.uint16 if idx_comp == 5123 else np.uint32
    flat_idx = np.array([remap[int(v)] for tri in keep_tris for v in tri], dtype=idx_dt)
    new_idx_acc = append_acc(doc, bin_buf, flat_idx.tobytes(), idx_comp, "SCALAR", len(flat_idx), target=34963)

    prim = {"attributes": new_attrs, "indices": new_idx_acc, "material": mat_idx}
    if "mode" in src_prim:
        prim["mode"] = src_prim["mode"]
    if new_targets:
        prim["targets"] = new_targets
    return prim


def split_anime_skin_covered_by(doc, bin_buf: bytearray, fitted, jnames):
    """Split Anime Body prim 0 (Кожа) into uncovered skin (prim 0, keeping all 52 ARKit blendshapes!)
    plus coveredBy sub-primitives (prim 8..N) so skin under worn garments is hidden at runtime.
    """
    body_mesh = doc["meshes"][0]
    prim0 = body_mesh["primitives"][0]
    pts = F.read_accessor_np(doc, bytes(bin_buf), prim0["attributes"]["POSITION"]).astype(np.float64)
    nrms = F.read_accessor_np(doc, bytes(bin_buf), prim0["attributes"]["NORMAL"]).astype(np.float64)
    js = F.read_accessor_np(doc, bytes(bin_buf), prim0["attributes"]["JOINTS_0"]).astype(np.int32)
    ws = F.read_accessor_np(doc, bytes(bin_buf), prim0["attributes"]["WEIGHTS_0"]).astype(np.float64)
    tris = F.read_accessor_np(doc, bytes(bin_buf), prim0["indices"]).astype(np.int32).reshape(-1, 3)

    # Never hide head/face/neck/hands/feet!
    keep_visible_bones = {
        i for i, n in enumerate(jnames)
        if n in ("Head", "Neck") or n.startswith(("Hand", "Thumb", "Index", "Middle", "Ring", "Little", "Thenar", "Foot", "Toe"))
    }
    vis_w = np.sum(ws * np.isin(js, list(keep_visible_bones)), axis=1)
    # Also identify arm vertices so torso garments don't hide forearms, and skirt doesn't hide wrists
    arm_bones = {i for i, n in enumerate(jnames) if n.startswith(F.ARM_BONE_PREFIXES)}
    arm_w = np.sum(ws * np.isin(js, list(arm_bones)), axis=1)

    # Collect garment meshes + boundary edge loops to enforce a generous safety margin from openings!
    cover_list = ["Top", "Tee", "Shirt", "Shorts", "CanvasShorts", "Jeans", "Skirt", "LeatherPants"]
    garment_info = {}

    def build_boundary_kd(g_pts, g_tris):
        edge_cnt = defaultdict(int)
        for a, b, c in g_tris:
            for u, v in ((a, b), (b, c), (c, a)):
                k = (int(min(u, v)), int(max(u, v)))
                edge_cnt[k] += 1
        bverts = sorted({vi for (u, v), cnt in edge_cnt.items() if cnt == 1 for vi in (u, v)})
        from mathutils.kdtree import KDTree
        kd = KDTree(max(1, len(bverts)))
        for idx, vi in enumerate(bverts):
            p = g_pts[vi]
            kd.insert(Vector((float(p[0]), float(p[1]), float(p[2]))), idx)
        kd.balance()
        return kd, len(bverts)

    # Native Top and Shorts from Anime.gltf
    for native_name in ("Top", "Shorts"):
        m = next(x for x in doc["meshes"] if x["name"] == native_name + "Surface")
        p_all = []
        t_all = []
        off = 0
        for pr in m["primitives"]:
            pp = F.read_accessor_np(doc, bytes(bin_buf), pr["attributes"]["POSITION"]).astype(np.float64)
            tt = F.read_accessor_np(doc, bytes(bin_buf), pr["indices"]).astype(np.int32).reshape(-1, 3)
            p_all.append(pp); t_all.append(tt + off); off += len(pp)
        gp = np.vstack(p_all); gt = np.vstack(t_all)
        garment_info[native_name] = (F.make_bvh(gp, gt), *build_boundary_kd(gp, gt), float(gp[:, 1].min()), float(gp[:, 1].max()))

    # Transferred garments
    for gname in ("Tee", "Shirt", "CanvasShorts", "Jeans", "Skirt", "LeatherPants"):
        p_all = []
        t_all = []
        off = 0
        for pr in fitted[gname]["prims"]:
            pp = pr["pts"].astype(np.float64)
            p_all.append(pp); t_all.append(pr["tris"] + off); off += len(pp)
        gp = np.vstack(p_all); gt = np.vstack(t_all)
        garment_info[gname] = (F.make_bvh(gp, gt), *build_boundary_kd(gp, gt), float(gp[:, 1].min()), float(gp[:, 1].max()))

    # Determine per-triangle covering bitmask using outward raycast along skin normal
    # (works identically for single-walled AND double-walled solidified garments!)
    n_tris = len(tris)
    tri_mask = np.zeros(n_tris, dtype=np.int32)
    tri_centers = pts[tris].mean(axis=1)
    tri_nrms = nrms[tris].mean(axis=1)
    tri_nrms /= np.maximum(np.linalg.norm(tri_nrms, axis=1, keepdims=True), 1e-8)
    tri_max_vis = vis_w[tris].max(axis=1)
    tri_max_arm = arm_w[tris].max(axis=1)

    for gi, gname in enumerate(cover_list):
        bvh, bkd, n_bv, gy_min, gy_max = garment_info[gname]
        bit = 1 << gi
        is_bottom = gname in ("Shorts", "CanvasShorts", "Jeans", "Skirt", "LeatherPants")
        margin_y_lo = 0.075 if gname == "Skirt" else (0.026 if is_bottom else 0.030)
        margin_y_hi = 0.025 if gname == "Top" else 0.024
        margin_open = 0.026 if gname != "Skirt" else 0.048
        max_dist = 0.055 if gname in ("Tee", "Shirt") else (0.045 if gname != "Skirt" else 0.038)

        for ti in range(n_tris):
            if tri_max_vis[ti] > 0.10:
                continue
            if is_bottom and tri_max_arm[ti] > 0.10:
                continue
            c = tri_centers[ti]
            if c[1] > 0.835 or c[1] < 0.095:
                continue
            if c[1] < gy_min + margin_y_lo or c[1] > gy_max - margin_y_hi:
                continue
            # Check centroid and all 3 corners: outward ray along skin normal must hit garment within max_dist,
            # AND every point must stay at least margin_open away from garment open boundaries!
            v_ok = True
            t_nrm = tri_nrms[ti]
            check_pairs = (
                (c, t_nrm),
                (pts[tris[ti, 0]], nrms[tris[ti, 0]]),
                (pts[tris[ti, 1]], nrms[tris[ti, 1]]),
                (pts[tris[ti, 2]], nrms[tris[ti, 2]]),
            )
            for p_chk, n_chk in check_pairs:
                vp = Vector((float(p_chk[0]), float(p_chk[1]), float(p_chk[2])))
                vn = Vector((float(n_chk[0]), float(n_chk[1]), float(n_chk[2])))
                if vn.length < 1e-6:
                    v_ok = False
                    break
                vn.normalize()
                hit, _, _, dist = bvh.ray_cast(vp - vn * 0.002, vn, max_dist)
                if hit is None:
                    v_ok = False
                    break
                if n_bv > 0:
                    _, _, bdist = bkd.find(vp)
                    if bdist < margin_open:
                        v_ok = False
                        break
            if v_ok:
                tri_mask[ti] |= bit

    # Group triangles by mask
    groups = defaultdict(list)
    for ti in range(n_tris):
        groups[int(tri_mask[ti])].append(tris[ti])

    print(f"Anime skin coveredBy split: uncovered tris={len(groups[0])}, covered groups={len(groups) - (1 if 0 in groups else 0)}")

    # Rebuild prim 0 (uncovered skin: face, head, neck, arms/hands, feet, margins) with FULL 52 ARKit blendshapes!
    body_mesh["primitives"][0] = slice_prim_for_tris(doc, bin_buf, prim0, groups[0], mat_idx=0, zero_targets=False)

    # Append each covered group as a new material "Кожа#<mask>" + new primitive on BodySurface
    base_skin_mat = doc["materials"][0]
    added_skin_prims = []  # list of (prim_idx, mat_idx, covered_names)
    for mask_val in sorted(k for k in groups if k != 0):
        covered_names = [cover_list[gi] for gi in range(len(cover_list)) if mask_val & (1 << gi)]
        new_mat = copy.deepcopy(base_skin_mat)
        new_mat["name"] = f"Кожа#{mask_val}"
        new_mat.setdefault("extras", {})["coveredBy"] = covered_names
        mat_idx = len(doc["materials"])
        doc["materials"].append(new_mat)
        prim_idx = len(body_mesh["primitives"])
        new_prim = slice_prim_for_tris(doc, bin_buf, prim0, groups[mask_val], mat_idx=mat_idx, zero_targets=True)
        body_mesh["primitives"].append(new_prim)
        added_skin_prims.append((prim_idx, mat_idx, covered_names))
        print(f"  BodySurface prim {prim_idx}: Кожа#{mask_val} tris={len(groups[mask_val])} coveredBy={covered_names}")

    return added_skin_prims


def add_cloth_bones_extra(doc, bin_buf: bytearray):
    """Add extras.clothBones to Anime.gltf using exact S * ibm * S transform matching ClothSkeleton.cs."""
    skin = doc["skins"][0]
    ibms = F.read_accessor_np(doc, bytes(bin_buf), skin["inverseBindMatrices"])  # (100, 16) float32 column-major
    neg = {1, 2, 4, 8, 12}
    cloth_bones = []
    for i, node_idx in enumerate(skin["joints"]):
        name = doc["nodes"][node_idx]["name"]
        m = ibms[i]
        bind = [float(-m[k] if k in neg else m[k]) for k in range(16)]
        cloth_bones.append({"name": name, "bind": bind})
    doc.setdefault("extras", {})["clothBones"] = cloth_bones
    print(f"Added extras.clothBones ({len(cloth_bones)} joints)")


def append_garment_mesh_to_gltf(doc, bin_buf: bytearray, mc_doc, anime_name, gdata, mat_idx_map):
    """Append a fitted garment mesh + node under Rig to Anime.gltf and return (mesh_idx, prim_mat_indices)."""
    prims_json = []
    prim_mat_indices = []
    keep_keys = gdata["target_names"]

    for p in gdata["prims"]:
        mat_name = p["mat_name"]
        if mat_name not in mat_idx_map:
            # Copy PBR base parameters from Main's glTF material (textures come from Fabric/*.mat remap in .meta!)
            src_mat = next((m for m in mc_doc["materials"] if m["name"] == mat_name), None)
            new_mat = {"name": mat_name, "doubleSided": True}
            if src_mat and "pbrMetallicRoughness" in src_mat:
                pbr = src_mat["pbrMetallicRoughness"]
                new_pbr = {}
                if "baseColorFactor" in pbr:
                    new_pbr["baseColorFactor"] = copy.deepcopy(pbr["baseColorFactor"])
                if "metallicFactor" in pbr:
                    new_pbr["metallicFactor"] = pbr["metallicFactor"]
                if "roughnessFactor" in pbr:
                    new_pbr["roughnessFactor"] = pbr["roughnessFactor"]
                new_mat["pbrMetallicRoughness"] = new_pbr
            else:
                new_mat["pbrMetallicRoughness"] = {"baseColorFactor": [1, 1, 1, 1], "metallicFactor": 0.0, "roughnessFactor": 0.7}
            mat_idx = len(doc["materials"])
            doc["materials"].append(new_mat)
            mat_idx_map[mat_name] = mat_idx
        else:
            mat_idx = mat_idx_map[mat_name]
        prim_mat_indices.append(mat_idx)

        pts = np.ascontiguousarray(p["pts"], dtype=np.float32)
        nrm = np.ascontiguousarray(p["nrm"], dtype=np.float32)
        uv0 = np.ascontiguousarray(p["uv0"], dtype=np.float32)
        js = np.ascontiguousarray(p["joints"], dtype=np.uint8)
        ws = np.ascontiguousarray(p["weights"], dtype=np.float32)
        tris = np.ascontiguousarray(p["tris"].reshape(-1), dtype=np.uint16 if len(pts) < 65535 else np.uint32)
        idx_comp = 5123 if len(pts) < 65535 else 5125

        attrs = {
            "POSITION": append_acc(doc, bin_buf, pts.tobytes(), 5126, "VEC3", len(pts), target=34962,
                                   min_v=pts.min(axis=0).tolist(), max_v=pts.max(axis=0).tolist()),
            "NORMAL": append_acc(doc, bin_buf, nrm.tobytes(), 5126, "VEC3", len(nrm), target=34962),
            "TEXCOORD_0": append_acc(doc, bin_buf, uv0.tobytes(), 5126, "VEC2", len(uv0), target=34962),
            "JOINTS_0": append_acc(doc, bin_buf, js.tobytes(), 5121, "VEC4", len(js), target=34962),
            "WEIGHTS_0": append_acc(doc, bin_buf, ws.tobytes(), 5126, "VEC4", len(ws), target=34962),
        }
        if p["uv1"] is not None:
            uv1 = np.ascontiguousarray(p["uv1"], dtype=np.float32)
            attrs["TEXCOORD_1"] = append_acc(doc, bin_buf, uv1.tobytes(), 5126, "VEC2", len(uv1), target=34962)

        idx_acc = append_acc(doc, bin_buf, tris.tobytes(), idx_comp, "SCALAR", len(tris), target=34963)
        prim_obj = {"attributes": attrs, "indices": idx_acc, "material": mat_idx}

        if keep_keys:
            targets = []
            for kname in keep_keys:
                dp, dn = p["shape_keys"].get(kname, (np.zeros_like(pts), np.zeros_like(nrm)))
                dp = np.ascontiguousarray(dp, dtype=np.float32)
                dn = np.ascontiguousarray(dn, dtype=np.float32)
                targets.append({
                    "POSITION": append_acc(doc, bin_buf, dp.tobytes(), 5126, "VEC3", len(dp),
                                           min_v=dp.min(axis=0).tolist(), max_v=dp.max(axis=0).tolist()),
                    "NORMAL": append_acc(doc, bin_buf, dn.tobytes(), 5126, "VEC3", len(dn)),
                })
            prim_obj["targets"] = targets

        prims_json.append(prim_obj)

    mesh_obj = {"name": anime_name + "Surface", "primitives": prims_json}
    extras = {}
    if keep_keys:
        extras["targetNames"] = list(keep_keys)
        mesh_obj["weights"] = [0.0] * len(keep_keys)
    if gdata["fold_drivers"]:
        extras["foldDrivers"] = copy.deepcopy(gdata["fold_drivers"])
    if extras:
        mesh_obj["extras"] = extras

    mesh_idx = len(doc["meshes"])
    doc["meshes"].append(mesh_obj)

    node_idx = len(doc["nodes"])
    doc["nodes"].append({"name": anime_name, "mesh": mesh_idx, "skin": 0})
    rig_node = next(n for n in doc["nodes"] if n.get("name") == "Rig")
    rig_node.setdefault("children", []).append(node_idx)

    return mesh_idx, prim_mat_indices


def append_stocking_to_gltf(doc, bin_buf: bytearray, leg, mat_idx_map):
    """Append Stocking_L or Stocking_R (unshared 3*T vertices!) to Anime.gltf."""
    mat_name = "Чулки • капрон"
    if mat_name not in mat_idx_map:
        mat_idx = len(doc["materials"])
        doc["materials"].append({
            "name": mat_name,
            "alphaMode": "BLEND",
            "doubleSided": True,
            "pbrMetallicRoughness": {"baseColorFactor": [1, 1, 1, 1], "metallicFactor": 0.0, "roughnessFactor": 0.65},
        })
        mat_idx_map[mat_name] = mat_idx
    else:
        mat_idx = mat_idx_map[mat_name]

    pts = np.ascontiguousarray(leg["gltf_pts"], dtype=np.float32)
    nrm = np.ascontiguousarray(leg["gltf_nrm"], dtype=np.float32)
    uv0 = np.ascontiguousarray(leg["gltf_uv0"], dtype=np.float32)
    js = np.ascontiguousarray(leg["gltf_joints"], dtype=np.uint8)
    ws = np.ascontiguousarray(leg["gltf_weights"], dtype=np.float32)
    tris = np.ascontiguousarray(leg["gltf_tris"].reshape(-1), dtype=np.uint32)

    attrs = {
        "POSITION": append_acc(doc, bin_buf, pts.tobytes(), 5126, "VEC3", len(pts), target=34962,
                               min_v=pts.min(axis=0).tolist(), max_v=pts.max(axis=0).tolist()),
        "NORMAL": append_acc(doc, bin_buf, nrm.tobytes(), 5126, "VEC3", len(nrm), target=34962),
        "TEXCOORD_0": append_acc(doc, bin_buf, uv0.tobytes(), 5126, "VEC2", len(uv0), target=34962),
        "JOINTS_0": append_acc(doc, bin_buf, js.tobytes(), 5121, "VEC4", len(js), target=34962),
        "WEIGHTS_0": append_acc(doc, bin_buf, ws.tobytes(), 5126, "VEC4", len(ws), target=34962),
    }
    idx_acc = append_acc(doc, bin_buf, tris.tobytes(), 5125, "SCALAR", len(tris), target=34963)
    mesh_idx = len(doc["meshes"])
    doc["meshes"].append({
        "name": leg["name"] + "Surface",
        "primitives": [{"attributes": attrs, "indices": idx_acc, "material": mat_idx}],
    })
    node_idx = len(doc["nodes"])
    doc["nodes"].append({"name": leg["name"], "mesh": mesh_idx, "skin": 0})
    rig_node = next(n for n in doc["nodes"] if n.get("name") == "Rig")
    rig_node.setdefault("children", []).append(node_idx)
    return mesh_idx, [mat_idx]


def write_stockings_bin(path: Path, stocking_data):
    """Write Stockings.bin in exact C# BinaryReader format (magic 0x324B5453, LEB128 strings, X-flipped Basis)."""
    def write_str(f, s: str):
        raw = s.encode("utf-8")
        n = len(raw)
        while True:
            b = n & 0x7F
            n >>= 7
            if n:
                f.write(bytes([b | 0x80]))
            else:
                f.write(bytes([b]))
                break
        f.write(raw)

    with open(path, "wb") as f:
        f.write(struct.pack("<I", 0x324B5453))
        garments = stocking_data["garments"]
        f.write(struct.pack("<i", len(garments)))
        for g in garments:
            write_str(f, g)
        legs = stocking_data["legs"]
        f.write(struct.pack("<i", len(legs)))
        for leg in legs:
            write_str(f, leg["name"])
            n = len(leg["basis"])
            f.write(struct.pack("<iii", leg["rings"], leg["sectors"], n))
            basis = leg["basis"]
            js = leg["joints"]
            ws = leg["weights"]
            ring = leg["ring"]
            sector = leg["sector"]
            for v in range(n):
                # Flip X for ZEngine left-handed space!
                f.write(struct.pack(
                    "<3f4B4f2h",
                    float(-basis[v, 0]), float(basis[v, 1]), float(basis[v, 2]),
                    int(js[v, 0]), int(js[v, 1]), int(js[v, 2]), int(js[v, 3]),
                    float(ws[v, 0]), float(ws[v, 1]), float(ws[v, 2]), float(ws[v, 3]),
                    int(ring[v]), int(sector[v]),
                ))
            corners = leg["corners"]
            cover = leg["cover"]
            under = leg["under"]
            f.write(struct.pack("<i", len(corners)))
            for ti in range(len(corners)):
                f.write(struct.pack(
                    "<3i2I",
                    int(corners[ti, 0]), int(corners[ti, 1]), int(corners[ti, 2]),
                    int(cover[ti]), int(under[ti]),
                ))
            # 0 shape keys on Anime stockings
            f.write(struct.pack("<i", 0))
    print(f"Wrote {path} ({path.stat().st_size:,} bytes)")


def update_anime_meta():
    mc_meta = json.loads(MAIN_META.read_text(encoding="utf-8"))
    an_meta = json.loads((BACKUP_DIR / ANIME_META.name).read_text(encoding="utf-8"))
    src_remap = mc_meta.get("importer", {}).get("remap", {})
    remap = {}
    for mname in FABRIC_MAT_NAMES:
        if mname in src_remap:
            remap[mname] = src_remap[mname]
        else:
            print(f"  WARNING: material '{mname}' not found in Character.gltf.meta remap!")
    an_meta.setdefault("importer", {})["remap"] = remap
    ANIME_META.write_text(json.dumps(an_meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Updated {ANIME_META} with {len(remap)} Fabric material remaps")
    return an_meta["guid"]


def update_main_scene(anime_guid: str, added_skin_prims, added_nodes):
    """Idempotently update ZEngine/Assets/Scenes/Main.scene with Anime's new garment, stocking, and skin region objects."""
    scene = json.loads(MAIN_SCENE.read_text(encoding="utf-8"))
    objs = scene["objects"]

    anime = next(o for o in objs if o["name"] == "Anime")
    rig = next(o for o in objs if o["parent"] == anime["id"] and o["name"] == "Rig")
    body = next(o for o in objs if o["parent"] == rig["id"] and o["name"] == "Body")
    top = next(o for o in objs if o["parent"] == rig["id"] and o["name"] == "Top")
    bones_refs = copy.deepcopy(next(c for c in top["components"] if c["type"] == "SkinnedMeshRenderer")["props"]["bones"])

    # Remove any previously-generated transferred objects under Anime Rig (or extra BodySurface_8+ under Anime Body)
    remove_names = set(NEW_NODE_ORDER)
    remove_ids = set()
    for o in objs:
        if o["parent"] == rig["id"] and o["name"] in remove_names:
            remove_ids.add(o["id"])
        if o["parent"] == body["id"] and o["name"].startswith("BodySurface_"):
            idx_num = int(o["name"].split("_")[1])
            if idx_num >= 8:
                remove_ids.add(o["id"])
    # Also remove children of removed parent containers (multi-prim garments)
    changed = True
    while changed:
        changed = False
        for o in objs:
            if o["parent"] in remove_ids and o["id"] not in remove_ids:
                remove_ids.add(o["id"])
                changed = True
    if remove_ids:
        objs = [o for o in objs if o["id"] not in remove_ids]
        print(f"Removed {len(remove_ids)} previous Anime wardrobe scene objects")

    next_id = max(o["id"] for o in objs) + 1

    def make_transform():
        return {
            "type": "Transform",
            "props": {"position": [0.0, 0.0, 0.0], "rotation": [0.0, 0.0, 0.0, 1.0], "scale": [1.0, 1.0, 1.0]},
        }

    def make_smr(mesh_idx, prim_idx, mat_idx):
        return {
            "type": "SkinnedMeshRenderer",
            "props": {
                "mesh": f"{anime_guid}#m{mesh_idx}.{prim_idx}",
                "material": f"{anime_guid}#mat{mat_idx}",
                "tint": [1.0, 1.0, 1.0, 1.0],
                "castShadows": True,
                "receiveShadows": True,
                "bones": copy.deepcopy(bones_refs),
            },
        }

    # Add extra BodySurface_8..N primitives for coveredBy skin regions
    for prim_idx, mat_idx, _ in added_skin_prims:
        objs.append({
            "id": next_id,
            "name": f"BodySurface_{prim_idx}",
            "active": True,
            "parent": body["id"],
            "components": [make_transform(), make_smr(0, prim_idx, mat_idx)],
        })
        next_id += 1

    # Add the 8 new garment/stocking nodes under Anime/Rig
    for node_name, mesh_idx, prim_mats in added_nodes:
        if len(prim_mats) == 1:
            objs.append({
                "id": next_id,
                "name": node_name,
                "active": True,
                "parent": rig["id"],
                "components": [make_transform(), make_smr(mesh_idx, 0, prim_mats[0])],
            })
            next_id += 1
        else:
            parent_id = next_id
            next_id += 1
            objs.append({
                "id": parent_id,
                "name": node_name,
                "active": True,
                "parent": rig["id"],
                "components": [make_transform()],
            })
            for pi, mat_idx in enumerate(prim_mats):
                objs.append({
                    "id": next_id,
                    "name": f"{node_name}Surface_{pi}",
                    "active": True,
                    "parent": parent_id,
                    "components": [make_transform(), make_smr(mesh_idx, pi, mat_idx)],
                })
                next_id += 1

    scene["objects"] = objs
    MAIN_SCENE.write_text(json.dumps(scene, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Updated {MAIN_SCENE} (total objects={len(objs)})")


def update_anime_blend(fitted, stocking_data, jnames):
    """Add the 6 fitted garments + 2 stockings into Assets/Characters/Anime/Anime_Character_model.blend,
    properly parented & armature-rigged to Anime's Скелет, with vertex groups, UVs, and shape keys!
    """
    src_blend = BACKUP_DIR / ANIME_MODEL_BLEND.name
    bpy.ops.wm.open_mainfile(filepath=str(src_blend))
    rig = bpy.data.objects["Скелет"]
    scene = bpy.context.scene

    # Append fabric materials from Character_Constructor_model.blend so Blender renders look great too!
    needed_mats = set(FABRIC_MAT_NAMES)
    if MAIN_MODEL_BLEND.exists():
        with bpy.data.libraries.load(str(MAIN_MODEL_BLEND), link=False) as (data_from, data_to):
            data_to.materials = [m for m in data_from.materials if m in needed_mats and m not in bpy.data.materials]

    def to_bl(pts):
        # glTF Y-up (x, y, z) -> Blender Z-up (x, -z, y)
        return [(float(p[0]), float(-p[2]), float(p[1])) for p in pts]

    blend_names = {
        "Tee": "Футболка",
        "Shirt": "Рубашка",
        "CanvasShorts": "Шорты • саржа",
        "Jeans": "Джинсы",
        "Skirt": "Юбка в складку",
        "LeatherPants": "Кожаные штаны",
    }

    for gname, obj_name in blend_names.items():
        g = fitted[gname]
        # Combine primitives into one multi-material Blender mesh object
        all_pts = []
        all_tris = []
        all_mat_idx = []
        all_uv0 = []
        all_j = []
        all_w = []
        mats = []
        off = 0
        for pi, p in enumerate(g["prims"]):
            mat = bpy.data.materials.get(p["mat_name"])
            if mat is None:
                mat = bpy.data.materials.new(p["mat_name"])
            mats.append(mat)
            nv = len(p["pts"])
            all_pts.extend(to_bl(p["pts"]))
            for a, b, c in p["tris"]:
                all_tris.append((int(a) + off, int(b) + off, int(c) + off))
                all_mat_idx.append(pi)
            all_uv0.append(p["uv0"])
            all_j.append(p["joints"])
            all_w.append(p["weights"])
            off += nv

        me = bpy.data.meshes.new(obj_name)
        me.from_pydata(all_pts, [], all_tris)
        for mat in mats:
            me.materials.append(mat)
        me.polygons.foreach_set("material_index", all_mat_idx)
        me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))

        # UVs (flip V back from glTF top-left to Blender bottom-left!)
        uv0_flat = np.vstack(all_uv0)
        uv_layer = me.uv_layers.new(name="UVMap")
        for poly in me.polygons:
            for li in poly.loop_indices:
                vi = me.loops[li].vertex_index
                uv_layer.data[li].uv = (float(uv0_flat[vi, 0]), float(1.0 - uv0_flat[vi, 1]))

        obj = bpy.data.objects.new(obj_name, me)
        scene.collection.objects.link(obj)
        obj.parent = rig
        mod = obj.modifiers.new(name="Скелет", type="ARMATURE")
        mod.object = rig

        # Vertex groups
        js_flat = np.vstack(all_j)
        ws_flat = np.vstack(all_w)
        used_bones = sorted({int(ji) for ji in js_flat.reshape(-1)})
        vg_map = {}
        for ji in used_bones:
            vg_map[ji] = obj.vertex_groups.new(name=jnames[ji])
        for vi in range(len(js_flat)):
            for s in range(4):
                w = float(ws_flat[vi, s])
                if w > 1e-5:
                    vg_map[int(js_flat[vi, s])].add([vi], w, "REPLACE")

        # Shape keys
        if g["target_names"]:
            obj.shape_key_add(name="Basis", from_mix=False)
            for kname in g["target_names"]:
                sk = obj.shape_key_add(name=kname, from_mix=False)
                v_off = 0
                for p in g["prims"]:
                    nv = len(p["pts"])
                    if kname in p["shape_keys"]:
                        dp, _ = p["shape_keys"][kname]
                        for i in range(nv):
                            base_co = me.vertices[v_off + i].co
                            sk.data[v_off + i].co = (
                                base_co.x + float(dp[i, 0]),
                                base_co.y - float(dp[i, 2]),
                                base_co.z + float(dp[i, 1]),
                            )
                    v_off += nv

        # Hide transferred garments by default in viewport so base Anime look stays clean when opened
        obj.hide_viewport = True
        obj.hide_render = True

    # Add Stocking_L and Stocking_R to .blend as well
    st_mat = bpy.data.materials.get("Чулки • капрон") or bpy.data.materials.new("Чулки • капрон")
    for leg, obj_name in zip(stocking_data["legs"], ("Чулок • левый", "Чулок • правый")):
        me = bpy.data.meshes.new(obj_name)
        me.from_pydata(to_bl(leg["basis"]), [], [(int(a), int(b), int(c)) for a, b, c in leg["corners"]])
        me.materials.append(st_mat)
        me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
        obj = bpy.data.objects.new(obj_name, me)
        scene.collection.objects.link(obj)
        obj.parent = rig
        mod = obj.modifiers.new(name="Скелет", type="ARMATURE")
        mod.object = rig
        js = leg["joints"]
        ws = leg["weights"]
        vg_map = {int(ji): obj.vertex_groups.new(name=jnames[int(ji)]) for ji in sorted({int(x) for x in js.reshape(-1)})}
        for vi in range(len(js)):
            for s in range(4):
                w = float(ws[vi, s])
                if w > 1e-5:
                    vg_map[int(js[vi, s])].add([vi], w, "REPLACE")
        obj.hide_viewport = True
        obj.hide_render = True

    bpy.ops.wm.save_as_mainfile(filepath=str(ANIME_MODEL_BLEND))
    print(f"Saved updated Blender file: {ANIME_MODEL_BLEND}")


def main():
    ensure_backups()

    # Always read pristine base Anime.gltf + Anime.bin from backup for 100% idempotency!
    mc_doc, mc_buf = F.load_gltf(F.MAIN_GLTF, F.MAIN_BIN)
    an_doc, an_buf_bytes = F.load_gltf(BACKUP_DIR / F.ANIME_GLTF.name, BACKUP_DIR / F.ANIME_BIN.name)

    fitted, stocking_data, an_body, jnames = F.fit_all_garments(mc_doc, mc_buf, an_doc, an_buf_bytes)

    bin_buf = bytearray(an_buf_bytes)

    # 1. Split Anime skin (BodySurface prim 0) into coveredBy regions (preserving 52 ARKit blendshapes!)
    added_skin_prims = split_anime_skin_covered_by(an_doc, bin_buf, fitted, jnames)

    # 2. Add extras.clothBones
    add_cloth_bones_extra(an_doc, bin_buf)

    # 3. Append all 6 garments + 2 stockings to Anime.gltf
    mat_idx_map = {m["name"]: i for i, m in enumerate(an_doc["materials"])}
    added_nodes = []
    for node_name in NEW_NODE_ORDER:
        if node_name in fitted:
            mesh_idx, prim_mats = append_garment_mesh_to_gltf(an_doc, bin_buf, mc_doc, node_name, fitted[node_name], mat_idx_map)
            added_nodes.append((node_name, mesh_idx, prim_mats))
            print(f"Appended glTF mesh {node_name}Surface (mesh={mesh_idx}, prims={len(prim_mats)})")
        else:
            leg = next(l for l in stocking_data["legs"] if l["name"] == node_name)
            mesh_idx, prim_mats = append_stocking_to_gltf(an_doc, bin_buf, leg, mat_idx_map)
            added_nodes.append((node_name, mesh_idx, prim_mats))
            print(f"Appended glTF stocking {node_name}Surface (mesh={mesh_idx})")

    # Pad final binary buffer to 4 bytes and update byteLength
    pad = (-len(bin_buf)) % 4
    if pad:
        bin_buf.extend(b"\x00" * pad)
    an_doc["buffers"][0]["byteLength"] = len(bin_buf)

    F.ANIME_BIN.write_bytes(bytes(bin_buf))
    F.ANIME_GLTF.write_text(json.dumps(an_doc, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote {F.ANIME_GLTF} + {F.ANIME_BIN} ({len(bin_buf):,} bytes)")

    # 4. Write Anime/Stockings.bin
    write_stockings_bin(ANIME_STOCKINGS_BIN, stocking_data)

    # 5. Write Anime/Wardrobe.json
    ANIME_WARDROBE_JSON.write_text(json.dumps(ANIME_WARDROBE, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {ANIME_WARDROBE_JSON}")

    # 6. Update Anime.gltf.meta with Fabric PBR material GUID remaps
    anime_guid = update_anime_meta()

    # 7. Update Main.scene
    update_main_scene(anime_guid, added_skin_prims, added_nodes)

    # 8. Update Anime_Character_model.blend
    update_anime_blend(fitted, stocking_data, jnames)

    print("\nALL ANIME WARDROBE EXPORTS COMPLETED SUCCESSFULLY!")


if __name__ == "__main__":
    main()
