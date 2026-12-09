"""Sync the 52 ARKit facial blendshapes directly onto:
  1) ZEngine/Assets/Character/Character.gltf (+ .bin)
  2) ZEngine/Assets/Characters/Anime/Anime.gltf (+ .bin)

Computes every ARKit 52 morph target directly from each glTF's own exact vertex coordinates,
material primitives, and face topology (unwelding Character.gltf prim 0's pinched mouth seam first),
guaranteeing 100% vertex coverage with zero unmatched spikes while preserving all existing
morph targets, skins, animations, materials, coveredBy regions, cutPose, clothBones, and hairStyle.

Run with:
  python Scripts/sync_facial_gltf.py
"""
import io
import json
import math
import os
import shutil
import struct
from collections import deque
from PIL import Image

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

COMP_STRUCT = {5120: "b", 5121: "B", 5122: "h", 5123: "H", 5125: "I", 5126: "f"}
TYPE_COUNT = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def clamp01(x: float) -> float:
    return 0.0 if x < 0.0 else (1.0 if x > 1.0 else x)


def smoothstep(a: float, b: float, x: float) -> float:
    if abs(b - a) < 1e-9:
        return 1.0 if x >= b else 0.0
    t = clamp01((x - a) / (b - a))
    return t * t * (3.0 - 2.0 * t)


def gauss(d: float, sigma: float) -> float:
    u = d / max(sigma, 1e-6)
    return 0.0 if u > 4.0 else math.exp(-0.5 * u * u)


def v_dist(a, b) -> float:
    dx, dy, dz = a[0] - b[0], a[1] - b[1], a[2] - b[2]
    return math.sqrt(dx * dx + dy * dy + dz * dz)


def v_norm(x, y, z):
    l = math.sqrt(x * x + y * y + z * z)
    return (x / l, y / l, z / l) if l > 1e-12 else (0.0, 0.0, 1.0)


def rot_x(p, pivot, rad):
    c, s = math.cos(rad), math.sin(rad)
    dx, dy, dz = p[0] - pivot[0], p[1] - pivot[1], p[2] - pivot[2]
    ny = dy * c - dz * s
    nz = dy * s + dz * c
    return (dx + pivot[0] - p[0], ny + pivot[1] - p[1], nz + pivot[2] - p[2])


def rot_y(p, pivot, rad):
    c, s = math.cos(rad), math.sin(rad)
    dx, dy, dz = p[0] - pivot[0], p[1] - pivot[1], p[2] - pivot[2]
    nx = dx * c + dz * s
    nz = -dx * s + dz * c
    return (nx + pivot[0] - p[0], 0.0, nz + pivot[2] - p[2])


def read_accessor(doc, buf, acc_idx):
    acc = doc["accessors"][acc_idx]
    fmt = COMP_STRUCT[acc["componentType"]]
    cnt = TYPE_COUNT[acc["type"]]
    elem_fmt = "<" + fmt * cnt
    elem_sz = struct.calcsize(elem_fmt)
    n = acc["count"]
    if "bufferView" in acc:
        bv = doc["bufferViews"][acc["bufferView"]]
        off = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
        stride = bv.get("byteStride", elem_sz)
        out = [struct.unpack_from(elem_fmt, buf, off + i * stride) for i in range(n)]
    else:
        zero = (0.0 if fmt == "f" else 0,) * cnt
        out = [zero] * n
    if "sparse" in acc:
        sp = acc["sparse"]
        ibv = doc["bufferViews"][sp["indices"]["bufferView"]]
        ioff = ibv.get("byteOffset", 0) + sp["indices"].get("byteOffset", 0)
        ifmt = "<" + COMP_STRUCT[sp["indices"]["componentType"]]
        isz = struct.calcsize(ifmt)
        vbv = doc["bufferViews"][sp["values"]["bufferView"]]
        voff = vbv.get("byteOffset", 0) + sp["values"].get("byteOffset", 0)
        for k in range(sp["count"]):
            idx_k = struct.unpack_from(ifmt, buf, ioff + k * isz)[0]
            out[idx_k] = struct.unpack_from(elem_fmt, buf, voff + k * elem_sz)
    return out, acc


def append_buffer_view(doc, bin_buf: bytearray, raw: bytes, target=None):
    pad = (-len(bin_buf)) % 4
    if pad:
        bin_buf.extend(b"\x00" * pad)
    offset = len(bin_buf)
    bin_buf.extend(raw)
    bv = {"buffer": 0, "byteOffset": offset, "byteLength": len(raw)}
    if target is not None:
        bv["target"] = target
    bv_idx = len(doc["bufferViews"])
    doc["bufferViews"].append(bv)
    return bv_idx


def append_accessor(doc, bin_buf: bytearray, raw: bytes, comp_type: int, acc_type: str, count: int,
                    target=None, min_v=None, max_v=None):
    bv_idx = append_buffer_view(doc, bin_buf, raw, target=target)
    acc = {"bufferView": bv_idx, "componentType": comp_type, "count": count, "type": acc_type}
    if min_v is not None:
        acc["min"] = list(min_v)
    if max_v is not None:
        acc["max"] = list(max_v)
    acc_idx = len(doc["accessors"])
    doc["accessors"].append(acc)
    return acc_idx


def pack_vec2_list(vecs):
    raw = bytearray(len(vecs) * 8)
    for i, (u, v) in enumerate(vecs):
        struct.pack_into("<ff", raw, i * 8, u, v)
    return bytes(raw)


def embed_png_texture(doc, bin_buf: bytearray, name: str, png_path: str) -> int:
    raw = open(png_path, "rb").read()
    bv_idx = append_buffer_view(doc, bin_buf, raw, target=None)
    images = doc.setdefault("images", [])
    img_idx = len(images)
    images.append({"bufferView": bv_idx, "mimeType": "image/png", "name": name})
    textures = doc.setdefault("textures", [])
    if not doc.get("samplers"):
        doc["samplers"] = [{"magFilter": 9729, "minFilter": 9987}]
    tex_idx = len(textures)
    textures.append({"sampler": 0, "source": img_idx})
    return tex_idx


def paint_main_lips_texture(doc, bin_buf: bytearray):
    """Repaint Main's Face_BaseColor lip region to cover the full 3D sculpted upper and lower lips
    with soft natural rosy-pink vermilion and remove the harsh baked dark closed-mouth crease line.
    """
    img0 = doc["images"][0]
    bv0 = doc["bufferViews"][img0["bufferView"]]
    off = bv0.get("byteOffset", 0)
    raw0 = bytes(bin_buf[off : off + bv0["byteLength"]])
    im = Image.open(io.BytesIO(raw0)).convert("RGBA")
    W, H = im.size
    px = im.load()

    # Region around Main's lips: U in [0.400..0.600], V in [0.622..0.688]
    x0, x1 = int(0.398 * W), int(0.602 * W)
    y0, y1 = int(0.620 * H), int(0.690 * H)

    # First cleanly restore smooth skin base over the old narrow lip blotch & baked dark line
    # by horizontally interpolating clean skin colors from the left & right borders of each scanline.
    base_skin = {}
    for py in range(y0, y1 + 1):
        cL = px[x0 - 4, py]
        cR = px[x1 + 4, py]
        for px_i in range(x0, x1 + 1):
            t = (px_i - x0) / max(1, x1 - x0)
            r = cL[0] * (1.0 - t) + cR[0] * t
            g = cL[1] * (1.0 - t) + cR[1] * t
            b = cL[2] * (1.0 - t) + cR[2] * t
            base_skin[(px_i, py)] = (r, g, b)

    # Paint full anatomically matched rosy-pink lips aligned to Main's exact 3D lip UVs:
    # U in [0.416..0.584], parting seam at V_seam(t), upper lip V up to ~0.633, lower lip V down to ~0.675.
    u_center = 0.500
    u_half = 0.084
    v_mid = 0.6515

    for py in range(y0, y1 + 1):
        v = py / H
        for px_i in range(x0, x1 + 1):
            u = px_i / W
            sr, sg, sb = base_skin[(px_i, py)]
            t = (u - u_center) / u_half
            at = abs(t)
            if at >= 1.12:
                px[px_i, py] = (int(round(sr)), int(round(sg)), int(round(sb)), 255)
                continue

            # Subtle gentle corner lift along the mouth parting line
            v_seam = v_mid - 0.0022 * (min(1.0, at) ** 2.2)
            # Upper lip Cupid's bow silhouette (extends upward to smaller V)
            arch_u = max(0.0, 1.0 - (at / 1.02) ** 2.0) ** 0.78
            cupid = 0.88 + 0.22 * math.exp(-((at - 0.22) / 0.19) ** 2) - 0.14 * math.exp(-(at / 0.11) ** 2)
            h_up = 0.0175 * arch_u * cupid
            # Full plump lower lip silhouette (extends downward to larger V)
            arch_l = max(0.0, 1.0 - (at / 1.00) ** 2.0) ** 0.82
            h_lo = 0.0235 * arch_l

            # Signed vertical distance outside the lip silhouette (negative = inside lip)
            if v < v_seam:
                d_out = (v_seam - h_up) - v
                is_upper = True
            else:
                d_out = v - (v_seam + h_lo)
                is_upper = False

            # Corner horizontal feather
            corner_fade = smoothstep(1.06, 0.84, at)
            feather = 0.0042 if is_upper else 0.0052
            lip_alpha = smoothstep(feather, -feather * 0.55, d_out) * corner_fade

            if lip_alpha <= 1e-4:
                px[px_i, py] = (int(round(sr)), int(round(sg)), int(round(sb)), 255)
                continue

            # Natural rosy-coral vermilion with subtle depth near inner parting edge (no harsh dark stain!)
            if is_upper:
                lr, lg, lb = 216.0, 124.0, 129.0
            else:
                lr, lg, lb = 226.0, 134.0, 138.0
                # Soft warm fullness highlight on center of lower lip (no harsh white stripe)
                hl = math.exp(-((at / 0.42) ** 2)) * math.exp(-(((v - (v_seam + 0.0105)) / 0.0062) ** 2))
                lr = lr + (242.0 - lr) * (0.45 * hl)
                lg = lg + (166.0 - lg) * (0.45 * hl)
                lb = lb + (168.0 - lb) * (0.45 * hl)

            # Very gentle rosy inner-rim tint right along the parting edge
            inner_rim = math.exp(-(((v - v_seam) / 0.0038) ** 2)) * (1.0 - 0.35 * min(1.0, at))
            lr = lr * (1.0 - 0.14 * inner_rim) + 186.0 * (0.14 * inner_rim)
            lg = lg * (1.0 - 0.22 * inner_rim) + 92.0 * (0.22 * inner_rim)
            lb = lb * (1.0 - 0.20 * inner_rim) + 98.0 * (0.20 * inner_rim)

            # Overall natural opacity (~0.88) so porcelain skin warmth shines softly through
            a = lip_alpha * 0.88
            nr = sr * (1.0 - a) + lr * a
            ng = sg * (1.0 - a) + lg * a
            nb = sb * (1.0 - a) + lb * a
            px[px_i, py] = (int(round(nr)), int(round(ng)), int(round(nb)), 255)

    out_buf = io.BytesIO()
    im.save(out_buf, format="PNG", optimize=True)
    new_bv = append_buffer_view(doc, bin_buf, out_buf.getvalue(), target=None)
    img0["bufferView"] = new_bv
    print("  Repainted Main Face_BaseColor lips cleanly (full upper/lower vermilion, no dark seam stain)")


def paint_anime_lips_texture_and_uvs(doc, bin_buf: bytearray, prim0, root_dir: str):
    """Paint soft, natural anime rosy-coral lips onto the unused lower half of Anime_Skin.png
    and assign continuous head/mouth UVs on Anime prim 0 (Кожа) so lips color cleanly in all emotions & shaders.
    """
    img0 = doc["images"][0]
    bv0 = doc["bufferViews"][img0["bufferView"]]
    off = bv0.get("byteOffset", 0)
    raw0 = bytes(bin_buf[off : off + bv0["byteLength"]])
    im = Image.open(io.BytesIO(raw0)).convert("RGBA")
    W, H = im.size
    px = im.load()

    # Clear lower half V in [0.54..0.99] to pure white (255,255,255) as neutral multiplicative skin base
    for py in range(int(0.54 * H), H):
        for px_i in range(W):
            px[px_i, py] = (255, 255, 255, 255)

    # Mouth UV projection parameters:
    # u = 0.50 + (x / 0.018) * 0.24   -> |x| = 0.0118 maps to |u - 0.50| = 0.157
    # v = 0.76 - ((y - 0.8938) / 0.0095) * 0.14
    u_center = 0.50
    v_center = 0.76
    u_scale = 0.24 / 0.018
    v_scale = 0.14 / 0.0095

    # Paint lips in multiplicative tint space (255,255,255 = bare skin; multiplied by Кожа baseColorFactor [0.86,0.66,0.58])
    y_start, y_end = int(0.60 * H), int(0.92 * H)
    x_start, x_end = int(0.22 * W), int(0.78 * W)
    for py in range(y_start, y_end + 1):
        v = py / H
        y3d = 0.8938 - (v - v_center) / v_scale
        for px_i in range(x_start, x_end + 1):
            u = px_i / W
            x3d = (u - u_center) / u_scale
            t = x3d / 0.0118
            at = abs(t)
            if at >= 1.15:
                continue

            # Sculpted lip parting line on Anime
            y_seam = 0.8938 + 0.0005 * (min(1.0, at) ** 2.0)
            # Upper lip Cupid's bow: peaks at |x|~0.0026 (y~0.8974), slight dip at center, tapers to corners
            arch_u = max(0.0, 1.0 - (at / 1.02) ** 2.0) ** 0.78
            cupid = 0.88 + 0.20 * math.exp(-((at - 0.22) / 0.19) ** 2) - 0.14 * math.exp(-(at / 0.11) ** 2)
            h_up = 0.0034 * arch_u * cupid
            # Full plump lower lip down to y~0.8899 at center
            arch_l = max(0.0, 1.0 - (at / 1.00) ** 2.0) ** 0.80
            h_lo = 0.0040 * arch_l

            if y3d >= y_seam:
                d_out = y3d - (y_seam + h_up)
                is_upper = True
            else:
                d_out = (y_seam - h_lo) - y3d
                is_upper = False

            corner_fade = smoothstep(1.08, 0.82, at)
            feather = 0.00085 if is_upper else 0.00105
            lip_alpha = smoothstep(feather, -feather * 0.5, d_out) * corner_fade
            if lip_alpha <= 1e-4:
                continue

            # Multiplicative tint over warm skin [0.86, 0.66, 0.58] -> delicate rose-pink anime lips
            if is_upper:
                tr, tg, tb = 244.0, 152.0, 170.0
            else:
                tr, tg, tb = 250.0, 164.0, 180.0
                # Soft luminous sheen on plump center of lower lip
                hl = math.exp(-((at / 0.42) ** 2)) * math.exp(-(((y3d - (y_seam - 0.0019)) / 0.0011) ** 2))
                tr = tr + (255.0 - tr) * (0.45 * hl)
                tg = tg + (206.0 - tg) * (0.45 * hl)
                tb = tb + (214.0 - tb) * (0.45 * hl)

            # Subtle deeper warm rose right at the inner parting edge / mucosa
            inner_rim = math.exp(-(((y3d - y_seam) / 0.00075) ** 2)) * (1.0 - 0.30 * min(1.0, at))
            tr = tr * (1.0 - 0.14 * inner_rim) + 214.0 * (0.14 * inner_rim)
            tg = tg * (1.0 - 0.24 * inner_rim) + 120.0 * (0.24 * inner_rim)
            tb = tb * (1.0 - 0.20 * inner_rim) + 138.0 * (0.20 * inner_rim)

            a = lip_alpha * 0.85
            nr = 255.0 * (1.0 - a) + tr * a
            ng = 255.0 * (1.0 - a) + tg * a
            nb = 255.0 * (1.0 - a) + tb * a
            px[px_i, py] = (int(round(nr)), int(round(ng)), int(round(nb)), 255)

    out_buf = io.BytesIO()
    im.save(out_buf, format="PNG", optimize=True)
    png_bytes = out_buf.getvalue()
    new_bv = append_buffer_view(doc, bin_buf, png_bytes, target=None)
    img0["bufferView"] = new_bv

    # Remap the entire head island of Anime prim 0 with ONE continuous projection into the lower half
    # (zero UV jumps on chin/cheeks, back-of-head routed smoothly around the white outer margin, body/chest untouched!).
    pts, _ = read_accessor(doc, bin_buf, prim0["attributes"]["POSITION"])
    uvs, _ = read_accessor(doc, bin_buf, prim0["attributes"]["TEXCOORD_0"])
    idx_t, _ = read_accessor(doc, bin_buf, prim0["indices"])
    tris = [t[0] for t in idx_t]
    n_v = len(pts)
    adj = [[] for _ in range(n_v)]
    for k in range(0, len(tris), 3):
        a, b, c = tris[k], tris[k + 1], tris[k + 2]
        adj[a].append(b); adj[a].append(c)
        adj[b].append(a); adj[b].append(c)
        adj[c].append(a); adj[c].append(b)
    # Find the head connected component (by index, containing the lips at y~0.894, z>0.035)
    head_seeds = [i for i, p in enumerate(pts) if abs(p[0]) < 0.010 and 0.890 < p[1] < 0.898 and p[2] > 0.035]
    head_verts = set(head_seeds)
    st = list(head_seeds)
    while st:
        cur = st.pop()
        for nb in adj[cur]:
            if nb not in head_verts:
                head_verts.add(nb)
                st.append(nb)

    # Cylindrical azimuth around head center (0, 0.8938, -0.010):
    # At lip front (z~0.0385, dz=0.0485), theta = atan2(x, 0.0485) ~ x / 0.0485,
    # so x = 0.018 corresponds to theta ~ 0.355 rad -> u_offset = 0.24.
    z_head_c = -0.010
    theta_scale = 0.24 / math.atan2(0.018, 0.0485)

    new_uvs = list(uvs)
    remapped = 0
    for i in head_verts:
        x, y, z = pts[i]
        ou, ov = uvs[i]
        if abs(ou - 0.503) > 0.02 or abs(ov - 0.003) > 0.02:
            continue
        theta = math.atan2(x, z - z_head_c)
        u = max(0.06, min(0.94, u_center + theta * theta_scale))
        v = max(0.56, min(0.96, v_center - (y - 0.8938) * v_scale))
        # Pull deep inner-mouth cavity vertices smoothly toward the warm rose inner-lip center
        if abs(x) < 0.013 and 0.887 < y < 0.900 and 0.015 < z < 0.0355:
            t_in = smoothstep(0.0355, 0.0275, z)
            u = u * (1.0 - t_in) + u_center * t_in
            v = v * (1.0 - t_in) + v_center * t_in
        # Beyond the cheeks/ears (|theta| > 0.85, where u is already clamped to pure white 0.06 or 0.94),
        # smoothly park v at 0.56 so the back-of-head azimuth wrap stays 100% inside the pure-white top band.
        if abs(theta) > 0.85:
            t_back = smoothstep(0.85, 1.35, abs(theta))
            v = v * (1.0 - t_back) + 0.56 * t_back
        new_uvs[i] = (u, v)
        remapped += 1

    prim0["attributes"]["TEXCOORD_0"] = append_accessor(
        doc, bin_buf, pack_vec2_list(new_uvs), 5126, "VEC2", len(new_uvs), target=34962
    )
    print(f"  Painted Anime_Skin lips cleanly and remapped {remapped} head vertices (cylindrical, zero seam)")


def create_mouth_materials(doc, bin_buf: bytearray, root_dir: str, teeth_idx=None, tongue_idx=None):
    tex_dir = os.path.join(root_dir, "Textures")
    t_col = embed_png_texture(doc, bin_buf, "Teeth_BaseColor", os.path.join(tex_dir, "Teeth_BaseColor.png"))
    t_nrm = embed_png_texture(doc, bin_buf, "Teeth_Normal", os.path.join(tex_dir, "Teeth_Normal.png"))
    t_mr = embed_png_texture(doc, bin_buf, "Teeth_Roughness", os.path.join(tex_dir, "Teeth_Roughness.png"))

    g_col = embed_png_texture(doc, bin_buf, "Tongue_BaseColor", os.path.join(tex_dir, "Tongue_BaseColor.png"))
    g_nrm = embed_png_texture(doc, bin_buf, "Tongue_Normal", os.path.join(tex_dir, "Tongue_Normal.png"))
    g_mr = embed_png_texture(doc, bin_buf, "Tongue_Roughness", os.path.join(tex_dir, "Tongue_Roughness.png"))

    teeth_mat = {
        "doubleSided": True,
        "name": "Зубы",
        "normalTexture": {"index": t_nrm, "scale": 0.45},
        "pbrMetallicRoughness": {
            "baseColorFactor": [1.0, 1.0, 1.0, 1.0],
            "baseColorTexture": {"index": t_col},
            "metallicFactor": 0.0,
            "roughnessFactor": 1.0,
            "metallicRoughnessTexture": {"index": t_mr},
        },
    }
    tongue_mat = {
        "doubleSided": True,
        "name": "Язык",
        "normalTexture": {"index": g_nrm, "scale": 0.50},
        "pbrMetallicRoughness": {
            "baseColorFactor": [1.0, 1.0, 1.0, 1.0],
            "baseColorTexture": {"index": g_col},
            "metallicFactor": 0.0,
            "roughnessFactor": 1.0,
            "metallicRoughnessTexture": {"index": g_mr},
        },
    }

    mats = doc["materials"]
    if teeth_idx is None:
        teeth_idx = len(mats)
        mats.append(teeth_mat)
    else:
        mats[teeth_idx] = teeth_mat
    if tongue_idx is None:
        tongue_idx = len(mats)
        mats.append(tongue_mat)
    else:
        mats[tongue_idx] = tongue_mat
    return teeth_idx, tongue_idx


def compute_teeth_uvs(pts, is_upper_flags):
    """Project upper and lower dental arches cleanly onto Teeth_BaseColor UV layout.
    u in [0.04..0.96] wraps along the horseshoe arch angle;
    v in [0.04..0.48] covers upper gum -> upper biting edge,
    v in [0.52..0.96] covers lower biting edge -> lower gum.
    """
    uvs = [(0.5, 0.5)] * len(pts)
    for upper_val in (True, False):
        idxs = [i for i, fl in enumerate(is_upper_flags) if fl == upper_val]
        if not idxs:
            continue
        zs = [pts[i][2] for i in idxs]
        z_min, z_max = min(zs), max(zs)
        z_center = z_min + 0.10 * (z_max - z_min)
        thetas = [math.atan2(pts[i][0], pts[i][2] - z_center) for i in idxs]
        t_abs = sorted(abs(th) for th in thetas)
        t_span = max(0.85, t_abs[int(0.98 * (len(t_abs) - 1))])

        nbins = 12
        bin_lo = [1e9] * nbins
        bin_hi = [-1e9] * nbins
        for i, th in zip(idxs, thetas):
            b = min(nbins - 1, max(0, int((th / t_span * 0.5 + 0.5) * nbins)))
            y = pts[i][1]
            if y < bin_lo[b]: bin_lo[b] = y
            if y > bin_hi[b]: bin_hi[b] = y
        global_lo = min(pts[i][1] for i in idxs)
        global_hi = max(pts[i][1] for i in idxs)
        for b in range(nbins):
            if bin_lo[b] > 1e8:
                bin_lo[b], bin_hi[b] = global_lo, global_hi
        s_lo = [0.25 * bin_lo[max(0, b - 1)] + 0.50 * bin_lo[b] + 0.25 * bin_lo[min(nbins - 1, b + 1)] for b in range(nbins)]
        s_hi = [0.25 * bin_hi[max(0, b - 1)] + 0.50 * bin_hi[b] + 0.25 * bin_hi[min(nbins - 1, b + 1)] for b in range(nbins)]

        for i, th in zip(idxs, thetas):
            u_norm = max(-1.0, min(1.0, th / t_span))
            u = 0.5 + 0.46 * u_norm
            bf = (u_norm * 0.5 + 0.5) * (nbins - 1)
            b0 = min(nbins - 1, max(0, int(math.floor(bf))))
            b1 = min(nbins - 1, b0 + 1)
            frac = bf - b0
            ylo = s_lo[b0] * (1.0 - frac) + s_lo[b1] * frac
            yhi = s_hi[b0] * (1.0 - frac) + s_hi[b1] * frac
            span_y = max(yhi - ylo, 1e-4)
            if upper_val:
                t_rb = clamp01((yhi - pts[i][1]) / span_y)
                v = 0.04 + 0.44 * t_rb
            else:
                t_rb = clamp01((pts[i][1] - ylo) / span_y)
                v = 0.96 - 0.44 * t_rb
            uvs[i] = (u, v)
    return uvs


def compute_tongue_uvs(pts):
    """Project tongue cleanly top-down: u across width (0.5 = midline), v=0.04 front tip -> v=0.96 back root."""
    if not pts:
        return []
    x_max = max(max(abs(p[0]) for p in pts), 1e-4)
    z_min = min(p[2] for p in pts)
    z_max = max(p[2] for p in pts)
    z_span = max(z_max - z_min, 1e-4)
    return [
        (0.5 + 0.46 * max(-1.0, min(1.0, p[0] / x_max)),
         0.04 + 0.92 * clamp01((z_max - p[2]) / z_span))
        for p in pts
    ]


def extract_sub_primitive(doc, bin_buf: bytearray, src_prim, keep_tris, new_mat_idx: int, new_uvs_fn=None):
    """Build a compacted glTF primitive from a subset of triangles of src_prim, preserving all attributes & targets."""
    used_verts = sorted({v for tri in keep_tris for v in tri})
    remap = {old_v: new_i for new_i, old_v in enumerate(used_verts)}
    new_n = len(used_verts)

    def slice_acc(acc_idx, target=None, keep_minmax=False):
        vals, acc = read_accessor(doc, bin_buf, acc_idx)
        comp = acc["componentType"]
        atype = acc["type"]
        fmt = "<" + COMP_STRUCT[comp] * TYPE_COUNT[atype]
        sub = [vals[v] for v in used_verts]
        raw = b"".join(struct.pack(fmt, *x) for x in sub)
        mn = mx = None
        if keep_minmax and sub:
            k = len(sub[0])
            mn = [min(x[c] for x in sub) for c in range(k)]
            mx = [max(x[c] for x in sub) for c in range(k)]
        return append_accessor(doc, bin_buf, raw, comp, atype, new_n, target=target, min_v=mn, max_v=mx), sub

    new_attrs = {}
    sub_pts = None
    for attr_name, acc_idx in src_prim["attributes"].items():
        new_acc, sub_vals = slice_acc(acc_idx, target=34962, keep_minmax=(attr_name == "POSITION"))
        new_attrs[attr_name] = new_acc
        if attr_name == "POSITION":
            sub_pts = sub_vals

    if new_uvs_fn is not None and sub_pts is not None:
        uvs = new_uvs_fn(used_verts, sub_pts)
        new_attrs["TEXCOORD_0"] = append_accessor(doc, bin_buf, pack_vec2_list(uvs), 5126, "VEC2", new_n, target=34962)

    new_targets = []
    for t in src_prim.get("targets", []):
        nt = {}
        for k, acc_idx in t.items():
            nt[k], _ = slice_acc(acc_idx, target=None, keep_minmax=(k == "POSITION"))
        new_targets.append(nt)

    _, idx_acc = read_accessor(doc, bin_buf, src_prim["indices"])
    idx_comp = idx_acc["componentType"]
    idx_fmt = "<" + COMP_STRUCT[idx_comp]
    flat_idx = [remap[v] for tri in keep_tris for v in tri]
    idx_raw = b"".join(struct.pack(idx_fmt, v) for v in flat_idx)
    new_idx_acc = append_accessor(doc, bin_buf, idx_raw, idx_comp, "SCALAR", len(flat_idx), target=34963)

    prim = {
        "attributes": new_attrs,
        "indices": new_idx_acc,
        "material": new_mat_idx,
    }
    if "mode" in src_prim:
        prim["mode"] = src_prim["mode"]
    if new_targets:
        prim["targets"] = new_targets
    return prim


def weld_positions(pts, prec=5):
    """Map vertex indices to quantized 3D position IDs so UV/normal seams stay topologically welded."""
    pmap = {}
    v2p = []
    for p in pts:
        k = (round(p[0], prec), round(p[1], prec), round(p[2], prec))
        pid = pmap.get(k)
        if pid is None:
            pid = len(pmap)
            pmap[k] = pid
        v2p.append(pid)
    n_p = len(pmap)
    pcoord = [None] * n_p
    for vi, p in enumerate(pts):
        pcoord[v2p[vi]] = p
    return v2p, n_p, pcoord


def lock_primitive_to_head(doc, bin_buf: bytearray, prim, head_joint_idx: int):
    """Force 100% rigid Head bone skinning on teeth/tongue primitives so they never drift when the neck bends."""
    if head_joint_idx is None:
        return
    if "JOINTS_0" not in prim["attributes"] or "WEIGHTS_0" not in prim["attributes"]:
        return
    pts, _ = read_accessor(doc, bin_buf, prim["attributes"]["POSITION"])
    n_v = len(pts)
    _, j_acc = read_accessor(doc, bin_buf, prim["attributes"]["JOINTS_0"])
    j_comp = j_acc["componentType"]
    j_fmt = "<" + COMP_STRUCT[j_comp] * 4
    j_raw = struct.pack(j_fmt, head_joint_idx, 0, 0, 0) * n_v
    prim["attributes"]["JOINTS_0"] = append_accessor(doc, bin_buf, j_raw, j_comp, "VEC4", n_v, target=34962)

    w_raw = struct.pack("<ffff", 1.0, 0.0, 0.0, 0.0) * n_v
    prim["attributes"]["WEIGHTS_0"] = append_accessor(doc, bin_buf, w_raw, 5126, "VEC4", n_v, target=34962)


def find_head_joint_index(doc):
    """Return the joint index of 'Head' inside skin 0's joint palette, or None."""
    skins = doc.get("skins", [])
    if not skins:
        return None
    nodes = doc.get("nodes", [])
    for ji, node_idx in enumerate(skins[0].get("joints", [])):
        name = (nodes[node_idx].get("name") or "").lower()
        if name == "head" or name.endswith(":head") or name.endswith("_head"):
            return ji
    return None


def rewrite_primitive_positions(doc, bin_buf: bytearray, prim, new_pts):
    """Overwrite a primitive's POSITION accessor with adjusted rest positions."""
    raw, mn, mx = pack_vec3_list(new_pts)
    prim["attributes"]["POSITION"] = append_accessor(
        doc, bin_buf, raw, 5126, "VEC3", len(new_pts), target=34962, min_v=mn, max_v=mx
    )


def remove_stray_mouth_islands(doc, bin_buf: bytearray, prim, in_mouth_box_fn, max_pos_verts=45):
    """Drop tiny detached position-welded polygon scraps inside the mouth region."""
    pts, _ = read_accessor(doc, bin_buf, prim["attributes"]["POSITION"])
    idx_t, idx_acc = read_accessor(doc, bin_buf, prim["indices"])
    tris = [t[0] for t in idx_t]
    v2p, n_p, pcoord = weld_positions(pts)
    padj = [set() for _ in range(n_p)]
    used = [False] * n_p
    for k in range(0, len(tris), 3):
        a, b, c = v2p[tris[k]], v2p[tris[k + 1]], v2p[tris[k + 2]]
        padj[a].add(b); padj[a].add(c)
        padj[b].add(a); padj[b].add(c)
        padj[c].add(a); padj[c].add(b)
        used[a] = used[b] = used[c] = True

    vis = set()
    drop_pos = set()
    dropped_islands = 0
    for i in range(n_p):
        if i in vis or not used[i]:
            continue
        st = [i]; comp = []
        while st:
            u = st.pop()
            if u in vis: continue
            vis.add(u); comp.append(u)
            for nb in padj[u]:
                if nb not in vis: st.append(nb)
        if len(comp) < max_pos_verts and all(in_mouth_box_fn(pcoord[u]) for u in comp):
            drop_pos.update(comp)
            dropped_islands += 1

    if not drop_pos:
        return 0

    kept = []
    dropped_tris = 0
    for k in range(0, len(tris), 3):
        a, b, c = tris[k], tris[k + 1], tris[k + 2]
        if v2p[a] in drop_pos or v2p[b] in drop_pos or v2p[c] in drop_pos:
            dropped_tris += 1
            continue
        kept.extend((a, b, c))
    idx_comp = idx_acc["componentType"]
    idx_fmt = "<" + COMP_STRUCT[idx_comp]
    prim["indices"] = append_accessor(
        doc, bin_buf, b"".join(struct.pack(idx_fmt, v) for v in kept),
        idx_comp, "SCALAR", len(kept), target=34963
    )
    return dropped_tris


def split_main_teeth_and_tongue(doc, bin_buf: bytearray, body_mesh, teeth_mat_idx: int, tongue_mat_idx: int):
    """Split upper/lower teeth arches (including hard-normal biting-edge facets) and tongue out of
    Character.gltf prim 0 into dedicated textured primitives, while removing stray floating mouth polygons.
    """
    prim0 = body_mesh["primitives"][0]
    pts, _ = read_accessor(doc, bin_buf, prim0["attributes"]["POSITION"])
    idx_t, idx_acc = read_accessor(doc, bin_buf, prim0["indices"])
    tris = [t[0] for t in idx_t]
    n_v = len(pts)

    adj = [[] for _ in range(n_v)]
    for k in range(0, len(tris), 3):
        a, b, c = tris[k], tris[k + 1], tris[k + 2]
        adj[a].append(b); adj[a].append(c)
        adj[b].append(a); adj[b].append(c)
        adj[c].append(a); adj[c].append(b)

    def pkey(p):
        return (round(p[0], 5), round(p[1], 5), round(p[2], 5))

    upper_teeth_verts = set()
    lower_teeth_verts = set()
    tongue_verts = set()
    tiny_mouth_comps = []
    vis = set()
    for i in range(n_v):
        if i in vis or pts[i][1] <= 0.84:
            continue
        st = [i]
        comp = []
        while st:
            u = st.pop()
            if u in vis:
                continue
            vis.add(u)
            comp.append(u)
            for nb in adj[u]:
                if nb not in vis and pts[nb][1] > 0.83:
                    st.append(nb)
        xs = [pts[u][0] for u in comp]
        ys = [pts[u][1] for u in comp]
        zs = [pts[u][2] for u in comp]
        cx = sum(xs) / len(comp)
        cy = sum(ys) / len(comp)
        zmin, zmax = min(zs), max(zs)
        if 250 <= len(comp) <= 450 and abs(cx) < 0.005 and zmin > 0.020 and zmax < 0.048:
            if cy >= 0.880:
                upper_teeth_verts.update(comp)
            else:
                lower_teeth_verts.update(comp)
        elif 120 <= len(comp) < 240 and abs(cx) < 0.005 and 0.875 < cy < 0.890 and zmin > -0.002 and zmax < 0.044:
            tongue_verts.update(comp)
        elif len(comp) < 100 and min(ys) < 0.892 and max(ys) > 0.868 and zmax > 0.020 and max(abs(x) for x in xs) < 0.020:
            tiny_mouth_comps.append(comp)

    if not (upper_teeth_verts or lower_teeth_verts) or not tongue_verts:
        print(f"  WARNING: Main teeth ({len(upper_teeth_verts)}+{len(lower_teeth_verts)}) or tongue ({len(tongue_verts)}) not found; skipping split.")
        return set(), set()

    # Reclaim hard-normal tooth edge/occlusal facets that share 3D positions with upper/lower teeth
    # (previously left behind in prim 0 as floating skin-colored shards inside the open mouth!).
    tu_pos = {pkey(pts[v]) for v in upper_teeth_verts}
    tl_pos = {pkey(pts[v]) for v in lower_teeth_verts}
    claimed_tiny = set()
    main_skin_verts = set(range(n_v)) - upper_teeth_verts - lower_teeth_verts - tongue_verts
    for c in tiny_mouth_comps:
        main_skin_verts.difference_update(c)
    main_skin_pos = {pkey(pts[v]) for v in main_skin_verts}

    both_teeth_verts = set()
    stray_drop_verts = set()
    for c in tiny_mouth_comps:
        cp = {pkey(pts[v]) for v in c}
        htu = bool(cp & tu_pos)
        htl = bool(cp & tl_pos)
        hsk = bool(cp & main_skin_pos)
        if htu and not htl and not hsk:
            upper_teeth_verts.update(c)
            claimed_tiny.update(c)
        elif htl and not htu and not hsk:
            lower_teeth_verts.update(c)
            claimed_tiny.update(c)
        elif htu and htl and not hsk:
            both_teeth_verts.update(c)
            claimed_tiny.update(c)
        elif not htu and not htl and not hsk:
            # Completely detached floating scrap inside mouth -> remove!
            stray_drop_verts.update(c)
        elif htu and hsk and len(c) <= 6:
            # Tiny sliver wedged between upper teeth and inner lip -> treat as upper tooth edge
            upper_teeth_verts.update(c)
            claimed_tiny.update(c)

    def y_bite_main(z):
        return 0.8785 + 0.0022 * clamp01((0.043 - z) / 0.015)

    skin_tris = []
    upper_teeth_tris = []
    lower_teeth_tris = []
    tongue_tris = []
    dropped_tris = 0
    for k in range(0, len(tris), 3):
        a, b, c = tris[k], tris[k + 1], tris[k + 2]
        if a in stray_drop_verts:
            dropped_tris += 1
            continue
        if a in upper_teeth_verts:
            upper_teeth_tris.append((a, b, c))
        elif a in lower_teeth_verts:
            lower_teeth_tris.append((a, b, c))
        elif a in both_teeth_verts:
            pa, pb, pc = pts[a], pts[b], pts[c]
            ux, uy, uz = pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2]
            vx, vy, vz = pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2]
            nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
            nl = math.sqrt(nx * nx + ny * ny + nz * nz)
            if nl < 1e-12:
                dropped_tris += 1
                continue
            ny_n = ny / nl
            cy = (pa[1] + pb[1] + pc[1]) / 3.0
            cz = (pa[2] + pb[2] + pc[2]) / 3.0
            # Downward-facing biting facet belongs to upper teeth; upward-facing belongs to lower teeth
            if ny_n < -0.35:
                upper_teeth_tris.append((a, b, c))
            elif ny_n > 0.35:
                lower_teeth_tris.append((a, b, c))
            elif cy >= y_bite_main(cz):
                upper_teeth_tris.append((a, b, c))
            else:
                lower_teeth_tris.append((a, b, c))
        elif a in tongue_verts:
            tongue_tris.append((a, b, c))
        else:
            skin_tris.append((a, b, c))

    idx_comp = idx_acc["componentType"]
    idx_fmt = "<" + COMP_STRUCT[idx_comp]
    flat_skin = [v for tri in skin_tris for v in tri]
    prim0["indices"] = append_accessor(
        doc, bin_buf, b"".join(struct.pack(idx_fmt, v) for v in flat_skin),
        idx_comp, "SCALAR", len(flat_skin), target=34963
    )

    # Also strip any remaining tiny floating pos-islands inside the mouth box from prim 0
    extra_dropped = remove_stray_mouth_islands(
        doc, bin_buf, prim0,
        lambda p: abs(p[0]) < 0.018 and 0.869 < p[1] < 0.892 and 0.018 < p[2] < 0.046,
        max_pos_verts=35,
    )

    # Build a single teeth primitive with strictly disjoint upper & lower vertex index sets
    # (duplicate any vertex index that appeared in both upper_teeth_tris and lower_teeth_tris).
    all_teeth_tris = upper_teeth_tris + lower_teeth_tris
    teeth_prim = extract_sub_primitive(doc, bin_buf, prim0, all_teeth_tris, teeth_mat_idx)
    # Identify upper vs lower inside teeth_prim cleanly by triangle count split
    n_up_tris = len(upper_teeth_tris)
    t_idx_tuples, t_idx_acc = read_accessor(doc, bin_buf, teeth_prim["indices"])
    t_indices = [t[0] for t in t_idx_tuples]
    t_pts, _ = read_accessor(doc, bin_buf, teeth_prim["attributes"]["POSITION"])
    up_v = set(t_indices[: n_up_tris * 3])
    lo_v = set(t_indices[n_up_tris * 3:])
    shared = sorted(up_v & lo_v)
    if shared:
        old_n = len(t_pts)
        lo_map = {vi: old_n + k for k, vi in enumerate(shared)}
        for k in range(n_up_tris * 3, len(t_indices)):
            if t_indices[k] in lo_map:
                t_indices[k] = lo_map[t_indices[k]]

        def dup_teeth_acc(acc_idx, target=None, keep_minmax=False):
            vals, acc = read_accessor(doc, bin_buf, acc_idx)
            comp = acc["componentType"]
            atype = acc["type"]
            fmt = "<" + COMP_STRUCT[comp] * TYPE_COUNT[atype]
            ext = list(vals) + [vals[vi] for vi in shared]
            raw = b"".join(struct.pack(fmt, *v) for v in ext)
            return append_accessor(
                doc, bin_buf, raw, comp, atype, len(ext), target=target,
                min_v=acc.get("min") if keep_minmax else None,
                max_v=acc.get("max") if keep_minmax else None,
            )

        for attr_name, acc_idx in list(teeth_prim["attributes"].items()):
            teeth_prim["attributes"][attr_name] = dup_teeth_acc(acc_idx, target=34962, keep_minmax=(attr_name == "POSITION"))
        for t in teeth_prim.get("targets", []):
            for k, acc_idx in list(t.items()):
                t[k] = dup_teeth_acc(acc_idx, target=None, keep_minmax=(k == "POSITION"))
        t_ifmt = "<" + COMP_STRUCT[t_idx_acc["componentType"]]
        teeth_prim["indices"] = append_accessor(
            doc, bin_buf, b"".join(struct.pack(t_ifmt, v) for v in t_indices),
            t_idx_acc["componentType"], "SCALAR", len(t_indices), target=34963,
        )
        t_pts, _ = read_accessor(doc, bin_buf, teeth_prim["attributes"]["POSITION"])

    teeth_upper_set = set(t_indices[: n_up_tris * 3])
    teeth_lower_set = set(t_indices[n_up_tris * 3:])

    # Apply anatomical rest-pose clearance on Main teeth (keep upper teeth cleanly behind outer lip while visible in smiles,
    # tuck lower teeth with anatomical overbite & lower gum root tuck behind mentolabial chin crease)
    adj_t_pts = []
    for i, (x, y, z) in enumerate(t_pts):
        if i in teeth_upper_set:
            adj_t_pts.append((x * 0.92, y + 0.0005, z - 0.0018))
        else:
            ny = 0.8760 - (0.8760 - y) * 0.70 if y < 0.8760 else y
            root_tuck = 0.0014 * clamp01((0.8760 - y) / 0.006)
            adj_t_pts.append((x * 0.88, ny, z - 0.0030 - root_tuck))
    rewrite_primitive_positions(doc, bin_buf, teeth_prim, adj_t_pts)
    uvs_t = compute_teeth_uvs(adj_t_pts, [i in teeth_upper_set for i in range(len(adj_t_pts))])
    teeth_prim["attributes"]["TEXCOORD_0"] = append_accessor(
        doc, bin_buf, pack_vec2_list(uvs_t), 5126, "VEC2", len(uvs_t), target=34962
    )

    tongue_prim = extract_sub_primitive(
        doc, bin_buf, prim0, tongue_tris, tongue_mat_idx,
        new_uvs_fn=lambda used, sub_pts: compute_tongue_uvs(sub_pts),
    )
    # Seat Main tongue naturally down onto the lower mouth floor behind the lower teeth
    g_pts, _ = read_accessor(doc, bin_buf, tongue_prim["attributes"]["POSITION"])
    adj_g_pts = []
    for x, y, z in g_pts:
        t_back = clamp01((0.036 - z) / 0.030)
        adj_g_pts.append((x * 0.86, y - (0.0046 - 0.0014 * t_back), z - 0.0026))
    rewrite_primitive_positions(doc, bin_buf, tongue_prim, adj_g_pts)

    head_ji = find_head_joint_index(doc)
    lock_primitive_to_head(doc, bin_buf, teeth_prim, head_ji)
    lock_primitive_to_head(doc, bin_buf, tongue_prim, head_ji)

    body_mesh["primitives"].append(teeth_prim)
    body_mesh["primitives"].append(tongue_prim)
    print(
        f"  Split Main mouth primitives: Teeth ({len(teeth_upper_set)} upper + {len(teeth_lower_set)} lower verts, "
        f"reclaimed {len(claimed_tiny)} edge verts, dropped {dropped_tris + extra_dropped} stray tris), "
        f"Tongue ({len(adj_g_pts)} verts), locked to Head joint={head_ji}"
    )
    return teeth_upper_set, teeth_lower_set


def split_anime_teeth_seam(doc, bin_buf: bytearray, prim):
    """Unweld Anime's fused upper and lower teeth cleanly along the anatomical occlusal bite plane
    using position-welded topology and face normals, removing stray floating islands and degenerate faces.
    """
    pts, _ = read_accessor(doc, bin_buf, prim["attributes"]["POSITION"])
    idx_tuples, idx_acc = read_accessor(doc, bin_buf, prim["indices"])
    indices = [t[0] for t in idx_tuples]
    n_tris = len(indices) // 3

    def y_bite(z):
        # Anatomical occlusal plane slopes slightly upward toward the back molars
        return 0.89385 + 0.0024 * clamp01((0.034 - z) / 0.022)

    # First discard detached tiny stray islands (e.g. the 2 flat 6-vert scraps floating at the front incisors)
    v2p, n_p, _ = weld_positions(pts)
    padj = [set() for _ in range(n_p)]
    for ti in range(n_tris):
        a, b, c = v2p[indices[3 * ti]], v2p[indices[3 * ti + 1]], v2p[indices[3 * ti + 2]]
        padj[a].add(b); padj[a].add(c)
        padj[b].add(a); padj[b].add(c)
        padj[c].add(a); padj[c].add(b)
    vis = set()
    keep_pos = set()
    for i in range(n_p):
        if i in vis:
            continue
        st = [i]; comp = []
        while st:
            u = st.pop()
            if u in vis: continue
            vis.add(u); comp.append(u)
            for nb in padj[u]:
                if nb not in vis: st.append(nb)
        if len(comp) >= 20:
            keep_pos.update(comp)

    # Classify every valid triangle into upper (+1) or lower (-1), using face normal ny on flat bite faces
    kept_tris = []
    tri_side = []
    dropped = 0
    for ti in range(n_tris):
        a, b, c = indices[3 * ti], indices[3 * ti + 1], indices[3 * ti + 2]
        if v2p[a] not in keep_pos:
            dropped += 1
            continue
        pa, pb, pc = pts[a], pts[b], pts[c]
        ux, uy, uz = pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2]
        vx, vy, vz = pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2]
        nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
        nl = math.sqrt(nx * nx + ny * ny + nz * nz)
        if nl < 1e-12:
            dropped += 1
            continue
        ny_n = ny / nl
        ys = (pa[1], pb[1], pc[1])
        cy = sum(ys) / 3.0
        cz = (pa[2] + pb[2] + pc[2]) / 3.0
        yb = y_bite(cz)
        if (max(ys) - min(ys)) < 0.0003 and abs(cy - yb) < 0.0008:
            if ny_n < -0.3:
                side = +1
            elif ny_n > 0.3:
                side = -1
            else:
                dropped += 1
                continue
        else:
            side = +1 if cy >= yb else -1
        kept_tris.append((a, b, c))
        tri_side.append(side)

    # Filter out any tiny detached (<20 pos-vert) scraps on either upper or lower arch after splitting
    final_tris = []
    final_side = []
    for wanted in (+1, -1):
        side_tris = [tri for tri, s in zip(kept_tris, tri_side) if s == wanted]
        sadj = {}
        for a, b, c in side_tris:
            pa, pb, pc = v2p[a], v2p[b], v2p[c]
            sadj.setdefault(pa, set()).update((pb, pc))
            sadj.setdefault(pb, set()).update((pa, pc))
            sadj.setdefault(pc, set()).update((pa, pb))
        svis = set()
        valid_p = set()
        for u in sadj:
            if u in svis: continue
            st = [u]; comp = []
            while st:
                x = st.pop()
                if x in svis: continue
                svis.add(x); comp.append(x)
                for nb in sadj[x]:
                    if nb not in svis: st.append(nb)
            if len(comp) >= 20:
                valid_p.update(comp)
        for tri in side_tris:
            if v2p[tri[0]] in valid_p:
                final_tris.append(tri)
                final_side.append(wanted)
            else:
                dropped += 1

    vert_sides = [set() for _ in range(len(pts))]
    for (a, b, c), side in zip(final_tris, final_side):
        vert_sides[a].add(side)
        vert_sides[b].add(side)
        vert_sides[c].add(side)

    seam_verts = [vi for vi, sides in enumerate(vert_sides) if (+1 in sides and -1 in sides)]
    old_count = len(pts)
    new_count = old_count + len(seam_verts)
    assert new_count < 65535
    lower_map = {vi: old_count + k for k, vi in enumerate(seam_verts)}

    new_indices = []
    for (a, b, c), side in zip(final_tris, final_side):
        if side == -1:
            new_indices.extend((lower_map.get(a, a), lower_map.get(b, b), lower_map.get(c, c)))
        else:
            new_indices.extend((a, b, c))

    def dup_acc(acc_idx, target=None, keep_minmax=False):
        vals, acc = read_accessor(doc, bin_buf, acc_idx)
        comp = acc["componentType"]
        atype = acc["type"]
        fmt = "<" + COMP_STRUCT[comp] * TYPE_COUNT[atype]
        ext = list(vals) + [vals[vi] for vi in seam_verts]
        raw = b"".join(struct.pack(fmt, *v) for v in ext)
        return append_accessor(
            doc, bin_buf, raw, comp, atype, len(ext), target=target,
            min_v=acc.get("min") if keep_minmax else None,
            max_v=acc.get("max") if keep_minmax else None,
        )

    if seam_verts:
        for attr_name, acc_idx in list(prim["attributes"].items()):
            prim["attributes"][attr_name] = dup_acc(acc_idx, target=34962, keep_minmax=(attr_name == "POSITION"))
        for t in prim.get("targets", []):
            for k, acc_idx in list(t.items()):
                t[k] = dup_acc(acc_idx, target=None, keep_minmax=(k == "POSITION"))
    idx_fmt = "<" + COMP_STRUCT[idx_acc["componentType"]]
    idx_raw = b"".join(struct.pack(idx_fmt, v) for v in new_indices)
    prim["indices"] = append_accessor(doc, bin_buf, idx_raw, idx_acc["componentType"], "SCALAR", len(new_indices), target=34963)

    upper_set = set()
    lower_set = set()
    for ti, side in enumerate(final_side):
        dst_set = upper_set if side == +1 else lower_set
        for k in range(3):
            dst_set.add(new_indices[3 * ti + k])
    ext_pts, _ = read_accessor(doc, bin_buf, prim["attributes"]["POSITION"])
    for vi in range(len(ext_pts)):
        if vi not in upper_set and vi not in lower_set:
            if ext_pts[vi][1] >= y_bite(ext_pts[vi][2]):
                upper_set.add(vi)
            else:
                lower_set.add(vi)
    print(f"  Anime teeth seam unwelded cleanly: {old_count} -> {new_count} verts (+{len(seam_verts)}, dropped {dropped} stray/degen tris, upper={len(upper_set)}, lower={len(lower_set)})")
    return upper_set, lower_set


def pack_vec3_list(vecs):
    raw = bytearray(len(vecs) * 12)
    mn = [1e30, 1e30, 1e30]
    mx = [-1e30, -1e30, -1e30]
    for i, (x, y, z) in enumerate(vecs):
        struct.pack_into("<fff", raw, i * 12, x, y, z)
        if x < mn[0]: mn[0] = x
        if y < mn[1]: mn[1] = y
        if z < mn[2]: mn[2] = z
        if x > mx[0]: mx[0] = x
        if y > mx[1]: mx[1] = y
        if z > mx[2]: mx[2] = z
    if not vecs:
        mn = [0.0, 0.0, 0.0]
        mx = [0.0, 0.0, 0.0]
    return bytes(raw), mn, mx


def split_mouth_seam_welded(doc, bin_buf: bytearray, prim, y_lip_fn,
                            x_lim: float, z_min: float, z_max: float, y_min: float, y_max: float,
                            label: str = "prim 0"):
    """Unweld merged or UV-coincident upper/lower lip seam vertices cleanly by 3D position.
    Returns (upper_set, lower_set) covering ALL vertex indices at every lip-parting 3D position
    so position-welded BFS keeps UV seams welded within each lip without ever crossing the parting line.
    """
    pts, _ = read_accessor(doc, bin_buf, prim["attributes"]["POSITION"])
    idx_tuples, idx_acc = read_accessor(doc, bin_buf, prim["indices"])
    indices = [t[0] for t in idx_tuples]

    tri_side = {}
    vert_tris = {}
    n_tris = len(indices) // 3
    for ti in range(n_tris):
        a, b, c = indices[3 * ti], indices[3 * ti + 1], indices[3 * ti + 2]
        pa, pb, pc = pts[a], pts[b], pts[c]
        cx = (pa[0] + pb[0] + pc[0]) / 3.0
        cy = (pa[1] + pb[1] + pc[1]) / 3.0
        cz = (pa[2] + pb[2] + pc[2]) / 3.0
        for v in (a, b, c):
            vert_tris.setdefault(v, []).append(ti)
        if abs(cx) < 0.025 and cz > 0.0 and (y_min - 0.010) < cy < (y_max + 0.012):
            ux, uy, uz = pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2]
            vx, vy, vz = pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2]
            nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
            nl = math.sqrt(nx * nx + ny * ny + nz * nz)
            if nl > 1e-12:
                ny /= nl
            yl = y_lip_fn(cx)
            if abs(cy - yl) < 0.00050:
                if ny < -0.1:
                    tri_side[ti] = +1
                elif ny > 0.1:
                    tri_side[ti] = -1
                else:
                    tri_side[ti] = +1 if cy >= yl else -1
            else:
                tri_side[ti] = +1 if cy > yl else -1

    # Detect lip-parting seam positions across ALL UV/normal-split vertex copies at each 3D coordinate
    v2p, n_p, _ = weld_positions(pts)
    pos_verts = [[] for _ in range(n_p)]
    pos_sides = [set() for _ in range(n_p)]
    for vi, p in enumerate(pts):
        pid = v2p[vi]
        pos_verts[pid].append(vi)
        if abs(p[0]) < x_lim and z_min < p[2] < z_max and y_min < p[1] < y_max:
            for ti in vert_tris.get(vi, ()):
                s = tri_side.get(ti, 0)
                if s:
                    pos_sides[pid].add(s)

    seam_verts_to_dup = []
    upper_set = set()
    lower_set = set()
    for pid in range(n_p):
        if +1 in pos_sides[pid] and -1 in pos_sides[pid]:
            for vi in pos_verts[pid]:
                sides = {tri_side.get(ti, 0) for ti in vert_tris.get(vi, ())}
                if +1 in sides and -1 in sides:
                    seam_verts_to_dup.append(vi)
                    upper_set.add(vi)
                elif +1 in sides:
                    upper_set.add(vi)
                elif -1 in sides:
                    lower_set.add(vi)

    old_count = len(pts)
    if seam_verts_to_dup:
        new_count = old_count + len(seam_verts_to_dup)
        assert new_count < 65535
        lower_map = {vi: old_count + k for k, vi in enumerate(seam_verts_to_dup)}
        lower_set.update(lower_map.values())

        new_indices = list(indices)
        for ti in range(n_tris):
            if tri_side.get(ti, 0) == -1:
                for k in range(3):
                    v = new_indices[3 * ti + k]
                    if v in lower_map:
                        new_indices[3 * ti + k] = lower_map[v]

        def dup_acc(acc_idx, target=None, keep_minmax=False):
            vals, acc = read_accessor(doc, bin_buf, acc_idx)
            comp = acc["componentType"]
            atype = acc["type"]
            fmt = "<" + COMP_STRUCT[comp] * TYPE_COUNT[atype]
            ext = list(vals) + [vals[vi] for vi in seam_verts_to_dup]
            raw = b"".join(struct.pack(fmt, *v) for v in ext)
            return append_accessor(
                doc, bin_buf, raw, comp, atype, len(ext), target=target,
                min_v=acc.get("min") if keep_minmax else None,
                max_v=acc.get("max") if keep_minmax else None,
            )

        for attr_name, acc_idx in list(prim["attributes"].items()):
            prim["attributes"][attr_name] = dup_acc(acc_idx, target=34962, keep_minmax=(attr_name == "POSITION"))
        for t in prim.get("targets", []):
            for k, acc_idx in list(t.items()):
                t[k] = dup_acc(acc_idx, target=None, keep_minmax=(k == "POSITION"))

        idx_fmt = "<" + COMP_STRUCT[idx_acc["componentType"]]
        idx_raw = b"".join(struct.pack(idx_fmt, v) for v in new_indices)
        prim["indices"] = append_accessor(doc, bin_buf, idx_raw, idx_acc["componentType"], "SCALAR", len(new_indices), target=34963)
    print(f"  {label} mouth seam unwelded: {old_count} -> {old_count + len(seam_verts_to_dup)} verts (+{len(seam_verts_to_dup)}, upper_seam={len(upper_set)}, lower_seam={len(lower_set)})")
    return upper_set, lower_set


def split_prim0_mouth_seam(doc, bin_buf: bytearray, prim):
    """Unweld merged upper/lower lip seam vertices on Character.gltf prim 0 (Porcelain skin)."""
    def y_lip(x):
        return 0.8784 + 0.0007 * min(1.0, (abs(x) / 0.0105) ** 2)
    return split_mouth_seam_welded(doc, bin_buf, prim, y_lip, 0.0112, 0.020, 0.049, 0.874, 0.883, label="Character prim 0")


def bfs_dist(adj, pts, seeds, min_y, limit=35):
    dist = {i: 0 for i in seeds}
    q = deque(seeds)
    while q:
        u = q.popleft()
        d = dist[u]
        if d >= limit:
            continue
        for nb in adj[u]:
            if nb not in dist and pts[nb][1] > min_y:
                dist[nb] = d + 1
                q.append(nb)
    return dist


def build_welded_bfs(pts, tris, seeds_vi, min_y, limit=35, exclude_vi=None, split_a=None, split_b=None):
    """Run topological BFS on position-welded mesh adjacency so UV/normal seams never tear apart,
    while respecting intentional unwelded mouth parting seams (split_a vs split_b).
    """
    sa = split_a or ()
    sb = split_b or ()
    pmap = {}
    v2p = []
    for vi, p in enumerate(pts):
        tag = 1 if vi in sa else (-1 if vi in sb else 0)
        k = (round(p[0], 5), round(p[1], 5), round(p[2], 5), tag)
        pid = pmap.get(k)
        if pid is None:
            pid = len(pmap)
            pmap[k] = pid
        v2p.append(pid)
    n_p = len(pmap)
    pcoord = [None] * n_p
    for vi, p in enumerate(pts):
        pcoord[v2p[vi]] = p

    adj_p = [set() for _ in range(n_p)]
    excl = exclude_vi or ()
    for k in range(0, len(tris), 3):
        a, b, c = tris[k], tris[k + 1], tris[k + 2]
        if a in excl or b in excl or c in excl:
            continue
        pa, pb, pc = v2p[a], v2p[b], v2p[c]
        adj_p[pa].add(pb); adj_p[pa].add(pc)
        adj_p[pb].add(pa); adj_p[pb].add(pc)
        adj_p[pc].add(pa); adj_p[pc].add(pb)
    seed_p = {v2p[vi] for vi in seeds_vi if vi not in excl}
    p_dist = bfs_dist(adj_p, pcoord, seed_p, min_y, limit)
    return {vi: p_dist[v2p[vi]] for vi in range(len(pts)) if v2p[vi] in p_dist}


def sync_character_gltf(root_dir):
    gltf_path = os.path.join(root_dir, "ZEngine", "Assets", "Character", "Character.gltf")
    bin_path = os.path.join(root_dir, "ZEngine", "Assets", "Character", "Character.bin")
    bak_dir = os.path.join(root_dir, "Versions", "Face_Rig_Before")
    os.makedirs(bak_dir, exist_ok=True)
    bak_gltf = os.path.join(bak_dir, "Character.gltf")
    bak_bin = os.path.join(bak_dir, "Character.bin")
    if not os.path.exists(bak_gltf):
        shutil.copy2(gltf_path, bak_gltf)
        shutil.copy2(bin_path, bak_bin)

    doc = json.load(open(bak_gltf, encoding="utf-8"))
    bin_buf = bytearray(open(bak_bin, "rb").read())
    body_mesh = next(m for m in doc["meshes"] if m["name"] == "BodySurface")

    upper_seam, lower_seam = split_prim0_mouth_seam(doc, bin_buf, body_mesh["primitives"][0])
    paint_main_lips_texture(doc, bin_buf)
    teeth_mat_idx, tongue_mat_idx = create_mouth_materials(doc, bin_buf, root_dir)
    main_teeth_upper, main_teeth_lower = split_main_teeth_and_tongue(doc, bin_buf, body_mesh, teeth_mat_idx, tongue_mat_idx)

    # Measure exact eye center from prim 1 (Mauve eyes) in glTF coords (X=left, Y=up, Z=front)
    eye_pts, _ = read_accessor(doc, bin_buf, body_mesh["primitives"][1]["attributes"]["POSITION"])
    l_eye = [p for p in eye_pts if p[0] > 0]
    ex = sum(p[0] for p in l_eye) / len(l_eye)
    ey = sum(p[1] for p in l_eye) / len(l_eye)
    eye_c_L = (ex, ey, 0.0255)
    eye_c_R = (-ex, ey, 0.0255)
    jaw_pivot = (0.0, 0.892, -0.007)
    mouth_y = 0.8784
    corner_x = 0.0125
    gaze_h = math.radians(13.5)
    gaze_v = math.radians(11.0)

    def y_lip(x):
        return 0.8784 + 0.0007 * min(1.0, (abs(x) / 0.0105) ** 2)

    def side_mask(x, s, b=0.0045):
        return smoothstep(-b, b, x * s)

    for pidx, prim in enumerate(body_mesh["primitives"]):
        mat_name = doc["materials"][prim["material"]]["name"]
        base_mat = mat_name.split("#")[0]
        pts, _ = read_accessor(doc, bin_buf, prim["attributes"]["POSITION"])
        nrms, _ = read_accessor(doc, bin_buf, prim["attributes"]["NORMAL"])
        n_v = len(pts)

        is_skin = base_mat == "Porcelain skin"
        is_iris = mat_name == "Mauve eyes"
        is_brow_lash = mat_name == "Brow and lash color"
        is_sclera = mat_name == "Sclera"
        is_teeth = mat_name == "Зубы"
        is_tongue = mat_name == "Язык"

        # Fast-path: primitives with NO vertices above Y=0.83 get shared zero accessors!
        has_head = any(p[1] > 0.830 for p in pts)
        if not has_head:
            zero_raw = bytes(n_v * 12)
            z_pos = append_accessor(doc, bin_buf, zero_raw, 5126, "VEC3", n_v, min_v=[0.0, 0.0, 0.0], max_v=[0.0, 0.0, 0.0])
            z_nrm = append_accessor(doc, bin_buf, zero_raw, 5126, "VEC3", n_v)
            targets = prim.setdefault("targets", [])
            for _ in ARKIT_52:
                targets.append({"POSITION": z_pos, "NORMAL": z_nrm})
            continue

        # Topological masks for prim 0 (unwelded lips, tongue island, upper/lower eyelids)
        lip_lower = [0.0] * n_v
        lip_upper = [0.0] * n_v
        tongue = set()
        lower_eye_bits = set()
        du_eye_L, dl_eye_L, du_eye_R, dl_eye_R = {}, {}, {}, {}

        if pidx == 0:
            idx_t, _ = read_accessor(doc, bin_buf, prim["indices"])
            tris = [t[0] for t in idx_t]
            adj = [[] for _ in range(n_v)]
            for k in range(0, len(tris), 3):
                a, b, c = tris[k], tris[k + 1], tris[k + 2]
                adj[a].append(b); adj[a].append(c)
                adj[b].append(a); adj[b].append(c)
                adj[c].append(a); adj[c].append(b)

            # Find small detached islands in head (tongue & lower-lid detail bits)
            vis = set()
            for i in range(n_v):
                if i in vis or pts[i][1] <= 0.84:
                    continue
                st = [i]; comp = []
                while st:
                    cur = st.pop()
                    if cur in vis: continue
                    vis.add(cur); comp.append(cur)
                    for nb in adj[cur]:
                        if nb not in vis and pts[nb][1] > 0.83:
                            st.append(nb)
                if len(comp) < 400:
                    xs = [pts[u][0] for u in comp]
                    ys = [pts[u][1] for u in comp]
                    zs = [pts[u][2] for u in comp]
                    cx, cy, cz = sum(xs) / len(comp), sum(ys) / len(comp), sum(zs) / len(comp)
                    if abs(cx) < 0.005 and 0.875 < cy < 0.890 and min(zs) > -0.002 and max(zs) < 0.044 and len(comp) > 100:
                        tongue.update(comp)
                    elif cz > 0.025 and 0.892 < cy < 0.912 and abs(cx) > 0.015:
                        lower_eye_bits.update(comp)

            u_seeds = [i for i, p in enumerate(pts) if i not in tongue and abs(p[0]) < 0.009 and p[2] > 0.0465 and 0.8792 < p[1] < 0.8855]
            l_seeds = [i for i, p in enumerate(pts) if i not in tongue and abs(p[0]) < 0.009 and p[2] > 0.0445 and 0.8720 < p[1] < 0.8778]
            u_seeds.extend(upper_seam)
            l_seeds.extend(lower_seam)
            du = build_welded_bfs(pts, tris, u_seeds, 0.83, 35, exclude_vi=tongue, split_a=upper_seam, split_b=lower_seam)
            dl = build_welded_bfs(pts, tris, l_seeds, 0.83, 35, exclude_vi=tongue, split_a=upper_seam, split_b=lower_seam)
            for i, p in enumerate(pts):
                if p[1] < 0.835 or p[1] > 0.915 or i in tongue:
                    continue
                ud, ld = du.get(i, 99), dl.get(i, 99)
                yl = y_lip(p[0])
                geo_l = smoothstep(yl + 0.004, yl - 0.004, p[1])
                geo_u = smoothstep(yl - 0.004, yl + 0.004, p[1])
                t_topo = smoothstep(18.0, 10.0, float(min(ud, ld))) * smoothstep(0.020, 0.012, abs(p[0]))
                if t_topo > 1e-4:
                    topo_l = smoothstep(-2.0, 2.0, float(ud - ld))
                    topo_u = smoothstep(-2.0, 2.0, float(ld - ud))
                    lip_lower[i] = geo_l * (1.0 - t_topo) + topo_l * t_topo
                    lip_upper[i] = geo_u * (1.0 - t_topo) + topo_u * t_topo
                else:
                    lip_lower[i] = geo_l
                    lip_upper[i] = geo_u

            for s, out_u, out_l in [(+1, du_eye_L, dl_eye_L), (-1, du_eye_R, dl_eye_R)]:
                us = [i for i, p in enumerate(pts) if 0.013 < p[0] * s < 0.039 and p[2] > 0.032 and 0.918 < p[1] < 0.930]
                ls = [i for i, p in enumerate(pts) if 0.013 < p[0] * s < 0.039 and p[2] > 0.032 and 0.903 < p[1] < 0.912]
                out_u.update(build_welded_bfs(pts, tris, us, 0.89, 14))
                out_l.update(build_welded_bfs(pts, tris, ls, 0.89, 14))
        elif pidx == 7:
            # prim 7 (Porcelain skin#63) has lower-eyelid tear-trough bits above Y=0.89
            for i, p in enumerate(pts):
                if p[1] > 0.892 and p[2] > 0.025 and abs(p[0]) > 0.015:
                    lower_eye_bits.add(i)
        elif is_teeth:
            for i in range(n_v):
                if i in main_teeth_lower:
                    lip_lower[i] = 1.0
                else:
                    lip_upper[i] = 1.0
        elif is_tongue:
            tongue.update(range(n_v))

        def upper_lid_w(i, p, s):
            sx = p[0] * s
            if sx < 0.004 or sx > 0.054 or p[2] < 0.022 or p[1] < 0.905 or p[1] > 0.940:
                return 0.0
            if is_iris or is_sclera:
                return 0.0
            if is_brow_lash:
                if p[1] > 0.935:
                    return 0.0
                u = clamp01((sx - 0.0115) / (0.049 - 0.0115))
                return 0.35 + 0.65 * (math.sin(math.pi * clamp01(u * 0.84 + 0.08)) ** 0.65)
            if not is_skin or i in lower_eye_bits:
                return 0.0
            du_e = du_eye_L if s > 0 else du_eye_R
            dl_e = dl_eye_L if s > 0 else dl_eye_R
            ud, ld = du_e.get(i, 99), dl_e.get(i, 99)
            if ud >= 14:
                return 0.0
            topo_u = smoothstep(-1.5, 1.5, float(ld - ud))
            u = clamp01((sx - 0.011) / (0.041 - 0.011))
            arch = math.sin(math.pi * u) ** 0.75
            y_margin = 0.916 + 0.009 * math.sin(math.pi * u)
            fy = gauss(max(0.0, p[1] - y_margin), 0.0068) * smoothstep(0.909, 0.917, p[1])
            fz = smoothstep(0.024, 0.036, p[2])
            return topo_u * arch * fy * fz

        def lower_lid_w(i, p, s):
            sx = p[0] * s
            if sx < 0.006 or sx > 0.048 or p[2] < 0.024 or p[1] < 0.892 or p[1] > 0.920:
                return 0.0
            if is_iris or is_sclera or is_brow_lash:
                return 0.0
            u = clamp01((sx - 0.012) / (0.039 - 0.012))
            arch = math.sin(math.pi * u) ** 0.8
            if i in lower_eye_bits:
                return 0.45 + 0.55 * arch
            if not is_skin:
                return 0.0
            du_e = du_eye_L if s > 0 else du_eye_R
            dl_e = dl_eye_L if s > 0 else dl_eye_R
            ud, ld = du_e.get(i, 99), dl_e.get(i, 99)
            if ld >= 12:
                return 0.0
            topo_l = smoothstep(-1.5, 1.5, float(ud - ld))
            y_margin = 0.9065 + 0.005 * ((2.0 * u - 1.0) ** 2)
            fy = gauss(p[1] - y_margin, 0.0065) * smoothstep(0.918, 0.911, p[1])
            fz = smoothstep(0.025, 0.036, p[2])
            return topo_l * arch * fy * fz

        def brow_w(i, p, s, mode="full"):
            sx = p[0] * s
            if p[2] < 0.024 or p[1] < 0.922 or p[1] > 0.968:
                return 0.0
            if is_iris or is_sclera:
                return 0.0
            if is_brow_lash:
                if p[1] <= 0.935 or sx < 0.004:
                    return 0.0
                t = clamp01((sx - 0.0115) / (0.0403 - 0.0115))
                if mode == "inner": return (1.0 - t) ** 1.35
                if mode == "outer": return t ** 1.25
                return 0.75 + 0.25 * (1.0 - abs(2.0 * t - 1.0))
            if not is_skin or sx < -0.004 or sx > 0.052:
                return 0.0
            if mode == "inner":
                fx = gauss(sx - 0.013, 0.011) * smoothstep(-0.004, 0.006, sx)
            elif mode == "outer":
                fx = gauss(sx - 0.036, 0.012) * smoothstep(0.016, 0.026, sx)
            else:
                fx = gauss(sx - 0.025, 0.016) * smoothstep(0.002, 0.012, sx)
            fy = gauss(p[1] - 0.940, 0.0095) * smoothstep(0.924, 0.931, p[1])
            fz = smoothstep(0.024, 0.038, p[2])
            return 0.82 * fx * fy * fz

        def jaw_w(i, p):
            if is_teeth:
                return lip_lower[i] * 0.84
            if is_tongue or i in tongue:
                t_fwd = clamp01((p[2] - 0.002) / (0.0392 - 0.002))
                return 0.72 + 0.14 * t_fwd
            if not is_skin:
                return 0.0
            if p[1] < 0.835 or p[1] > 0.898 or p[2] < -0.018:
                return 0.0
            lw = lip_lower[i]
            fz = smoothstep(-0.014, 0.036, p[2])
            fx = 1.0 - 0.62 * smoothstep(0.014, 0.052, abs(p[0]))
            fy_neck = smoothstep(0.840, 0.860, p[1])
            bw = lw * fz * fx * fy_neck
            if p[2] > 0.024 and 0.870 < p[1] < 0.885:
                rim_band = smoothstep(0.868, 0.8775, p[1])
                ux = clamp01(abs(p[0]) / 0.0110)
                oval = math.cos(0.5 * math.pi * ux) ** 1.15
                corner_soft = 0.22 * gauss(abs(p[0]) - 0.011, 0.0045)
                bw = bw * (1.0 - rim_band * (1.0 - max(oval, corner_soft)))
                if lw < 0.35 and 0.0095 < abs(p[0]) < 0.0165 and 0.876 < p[1] < 0.882:
                    c_pull = 0.22 * gauss(abs(p[0]) - 0.0115, 0.0030) * gauss(p[1] - 0.8788, 0.0020) * fz
                    bw = max(bw, c_pull)
            return bw

        def mouth_w(p, rx=0.020, ry=0.013):
            if p[2] < 0.018:
                return 0.0
            fz = smoothstep(0.018, 0.042, p[2])
            r = math.sqrt((abs(p[0]) / rx) ** 2 + ((p[1] - mouth_y) / ry) ** 2)
            return fz * gauss(r, 0.65)

        def delta_for(key, i, p):
            if p[1] < 0.830:
                return (0.0, 0.0, 0.0)
            if key in ("browDownLeft", "browDownRight"):
                s = +1 if key.endswith("Left") else -1
                w = brow_w(i, p, s, "full")
                if w < 1e-4: return (0.0, 0.0, 0.0)
                inner = 1.0 - clamp01((p[0] * s - 0.0115) / 0.029)
                return (-s * 0.0020 * w * inner, -0.0050 * w * (0.70 + 0.45 * inner), 0.0010 * w * inner)
            if key == "browInnerUp":
                w = max(brow_w(i, p, +1, "inner"), brow_w(i, p, -1, "inner"))
                if is_skin and p[2] > 0.032:
                    w = max(w, 0.72 * gauss(abs(p[0]), 0.010) * gauss(p[1] - 0.939, 0.009) * smoothstep(0.925, 0.932, p[1]))
                return (0.0, 0.0058 * w, 0.0008 * w) if w > 1e-4 else (0.0, 0.0, 0.0)
            if key in ("browOuterUpLeft", "browOuterUpRight"):
                s = +1 if key.endswith("Left") else -1
                w = brow_w(i, p, s, "outer")
                return (s * 0.0008 * w, 0.0062 * w, 0.0005 * w) if w > 1e-4 else (0.0, 0.0, 0.0)
            if key == "cheekPuff":
                if not is_skin or i in tongue or p[2] < 0.014 or p[1] < 0.868 or p[1] > 0.908 or abs(p[0]) < 0.008:
                    return (0.0, 0.0, 0.0)
                w = gauss(abs(p[0]) - 0.024, 0.0105) * smoothstep(0.010, 0.017, abs(p[0])) * gauss(p[1] - 0.886, 0.0095) * smoothstep(0.868, 0.876, p[1]) * smoothstep(0.016, 0.034, p[2])
                if w < 1e-4: return (0.0, 0.0, 0.0)
                sx = 1.0 if p[0] >= 0 else -1.0
                n = nrms[i]
                ox, oy, oz = v_norm(sx * 0.52 + n[0] * 0.48, 0.06, 0.65 + n[2] * 0.35)
                s = 0.0056 * w
                return (ox * s, oy * s, oz * s)
            if key in ("cheekSquintLeft", "cheekSquintRight"):
                if not is_skin or i in tongue: return (0.0, 0.0, 0.0)
                s = +1 if key.endswith("Left") else -1
                sx = p[0] * s
                if sx < 0.006 or p[2] < 0.016 or p[1] < 0.880 or p[1] > 0.916: return (0.0, 0.0, 0.0)
                w = gauss(sx - 0.026, 0.013) * smoothstep(0.008, 0.016, sx) * gauss(p[1] - 0.898, 0.010) * smoothstep(0.916, 0.908, p[1]) * smoothstep(0.018, 0.036, p[2])
                return (s * 0.0012 * w, 0.0046 * w, 0.0022 * w) if w > 1e-4 else (0.0, 0.0, 0.0)
            if key in ("eyeBlinkLeft", "eyeBlinkRight"):
                s = +1 if key.endswith("Left") else -1
                wu, wl = upper_lid_w(i, p, s), lower_lid_w(i, p, s)
                if wu < 1e-4 and wl < 1e-4: return (0.0, 0.0, 0.0)
                u = clamp01((p[0] * s - 0.012) / (0.040 - 0.012))
                if wu >= wl:
                    y_close = 0.9095 + 0.0045 * ((2.0 * u - 1.0) ** 2)
                    y_u = 0.9150 + 0.0100 * math.sin(math.pi * u)
                    drop = max(0.002, y_u - y_close)
                    return (0.0, -drop * wu, 0.0038 * wu * (math.sin(math.pi * u) ** 0.7))
                return (0.0, 0.0034 * wl, 0.0010 * wl)
            if key.startswith("eyeLook"):
                s = +1 if key.endswith("Left") else -1
                if is_iris and ((p[0] > 0) == (s > 0)):
                    c = eye_c_L if s > 0 else eye_c_R
                    if "Down" in key: return rot_x(p, c, +gaze_v)
                    if "Up" in key:   return rot_x(p, c, -gaze_v)
                    if "In" in key:   return rot_y(p, c, -gaze_h if s > 0 else +gaze_h)
                    return rot_y(p, c, +gaze_h if s > 0 else -gaze_h)
                if "Down" in key:
                    wu = upper_lid_w(i, p, s)
                    return (0.0, -0.0032 * wu, 0.0006 * wu) if wu > 1e-4 else (0.0, 0.0, 0.0)
                if "Up" in key:
                    wu = upper_lid_w(i, p, s)
                    return (0.0, 0.0018 * wu, -0.0004 * wu) if wu > 1e-4 else (0.0, 0.0, 0.0)
                return (0.0, 0.0, 0.0)
            if key in ("eyeSquintLeft", "eyeSquintRight"):
                s = +1 if key.endswith("Left") else -1
                wl, wu = lower_lid_w(i, p, s), upper_lid_w(i, p, s)
                if wl > 1e-4 and wl >= wu: return (0.0, 0.0052 * wl, 0.0014 * wl)
                if wu > 1e-4: return (0.0, -0.0028 * wu, 0.0008 * wu)
                return (0.0, 0.0, 0.0)
            if key in ("eyeWideLeft", "eyeWideRight"):
                s = +1 if key.endswith("Left") else -1
                wu, wl = upper_lid_w(i, p, s), lower_lid_w(i, p, s)
                if wu > 1e-4 and wu >= wl: return (0.0, 0.0044 * wu, -0.0008 * wu)
                if wl > 1e-4: return (0.0, -0.0016 * wl, -0.0004 * wl)
                return (0.0, 0.0, 0.0)
            if key == "jawOpen":
                w = jaw_w(i, p)
                if w <= 1e-4:
                    return (0.0, 0.0, 0.0)
                dx, dy, dz = rot_x(p, jaw_pivot, 0.30 * w)
                if is_teeth and lip_lower[i] > 0.5:
                    # Keep lower teeth tracking mandible cleanly behind lower lip/chin
                    dz -= 0.0012
                elif is_tongue or i in tongue:
                    # Settle tongue cleanly onto the lower mouth floor inside the lower dental arch
                    t_fwd = clamp01((p[2] - 0.002) / (0.0392 - 0.002))
                    dy -= 0.0026 * (0.55 + 0.45 * t_fwd)
                    dz -= 0.0016 * t_fwd
                return (dx, dy, dz)
            if key == "jawForward":
                w = jaw_w(i, p)
                if w <= 1e-4:
                    return (0.0, 0.0, 0.0)
                if is_teeth or is_tongue or i in tongue:
                    return (0.0, 0.0, 0.0032 * w)
                return (0.0, 0.0, 0.0055 * w)
            if key in ("jawLeft", "jawRight"):
                s = +1 if key.endswith("Left") else -1
                w = jaw_w(i, p)
                if w <= 1e-4:
                    return (0.0, 0.0, 0.0)
                if is_teeth or is_tongue or i in tongue:
                    return (s * 0.0040 * w, -0.0004 * w, 0.0)
                return (s * 0.0068 * w, -0.0006 * w, 0.0)
            if key == "tongueOut":
                if not is_tongue and i not in tongue: return (0.0, 0.0, 0.0)
                t_f = clamp01((p[2] - 0.002) / (0.0392 - 0.002))
                # Flatten the thick resting tongue into a sleek blade (~4mm) so it passes cleanly
                # through the open mouth slot above the lower lip and below the upper teeth,
                # curving gently downward ONLY after clearing the front lower lip (t_f > 0.58).
                y_mid_t = 0.8798 - 0.0020 * t_f
                dy_flat = (y_mid_t - p[1]) * (0.74 * (t_f ** 0.65))
                tip_drop = max(0.0, (t_f - 0.62) / 0.38) ** 2.0
                dy_arch = 0.0066 * (t_f ** 0.72) - 0.0032 * tip_drop
                return (-p[0] * 0.32 * t_f, dy_flat + dy_arch, 0.0220 * (0.18 + 0.82 * t_f))
            if (is_teeth and lip_lower[i] > 0.5) or is_tongue or i in tongue:
                # Couple lower teeth & tongue smoothly against inward-retracting or lateral lip shapes
                if key in ("mouthSmileLeft", "mouthSmileRight"):
                    s = +1 if key.endswith("Left") else -1
                    sm = side_mask(p[0], s, 0.008)
                    return (0.0, 0.0004 * sm, -0.0018 * sm)
                if key in ("mouthDimpleLeft", "mouthDimpleRight", "mouthStretchLeft", "mouthStretchRight"):
                    s = +1 if key.endswith("Left") else -1
                    sm = side_mask(p[0], s, 0.008)
                    return (0.0, 0.0, -0.0014 * sm)
                if key in ("mouthPressLeft", "mouthPressRight"):
                    s = +1 if key.endswith("Left") else -1
                    sm = side_mask(p[0], s, 0.008)
                    return (0.0, 0.0, -0.0014 * sm)
                if key == "mouthRollLower":
                    return (0.0, -0.0006, -0.0022)
                if key in ("mouthLeft", "mouthRight"):
                    s = +1 if key.endswith("Left") else -1
                    return (s * 0.0024, 0.0, 0.0)
                return (0.0, 0.0, 0.0)
            if not is_skin or i in tongue:
                return (0.0, 0.0, 0.0)
            if key == "mouthClose":
                mw = mouth_w(p, 0.019, 0.012)
                if mw < 1e-4: return (0.0, 0.0, 0.0)
                return (0.0, (0.0105 * lip_lower[i] - 0.0015 * lip_upper[i]) * mw, 0.0015 * lip_lower[i] * mw)
            if key in ("mouthDimpleLeft", "mouthDimpleRight"):
                s = +1 if key.endswith("Left") else -1
                w = gauss(v_dist(p, (s * corner_x, mouth_y, 0.0435)), 0.011) * side_mask(p[0], s, 0.004)
                if w < 1e-4: return (0.0, 0.0, 0.0)
                lat = 0.20 + 0.80 * smoothstep(0.004, 0.012, abs(p[0]))
                return (s * 0.0022 * w, 0.0005 * w, -0.0038 * w * lat)
            if key in ("mouthFrownLeft", "mouthFrownRight"):
                s = +1 if key.endswith("Left") else -1
                w = gauss(v_dist(p, (s * corner_x, mouth_y, 0.044)), 0.0115) * side_mask(p[0], s, 0.004)
                return (-s * 0.0010 * w, -0.0058 * w, -0.0014 * w) if w > 1e-4 else (0.0, 0.0, 0.0)
            if key == "mouthFunnel":
                mw = mouth_w(p, 0.018, 0.013)
                if mw < 1e-4: return (0.0, 0.0, 0.0)
                oval = math.cos(0.5 * math.pi * clamp01(abs(p[0]) / 0.0110)) ** 1.15
                return (-p[0] * 0.32 * mw, (0.0022 * lip_upper[i] - 0.0024 * lip_lower[i]) * mw * oval, 0.0065 * mw)
            if key in ("mouthLeft", "mouthRight"):
                s = +1 if key.endswith("Left") else -1
                mw = mouth_w(p, 0.024, 0.015)
                return (s * 0.0068 * mw, 0.0, 0.0) if mw > 1e-4 else (0.0, 0.0, 0.0)
            if key in ("mouthLowerDownLeft", "mouthLowerDownRight"):
                s = +1 if key.endswith("Left") else -1
                oval = math.cos(0.5 * math.pi * clamp01(abs(p[0]) / 0.0112)) ** 1.1
                w = lip_lower[i] * mouth_w(p, 0.018, 0.012) * side_mask(p[0], s, 0.004) * oval
                return (0.0, -0.0056 * w, 0.0018 * w) if w > 1e-4 else (0.0, 0.0, 0.0)
            if key in ("mouthPressLeft", "mouthPressRight"):
                s = +1 if key.endswith("Left") else -1
                w = mouth_w(p, 0.018, 0.010) * side_mask(p[0], s, 0.004)
                return (0.0, (y_lip(p[0]) - p[1]) * 0.55 * w, -0.0014 * w) if w > 1e-4 else (0.0, 0.0, 0.0)
            if key == "mouthPucker":
                mw = mouth_w(p, 0.022, 0.013)
                if mw < 1e-4: return (0.0, 0.0, 0.0)
                return (-p[0] * 0.42 * mw, (y_lip(p[0]) - p[1]) * 0.22 * mw, 0.0078 * mw * gauss(abs(p[0]), 0.011))
            if key == "mouthRollLower":
                w = lip_lower[i] * mouth_w(p, 0.016, 0.009)
                return (0.0, 0.0024 * w, -0.0022 * w) if w > 1e-4 else (0.0, 0.0, 0.0)
            if key == "mouthRollUpper":
                w = lip_upper[i] * mouth_w(p, 0.016, 0.009)
                return (0.0, -0.0024 * w, -0.0022 * w) if w > 1e-4 else (0.0, 0.0, 0.0)
            if key == "mouthShrugLower":
                w = lip_lower[i] * mouth_w(p, 0.019, 0.014)
                return (0.0, 0.0048 * w, 0.0026 * w) if w > 1e-4 else (0.0, 0.0, 0.0)
            if key == "mouthShrugUpper":
                w = lip_upper[i] * mouth_w(p, 0.018, 0.012)
                return (0.0, 0.0040 * w, 0.0022 * w) if w > 1e-4 else (0.0, 0.0, 0.0)
            if key in ("mouthSmileLeft", "mouthSmileRight"):
                s = +1 if key.endswith("Left") else -1
                w = gauss(v_dist(p, (s * corner_x, mouth_y, 0.0435)), 0.0135) * side_mask(p[0], s, 0.0045)
                if w < 1e-4: return (0.0, 0.0, 0.0)
                lat = 0.15 + 0.85 * smoothstep(0.004, 0.012, abs(p[0]))
                return (s * 0.0048 * w, 0.0062 * w, -0.0036 * w * lat)
            if key in ("mouthStretchLeft", "mouthStretchRight"):
                s = +1 if key.endswith("Left") else -1
                w = gauss(v_dist(p, (s * corner_x, mouth_y, 0.0435)), 0.013) * side_mask(p[0], s, 0.004)
                if w < 1e-4: return (0.0, 0.0, 0.0)
                lat = 0.20 + 0.80 * smoothstep(0.004, 0.012, abs(p[0]))
                return (s * 0.0064 * w, -0.0018 * w, -0.0026 * w * lat)
            if key in ("mouthUpperUpLeft", "mouthUpperUpRight"):
                s = +1 if key.endswith("Left") else -1
                oval = math.cos(0.5 * math.pi * clamp01(abs(p[0]) / 0.0112)) ** 1.1
                w = lip_upper[i] * mouth_w(p, 0.018, 0.012) * side_mask(p[0], s, 0.004) * oval
                return (0.0, 0.0052 * w, 0.0016 * w) if w > 1e-4 else (0.0, 0.0, 0.0)
            if key in ("noseSneerLeft", "noseSneerRight"):
                s = +1 if key.endswith("Left") else -1
                w = gauss(v_dist(p, (s * 0.009, 0.895, 0.048)), 0.010) * side_mask(p[0], s, 0.003)
                return (s * 0.0012 * w, 0.0046 * w, 0.0010 * w) if w > 1e-4 else (0.0, 0.0, 0.0)
            return (0.0, 0.0, 0.0)

        targets = prim.setdefault("targets", [])
        zero_nrm = append_accessor(doc, bin_buf, bytes(n_v * 12), 5126, "VEC3", n_v)
        for key in ARKIT_52:
            p_vecs = [delta_for(key, i, pts[i]) for i in range(n_v)]
            p_raw, p_mn, p_mx = pack_vec3_list(p_vecs)
            p_acc = append_accessor(doc, bin_buf, p_raw, 5126, "VEC3", n_v, min_v=p_mn, max_v=p_mx)
            targets.append({"POSITION": p_acc, "NORMAL": zero_nrm})

    body_mesh.setdefault("extras", {}).setdefault("targetNames", []).extend(ARKIT_52)
    body_mesh["weights"] = [0.0] * len(body_mesh["extras"]["targetNames"])
    doc["buffers"][0]["byteLength"] = len(bin_buf)

    with open(bin_path, "wb") as f:
        f.write(bin_buf)
    with open(gltf_path, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
    print(f"Synced Character.gltf cleanly (100% direct coverage, {len(body_mesh['weights'])} BodySurface targets, bin={len(bin_buf)/1048576:.1f} MB)")

    sync_main_scene_mouth_prims(
        root_dir,
        teeth_prim_idx=len(body_mesh["primitives"]) - 2,
        teeth_mat_idx=teeth_mat_idx,
        tongue_prim_idx=len(body_mesh["primitives"]) - 1,
        tongue_mat_idx=tongue_mat_idx,
    )


def sync_main_scene_mouth_prims(root_dir: str, teeth_prim_idx: int, teeth_mat_idx: int,
                                tongue_prim_idx: int, tongue_mat_idx: int):
    """Ensure Main.scene has SkinnedMeshRenderer GameObjects for the split Main Teeth and Tongue primitives."""
    import copy
    scene_path = os.path.join(root_dir, "ZEngine", "Assets", "Scenes", "Main.scene")
    if not os.path.exists(scene_path):
        return
    sc = json.load(open(scene_path, encoding="utf-8"))
    objs = sc.get("objects", [])
    tpl_idx = next((i for i, o in enumerate(objs) if o.get("name") == "BodySurface_22"), None)
    if tpl_idx is None:
        return
    tpl = objs[tpl_idx]
    tpl_smr = next(c for c in tpl["components"] if c["type"] == "SkinnedMeshRenderer")
    asset_guid = tpl_smr["props"]["mesh"].split("#")[0]

    max_id = max(o["id"] for o in objs)
    by_name = {o.get("name"): o for o in objs}
    inserted = 0
    for prim_idx, mat_idx in ((teeth_prim_idx, teeth_mat_idx), (tongue_prim_idx, tongue_mat_idx)):
        name = f"BodySurface_{prim_idx}"
        mesh_ref = f"{asset_guid}#m0.{prim_idx}"
        mat_ref = f"{asset_guid}#mat{mat_idx}"
        if name in by_name:
            smr = next(c for c in by_name[name]["components"] if c["type"] == "SkinnedMeshRenderer")
            smr["props"]["mesh"] = mesh_ref
            smr["props"]["material"] = mat_ref
        else:
            max_id += 1
            node = copy.deepcopy(tpl)
            node["id"] = max_id
            node["name"] = name
            smr = next(c for c in node["components"] if c["type"] == "SkinnedMeshRenderer")
            smr["props"]["mesh"] = mesh_ref
            smr["props"]["material"] = mat_ref
            inserted += 1
            objs.insert(tpl_idx + inserted, node)

    with open(scene_path, "w", encoding="utf-8") as f:
        json.dump(sc, f, indent=2, ensure_ascii=False)
    print(f"  Synced Main.scene mouth primitives (BodySurface_{teeth_prim_idx}=#mat{teeth_mat_idx}, BodySurface_{tongue_prim_idx}=#mat{tongue_mat_idx})")


def sync_anime_gltf(root_dir):
    gltf_path = os.path.join(root_dir, "ZEngine", "Assets", "Characters", "Anime", "Anime.gltf")
    bin_path = os.path.join(root_dir, "ZEngine", "Assets", "Characters", "Anime", "Anime.bin")
    if not os.path.exists(gltf_path):
        return
    bak_dir = os.path.join(root_dir, "Versions", "Face_Rig_Before")
    os.makedirs(bak_dir, exist_ok=True)
    bak_gltf = os.path.join(bak_dir, "Anime.gltf")
    bak_bin = os.path.join(bak_dir, "Anime.bin")
    if not os.path.exists(bak_gltf):
        shutil.copy2(gltf_path, bak_gltf)
        shutil.copy2(bin_path, bak_bin)

    doc = json.load(open(bak_gltf, encoding="utf-8"))
    bin_buf = bytearray(open(bak_bin, "rb").read())
    body_mesh = next(m for m in doc["meshes"] if m["name"] == "BodySurface")

    teeth_idx = next((i for i, m in enumerate(doc["materials"]) if m["name"] == "Зубы"), None)
    tongue_idx = next((i for i, m in enumerate(doc["materials"]) if m["name"] == "Язык"), None)
    create_mouth_materials(doc, bin_buf, root_dir, teeth_idx=teeth_idx, tongue_idx=tongue_idx)
    head_ji = find_head_joint_index(doc)
    anime_teeth_upper = set()
    anime_teeth_lower = set()
    anime_upper_seam = set()
    anime_lower_seam = set()
    def y_lip_anime_seam(x):
        return 0.8938 + 0.0005 * min(1.0, (abs(x) / 0.011) ** 2)
    for prim in body_mesh["primitives"]:
        mname = doc["materials"][prim["material"]]["name"]
        if mname == "Кожа":
            # Strip the 20 stray detached mouth-interior skin scraps sitting between the molars
            dropped_skin = remove_stray_mouth_islands(
                doc, bin_buf, prim,
                lambda p: abs(p[0]) < 0.016 and 0.888 < p[1] < 0.900 and 0.010 < p[2] < 0.035,
                max_pos_verts=45,
            )
            if dropped_skin:
                print(f"  Anime skin: removed {dropped_skin} stray floating mouth-interior triangles")
            anime_upper_seam, anime_lower_seam = split_mouth_seam_welded(
                doc, bin_buf, prim, y_lip_anime_seam, 0.0110, 0.020, 0.042, 0.890, 0.897, label="Anime prim 0"
            )
            paint_anime_lips_texture_and_uvs(doc, bin_buf, prim, root_dir)
        elif mname == "Зубы":
            anime_teeth_upper, anime_teeth_lower = split_anime_teeth_seam(doc, bin_buf, prim)
            pts_t, _ = read_accessor(doc, bin_buf, prim["attributes"]["POSITION"])
            # Apply anatomical overbite & lower gum root tuck so teeth stay cleanly behind Anime's thin lower lip & chin
            adj_t = []
            for i, (x, y, z) in enumerate(pts_t):
                if i in anime_teeth_upper:
                    adj_t.append((x * 0.90, y + 0.0005, z - 0.0020))
                else:
                    ny = 0.8910 - (0.8910 - y) * 0.70 if y < 0.8910 else y
                    root_tuck = 0.0014 * clamp01((0.8910 - y) / 0.005)
                    adj_t.append((x * 0.86, ny, z - 0.0036 - root_tuck))
            rewrite_primitive_positions(doc, bin_buf, prim, adj_t)
            uvs_t = compute_teeth_uvs(adj_t, [i in anime_teeth_upper for i in range(len(adj_t))])
            prim["attributes"]["TEXCOORD_0"] = append_accessor(
                doc, bin_buf, pack_vec2_list(uvs_t), 5126, "VEC2", len(uvs_t), target=34962
            )
            lock_primitive_to_head(doc, bin_buf, prim, head_ji)
        elif mname == "Язык":
            pts_g, _ = read_accessor(doc, bin_buf, prim["attributes"]["POSITION"])
            adj_g = []
            for x, y, z in pts_g:
                t_back = clamp01((0.028 - z) / 0.024)
                adj_g.append((x * 0.86, y - (0.0034 - 0.0010 * t_back), z - 0.0025))
            rewrite_primitive_positions(doc, bin_buf, prim, adj_g)
            uvs_g = compute_tongue_uvs(adj_g)
            prim["attributes"]["TEXCOORD_0"] = append_accessor(
                doc, bin_buf, pack_vec2_list(uvs_g), 5126, "VEC2", len(uvs_g), target=34962
            )
            lock_primitive_to_head(doc, bin_buf, prim, head_ji)

    eye_c_L = (0.0225, 0.9305, 0.0215)
    eye_c_R = (-0.0225, 0.9305, 0.0215)
    jaw_pivot = (0.0, 0.908, -0.006)
    mouth_y = 0.8938
    corner_x = 0.0115
    gaze_h = math.radians(13.0)
    gaze_v = math.radians(10.5)

    def y_lip_anime(x):
        return 0.8938 + 0.0005 * min(1.0, (abs(x) / 0.011) ** 2)

    def side_mask(x, s, b=0.0045):
        return smoothstep(-b, b, x * s)

    for pidx, prim in enumerate(body_mesh["primitives"]):
        mat_name = doc["materials"][prim["material"]]["name"]
        pts, _ = read_accessor(doc, bin_buf, prim["attributes"]["POSITION"])
        nrms, _ = read_accessor(doc, bin_buf, prim["attributes"]["NORMAL"])
        n_v = len(pts)

        if not any(p[1] > 0.845 for p in pts):
            zero_raw = bytes(n_v * 12)
            z_pos = append_accessor(doc, bin_buf, zero_raw, 5126, "VEC3", n_v, min_v=[0.0, 0.0, 0.0], max_v=[0.0, 0.0, 0.0])
            z_nrm = append_accessor(doc, bin_buf, zero_raw, 5126, "VEC3", n_v)
            targets = prim.setdefault("targets", [])
            for _ in ARKIT_52:
                targets.append({"POSITION": z_pos, "NORMAL": z_nrm})
            continue

        lip_lower = [0.0] * n_v
        lip_upper = [0.0] * n_v
        if mat_name == "Кожа":
            idx_t, _ = read_accessor(doc, bin_buf, prim["indices"])
            tris = [t[0] for t in idx_t]
            u_seeds = [i for i, p in enumerate(pts) if abs(p[0]) < 0.008 and p[2] > 0.039 and 0.8945 < p[1] < 0.900]
            l_seeds = [i for i, p in enumerate(pts) if abs(p[0]) < 0.008 and p[2] > 0.036 and 0.888 < p[1] < 0.8932]
            u_seeds.extend(anime_upper_seam)
            l_seeds.extend(anime_lower_seam)
            du = build_welded_bfs(pts, tris, u_seeds, 0.84, 28, split_a=anime_upper_seam, split_b=anime_lower_seam)
            dl = build_welded_bfs(pts, tris, l_seeds, 0.84, 28, split_a=anime_upper_seam, split_b=anime_lower_seam)
            for i, p in enumerate(pts):
                if p[1] < 0.845 or p[1] > 0.920:
                    continue
                ud, ld = du.get(i, 99), dl.get(i, 99)
                yl = y_lip_anime(p[0])
                geo_l = smoothstep(yl + 0.006, yl - 0.006, p[1])
                geo_u = smoothstep(yl - 0.006, yl + 0.006, p[1])
                # Smoothly blend topological lip separation into geometric height falloff so outer cheeks never form a step crease
                t_topo = smoothstep(14.0, 7.0, float(min(ud, ld))) * smoothstep(0.017, 0.011, abs(p[0])) * smoothstep(yl + 0.007, yl + 0.002, p[1])
                if t_topo > 1e-4:
                    topo_l = smoothstep(-2.0, 2.0, float(ud - ld))
                    topo_u = smoothstep(-2.0, 2.0, float(ld - ud))
                    lip_lower[i] = geo_l * (1.0 - t_topo) + topo_l * t_topo
                    lip_upper[i] = geo_u * (1.0 - t_topo) + topo_u * t_topo
                else:
                    lip_lower[i] = geo_l
                    lip_upper[i] = geo_u
        elif mat_name == "Зубы":
            for i in range(n_v):
                if i in anime_teeth_lower:
                    lip_lower[i] = 1.0
                else:
                    lip_upper[i] = 1.0

        is_skin = mat_name == "Кожа"
        is_iris = mat_name in ("Радужка", "Зрачок")
        is_sclera = mat_name == "Белки глаз"
        is_brow_lash = mat_name == "Ресницы и брови"
        is_teeth = mat_name == "Зубы"
        is_tongue = mat_name == "Язык"

        def jaw_w(i, p):
            if is_iris or is_sclera or is_brow_lash: return 0.0
            if is_tongue:
                t_fwd = clamp01((p[2] - 0.000) / (0.0290 - 0.000))
                return 0.72 + 0.14 * t_fwd
            if is_teeth: return lip_lower[i] * 0.84
            if not is_skin or p[1] < 0.850 or p[1] > 0.912 or p[2] < -0.015: return 0.0
            lw = lip_lower[i]
            fz = smoothstep(-0.012, 0.032, p[2])
            fx = 1.0 - 0.60 * smoothstep(0.012, 0.048, abs(p[0]))
            fy_neck = smoothstep(0.852, 0.872, p[1])
            bw = lw * fz * fx * fy_neck
            if p[2] > 0.022 and 0.882 < p[1] < 0.899:
                rim_band = smoothstep(0.882, 0.892, p[1]) * smoothstep(0.022, 0.013, abs(p[0]))
                oval = math.cos(0.5 * math.pi * clamp01(abs(p[0]) / 0.0112)) ** 1.1
                bw = bw * (1.0 - rim_band * (1.0 - max(oval, 0.22 * gauss(abs(p[0]) - 0.011, 0.0045))))
            return bw

        def mouth_w(p, rx=0.019, ry=0.012):
            if p[2] < 0.016: return 0.0
            fz = smoothstep(0.016, 0.036, p[2])
            return fz * gauss(math.sqrt((abs(p[0]) / rx) ** 2 + ((p[1] - mouth_y) / ry) ** 2), 0.65)

        def upper_lid_w(i, p, s):
            sx = p[0] * s
            if sx < 0.004 or sx > 0.049 or p[2] < 0.018 or p[1] < 0.922 or p[1] > 0.946: return 0.0
            if is_brow_lash:
                if p[1] > 0.9415 or p[1] < 0.9265: return 0.0
                u = clamp01((sx - 0.009) / (0.046 - 0.009))
                return 0.35 + 0.65 * (math.sin(math.pi * clamp01(u * 0.84 + 0.08)) ** 0.65)
            if not is_skin: return 0.0
            u = clamp01((sx - 0.009) / (0.041 - 0.009))
            return (math.sin(math.pi * u) ** 0.75) * gauss(p[1] - 0.937, 0.0055) * smoothstep(0.928, 0.933, p[1]) * smoothstep(0.946, 0.940, p[1]) * smoothstep(0.020, 0.032, p[2])

        def lower_lid_w(i, p, s):
            sx = p[0] * s
            if sx < 0.005 or sx > 0.045 or p[2] < 0.020 or p[1] < 0.908 or p[1] > 0.929: return 0.0
            if is_brow_lash:
                if p[1] >= 0.9265: return 0.0
                u = clamp01((sx - 0.010) / (0.040 - 0.010))
                return 0.45 + 0.55 * (math.sin(math.pi * u) ** 0.8)
            if not is_skin: return 0.0
            u = clamp01((sx - 0.010) / (0.039 - 0.010))
            return (math.sin(math.pi * u) ** 0.8) * gauss(p[1] - 0.921, 0.0055) * smoothstep(0.928, 0.924, p[1]) * smoothstep(0.020, 0.032, p[2])

        def brow_w(i, p, s, mode="full"):
            sx = p[0] * s
            if p[2] < 0.020 or p[1] < 0.936 or p[1] > 0.970: return 0.0
            if is_brow_lash:
                if p[1] <= 0.9415 or sx < 0.004: return 0.0
                t = clamp01((sx - 0.010) / (0.039 - 0.010))
                if mode == "inner": return (1.0 - t) ** 1.3
                if mode == "outer": return t ** 1.25
                return 0.78 + 0.22 * (1.0 - abs(2.0 * t - 1.0))
            if not is_skin or sx < -0.004 or sx > 0.048: return 0.0
            if mode == "inner": fx = gauss(sx - 0.012, 0.010) * smoothstep(-0.004, 0.005, sx)
            elif mode == "outer": fx = gauss(sx - 0.034, 0.011) * smoothstep(0.015, 0.025, sx)
            else: fx = gauss(sx - 0.023, 0.015) * smoothstep(0.002, 0.011, sx)
            return 0.80 * fx * gauss(p[1] - 0.948, 0.0085) * smoothstep(0.938, 0.943, p[1]) * smoothstep(0.020, 0.032, p[2])

        def delta_for(key, i, p):
            if p[1] < 0.845: return (0.0, 0.0, 0.0)
            if key in ("browDownLeft", "browDownRight"):
                s = +1 if key.endswith("Left") else -1
                w = brow_w(i, p, s, "full")
                if w < 1e-4: return (0.0, 0.0, 0.0)
                inner = 1.0 - clamp01((p[0] * s - 0.010) / 0.028)
                return (-s * 0.0018 * w * inner, -0.0048 * w * (0.7 + 0.45 * inner), 0.0008 * w * inner)
            if key == "browInnerUp":
                w = max(brow_w(i, p, +1, "inner"), brow_w(i, p, -1, "inner"))
                if is_skin and p[2] > 0.028:
                    w = max(w, 0.7 * gauss(abs(p[0]), 0.009) * gauss(p[1] - 0.947, 0.008) * smoothstep(0.937, 0.943, p[1]))
                return (0.0, 0.0054 * w, 0.0006 * w) if w > 1e-4 else (0.0, 0.0, 0.0)
            if key in ("browOuterUpLeft", "browOuterUpRight"):
                s = +1 if key.endswith("Left") else -1
                w = brow_w(i, p, s, "outer")
                return (s * 0.0008 * w, 0.0058 * w, 0.0004 * w) if w > 1e-4 else (0.0, 0.0, 0.0)
            if key == "cheekPuff":
                if not is_skin or p[2] < 0.012 or p[1] < 0.880 or p[1] > 0.922 or abs(p[0]) < 0.008: return (0.0, 0.0, 0.0)
                w = gauss(abs(p[0]) - 0.023, 0.010) * smoothstep(0.010, 0.016, abs(p[0])) * gauss(p[1] - 0.900, 0.009) * smoothstep(0.014, 0.030, p[2])
                if w < 1e-4: return (0.0, 0.0, 0.0)
                sx = 1.0 if p[0] >= 0 else -1.0
                n = nrms[i]
                ox, oy, oz = v_norm(sx * 0.55 + n[0] * 0.45, 0.05, 0.60 + n[2] * 0.40)
                s = 0.0054 * w
                return (ox * s, oy * s, oz * s)
            if key in ("cheekSquintLeft", "cheekSquintRight"):
                if not is_skin: return (0.0, 0.0, 0.0)
                s = +1 if key.endswith("Left") else -1
                sx = p[0] * s
                if sx < 0.006 or p[2] < 0.014 or p[1] < 0.892 or p[1] > 0.930: return (0.0, 0.0, 0.0)
                w = gauss(sx - 0.024, 0.012) * smoothstep(0.008, 0.015, sx) * gauss(p[1] - 0.912, 0.009) * smoothstep(0.016, 0.032, p[2])
                return (s * 0.0010 * w, 0.0044 * w, 0.0020 * w) if w > 1e-4 else (0.0, 0.0, 0.0)
            if key in ("eyeBlinkLeft", "eyeBlinkRight"):
                s = +1 if key.endswith("Left") else -1
                wu, wl = upper_lid_w(i, p, s), lower_lid_w(i, p, s)
                if wu < 1e-4 and wl < 1e-4: return (0.0, 0.0, 0.0)
                u = clamp01((p[0] * s - 0.010) / (0.040 - 0.010))
                if wu >= wl:
                    y_close = 0.9235 + 0.004 * ((2.0 * u - 1.0) ** 2)
                    y_u = 0.929 + 0.009 * math.sin(math.pi * u)
                    return (0.0, -max(0.002, y_u - y_close) * wu, 0.0036 * wu * (math.sin(math.pi * u) ** 0.7))
                return (0.0, 0.0030 * wl, 0.0008 * wl)
            if key.startswith("eyeLook"):
                s = +1 if key.endswith("Left") else -1
                if is_iris and ((p[0] > 0) == (s > 0)):
                    c = eye_c_L if s > 0 else eye_c_R
                    if "Down" in key: return rot_x(p, c, +gaze_v)
                    if "Up" in key:   return rot_x(p, c, -gaze_v)
                    if "In" in key:   return rot_y(p, c, -gaze_h if s > 0 else +gaze_h)
                    return rot_y(p, c, +gaze_h if s > 0 else -gaze_h)
                if "Down" in key:
                    wu = upper_lid_w(i, p, s)
                    return (0.0, -0.0028 * wu, 0.0005 * wu) if wu > 1e-4 else (0.0, 0.0, 0.0)
                if "Up" in key:
                    wu = upper_lid_w(i, p, s)
                    return (0.0, 0.0016 * wu, -0.0003 * wu) if wu > 1e-4 else (0.0, 0.0, 0.0)
                return (0.0, 0.0, 0.0)
            if key in ("eyeSquintLeft", "eyeSquintRight"):
                s = +1 if key.endswith("Left") else -1
                wl, wu = lower_lid_w(i, p, s), upper_lid_w(i, p, s)
                if wl > 1e-4 and wl >= wu: return (0.0, 0.0046 * wl, 0.0012 * wl)
                if wu > 1e-4: return (0.0, -0.0024 * wu, 0.0006 * wu)
                return (0.0, 0.0, 0.0)
            if key in ("eyeWideLeft", "eyeWideRight"):
                s = +1 if key.endswith("Left") else -1
                wu, wl = upper_lid_w(i, p, s), lower_lid_w(i, p, s)
                if wu > 1e-4 and wu >= wl: return (0.0, 0.0040 * wu, -0.0006 * wu)
                if wl > 1e-4: return (0.0, -0.0014 * wl, -0.0003 * wl)
                return (0.0, 0.0, 0.0)
            if key == "jawOpen":
                w = jaw_w(i, p)
                if w <= 1e-4:
                    return (0.0, 0.0, 0.0)
                dx, dy, dz = rot_x(p, jaw_pivot, 0.28 * w)
                if is_teeth and lip_lower[i] > 0.5:
                    # Keep lower teeth tucked cleanly behind the lower lip/chin
                    dz -= 0.0012
                elif is_tongue:
                    # Rest tongue low on the mouth floor right behind the lower teeth
                    t_fwd = clamp01((p[2] - 0.000) / (0.0290 - 0.000))
                    dy -= 0.0020 * (0.55 + 0.45 * t_fwd)
                    dz -= 0.0012 * t_fwd
                return (dx, dy, dz)
            if key == "jawForward":
                w = jaw_w(i, p)
                if w <= 1e-4: return (0.0, 0.0, 0.0)
                if is_teeth or is_tongue: return (0.0, 0.0, 0.0030 * w)
                return (0.0, 0.0, 0.0052 * w)
            if key in ("jawLeft", "jawRight"):
                s = +1 if key.endswith("Left") else -1
                w = jaw_w(i, p)
                if w <= 1e-4: return (0.0, 0.0, 0.0)
                if is_teeth or is_tongue: return (s * 0.0038 * w, -0.0003 * w, 0.0)
                return (s * 0.0062 * w, -0.0005 * w, 0.0)
            if key == "tongueOut":
                if not is_tongue: return (0.0, 0.0, 0.0)
                t_f = clamp01((p[2] - 0.000) / (0.0289 - 0.000))
                # Flatten the resting tongue into a thin (~3.4mm) blade that glides cleanly through Anime's
                # open lip slot above the lower teeth & lower lip, curling softly down only past the lip edge.
                y_mid_t = 0.8908 - 0.0012 * t_f
                dy_flat = (y_mid_t - p[1]) * (0.68 * (t_f ** 0.65))
                tip_drop = max(0.0, (t_f - 0.62) / 0.38) ** 2.0
                dy_arch = 0.0074 * (t_f ** 0.72) - 0.0028 * tip_drop
                return (-p[0] * 0.28 * t_f, dy_flat + dy_arch, 0.0215 * (0.18 + 0.82 * t_f))
            if (is_teeth and lip_lower[i] > 0.5) or is_tongue:
                if key in ("mouthSmileLeft", "mouthSmileRight"):
                    s = +1 if key.endswith("Left") else -1
                    sm = side_mask(p[0], s, 0.008)
                    return (0.0, 0.0003 * sm, -0.0016 * sm)
                if key in ("mouthDimpleLeft", "mouthDimpleRight", "mouthStretchLeft", "mouthStretchRight"):
                    s = +1 if key.endswith("Left") else -1
                    sm = side_mask(p[0], s, 0.008)
                    return (0.0, 0.0, -0.0014 * sm)
                if key in ("mouthPressLeft", "mouthPressRight"):
                    s = +1 if key.endswith("Left") else -1
                    sm = side_mask(p[0], s, 0.008)
                    return (0.0, 0.0, -0.0014 * sm)
                if key == "mouthRollLower":
                    return (0.0, -0.0005, -0.0020)
                if key in ("mouthLeft", "mouthRight"):
                    s = +1 if key.endswith("Left") else -1
                    return (s * 0.0022, 0.0, 0.0)
                return (0.0, 0.0, 0.0)
            if not is_skin:
                return (0.0, 0.0, 0.0)
            if key == "mouthClose":
                mw = mouth_w(p, 0.018, 0.011)
                return (0.0, (0.0095 * lip_lower[i] - 0.0014 * lip_upper[i]) * mw, 0.0012 * lip_lower[i] * mw) if mw > 1e-4 else (0.0, 0.0, 0.0)
            if key in ("mouthSmileLeft", "mouthSmileRight"):
                s = +1 if key.endswith("Left") else -1
                w = gauss(v_dist(p, (s * corner_x, mouth_y, 0.036)), 0.013) * side_mask(p[0], s, 0.004)
                if w < 1e-4: return (0.0, 0.0, 0.0)
                lat = 0.15 + 0.85 * smoothstep(0.0035, 0.011, abs(p[0]))
                return (s * 0.0046 * w, 0.0058 * w, -0.0032 * w * lat)
            if key in ("mouthFrownLeft", "mouthFrownRight"):
                s = +1 if key.endswith("Left") else -1
                w = gauss(v_dist(p, (s * corner_x, mouth_y, 0.036)), 0.011) * side_mask(p[0], s, 0.004)
                return (-s * 0.0010 * w, -0.0054 * w, -0.0012 * w) if w > 1e-4 else (0.0, 0.0, 0.0)
            if key in ("mouthDimpleLeft", "mouthDimpleRight"):
                s = +1 if key.endswith("Left") else -1
                w = gauss(v_dist(p, (s * corner_x, mouth_y, 0.036)), 0.0105) * side_mask(p[0], s, 0.004)
                if w < 1e-4: return (0.0, 0.0, 0.0)
                lat = 0.20 + 0.80 * smoothstep(0.0035, 0.011, abs(p[0]))
                return (s * 0.0020 * w, 0.0005 * w, -0.0034 * w * lat)
            if key in ("mouthStretchLeft", "mouthStretchRight"):
                s = +1 if key.endswith("Left") else -1
                w = gauss(v_dist(p, (s * corner_x, mouth_y, 0.036)), 0.0125) * side_mask(p[0], s, 0.004)
                if w < 1e-4: return (0.0, 0.0, 0.0)
                lat = 0.20 + 0.80 * smoothstep(0.0035, 0.011, abs(p[0]))
                return (s * 0.0060 * w, -0.0016 * w, -0.0022 * w * lat)
            if key in ("mouthPressLeft", "mouthPressRight"):
                s = +1 if key.endswith("Left") else -1
                w = mouth_w(p, 0.017, 0.0095) * side_mask(p[0], s, 0.004)
                return (0.0, (y_lip_anime(p[0]) - p[1]) * 0.55 * w, -0.0012 * w) if w > 1e-4 else (0.0, 0.0, 0.0)
            if key == "mouthFunnel":
                mw = mouth_w(p, 0.017, 0.012)
                if mw < 1e-4: return (0.0, 0.0, 0.0)
                oval = math.cos(0.5 * math.pi * clamp01(abs(p[0]) / 0.0112)) ** 1.15
                return (-p[0] * 0.30 * mw, (0.0020 * lip_upper[i] - 0.0022 * lip_lower[i]) * mw * oval, 0.0060 * mw)
            if key == "mouthPucker":
                mw = mouth_w(p, 0.020, 0.012)
                if mw < 1e-4: return (0.0, 0.0, 0.0)
                return (-p[0] * 0.40 * mw, (y_lip_anime(p[0]) - p[1]) * 0.22 * mw, 0.0070 * mw * gauss(abs(p[0]), 0.010))
            if key in ("mouthLeft", "mouthRight"):
                s = +1 if key.endswith("Left") else -1
                mw = mouth_w(p, 0.022, 0.014)
                return (s * 0.0062 * mw, 0.0, 0.0) if mw > 1e-4 else (0.0, 0.0, 0.0)
            if key in ("mouthLowerDownLeft", "mouthLowerDownRight"):
                s = +1 if key.endswith("Left") else -1
                oval = math.cos(0.5 * math.pi * clamp01(abs(p[0]) / 0.0112)) ** 1.1
                w = lip_lower[i] * mouth_w(p, 0.017, 0.011) * side_mask(p[0], s, 0.004) * oval
                return (0.0, -0.0052 * w, 0.0016 * w) if w > 1e-4 else (0.0, 0.0, 0.0)
            if key in ("mouthUpperUpLeft", "mouthUpperUpRight"):
                s = +1 if key.endswith("Left") else -1
                oval = math.cos(0.5 * math.pi * clamp01(abs(p[0]) / 0.0112)) ** 1.1
                w = lip_upper[i] * mouth_w(p, 0.017, 0.011) * side_mask(p[0], s, 0.004) * oval
                return (0.0, 0.0048 * w, 0.0014 * w) if w > 1e-4 else (0.0, 0.0, 0.0)
            if key == "mouthRollLower":
                w = lip_lower[i] * mouth_w(p, 0.015, 0.0085)
                return (0.0, 0.0022 * w, -0.0020 * w) if w > 1e-4 else (0.0, 0.0, 0.0)
            if key == "mouthRollUpper":
                w = lip_upper[i] * mouth_w(p, 0.015, 0.0085)
                return (0.0, -0.0022 * w, -0.0020 * w) if w > 1e-4 else (0.0, 0.0, 0.0)
            if key == "mouthShrugLower":
                w = lip_lower[i] * mouth_w(p, 0.018, 0.013)
                return (0.0, 0.0044 * w, 0.0024 * w) if w > 1e-4 else (0.0, 0.0, 0.0)
            if key == "mouthShrugUpper":
                w = lip_upper[i] * mouth_w(p, 0.017, 0.011)
                return (0.0, 0.0036 * w, 0.0020 * w) if w > 1e-4 else (0.0, 0.0, 0.0)
            if key in ("noseSneerLeft", "noseSneerRight"):
                s = +1 if key.endswith("Left") else -1
                w = gauss(v_dist(p, (s * 0.008, 0.909, 0.041)), 0.0095) * side_mask(p[0], s, 0.003)
                return (s * 0.0010 * w, 0.0042 * w, 0.0008 * w) if w > 1e-4 else (0.0, 0.0, 0.0)
            return (0.0, 0.0, 0.0)

        targets = prim.setdefault("targets", [])
        zero_nrm = append_accessor(doc, bin_buf, bytes(n_v * 12), 5126, "VEC3", n_v)
        for key in ARKIT_52:
            p_vecs = [delta_for(key, i, pts[i]) for i in range(n_v)]
            p_raw, p_mn, p_mx = pack_vec3_list(p_vecs)
            p_acc = append_accessor(doc, bin_buf, p_raw, 5126, "VEC3", n_v, min_v=p_mn, max_v=p_mx)
            targets.append({"POSITION": p_acc, "NORMAL": zero_nrm})

    body_mesh.setdefault("extras", {})["targetNames"] = list(ARKIT_52)
    body_mesh["weights"] = [0.0] * len(ARKIT_52)
    doc["buffers"][0]["byteLength"] = len(bin_buf)

    with open(bin_path, "wb") as f:
        f.write(bin_buf)
    with open(gltf_path, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
    print(f"Synced Anime.gltf cleanly ({len(ARKIT_52)} targets across {len(body_mesh['primitives'])} prims, bin={len(bin_buf)/1048576:.1f} MB)")


def main():
    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sync_character_gltf(root_dir)
    sync_anime_gltf(root_dir)


if __name__ == "__main__":
    main()
