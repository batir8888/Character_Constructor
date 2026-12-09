"""viewkit: «глаза» для моделирования. Рендерит лист видов (спереди, сбоку, сверху, перспектива)
с сеткой поверх формы, подсветкой меток и референсами рядом.

    import viewkit
    viewkit.sheet(r"C:\\Temp\\bmm\\mug\\v1.png", wire="cage", highlight="ручка")

Сцену не портит: временные объекты и настройки рендера убираются после съёмки.
"""
import math
import os
import shutil
import tempfile

import bpy
import numpy as np
from mathutils import Vector

import _img

VIEWS = {  # имя: (откуда смотрит камера, подпись)
    "front": ((0, -1, 0), "FRONT  X RIGHT, Z UP"),
    "back": ((0, 1, 0), "BACK  -X RIGHT, Z UP"),
    "side": ((1, 0, 0), "RIGHT SIDE  Y RIGHT, Z UP"),
    "left": ((-1, 0, 0), "LEFT SIDE  -Y RIGHT, Z UP"),
    "top": ((0, 0, 1), "TOP  X RIGHT, Y UP"),
    "bottom": ((0, 0, -1), "BOTTOM  X RIGHT, -Y UP"),
    "persp": ((0.62, -0.78, 0.42), "PERSP FRONT-RIGHT"),
    "persp_l": ((-0.62, -0.78, 0.42), "PERSP FRONT-LEFT"),
    "persp_back": ((-0.62, 0.78, 0.42), "PERSP BACK"),
    "persp_low": ((0.62, -0.78, -0.35), "PERSP FROM BELOW"),
}
CLAY = (0.86, 0.80, 0.72, 1.0)
WIRE = (0.04, 0.05, 0.08, 1.0)
MARK = (0.95, 0.15, 0.10, 1.0)
BG = np.array([0.93, 0.93, 0.95, 1.0], dtype=np.float32)


def _targets(objects):
    if objects is None:
        return [o for o in bpy.context.scene.objects if o.type == "MESH" and not o.hide_render
                and not o.name.startswith("_mk_")]
    out = []
    for o in objects:
        ob = bpy.data.objects.get(o) if isinstance(o, str) else o
        if ob is None:
            raise ValueError(f"объект '{o}' не найден")
        out.append(ob)
    return out


def _bbox(objs, dg):
    pts = []
    for ob in objs:
        ev = ob.evaluated_get(dg)
        pts += [ev.matrix_world @ Vector(c) for c in ev.bound_box]
    lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    return lo, hi


def _resize(arr, h, w):
    ys = (np.arange(h) * arr.shape[0] / h).astype(int)
    xs = (np.arange(w) * arr.shape[1] / w).astype(int)
    return arr[ys][:, xs]


def sheet(out, objects=None, views=("front", "side", "top", "persp"), tile=720, wire="cage",
          highlight=None, focus=None, refs=(), cols=None):
    """Снять лист видов в PNG.

    objects    объекты или имена (по умолчанию все видимые меши)
    views      виды из VIEWS
    wire       "cage": базовая сетка поверх сглаженной формы (как в Edit Mode);
               "final": сетка после всех модификаторов; "none": только форма
    highlight  имя метки (m.tag) или список: помеченные грани красятся красным
    focus      ((x0, y0, z0), (x1, y1, z1)): снять крупно только эту область
    refs       пути к картинкам-референсам, они добавляются плитками в конец листа
    """
    scene = bpy.context.scene
    objs = _targets(objects)
    if not objs:
        raise ValueError("нет мешей для съёмки")
    views = [v.strip() for v in (views.split(",") if isinstance(views, str) else views) if v.strip()]
    for v in views:
        if v not in VIEWS:
            raise ValueError(f"неизвестный вид '{v}'. Есть: {', '.join(VIEWS)}")
    tags = [highlight] if isinstance(highlight, str) else list(highlight or [])

    r = scene.render
    saved = dict(engine=r.engine, rx=r.resolution_x, ry=r.resolution_y, pct=r.resolution_percentage,
                 film=r.film_transparent, path=r.filepath, fmt=r.image_settings.file_format,
                 mode=r.image_settings.color_mode, cam=scene.camera)
    sh = scene.display.shading
    saved_sh = dict(light=sh.light, color=sh.color_type, outline=sh.show_object_outline, cavity=sh.show_cavity)
    saved_obj = [(o, o.hide_render, tuple(o.color)) for o in bpy.data.objects]
    temp_objs, temp_meshes = [], []
    tmp = tempfile.mkdtemp(prefix="mk_sheet_")
    try:
        dg = bpy.context.evaluated_depsgraph_get()
        full_lo, full_hi = _bbox(objs, dg)
        lo, hi = (Vector(focus[0]), Vector(focus[1])) if focus else (full_lo, full_hi)
        center = (lo + hi) / 2
        diag = max((hi - lo).length, 1e-6)

        for o in bpy.data.objects:
            if o.type == "MESH" and o not in objs:
                o.hide_render = True
        for o in objs:
            o.color = CLAY

        def add_temp(name, mesh, src, color):
            ob = bpy.data.objects.new(name, mesh)
            scene.collection.objects.link(ob)
            ob.matrix_world = src.matrix_world.copy()
            ob.color = color
            temp_objs.append(ob)
            temp_meshes.append(mesh)
            return ob

        if wire in ("cage", "final"):
            for o in objs:
                off = []
                if wire == "cage":
                    for md in o.modifiers:
                        if md.type in ("SUBSURF", "MULTIRES", "BEVEL") and md.show_viewport:
                            md.show_viewport = False
                            off.append(md)
                dg = bpy.context.evaluated_depsgraph_get()
                me = bpy.data.meshes.new_from_object(o.evaluated_get(dg), depsgraph=dg)
                for md in off:
                    md.show_viewport = True
                w = add_temp("_mk_wire", me, o, WIRE)
                md = w.modifiers.new("w", "WIREFRAME")
                md.thickness = diag * 0.0022
                md.use_replace = True
                md.use_even_offset = False
        dg = bpy.context.evaluated_depsgraph_get()
        marked = set()
        for o in objs:
            for t in tags:
                # берём сетку после модификаторов: подсветка повторяет сглаженную форму, а не гранёную клетку
                me = o.evaluated_get(dg).data
                at = me.attributes.get("mk_" + t)
                if at is None or at.domain != "FACE":
                    me = o.data
                    at = me.attributes.get("mk_" + t)
                    if at is None or at.domain != "FACE":
                        continue
                keep = [p for p in me.polygons if at.data[p.index].value]
                if not keep:
                    continue
                marked.add(t)
                push = diag * 0.003
                verts, faces = [], []
                for p in keep:
                    base = len(verts)
                    verts += [tuple(me.vertices[i].co + p.normal * push) for i in p.vertices]
                    faces.append(tuple(range(base, base + len(p.vertices))))
                hm = bpy.data.meshes.new("_mk_mark")
                hm.from_pydata(verts, [], faces)
                add_temp("_mk_mark", hm, o, MARK)
        for t in tags:
            if t not in marked:
                print(f"WARN sheet: ни на одном объекте нет граней с меткой '{t}'")
        bpy.context.view_layer.update()

        r.engine = "BLENDER_WORKBENCH"
        sh.light, sh.color_type = "STUDIO", "OBJECT"
        sh.show_object_outline, sh.show_cavity = True, True
        r.resolution_x = r.resolution_y = tile
        r.resolution_percentage = 100
        r.film_transparent = True
        r.image_settings.file_format = "PNG"
        r.image_settings.color_mode = "RGBA"

        cam_data = bpy.data.cameras.new("_mk_cam")
        cam = bpy.data.objects.new("_mk_cam", cam_data)
        scene.collection.objects.link(cam)
        scene.camera = cam
        cam_data.clip_start, cam_data.clip_end = diag * 0.001, diag * 100
        corners = [Vector((x, y, z)) for x in (lo.x, hi.x) for y in (lo.y, hi.y) for z in (lo.z, hi.z)]

        tiles = []
        for name in views:
            d = Vector(VIEWS[name][0]).normalized()
            cam.location = center + d * diag * 5
            if name == "top":
                cam.rotation_euler = (0, 0, 0)
            elif name == "bottom":
                cam.rotation_euler = (math.pi, 0, 0)
            else:
                cam.rotation_euler = (-d).to_track_quat("-Z", "Y").to_euler()
            bpy.context.view_layer.update()
            rot = cam.matrix_world.to_3x3()
            rx, ry = rot @ Vector((1, 0, 0)), rot @ Vector((0, 1, 0))
            span = 2 * max(max(abs((c - center).dot(rx)), abs((c - center).dot(ry))) for c in corners)
            span = max(span, diag * 0.05) * 1.12
            if name.startswith("persp"):
                cam_data.type = "PERSP"
                cam_data.lens = 60
                cam.location = center + d * (span / 2 / 0.30 * 0.85)
            else:
                cam_data.type = "ORTHO"
                cam_data.ortho_scale = span
            path = os.path.join(tmp, name + ".png")
            r.filepath = path
            bpy.ops.render.render(write_still=True)
            img = _img.load_png(path)
            a = img[..., 3:4]
            img = img * a + BG * (1 - a)
            img[..., 3] = 1.0
            _img.fill_rect(img, 0, 0, tile, 26, (1, 1, 1, 1))
            _img.draw_text(img, 8, 6, VIEWS[name][1], scale=2)
            tiles.append(img)
        for p in refs:
            ref = _img.load_png(p)
            h, w = ref.shape[:2]
            k = min(tile / w, (tile - 26) / h)
            small = _resize(ref, max(1, int(h * k)), max(1, int(w * k)))
            img = _img.canvas(tile, tile, tuple(BG))
            y0, x0 = 26 + (tile - 26 - small.shape[0]) // 2, (tile - small.shape[1]) // 2
            a = small[..., 3:4]
            img[y0:y0 + small.shape[0], x0:x0 + small.shape[1]] = small * a + BG * (1 - a)
            img[..., 3] = 1.0
            _img.fill_rect(img, 0, 0, tile, 26, (1, 1, 1, 1))
            _img.draw_text(img, 8, 6, "REFERENCE " + os.path.basename(p)[:40], color=(0.7, 0.1, 0.1, 1), scale=2)
            tiles.append(img)

        n = len(tiles)
        cols = cols or (n if n <= 3 else math.ceil(n / 2))
        rows = math.ceil(n / cols)
        gap, foot = 6, 30
        big = _img.canvas(rows * tile + (rows + 1) * gap + foot, cols * tile + (cols + 1) * gap, (0.2, 0.2, 0.22, 1))
        for i, t in enumerate(tiles):
            y, x = gap + (i // cols) * (tile + gap), gap + (i % cols) * (tile + gap)
            big[y:y + tile, x:x + tile] = t
        s = full_hi - full_lo
        info = "SIZE X %.4g  Y %.4g  Z %.4g   WIRE: %s" % (s.x, s.y, s.z, wire.upper())
        if focus:
            info += "   ZOOM"
        _img.draw_text(big, gap + 4, big.shape[0] - foot + 6, info, color=(1, 1, 1, 1), scale=2)
        _img.save_png(big, out)
        print("SHEET:", out)
    finally:
        for ob in temp_objs:
            bpy.data.objects.remove(ob, do_unlink=True)
        for me in temp_meshes:
            if me.users == 0:
                bpy.data.meshes.remove(me)
        c = bpy.data.objects.get("_mk_cam")
        if c is not None:
            cd = c.data
            bpy.data.objects.remove(c, do_unlink=True)
            bpy.data.cameras.remove(cd)
        for o, hide, col in saved_obj:
            try:
                o.hide_render, o.color = hide, col
            except ReferenceError:
                pass
        r.engine = saved["engine"]
        r.resolution_x, r.resolution_y, r.resolution_percentage = saved["rx"], saved["ry"], saved["pct"]
        r.film_transparent, r.filepath = saved["film"], saved["path"]
        r.image_settings.file_format, r.image_settings.color_mode = saved["fmt"], saved["mode"]
        scene.camera = saved["cam"]
        sh.light, sh.color_type = saved_sh["light"], saved_sh["color"]
        sh.show_object_outline, sh.show_cavity = saved_sh["outline"], saved_sh["cavity"]
        shutil.rmtree(tmp, ignore_errors=True)
    return out
