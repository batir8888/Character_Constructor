"""Procedural builder (v4) for the ZZZ-style high-ponytail anime hairstyle
using Blender Curves with Bevel Profiles, fitted onto Character_Constructor_model.blend.

Usage:
    blender --background Character_Constructor_model.blend --python Scripts/build_zzz_hair.py
"""
import math
import os
import sys

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

SKILL_SCRIPTS = os.path.expanduser(r"~\.gemini\config\skills\blender-mesh-modeling\scripts")
if SKILL_SCRIPTS not in sys.path:
    sys.path.insert(0, SKILL_SCRIPTS)

import meshkit as mk
import viewkit
import _img


PROJECT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
OUT_BLEND = os.path.join(PROJECT_DIR, "ZZZ_Ponytail_Hair.blend")
OUT_PREVIEW = os.path.join(PROJECT_DIR, "Previews", "ZZZ_Ponytail_Hair_Sheet.png")
TMP_DIR = r"C:\Temp\bmm\zzz_hair"
REF_IMAGE = r"C:\Users\arvin\.gemini\antigravity\brain\6baa8e5c-dcf6-4102-802c-deb395bfdcdd\.user_uploaded\media_1796228422974_aca61df5.jpg"

HEAD_CENTER = Vector((0.0, 0.008, 0.935))
TIE_CENTER = Vector((0.012, 0.068, 0.986))
TIE_AXIS = Vector((0.08, 0.85, 0.52)).normalized()


def ensure_collection(name, parent=None):
    col = bpy.data.collections.get(name)
    if col is None:
        col = bpy.data.collections.new(name)
        target = parent if parent is not None else bpy.context.scene.collection
        target.children.link(col)
    return col


def move_to_collection(obj, col):
    for c in list(obj.users_collection):
        c.objects.unlink(obj)
    col.objects.link(obj)


def make_material(name, base_color, roughness=0.45, metallic=0.0, specular=0.35):
    mat = bpy.data.materials.get(name)
    if mat is None:
        mat = bpy.data.materials.new(name)
    mat.diffuse_color = base_color
    mat.roughness = roughness
    mat.metallic = metallic
    if mat.node_tree:
        bsdf = mat.node_tree.nodes.get("Principled BSDF")
        if bsdf:
            bsdf.inputs["Base Color"].default_value = base_color
            bsdf.inputs["Roughness"].default_value = roughness
            bsdf.inputs["Metallic"].default_value = metallic
            if "Specular IOR Level" in bsdf.inputs:
                bsdf.inputs["Specular IOR Level"].default_value = specular
    return mat


def create_profile_curve(name, pts_2d, col, location):
    """Create a 2D closed POLY bevel profile curve in XY (Y+ = outer ridge)."""
    cu = bpy.data.curves.new(name, type="CURVE")
    cu.dimensions = "2D"
    cu.resolution_u = 1
    sp = cu.splines.new("POLY")
    sp.use_cyclic_u = True
    sp.points.add(len(pts_2d) - 1)
    for i, (x, y) in enumerate(pts_2d):
        sp.points[i].co = (x, y, 0.0, 1.0)
    obj = bpy.data.objects.new(name, cu)
    obj.location = location
    obj.hide_render = True
    col.objects.link(obj)
    return obj


def build_profiles(col):
    """Four sleek flat-arched ZZZ ribbon profiles (~7:1 width:thickness, crisp +Y ridge)."""
    main_pts = [
        (0.0000, 0.0034),
        (0.0076, 0.0020),
        (0.0150, 0.0003),
        (0.0084, -0.0011),
        (0.0000, -0.0009),
        (-0.0084, -0.0011),
        (-0.0150, 0.0003),
        (-0.0076, 0.0020),
    ]
    chunk_pts = [
        (0.0000, 0.0044),
        (0.0108, 0.0026),
        (0.0210, 0.0004),
        (0.0118, -0.0015),
        (0.0000, -0.0012),
        (-0.0118, -0.0015),
        (-0.0210, 0.0004),
        (-0.0108, 0.0026),
    ]
    inner_pts = [
        (0.0000, 0.0028),
        (0.0064, 0.0016),
        (0.0125, 0.0002),
        (0.0070, -0.0010),
        (0.0000, -0.0008),
        (-0.0070, -0.0010),
        (-0.0125, 0.0002),
        (-0.0064, 0.0016),
    ]
    wisp_pts = [
        (0.0000, 0.0022),
        (0.0072, 0.0003),
        (0.0040, -0.0008),
        (0.0000, -0.0006),
        (-0.0040, -0.0008),
        (-0.0072, 0.0003),
    ]
    return {
        "main": create_profile_curve("Profile_Main_Ridge", main_pts, col, (0.28, 0.0, 0.94)),
        "chunk": create_profile_curve("Profile_Chunk_Volume", chunk_pts, col, (0.34, 0.0, 0.94)),
        "inner": create_profile_curve("Profile_Inner_Ribbon", inner_pts, col, (0.40, 0.0, 0.94)),
        "wisp": create_profile_curve("Profile_Wisp_Blade", wisp_pts, col, (0.45, 0.0, 0.94)),
    }


def build_body_bvh(body_obj):
    dg = bpy.context.evaluated_depsgraph_get()
    return BVHTree.FromObject(body_obj, dg)


def push_outside_body(pt, bvh, min_clearance=0.0028, bias_dir=None):
    """Ensure point stays at least min_clearance outside body mesh."""
    p = Vector(pt)
    loc, norm, _, dist = bvh.find_nearest(p)
    if loc is None:
        return p
    delta = p - loc
    inside = delta.dot(norm) < 0.0
    if inside:
        out_dir = norm.normalized()
        if bias_dir is not None and bias_dir.dot(out_dir) > 0.2:
            out_dir = bias_dir.normalized()
        return loc + out_dir * min_clearance
    if dist < min_clearance:
        out_dir = delta.normalized() if delta.length > 1e-6 else norm.normalized()
        return loc + out_dir * min_clearance
    return p


def _measure_ring_crest(curve_obj, n_prof_pts):
    """Evaluate curve without fill caps and return ring centers, crest dirs, and tangents."""
    cu = curve_obj.data
    saved_caps = cu.use_fill_caps
    cu.use_fill_caps = False
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    me = bpy.data.meshes.new_from_object(curve_obj.evaluated_get(dg), depsgraph=dg)
    cu.use_fill_caps = saved_caps

    verts = [v.co.copy() for v in me.vertices]
    bpy.data.meshes.remove(me)
    if len(verts) < n_prof_pts * 2:
        return []
    n_rings = len(verts) // n_prof_pts
    rings = []
    for k in range(n_rings):
        ring_v = verts[k * n_prof_pts:(k + 1) * n_prof_pts]
        center = sum(ring_v, Vector()) / n_prof_pts
        best_pair = (0, 0, -1.0)
        for a in range(n_prof_pts):
            for b in range(a + 1, n_prof_pts):
                d2 = (ring_v[a] - ring_v[b]).length_squared
                if d2 > best_pair[2]:
                    best_pair = (a, b, d2)
        wa, wb = ring_v[best_pair[0]], ring_v[best_pair[1]]
        wing_mid = (wa + wb) * 0.5
        wing_axis = (wb - wa).normalized() if (wb - wa).length > 1e-9 else Vector((1, 0, 0))
        crest_v = max(
            ring_v,
            key=lambda v: ((v - wing_mid) - wing_axis * (v - wing_mid).dot(wing_axis)).length,
        )
        crest_dir = crest_v - wing_mid
        crest_dir -= wing_axis * crest_dir.dot(wing_axis)
        crest_dir = crest_dir.normalized() if crest_dir.length > 1e-9 else Vector((0, 0, 1))
        rings.append([center, crest_dir, None])

    for k in range(n_rings):
        if k == 0:
            t = rings[1][0] - rings[0][0]
        elif k == n_rings - 1:
            t = rings[-1][0] - rings[-2][0]
        else:
            t = rings[k + 1][0] - rings[k - 1][0]
        rings[k][2] = t.normalized() if t.length > 1e-9 else Vector((0, 0, -1))
    return rings


def orient_curve_ribbon(curve_obj, outward_fn, n_prof_pts):
    """Deterministically set per-point tilt so the profile's +Y ridge faces outward_fn(p, tangent)."""
    sp = curve_obj.data.splines[0]
    pts = sp.points
    tilt_sign = 1.0
    for _pass in range(3):
        rings = _measure_ring_crest(curve_obj, n_prof_pts)
        if not rings:
            return
        if _pass == 0:
            mid_idx = len(pts) // 2
            p_mid = Vector(pts[mid_idx].co[:3])
            rk_mid = min(rings, key=lambda r: (r[0] - p_mid).length_squared)
            c0, cr0, t0 = rk_mid
            old_tilt = pts[mid_idx].tilt
            pts[mid_idx].tilt = old_tilt + 0.35
            rings_probe = _measure_ring_crest(curve_obj, n_prof_pts)
            rk_p = min(rings_probe, key=lambda r: (r[0] - c0).length_squared)
            cr1 = rk_p[1]
            tilt_sign = 1.0 if t0.dot(cr0.cross(cr1)) >= 0.0 else -1.0
            pts[mid_idx].tilt = old_tilt
            rings = _measure_ring_crest(curve_obj, n_prof_pts)

        deltas = []
        for pt in pts:
            p = Vector(pt.co[:3])
            _, cur_out, tang = min(rings, key=lambda r: (r[0] - p).length_squared)
            cur_proj = cur_out - tang * cur_out.dot(tang)
            if cur_proj.length < 1e-8:
                deltas.append(0.0)
                continue
            cur_proj.normalize()
            want = Vector(outward_fn(p, tang))
            want_proj = want - tang * want.dot(tang)
            if want_proj.length < 1e-8:
                deltas.append(0.0)
                continue
            want_proj.normalize()
            ang = math.atan2(tang.dot(cur_proj.cross(want_proj)), cur_proj.dot(want_proj))
            deltas.append(tilt_sign * ang)

        for i in range(1, len(deltas)):
            while deltas[i] - deltas[i - 1] > math.pi:
                deltas[i] -= 2.0 * math.pi
            while deltas[i] - deltas[i - 1] < -math.pi:
                deltas[i] += 2.0 * math.pi

        max_err = max(abs(d) for d in deltas)
        for pt, d in zip(pts, deltas):
            pt.tilt += d
        if max_err < math.radians(1.5):
            break


def add_strand(
    name,
    points,
    radii,
    profile_obj,
    material,
    collection,
    outward_fn,
    resolution_u=12,
    bvh=None,
    min_clearance=0.0,
    clearance_mask=None,
):
    """Create a NURBS hair strand curve with bevel profile, skull clearance, and oriented ribbon tilt."""
    pts_clean = []
    for i, p in enumerate(points):
        v = Vector(p)
        if bvh is not None and min_clearance > 0.0:
            if clearance_mask is None or clearance_mask[i]:
                v = push_outside_body(v, bvh, min_clearance=min_clearance)
        pts_clean.append(v)

    cu = bpy.data.curves.new(name, type="CURVE")
    cu.dimensions = "3D"
    cu.resolution_u = resolution_u
    cu.twist_mode = "MINIMUM"
    cu.bevel_mode = "OBJECT"
    cu.bevel_object = profile_obj
    cu.use_fill_caps = True

    sp = cu.splines.new("NURBS")
    sp.points.add(len(pts_clean) - 1)
    sp.order_u = min(4, len(pts_clean))
    sp.use_endpoint_u = True
    for i, (co, rad) in enumerate(zip(pts_clean, radii)):
        sp.points[i].co = (co.x, co.y, co.z, 1.0)
        sp.points[i].radius = rad

    obj = bpy.data.objects.new(name, cu)
    obj.data.materials.append(material)
    collection.objects.link(obj)

    n_prof_pts = len(profile_obj.data.splines[0].points)
    orient_curve_ribbon(obj, outward_fn, n_prof_pts)
    return obj


# ------------------------------------------------------------------ Outward direction helpers

def out_front_bangs(p, _t):
    c = Vector((0.0, 0.010, 0.934))
    v = p - c
    v.z *= 0.30
    if v.y > -0.012:
        v.y = -0.022
    return v.normalized()


def out_side_strand(side_sign):
    def _fn(p, _t):
        return Vector((side_sign * 0.85, -0.50, 0.08)).normalized()
    return _fn


def out_side_back_sweep(side_sign):
    def _fn(p, _t):
        c = Vector((0.0, 0.012, 0.936))
        v = p - c
        v.x += side_sign * 0.012
        return v.normalized()
    return _fn


def out_ponytail_outer(p, _t):
    # S-curve spine: arches back to ~0.132 at z=0.98, curves gently in to ~0.116 at z=0.86, fans out at bottom
    if p.z >= 0.975:
        spine_y = 0.098
    elif p.z >= 0.860:
        t = (p.z - 0.860) / (0.975 - 0.860)
        spine_y = 0.115 + 0.015 * math.sin(t * math.pi)
    else:
        spine_y = 0.115
    spine = Vector((0.008, spine_y, min(p.z, 0.994)))
    v = p - spine
    if v.length < 1e-4:
        return Vector((0.0, 1.0, 0.2)).normalized()
    return v.normalized()


def out_ponytail_inner(p, _t):
    return Vector((p.x * 6.0, 0.88, -0.10)).normalized()


def out_ahoge(p, _t):
    return Vector((0.0, -0.85, 0.52)).normalized()


# ------------------------------------------------------------------ Scalp Cap (meshkit)

def build_scalp_cap(body_bvh, mat_dark, col):
    """Build a smooth hair-volume dome (cuts=4) tucked strictly below outer strands."""
    cap = mk.new_object("ZZZ_Hair_ScalpCap", "quadsphere", location=(0.0, 0.010, 0.944), radius=0.056, cuts=4)
    move_to_collection(cap, col)
    cap.data.materials.append(mat_dark)

    def _smoothstep(edge0, edge1, x):
        t = max(0.0, min(1.0, (x - edge0) / (edge1 - edge0)))
        return t * t * (3.0 - 2.0 * t)

    with mk.edit(cap) as m:
        for v in m.verts():
            co = v.co.copy()
            loc, norm, _, _ = body_bvh.find_nearest(co)
            if loc is not None:
                # Keep scalp cap strictly underneath outer hair strands (+0.0010 on crown/back/upper forehead,
                # tucked -0.0040 inside lower face/ears/neck) so it never pokes through flat ribbons.
                w_front = _smoothstep(-0.022, 0.010, loc.y)
                w_z_face = _smoothstep(0.946, 0.960, loc.z)
                w_forehead = max(w_front, w_z_face)
                w_nape = _smoothstep(0.898, 0.924, loc.z)
                w_ear = 1.0 - (1.0 - _smoothstep(0.934, 0.954, loc.z)) * _smoothstep(0.036, 0.052, abs(loc.x)) * (1.0 - _smoothstep(0.026, 0.048, loc.y))
                w = min(w_forehead, w_nape, w_ear)
                offset = -0.0040 * (1.0 - w) + 0.0010 * w
                co = loc + norm.normalized() * offset
            v.co = co
        m.recalc_normals()
    mk.shade(cap, smooth=True)
    return cap


# ------------------------------------------------------------------ Accessories (meshkit)

def _place_transformed(obj, matrix):
    with mk.edit(obj) as m:
        for v in m.verts():
            v.co = matrix @ v.co
        m.recalc_normals()


def _make_right_handed_frame(anchor, normal, up_ref=(0.0, 0.0, 1.0)):
    n = Vector(normal).normalized()
    tang_x = Vector(up_ref).cross(n).normalized()
    tang_y = n.cross(tang_x).normalized()
    if Matrix((tang_x, tang_y, n)).determinant() < 0.0:
        tang_x = -tang_x
    frame = Matrix((tang_x, tang_y, n)).transposed().to_4x4()
    frame.translation = Vector(anchor)
    return frame


def build_x_clip(mat_silver, col):
    """X-shaped metallic hair clip seated flush on top of the left-front bang ribbons (+X)."""
    # Offset outward by ~2.5mm along normal so it sits cleanly on Bangs_UpperLayerL_10 without sinking
    frame = _make_right_handed_frame((0.0422, -0.0468, 0.9574), (0.55, -0.78, 0.30))

    bars = []
    for idx, angle_deg in enumerate((42.0, -42.0)):
        b = mk.new_object(f"_xbar_{idx}", "cube", size=(0.0185, 0.0026, 0.0022))
        with mk.edit(b) as m:
            m.bevel(m.edges(), width=0.00055, segments=2)
        rot = Matrix.Rotation(math.radians(angle_deg), 4, "Z")
        z_off = Matrix.Translation((0.0, 0.0, 0.0007 if idx == 0 else -0.0004))
        _place_transformed(b, frame @ rot @ z_off)
        bars.append(b)

    clip = mk.join(bars, name="ZZZ_Hair_XClip")
    with mk.edit(clip) as m:
        m.recalc_normals()
    move_to_collection(clip, col)
    clip.data.materials.append(mat_silver)
    mk.shade(clip, smooth=True)
    return clip


def build_ponytail_tie_and_clasp(mat_tie_red, mat_silver, col):
    """Red hair-tie band around ponytail root + rectangular silver clasp on +X side."""
    rot_q = Vector((0, 0, 1)).rotation_difference(TIE_AXIS).to_matrix().to_4x4()
    frame = rot_q.copy()
    frame.translation = TIE_CENTER

    band = mk.new_object("ZZZ_Hair_TieBand", "cylinder", radius=0.0188, depth=0.0095, segments=24, caps="ngon")
    with mk.edit(band) as m:
        top = m.faces(facing="+Z", expect=1)
        bot = m.faces(facing="-Z", expect=1)
        r_top = m.inset(top, 0.0040)
        r_bot = m.inset(bot, 0.0040)
        m.bridge_faces(r_top.inner, r_bot.inner)
        rim_edges = [e for e in m.edges() if abs(e.verts[0].co.z - e.verts[1].co.z) < 1e-4]
        m.bevel(rim_edges, width=0.0014, segments=2)
    _place_transformed(band, frame)
    move_to_collection(band, col)
    band.data.materials.append(mat_tie_red)
    mk.shade(band, smooth=True)

    clasp_local = Matrix.Translation((0.0185, 0.0025, 0.0)) @ Matrix.Rotation(math.radians(-12), 4, "Z")
    clasp = mk.new_object("ZZZ_Hair_TieClasp", "cube", size=(0.0064, 0.0125, 0.0190))
    with mk.edit(clasp) as m:
        outer = m.faces(facing="+X", expect=1)
        r_in = m.inset(outer, 0.0016)
        m.extrude(r_in.inner, -0.0012)
        m.bevel(m.edges(sharp=35), width=0.00055, segments=2)
    _place_transformed(clasp, frame @ clasp_local)
    move_to_collection(clasp, col)
    clasp.data.materials.append(mat_silver)
    mk.shade(clasp, smooth=True)
    return band, clasp


def build_v_clip(mat_silver, col):
    """Small V/chevron metallic clip clamping the continuous behind-ear lock (+X)."""
    frame = _make_right_handed_frame((0.0522, 0.0402, 0.920), (0.86, 0.45, -0.15))

    bars = []
    for idx, (ang, yoff) in enumerate([(20.0, 0.0024), (-20.0, -0.0024)]):
        b = mk.new_object(f"_vbar_{idx}", "cube", size=(0.0125, 0.0022, 0.0022))
        with mk.edit(b) as m:
            m.bevel(m.edges(), width=0.0005, segments=2)
        m_loc = Matrix.Translation((0.0, yoff, 0.0)) @ Matrix.Rotation(math.radians(ang), 4, "Z")
        _place_transformed(b, frame @ m_loc)
        bars.append(b)
    vclip = mk.join(bars, name="ZZZ_Hair_VClip")
    with mk.edit(vclip) as m:
        m.recalc_normals()
    move_to_collection(vclip, col)
    vclip.data.materials.append(mat_silver)
    mk.shade(vclip, smooth=True)
    return vclip


# ------------------------------------------------------------------ Strand Definitions (v4)

def build_all_strands(profiles, mats, col, body_bvh):
    dark = mats["dark"]
    red = mats["red"]
    p_main = profiles["main"]
    p_chunk = profiles["chunk"]
    p_inner = profiles["inner"]
    p_wisp = profiles["wisp"]

    curves = []

    # 1. BANGS & SEAMLESS CROWN FLOW
    # Point 0 is tucked slightly inside the scalp cap (clearance_mask[0]=False, small radius 0.35..0.45)
    # so roots emerge smoothly out of the hair dome without stepped root stubs!
    bang_specs = [
        ("Bangs_Center_01", p_chunk,
         [(0.002, 0.014, 1.000), (0.002, -0.020, 0.994), (0.002, -0.046, 0.974), (0.002, -0.058, 0.948), (0.001, -0.056, 0.926), (-0.001, -0.052, 0.908)],
         [0.54, 0.98, 1.02, 0.94, 0.48, 0.04], 0.0045),
        ("Bangs_CenterL_02", p_chunk,
         [(0.008, 0.014, 0.999), (0.012, -0.020, 0.992), (0.016, -0.045, 0.972), (0.018, -0.056, 0.948), (0.018, -0.055, 0.932), (0.014, -0.052, 0.920)],
         [0.54, 0.96, 1.00, 0.88, 0.44, 0.04], 0.0046),
        ("Bangs_CenterR_03", p_chunk,
         [(-0.006, 0.014, 0.999), (-0.011, -0.020, 0.992), (-0.015, -0.045, 0.972), (-0.017, -0.056, 0.948), (-0.017, -0.055, 0.932), (-0.013, -0.052, 0.920)],
         [0.54, 0.96, 1.00, 0.88, 0.44, 0.04], 0.0046),
        ("Bangs_MidL_04", p_chunk,
         [(0.012, 0.014, 0.997), (0.026, -0.018, 0.986), (0.036, -0.038, 0.966), (0.042, -0.049, 0.942), (0.042, -0.050, 0.916), (0.037, -0.048, 0.896)],
         [0.56, 0.98, 1.02, 0.92, 0.50, 0.04], 0.0044),
        ("Bangs_MidR_05", p_chunk,
         [(-0.012, 0.014, 0.997), (-0.026, -0.018, 0.986), (-0.036, -0.038, 0.966), (-0.042, -0.049, 0.942), (-0.042, -0.050, 0.916), (-0.037, -0.048, 0.896)],
         [0.56, 0.98, 1.02, 0.92, 0.50, 0.04], 0.0044),
        ("Bangs_OuterL_06", p_chunk,
         [(0.016, 0.016, 0.992), (0.038, -0.010, 0.978), (0.052, -0.024, 0.956), (0.058, -0.032, 0.932), (0.056, -0.040, 0.900), (0.048, -0.042, 0.876)],
         [0.54, 0.96, 0.98, 0.90, 0.56, 0.04], 0.0044),
        ("Bangs_OuterR_07", p_chunk,
         [(-0.016, 0.016, 0.992), (-0.038, -0.010, 0.978), (-0.052, -0.024, 0.956), (-0.058, -0.032, 0.932), (-0.056, -0.040, 0.900), (-0.048, -0.042, 0.876)],
         [0.54, 0.96, 0.98, 0.90, 0.56, 0.04], 0.0044),
        ("Bangs_FlareL_08", p_main,
         [(0.020, 0.016, 0.986), (0.048, -0.004, 0.962), (0.066, -0.014, 0.920), (0.068, -0.016, 0.890), (0.077, -0.012, 0.870)],
         [0.48, 0.94, 0.84, 0.48, 0.04], 0.0042),
        ("Bangs_FlareR_09", p_main,
         [(-0.020, 0.016, 0.986), (-0.048, -0.004, 0.962), (-0.066, -0.014, 0.920), (-0.068, -0.016, 0.890), (-0.077, -0.012, 0.870)],
         [0.48, 0.94, 0.84, 0.48, 0.04], 0.0042),
        # Upper-bang overlay ribbons cleanly floating ~1.5mm ABOVE lower bangs (zero z-fight/seams!)
        ("Bangs_UpperLayerL_10", p_main,
         [(0.006, 0.018, 1.001), (0.024, -0.012, 0.992), (0.038, -0.036, 0.970), (0.043, -0.048, 0.944), (0.036, -0.048, 0.922)],
         [0.54, 0.96, 0.90, 0.48, 0.04], 0.0062),
        ("Bangs_UpperLayerR_11", p_main,
         [(-0.006, 0.018, 1.001), (-0.024, -0.012, 0.992), (-0.038, -0.036, 0.970), (-0.043, -0.048, 0.944), (-0.036, -0.048, 0.922)],
         [0.54, 0.96, 0.90, 0.48, 0.04], 0.0062),
        ("Bangs_AccentWispL_12", p_wisp,
         [(0.014, -0.012, 0.984), (0.026, -0.048, 0.954), (0.028, -0.058, 0.928), (0.022, -0.054, 0.908)],
         [0.32, 0.78, 0.48, 0.04], 0.0056),
    ]
    for name, prof, pts, rads, clr in bang_specs:
        mask = [False] + [True] * (len(pts) - 3) + [False, False]
        curves.append(add_strand(
            name, pts, rads, prof, dark, col, out_front_bangs,
            resolution_u=12, bvh=body_bvh, min_clearance=clr,
            clearance_mask=mask,
        ))

    # 2. SIDE DARK & RED PEEKABOO STRANDS (sleek S-curved ribbons & split tips)
    for sign, tag in ((1, "L"), (-1, "R")):
        curves.append(add_strand(
            f"Sides_Dark_Long_{tag}_01",
            [
                (sign * 0.042, 0.006, 0.962),
                (sign * 0.062, -0.004, 0.925),
                (sign * 0.058, -0.012, 0.882),
                (sign * 0.048, -0.022, 0.838),
                (sign * 0.034, -0.032, 0.804),
                (sign * 0.022, -0.036, 0.776),
            ],
            [0.36, 0.92, 0.82, 0.56, 0.34, 0.04],
            p_main, dark, col, out_side_strand(sign),
            resolution_u=12, bvh=body_bvh, min_clearance=0.0036,
            clearance_mask=[False, True, True, True, True, True],
        ))
        curves.append(add_strand(
            f"Sides_Dark_Cheek_{tag}_02",
            [
                (sign * 0.040, 0.010, 0.964),
                (sign * 0.064, 0.004, 0.926),
                (sign * 0.068, -0.002, 0.888),
                (sign * 0.066, -0.006, 0.864),
                (sign * 0.076, -0.004, 0.846),
            ],
            [0.34, 0.86, 0.74, 0.44, 0.04],
            p_main, dark, col, out_side_strand(sign),
            resolution_u=10, bvh=body_bvh, min_clearance=0.0034,
            clearance_mask=[False, True, True, True, True],
        ))
        curves.append(add_strand(
            f"Sides_Dark_Split_{tag}_03",
            [
                (sign * 0.056, -0.002, 0.902),
                (sign * 0.058, -0.010, 0.866),
                (sign * 0.054, -0.018, 0.834),
                (sign * 0.062, -0.022, 0.808),
            ],
            [0.32, 0.74, 0.46, 0.04],
            p_wisp, dark, col, out_side_strand(sign),
            resolution_u=10, bvh=body_bvh, min_clearance=0.0034,
            clearance_mask=[False, True, True, True],
        ))
        curves.append(add_strand(
            f"Sides_Red_Inner_{tag}_01",
            [
                (sign * 0.044, 0.008, 0.924),
                (sign * 0.052, -0.004, 0.892),
                (sign * 0.044, -0.014, 0.854),
                (sign * 0.036, -0.022, 0.818),
                (sign * 0.026, -0.026, 0.784),
            ],
            [0.30, 0.82, 0.74, 0.48, 0.04],
            p_inner, red, col, out_side_strand(sign),
            resolution_u=12, bvh=body_bvh, min_clearance=0.0028,
            clearance_mask=[False, True, True, True, True],
        ))
        curves.append(add_strand(
            f"Sides_Red_Inner_{tag}_02",
            [
                (sign * 0.042, 0.016, 0.916),
                (sign * 0.048, 0.004, 0.880),
                (sign * 0.042, -0.006, 0.846),
                (sign * 0.040, -0.012, 0.816),
                (sign * 0.048, -0.014, 0.792),
            ],
            [0.28, 0.74, 0.66, 0.42, 0.04],
            p_inner, red, col, out_side_strand(sign),
            resolution_u=10, bvh=body_bvh, min_clearance=0.0028,
            clearance_mask=[False, True, True, True, True],
        ))

    # 3. CONTINUOUS CROWN, TEMPLE-TO-EAR & OCCIPITAL SWEEP INTO HIGH PONYTAIL + NAPE
    for sign, tag in ((1, "L"), (-1, "R")):
        curves.append(add_strand(
            f"BackSweep_Crown_{tag}_01",
            [
                (sign * 0.012, -0.020, 0.996),
                (sign * 0.030, 0.016, 0.999),
                (sign * 0.026, 0.048, 0.992),
                (TIE_CENTER.x + sign * 0.004, TIE_CENTER.y, TIE_CENTER.z),
            ],
            [0.54, 1.10, 0.92, 0.36],
            p_chunk, dark, col, out_side_back_sweep(sign),
            resolution_u=12, bvh=body_bvh, min_clearance=0.0038,
            clearance_mask=[False, True, True, True],
        ))
        curves.append(add_strand(
            f"BackSweep_CrownSideFill_{tag}_01b",
            [
                (sign * 0.022, -0.016, 0.985),
                (sign * 0.046, 0.016, 0.980),
                (sign * 0.036, 0.046, 0.982),
                (TIE_CENTER.x + sign * 0.005, TIE_CENTER.y, TIE_CENTER.z - 0.001),
            ],
            [0.52, 1.06, 0.88, 0.36],
            p_chunk, dark, col, out_side_back_sweep(sign),
            resolution_u=12, bvh=body_bvh, min_clearance=0.0038,
            clearance_mask=[False, True, True, True],
        ))
        # Continuous graceful wave starting smoothly at temple, flowing over upper ear to tie
        curves.append(add_strand(
            f"BackSweep_OverEar_{tag}_02",
            [
                (sign * 0.036, -0.016, 0.970),
                (sign * 0.052, 0.008, 0.964),
                (sign * 0.052, 0.038, 0.964),
                (sign * 0.036, 0.058, 0.974),
                (TIE_CENTER.x + sign * 0.006, TIE_CENTER.y, TIE_CENTER.z - 0.002),
            ],
            [0.44, 1.04, 1.00, 0.84, 0.36],
            p_chunk, dark, col, out_side_back_sweep(sign),
            resolution_u=12, bvh=body_bvh, min_clearance=0.0044,
            clearance_mask=[False, True, True, True, True],
        ))
        # Smooth temple-behind-ear ribbon bridging upper ear to occipital sweep (zero abrupt cutoff!)
        curves.append(add_strand(
            f"BackSweep_EarBridge_{tag}_02b",
            [
                (sign * 0.044, -0.004, 0.952),
                (sign * 0.056, 0.024, 0.946),
                (sign * 0.052, 0.046, 0.948),
                (sign * 0.038, 0.062, 0.964),
                (TIE_CENTER.x + sign * 0.006, TIE_CENTER.y + 0.001, TIE_CENTER.z - 0.003),
            ],
            [0.36, 0.92, 0.90, 0.78, 0.34],
            p_main, dark, col, out_side_back_sweep(sign),
            resolution_u=12, bvh=body_bvh, min_clearance=0.0034,
            clearance_mask=[False, True, True, True, True],
        ))
        # Behind-ear lower sweep passing cleanly under V-clip up to tie
        curves.append(add_strand(
            f"BackSweep_BehindEar_{tag}_03",
            [
                (sign * 0.046, 0.024, 0.926),
                (sign * 0.054, 0.042, 0.928),
                (sign * 0.048, 0.058, 0.950),
                (sign * 0.032, 0.068, 0.968),
                (TIE_CENTER.x + sign * 0.005, TIE_CENTER.y + 0.002, TIE_CENTER.z - 0.003),
            ],
            [0.34, 0.88, 0.88, 0.76, 0.34],
            p_main, dark, col, out_side_back_sweep(sign),
            resolution_u=12, bvh=body_bvh, min_clearance=0.0034,
            clearance_mask=[False, True, True, True, True],
        ))
        curves.append(add_strand(
            f"BackSweep_Occipital_{tag}_04",
            [
                (sign * 0.032, 0.052, 0.906),
                (sign * 0.036, 0.066, 0.934),
                (sign * 0.024, 0.072, 0.962),
                (TIE_CENTER.x + sign * 0.004, TIE_CENTER.y + 0.002, TIE_CENTER.z - 0.003),
            ],
            [0.34, 0.88, 0.78, 0.34],
            p_main, dark, col, out_side_back_sweep(sign),
            resolution_u=10, bvh=body_bvh, min_clearance=0.0032,
            clearance_mask=[False, True, True, True],
        ))
        # Feathered behind-ear nape wolf-cut wisps
        curves.append(add_strand(
            f"BackSweep_NapeOuter_{tag}_05",
            [
                (sign * 0.044, 0.032, 0.936),
                (sign * 0.050, 0.050, 0.902),
                (sign * 0.046, 0.056, 0.870),
                (sign * 0.054, 0.052, 0.844),
            ],
            [0.34, 0.86, 0.64, 0.04],
            p_main, dark, col, out_side_back_sweep(sign),
            resolution_u=10, bvh=body_bvh, min_clearance=0.0032,
            clearance_mask=[False, True, True, True],
        ))
        curves.append(add_strand(
            f"BackSweep_NapeInner_{tag}_06",
            [
                (sign * 0.020, 0.060, 0.928),
                (sign * 0.026, 0.066, 0.894),
                (sign * 0.022, 0.062, 0.862),
                (sign * 0.028, 0.058, 0.836),
            ],
            [0.34, 0.84, 0.62, 0.04],
            p_main, dark, col, lambda p, t: Vector((p.x * 4.0, 1.0, -0.1)).normalized(),
            resolution_u=10, bvh=body_bvh, min_clearance=0.0030,
            clearance_mask=[False, True, True, True],
        ))

    curves.append(add_strand(
        "BackSweep_CrownCenter_07",
        [(0.001, -0.022, 0.999), (0.005, 0.022, 1.005), (0.008, 0.050, 0.996), (TIE_CENTER.x, TIE_CENTER.y, TIE_CENTER.z)],
        [0.54, 1.12, 0.92, 0.36],
        p_chunk, dark, col, lambda p, t: Vector((0.0, 0.35, 0.94)).normalized(),
        resolution_u=12, bvh=body_bvh, min_clearance=0.0038,
        clearance_mask=[False, True, True, True],
    ))
    curves.append(add_strand(
        "BackSweep_OccipitalCenter_08",
        [(0.004, 0.066, 0.916), (0.006, 0.074, 0.942), (0.009, 0.072, 0.968), (TIE_CENTER.x, TIE_CENTER.y + 0.002, TIE_CENTER.z - 0.002)],
        [0.36, 0.88, 0.78, 0.36],
        p_chunk, dark, col, lambda p, t: Vector((0.0, 0.95, -0.2)).normalized(),
        resolution_u=10, bvh=body_bvh, min_clearance=0.0032,
        clearance_mask=[False, True, True, True],
    ))
    curves.append(add_strand(
        "BackSweep_NapeCenter_09",
        [(0.000, 0.064, 0.932), (0.000, 0.068, 0.900), (0.000, 0.064, 0.866), (0.004, 0.062, 0.834)],
        [0.36, 0.86, 0.66, 0.04],
        p_main, dark, col, lambda p, t: Vector((0.0, 1.0, -0.1)).normalized(),
        resolution_u=10, bvh=body_bvh, min_clearance=0.0030,
        clearance_mask=[False, True, True, True],
    ))
    curves.append(add_strand(
        "BackSweep_NapeRed_10",
        [(0.004, 0.060, 0.892), (0.006, 0.062, 0.862), (0.008, 0.060, 0.834), (0.014, 0.060, 0.812)],
        [0.30, 0.68, 0.48, 0.04],
        p_inner, red, col, lambda p, t: Vector((0.0, 1.0, -0.1)).normalized(),
        resolution_u=10, bvh=body_bvh, min_clearance=0.0026,
        clearance_mask=[False, True, True, True],
    ))

    # 4. PONYTAIL DARK MASS (graceful S-curve + airy feathered contour)
    tx, ty, tz = TIE_CENTER.x, TIE_CENTER.y, TIE_CENTER.z
    pt_dark_specs = [
        # High arched top ribbon of ponytail (S-curve: arches out to y+0.068, curves gently in, flicks out at tip)
        ("Ponytail_Dark_TopArch_01", p_chunk,
         [(tx, ty, tz), (tx + 0.004, ty + 0.026, tz + 0.036), (tx + 0.008, ty + 0.064, tz + 0.030),
          (tx + 0.008, ty + 0.076, 0.962), (tx + 0.006, ty + 0.064, 0.910), (tx + 0.018, ty + 0.070, 0.866)],
         [0.30, 0.96, 1.04, 0.86, 0.54, 0.05]),
        ("Ponytail_Dark_UpperR_02", p_chunk,
         [(tx - 0.003, ty, tz), (-0.006, ty + 0.028, tz + 0.028), (-0.018, ty + 0.066, tz + 0.016),
          (-0.022, ty + 0.074, 0.942), (-0.018, ty + 0.060, 0.890), (-0.028, ty + 0.064, 0.848)],
         [0.30, 0.92, 1.00, 0.84, 0.54, 0.05]),
        ("Ponytail_Dark_UpperL_03", p_chunk,
         [(tx + 0.004, ty, tz), (0.024, ty + 0.024, tz + 0.024), (0.040, ty + 0.056, tz + 0.008),
          (0.044, ty + 0.064, 0.936), (0.036, ty + 0.052, 0.888), (0.046, ty + 0.056, 0.848)],
         [0.30, 0.90, 0.98, 0.80, 0.50, 0.05]),
        # Core S-curved long tail down to ~0.775 with gentle flare at bottom
        ("Ponytail_Dark_CoreLong_04", p_chunk,
         [(tx, ty, tz), (tx + 0.002, ty + 0.030, tz + 0.018), (tx, ty + 0.062, 0.964),
          (0.008, ty + 0.058, 0.908), (0.004, ty + 0.046, 0.856), (-0.002, ty + 0.044, 0.810), (-0.014, ty + 0.052, 0.774)],
         [0.34, 0.98, 1.08, 0.96, 0.78, 0.48, 0.05]),
        ("Ponytail_Dark_LongL_05", p_main,
         [(tx + 0.003, ty, tz), (0.020, ty + 0.026, tz + 0.010), (0.030, ty + 0.054, 0.950),
          (0.028, ty + 0.052, 0.896), (0.020, ty + 0.042, 0.844), (0.014, ty + 0.038, 0.806), (0.028, ty + 0.046, 0.778)],
         [0.28, 0.88, 0.94, 0.84, 0.64, 0.40, 0.05]),
        ("Ponytail_Dark_LongR_06", p_main,
         [(tx - 0.003, ty, tz), (-0.010, ty + 0.028, tz + 0.010), (-0.022, ty + 0.056, 0.950),
          (-0.024, ty + 0.054, 0.896), (-0.018, ty + 0.042, 0.844), (-0.012, ty + 0.038, 0.808), (-0.026, ty + 0.044, 0.780)],
         [0.28, 0.88, 0.94, 0.84, 0.64, 0.40, 0.05]),
        # Back-flared upper spikes
        ("Ponytail_Dark_BackSpike_07", p_main,
         [(tx, ty + 0.002, tz + 0.002), (tx + 0.004, ty + 0.036, tz + 0.026), (tx + 0.004, ty + 0.072, 0.986),
          (0.010, ty + 0.086, 0.944), (0.012, ty + 0.098, 0.910)],
         [0.28, 0.86, 0.88, 0.54, 0.04]),
        ("Ponytail_Dark_BackSpikeR_08", p_main,
         [(tx - 0.003, ty + 0.002, tz), (-0.008, ty + 0.036, tz + 0.018), (-0.016, ty + 0.072, 0.968),
          (-0.018, ty + 0.084, 0.926), (-0.024, ty + 0.094, 0.892)],
         [0.28, 0.84, 0.86, 0.50, 0.04]),
        # Mid-outer feathered flares
        ("Ponytail_Dark_MidFlareL_09", p_main,
         [(tx + 0.004, ty, tz - 0.002), (0.026, ty + 0.022, 0.974), (0.038, ty + 0.044, 0.932),
          (0.038, ty + 0.046, 0.888), (0.048, ty + 0.044, 0.854)],
         [0.28, 0.82, 0.82, 0.48, 0.04]),
        ("Ponytail_Dark_MidFlareR_10", p_main,
         [(tx - 0.004, ty, tz - 0.002), (-0.016, ty + 0.022, 0.974), (-0.030, ty + 0.044, 0.932),
          (-0.034, ty + 0.046, 0.888), (-0.044, ty + 0.044, 0.856)],
         [0.28, 0.82, 0.82, 0.48, 0.04]),
        # Lower S-curved flared tips
        ("Ponytail_Dark_LowTipL_11", p_main,
         [(tx + 0.003, ty + 0.004, tz - 0.003), (0.020, ty + 0.030, 0.956), (0.026, ty + 0.042, 0.906),
          (0.022, ty + 0.038, 0.856), (0.036, ty + 0.042, 0.818)],
         [0.26, 0.78, 0.78, 0.50, 0.04]),
        ("Ponytail_Dark_LowTipR_12", p_main,
         [(tx - 0.003, ty + 0.004, tz - 0.003), (-0.012, ty + 0.030, 0.956), (-0.020, ty + 0.042, 0.906),
          (-0.020, ty + 0.038, 0.856), (-0.032, ty + 0.042, 0.820)],
         [0.26, 0.78, 0.78, 0.50, 0.04]),
    ]
    for name, prof, pts, rads in pt_dark_specs:
        curves.append(add_strand(
            name, pts, rads, prof, dark, col, out_ponytail_outer,
            resolution_u=14, bvh=body_bvh, min_clearance=0.0035,
            clearance_mask=[False] + [True] * (len(pts) - 1),
        ))

    # 5. PONYTAIL CRIMSON RED UNDERLAYER WITH UNIFIED CRESCENT TIPS
    pt_red_specs = [
        ("Ponytail_Red_Core_01", p_inner,
         [(tx, ty + 0.004, tz - 0.004), (tx, ty + 0.028, 0.972), (0.006, ty + 0.040, 0.928),
          (0.004, ty + 0.034, 0.876), (0.000, ty + 0.026, 0.830), (-0.014, ty + 0.034, 0.790)],
         [0.28, 0.88, 0.96, 0.88, 0.62, 0.04]),
        ("Ponytail_Red_Left_02", p_inner,
         [(tx + 0.004, ty + 0.004, tz - 0.004), (0.018, ty + 0.026, 0.968), (0.024, ty + 0.040, 0.918),
          (0.020, ty + 0.034, 0.868), (0.012, ty + 0.028, 0.822), (0.026, ty + 0.036, 0.790)],
         [0.26, 0.84, 0.92, 0.82, 0.56, 0.04]),
        ("Ponytail_Red_Right_03", p_inner,
         [(tx - 0.004, ty + 0.004, tz - 0.004), (-0.008, ty + 0.026, 0.968), (-0.016, ty + 0.040, 0.918),
          (-0.018, ty + 0.034, 0.868), (-0.016, ty + 0.028, 0.822), (-0.030, ty + 0.036, 0.794)],
         [0.26, 0.84, 0.92, 0.82, 0.56, 0.04]),
        ("Ponytail_Red_SideL_04", p_inner,
         [(tx + 0.005, ty + 0.004, tz - 0.004), (0.022, ty + 0.028, 0.964), (0.034, ty + 0.048, 0.922),
          (0.034, ty + 0.046, 0.878), (0.046, ty + 0.048, 0.844)],
         [0.26, 0.78, 0.84, 0.58, 0.04]),
        ("Ponytail_Red_SideR_05", p_inner,
         [(tx - 0.005, ty + 0.004, tz - 0.004), (-0.014, ty + 0.028, 0.964), (-0.026, ty + 0.048, 0.922),
          (-0.030, ty + 0.046, 0.878), (-0.040, ty + 0.048, 0.846)],
         [0.26, 0.78, 0.84, 0.58, 0.04]),
        ("Ponytail_Red_BackStreak_06", p_inner,
         [(tx, ty + 0.005, tz - 0.003), (0.008, ty + 0.036, 0.974), (0.012, ty + 0.066, 0.936),
          (0.010, ty + 0.062, 0.888), (0.018, ty + 0.066, 0.842)],
         [0.26, 0.78, 0.84, 0.58, 0.04]),
        # Rhythmic crescent sickle tips sweeping together at ponytail bottom
        ("Ponytail_Red_CrescentHook_07", p_inner,
         [(0.002, ty + 0.028, 0.880), (0.002, ty + 0.026, 0.842), (-0.006, ty + 0.028, 0.808), (-0.022, ty + 0.036, 0.786)],
         [0.50, 0.78, 0.58, 0.04]),
        ("Ponytail_Red_CrescentHookL_08", p_inner,
         [(0.016, ty + 0.030, 0.876), (0.016, ty + 0.028, 0.838), (0.010, ty + 0.030, 0.806), (-0.002, ty + 0.036, 0.786)],
         [0.46, 0.74, 0.54, 0.04]),
    ]
    for name, prof, pts, rads in pt_red_specs:
        curves.append(add_strand(
            name, pts, rads, prof, red, col, out_ponytail_inner,
            resolution_u=14, bvh=body_bvh, min_clearance=0.0030,
            clearance_mask=[False] + [True] * (len(pts) - 1),
        ))

    # 6. AHOGE & AIRY FEATHER CONTOUR WISPS
    curves.append(add_strand(
        "Ahoge_Main_01",
        [
            (0.000, 0.000, 1.000),
            (-0.004, -0.006, 1.024),
            (-0.016, -0.014, 1.044),
            (-0.034, -0.018, 1.046),
            (-0.046, -0.018, 1.028),
        ],
        [0.48, 0.88, 0.72, 0.42, 0.04],
        p_wisp, dark, col, out_ahoge,
        resolution_u=14,
    ))
    curves.append(add_strand(
        "Ahoge_Sub_02",
        [
            (0.004, 0.004, 1.000),
            (0.012, 0.006, 1.018),
            (0.022, 0.006, 1.026),
            (0.030, 0.004, 1.016),
        ],
        [0.36, 0.64, 0.44, 0.04],
        p_wisp, dark, col, lambda p, t: Vector((0.2, -0.7, 0.7)).normalized(),
        resolution_u=10,
    ))
    # Staggered compact airy feather wisps along upper & outer ponytail silhouette
    contour_wisps = [
        ("Wisp_PonytailArch_01",
         [(tx + 0.004, ty + 0.020, tz + 0.030), (tx + 0.008, ty + 0.050, tz + 0.042),
          (tx + 0.010, ty + 0.078, tz + 0.028), (tx + 0.012, ty + 0.094, tz + 0.010)],
         [0.34, 0.68, 0.46, 0.04]),
        ("Wisp_PonytailUpperFlick_02",
         [(tx + 0.006, ty + 0.048, tz + 0.024), (tx + 0.012, ty + 0.078, tz + 0.010),
          (tx + 0.016, ty + 0.098, tz - 0.018), (tx + 0.020, ty + 0.112, tz - 0.040)],
         [0.34, 0.64, 0.44, 0.04]),
        ("Wisp_PonytailMidFlick_03",
         [(tx + 0.018, ty + 0.052, 0.946), (tx + 0.028, ty + 0.072, 0.914),
          (tx + 0.036, ty + 0.084, 0.884), (tx + 0.046, ty + 0.088, 0.862)],
         [0.34, 0.64, 0.44, 0.04]),
        ("Wisp_PonytailMidFlickR_04",
         [(tx - 0.018, ty + 0.052, 0.942), (-0.024, ty + 0.074, 0.908),
          (-0.030, ty + 0.086, 0.878), (-0.038, ty + 0.090, 0.854)],
         [0.34, 0.64, 0.44, 0.04]),
    ]
    for name, pts, rads in contour_wisps:
        curves.append(add_strand(
            name, pts, rads, p_wisp, dark, col, out_ponytail_outer,
            resolution_u=12,
        ))
    return curves


# ------------------------------------------------------------------ Bake & Validate

def bake_hair_mesh(curve_objs, col, name="ZZZ_Hair_BakedMesh"):
    parts = []
    dg = bpy.context.evaluated_depsgraph_get()
    for cu_obj in curve_objs:
        me = bpy.data.meshes.new_from_object(cu_obj.evaluated_get(dg), depsgraph=dg)
        ob = bpy.data.objects.new("_tmp_bake", me)
        col.objects.link(ob)
        parts.append(ob)
    baked = mk.join(parts, name=name)
    with mk.edit(baked) as m:
        m.merge(dist=1e-5)
        m.recalc_normals()
    mk.shade(baked, smooth=True)
    return baked


# ------------------------------------------------------------------ Render Sheets

def _render_views_sheet(out_path, views_spec, focus_lo, focus_hi, title, refs=(), tile=720):
    scene = bpy.context.scene
    r = scene.render
    sh = scene.display.shading
    saved = (r.engine, r.resolution_x, r.resolution_y, r.resolution_percentage,
             r.film_transparent, r.filepath, r.image_settings.file_format,
             r.image_settings.color_mode, scene.camera,
             sh.light, sh.color_type, sh.show_object_outline, sh.show_cavity)

    os.makedirs(TMP_DIR, exist_ok=True)
    r.engine = "BLENDER_WORKBENCH"
    sh.light = "STUDIO"
    sh.color_type = "MATERIAL"
    sh.show_object_outline = True
    sh.show_cavity = True
    r.resolution_x = r.resolution_y = tile
    r.resolution_percentage = 100
    r.film_transparent = True
    r.image_settings.file_format = "PNG"
    r.image_settings.color_mode = "RGBA"

    cam_data = bpy.data.cameras.new("_tmp_color_cam")
    cam = bpy.data.objects.new("_tmp_color_cam", cam_data)
    scene.collection.objects.link(cam)
    scene.camera = cam

    bg = np.array([0.92, 0.92, 0.94, 1.0], dtype=np.float32)
    tiles = []
    try:
        for idx, item in enumerate(views_spec):
            if len(item) == 5:
                name, dvec, label, vlo, vhi = item
            else:
                name, dvec, label = item
                vlo, vhi = focus_lo, focus_hi
            lo, hi = Vector(vlo), Vector(vhi)
            center = (lo + hi) * 0.5
            diag = max((hi - lo).length, 1e-6)
            corners = [Vector((x, y, z)) for x in (lo.x, hi.x) for y in (lo.y, hi.y) for z in (lo.z, hi.z)]
            cam_data.clip_start, cam_data.clip_end = diag * 0.001, diag * 100

            d = Vector(dvec).normalized()
            cam.location = center + d * diag * 5
            cam.rotation_euler = (-d).to_track_quat("-Z", "Y").to_euler()
            bpy.context.view_layer.update()
            rot = cam.matrix_world.to_3x3()
            rx, ry = rot @ Vector((1, 0, 0)), rot @ Vector((0, 1, 0))
            span = 2 * max(max(abs((c - center).dot(rx)), abs((c - center).dot(ry))) for c in corners)
            span = max(span, diag * 0.05) * 1.10
            if name.startswith("persp"):
                cam_data.type = "PERSP"
                cam_data.lens = 60
                cam.location = center + d * (span / 2 / 0.30 * 0.85)
            else:
                cam_data.type = "ORTHO"
                cam_data.ortho_scale = span
            p = os.path.join(TMP_DIR, f"_tile_{idx}_{name}.png")
            r.filepath = p
            bpy.ops.render.render(write_still=True)
            img = _img.load_png(p)
            a = img[..., 3:4]
            img = img * a + bg * (1.0 - a)
            img[..., 3] = 1.0
            _img.fill_rect(img, 0, 0, tile, 26, (1, 1, 1, 1))
            _img.draw_text(img, 8, 6, label, scale=2)
            tiles.append(img)

        for rp in refs:
            if not os.path.exists(rp):
                continue
            if rp.lower().endswith(".png"):
                ref = _img.load_png(rp)
            else:
                bimg = bpy.data.images.load(rp)
                w, h = bimg.size[0], bimg.size[1]
                ref = np.array(bimg.pixels[:], dtype=np.float32).reshape(h, w, 4)[::-1]
                bpy.data.images.remove(bimg)
            h, w = ref.shape[:2]
            k = min(tile / w, (tile - 26) / h)
            nh, nw = max(1, int(h * k)), max(1, int(w * k))
            ys = (np.arange(nh) * h / nh).astype(int)
            xs = (np.arange(nw) * w / nw).astype(int)
            small = ref[ys][:, xs]
            img = _img.canvas(tile, tile, tuple(bg))
            y0, x0 = 26 + (tile - 26 - nh) // 2, (tile - nw) // 2
            a = small[..., 3:4]
            img[y0:y0 + nh, x0:x0 + nw] = small * a + bg * (1.0 - a)
            img[..., 3] = 1.0
            _img.fill_rect(img, 0, 0, tile, 26, (1, 1, 1, 1))
            _img.draw_text(img, 8, 6, "REFERENCE", color=(0.7, 0.1, 0.1, 1), scale=2)
            tiles.append(img)

        cols = 3 if len(tiles) >= 5 else 2
        rows = math.ceil(len(tiles) / cols)
        gap, foot = 6, 30
        big = _img.canvas(rows * tile + (rows + 1) * gap + foot, cols * tile + (cols + 1) * gap, (0.2, 0.2, 0.22, 1))
        for i, t in enumerate(tiles):
            y, x = gap + (i // cols) * (tile + gap), gap + (i % cols) * (tile + gap)
            big[y:y + tile, x:x + tile] = t
        _img.draw_text(big, gap + 4, big.shape[0] - foot + 6, title, color=(1, 1, 1, 1), scale=2)
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        _img.save_png(big, out_path)
        print("COLOR SHEET:", out_path)
    finally:
        bpy.data.objects.remove(cam, do_unlink=True)
        bpy.data.cameras.remove(cam_data)
        (r.engine, r.resolution_x, r.resolution_y, r.resolution_percentage,
         r.film_transparent, r.filepath, r.image_settings.file_format,
         r.image_settings.color_mode, scene.camera,
         sh.light, sh.color_type, sh.show_object_outline, sh.show_cavity) = saved


def prepare_mannequin_visibility():
    """Remove hide drivers on old hairstyles and hide old hair & garments."""
    hide_names = {
        "Классическое каре", "Пикси", "Высокий хвост", "Два хвостика", "Аниме-каре",
        "Куртка", "Куртка • молния", "Куртка • карманы", "Рубашка", "Футболка",
        "Бельё • бюстгальтер", "Бельё • трусы", "Юбка в складку", "Кожаные штаны",
        "Шорты", "Джинсы", "Чулок • левый", "Чулок • правый",
    }
    for o in bpy.data.objects:
        if o.name in hide_names:
            try:
                o.driver_remove("hide_viewport")
            except TypeError:
                pass
            try:
                o.driver_remove("hide_render")
            except TypeError:
                pass
            o.hide_viewport = True
            o.hide_render = True
    body = bpy.data.objects["Тело"]
    body.hide_viewport = False
    body.hide_render = False
    return body


def main():
    os.makedirs(TMP_DIR, exist_ok=True)
    body = prepare_mannequin_visibility()
    body_bvh = build_body_bvh(body)

    col_profiles = ensure_collection("ZZZ_Hair_Profiles")
    col_cap = ensure_collection("ZZZ_Hair_Cap")
    col_curves = ensure_collection("ZZZ_Hair_Curves")
    col_acc = ensure_collection("ZZZ_Hair_Accessories")
    col_baked = ensure_collection("ZZZ_Hair_BakedMesh")

    mats = {
        "dark": make_material("Hair_ZZZ_Dark", (0.11, 0.09, 0.105, 1.0), roughness=0.42, specular=0.35),
        "red": make_material("Hair_ZZZ_Red", (0.58, 0.06, 0.13, 1.0), roughness=0.40, specular=0.42),
        "tie_red": make_material("Hair_ZZZ_TieRed", (0.48, 0.05, 0.10, 1.0), roughness=0.55, specular=0.25),
        "silver": make_material("Hair_ZZZ_Silver", (0.72, 0.72, 0.75, 1.0), roughness=0.28, metallic=0.85),
    }

    profiles = build_profiles(col_profiles)
    scalp_cap = build_scalp_cap(body_bvh, mats["dark"], col_cap)
    curve_objs = build_all_strands(profiles, mats, col_curves, body_bvh)
    xclip = build_x_clip(mats["silver"], col_acc)
    tie_band, tie_clasp = build_ponytail_tie_and_clasp(mats["tie_red"], mats["silver"], col_acc)
    vclip = build_v_clip(mats["silver"], col_acc)

    baked_mesh = bake_hair_mesh(curve_objs, col_baked)

    print("\n=== TOPOLOGY CHECKS (V4) ===")
    r_cap = mk.check(scalp_cap, closed=True, islands=1, quads=True)
    r_xclip = mk.check(xclip, closed=True, islands=2)
    r_band = mk.check(tie_band, closed=True, islands=1)
    r_clasp = mk.check(tie_clasp, closed=True, islands=1)
    r_vclip = mk.check(vclip, closed=True, islands=2)
    r_baked = mk.check(baked_mesh, closed=True, islands=None, contacts=False)
    r_asm = mk.check_assembly([baked_mesh, scalp_cap, xclip, tie_band, tie_clasp, vclip])

    baked_mesh.hide_render = True
    baked_mesh.hide_viewport = True
    focus_lo = (-0.11, -0.09, 0.76)
    focus_hi = (0.11, 0.19, 1.06)

    main_views = [
        ("front", (0, -1, 0), "FRONT (X RIGHT, Z UP)"),
        ("side", (1, 0, 0), "LEFT SIDE +X (CLIPS & TIE)"),
        ("back", (0, 1, 0), "BACK (PONYTAIL & NAPE)"),
        ("persp", (0.58, -0.80, 0.28), "PERSP 3/4 (+X SIDE)"),
    ]
    _render_views_sheet(
        OUT_PREVIEW,
        main_views, focus_lo, focus_hi,
        "ZZZ PONYTAIL HAIR - CURVES WITH PROFILE",
        refs=(REF_IMAGE,),
    )

    closeup_views = [
        ("persp_bangs", (0.45, -0.88, 0.18), "CLOSEUP: CROWN, BANGS & X-CLIP", (-0.06, -0.08, 0.89), (0.07, 0.02, 1.01)),
        ("persp_tie", (0.85, 0.45, 0.30), "CLOSEUP: TIE & CLASP", (-0.03, 0.03, 0.94), (0.06, 0.12, 1.03)),
        ("persp_tips", (0.35, 0.92, -0.10), "CLOSEUP: PONYTAIL RED TIPS", (-0.05, 0.08, 0.77), (0.05, 0.18, 0.92)),
        ("side_ear", (0.95, -0.25, 0.05), "CLOSEUP: EAR, V-CLIP & SIDES", (0.00, -0.05, 0.78), (0.08, 0.07, 0.97)),
    ]
    _render_views_sheet(
        os.path.join(TMP_DIR, "v5_closeups.png"),
        closeup_views, focus_lo, focus_hi,
        "ZZZ PONYTAIL HAIR V5 - CLOSEUPS",
    )

    baked_mesh.hide_render = False
    viewkit.sheet(
        os.path.join(TMP_DIR, "final_wire.png"),
        objects=[baked_mesh, scalp_cap, xclip, tie_band, tie_clasp, vclip, body],
        views=("front", "side", "back", "persp"),
        wire="cage",
        focus=(focus_lo, focus_hi),
    )

    baked_mesh.hide_render = True
    baked_mesh.hide_viewport = True

    mk.save(OUT_BLEND)
    print(f"DONE v4: curves={len(curve_objs)}, baked={r_baked['result']}, cap={r_cap['result']}, asm={r_asm['result']}")


if __name__ == "__main__":
    main()
