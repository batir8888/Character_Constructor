"""meshkit: полигональное моделирование «как в Edit Mode» поверх bmesh.

Работает только внутри Blender. Не зависит от контекста окна, режима и выделения,
поэтому одинаково ведёт себя в --background и в открытом Blender.

Главная идея: элементы выбираются по смыслу (направление нормали, координаты,
близость к точке, метка), а не по индексам. Каждая операция возвращает созданную
геометрию, и следующий шаг работает уже с ней.

    import meshkit as mk
    obj = mk.new_object("Box", "cube", size=(2, 1, 1))
    with mk.edit(obj) as m:
        top = m.faces(facing="+Z", expect=1)
        r = m.inset(top, 0.1)
        r = m.extrude(r.inner, -0.3)
        m.tag(r.top, "дно")
    mk.check(obj)

Все координаты в локальном пространстве объекта. new_object оставляет объект
в начале координат без поворота и масштаба, поэтому локальные координаты равны
мировым. Не двигай объект через obj.location, двигай геометрию.
"""
import math

import bmesh
import bpy
import numpy as np
from bmesh.types import BMEdge, BMFace, BMVert
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

_AXES = {"+X": (1, 0, 0), "-X": (-1, 0, 0), "+Y": (0, 1, 0), "-Y": (0, -1, 0),
         "+Z": (0, 0, 1), "-Z": (0, 0, -1)}


class MeshkitError(Exception):
    pass


class R(dict):
    """Результат операции: и словарь, и атрибуты (r.top, r["top"])."""
    __getattr__ = dict.__getitem__


def _dir(d):
    if isinstance(d, str):
        s = d.strip().upper()
        if len(s) == 1:
            s = "+" + s
        if s not in _AXES:
            raise MeshkitError(f"направление '{d}': нужно +X, -X, +Y, -Y, +Z, -Z или вектор")
        return Vector(_AXES[s])
    v = Vector(d)
    if v.length < 1e-12:
        raise MeshkitError("нулевой вектор направления")
    return v.normalized()


def _axis_index(a):
    return "XYZ".index(a.strip().upper()[-1])


def _center(e):
    if isinstance(e, BMVert):
        return e.co.copy()
    if isinstance(e, BMEdge):
        return (e.verts[0].co + e.verts[1].co) / 2
    return e.calc_center_median()


def _in_range(v, r):
    if r is None:
        return True
    if isinstance(r, (int, float)):
        return abs(v - r) <= 1e-4
    lo, hi = r
    return (lo is None or v >= lo - 1e-6) and (hi is None or v <= hi + 1e-6)


def _falloff(d, radius):
    if d >= radius:
        return 0.0
    t = 1.0 - (d / radius) ** 2
    return t * t


class Edit:
    """Сеанс правки меша. Используй через `with mk.edit(obj) as m:`."""

    def __init__(self, obj):
        if obj.type != "MESH":
            raise MeshkitError(f"'{obj.name}' не меш")
        if obj.mode == "EDIT":
            raise MeshkitError(f"'{obj.name}' открыт в Edit Mode: переключи в Object Mode")
        self.obj = obj
        self.bm = bmesh.new()
        self.bm.from_mesh(obj.data)
        base = self._basis_layer()
        if base is not None:  # то, что видно в Blender на базовой форме, это данные базового ключа
            for v in self.bm.verts:
                v.co = v[base]
        self._tags = {}
        self._fresh()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self._flush_tags()
            self.bm.normal_update()
            self._write()
        self.bm.free()
        return False

    def _basis_layer(self):
        keys = self.obj.data.shape_keys
        return self.bm.verts.layers.shape.get(keys.reference_key.name) if keys else None

    def _write(self):
        """Записать меш. Ключи формы пишутся явно: у каждой вершины сохраняется смещение ключа
        от базовой формы, у новых оно берётся от исходных. Один bmesh.to_mesh этого не гарантирует:
        после части операций (например, инсета без интерполяции) новые вершины ключа остаются
        на месте старых.
        """
        me, bm = self.obj.data, self.bm
        base = self._basis_layer()
        shapes = []
        if base is not None:
            ref = me.shape_keys.reference_key.name
            for kb in me.shape_keys.key_blocks:
                lay = bm.verts.layers.shape.get(kb.name)
                if kb.name == ref or lay is None:
                    continue
                co = np.empty((len(bm.verts), 3), np.float32)
                for i, v in enumerate(bm.verts):
                    co[i] = v[lay] if v.co == v[base] else v.co + (v[lay] - v[base])
                shapes.append((kb.name, co))
        bm.to_mesh(me)
        if base is not None:
            flat = np.empty(len(me.vertices) * 3, np.float32)
            me.vertices.foreach_get("co", flat)
            me.shape_keys.reference_key.data.foreach_set("co", flat)
            for name, co in shapes:
                me.shape_keys.key_blocks[name].data.foreach_set("co", co.ravel())
        me.update()

    # ------------------------------------------------------------ служебное

    def _fresh(self):
        bm = self.bm
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        bm.normal_update()

    @staticmethod
    def _flat(geom):
        """Развернуть вложенные списки (loop_cut и boundary_loops возвращают список петель)."""
        if geom is None:
            return
        if isinstance(geom, (BMVert, BMEdge, BMFace)):
            yield geom
            return
        if isinstance(geom, dict):
            raise MeshkitError("передан результат операции целиком: возьми нужную часть, например r.top, r.sides, "
                               "r.inner или r.edges")
        if isinstance(geom, (str, bytes)) or not hasattr(geom, "__iter__"):
            raise MeshkitError(f"ожидалась геометрия меша (вершины, рёбра, грани), а передано {geom!r}")
        for g in geom:
            yield from Edit._flat(g)

    @staticmethod
    def _valid(geom, kind=None):
        out, seen = [], set()
        for g in Edit._flat(geom):
            if g.is_valid and g not in seen and (kind is None or isinstance(g, kind)):
                seen.add(g)
                out.append(g)
        return out

    @staticmethod
    def _expect(out, expect, what):
        """Проверить число выбранных элементов и, если не совпало, показать, что выбралось."""
        if expect is None or len(out) == expect:
            return out
        lines = []
        for e in out[:12]:
            s = "(%.3g, %.3g, %.3g)" % tuple(_center(e))
            if isinstance(e, BMFace):
                s += " нормаль (%.2f, %.2f, %.2f)" % tuple(e.normal)
            lines.append("  " + s)
        if len(out) > 12:
            lines.append(f"  и ещё {len(out) - 12}")
        raise MeshkitError(f"{what}: ожидалось {expect}, а выбрано {len(out)}. Уточни tol, x/y/z, outer или of.\n"
                           + "\n".join(lines))

    def _need(self, geom, kind, what):
        out = self._valid(geom, kind)
        if not out:
            raise MeshkitError(f"{what}: пустой выбор. Проверь селектор через m.describe() или лист видов.")
        return out

    def _diag(self):
        vs = self.bm.verts
        if not vs:
            return 1.0
        lo = Vector((min(v.co.x for v in vs), min(v.co.y for v in vs), min(v.co.z for v in vs)))
        hi = Vector((max(v.co.x for v in vs), max(v.co.y for v in vs), max(v.co.z for v in vs)))
        return max((hi - lo).length, 1e-9)

    def _layer(self, seq, name, create=False):
        key = "mk_" + name
        lay = seq.layers.int.get(key)
        if lay is None and create:
            lay = seq.layers.int.new(key)
        return lay

    def _pool(self, seq, kind, of, tag):
        self._fresh()
        pool = list(seq) if of is None else self._valid(of, kind)
        if tag is not None:
            lay = self._layer(seq, tag)
            mem = self._tags.get(tag, ())
            pool = [e for e in pool if e in mem or (lay is not None and e[lay])]
        return pool

    def _spatial(self, elems, x, y, z, near, radius, where, extreme):
        if x is not None or y is not None or z is not None:
            keep = []
            for e in elems:
                c = _center(e)
                if _in_range(c.x, x) and _in_range(c.y, y) and _in_range(c.z, z):
                    keep.append(e)
            elems = keep
        if where is not None:
            elems = [e for e in elems if where(e)]
        if near is not None and elems:
            p = Vector(near)
            if radius is None:
                elems = [min(elems, key=lambda e: (_center(e) - p).length)]
            else:
                elems = [e for e in elems if (_center(e) - p).length <= radius]
        if extreme is not None and elems:
            d = _dir(extreme)
            vals = [_center(e).dot(d) for e in elems]
            top = max(vals)
            tol = max(1e-6, 1e-4 * self._diag())
            elems = [e for e, v in zip(elems, vals) if v >= top - tol]
        return elems

    # ------------------------------------------------------------ селекторы

    def faces(self, facing=None, tol=30.0, x=None, y=None, z=None, near=None, radius=None,
              extreme=None, tag=None, of=None, where=None, outer=None, expect=None):
        """Грани по смыслу. Все условия объединяются через «и».

        facing="+Z"   нормаль смотрит в эту сторону (допуск tol градусов)
        outer=True    только наружные: луч из центра грани по нормали уходит в пустоту.
                      ВАЖНО для полых тел (чашка, чайник, труба): внутренняя стенка напротив
                      тоже «смотрит в +X», и без outer=True facing выберет и её.
                      outer=False выбирает наоборот грани, смотрящие на другую геометрию.
        x/y/z         центр грани в диапазоне (lo, hi), None в границе = без ограничения;
                      число = ровно эта координата
        near, radius  ближайшая к точке грань; с radius все в радиусе
        extreme="+Z"  только самые крайние в этом направлении из оставшихся
        tag           грани с меткой (см. m.tag)
        of            искать только среди этой геометрии
        where         своя функция f(face) -> bool
        expect=N      ожидаемое число: если выбрано другое, ошибка со списком выбранного
        """
        if of is not None and not any(isinstance(g, BMFace) for g in self._valid(of)):
            of = self.faces_of(of, "all")  # дали рёбра или вершины: берём грани, целиком из них состоящие
        out = self._pool(self.bm.faces, BMFace, of, tag)
        if facing is not None:
            d, c = _dir(facing), math.cos(math.radians(tol))
            out = [f for f in out if f.normal.dot(d) >= c - 1e-6]
        out = self._spatial(out, x, y, z, near, radius, where, None)
        if outer is not None and out:
            from mathutils.bvhtree import BVHTree
            tree = BVHTree.FromBMesh(self.bm)
            eps = 1e-5 * self._diag()
            keep = []
            for f in out:
                c0 = f.calc_center_median()
                free = tree.ray_cast(c0 + f.normal * eps, f.normal)[0] is None
                if free == bool(outer):
                    keep.append(f)
            out = keep
        return self._expect(self._spatial(out, None, None, None, None, None, None, extreme), expect, "faces")

    def edges(self, along=None, tol=20.0, boundary=None, sharp=None, x=None, y=None, z=None,
              near=None, radius=None, extreme=None, tag=None, of=None, where=None, expect=None):
        """Рёбра по смыслу.

        along="Z"     ребро идёт вдоль оси (в любую сторону, допуск tol градусов)
        boundary      True только граничные (одна грань), False только внутренние
        sharp=30      угол между гранями не меньше стольки градусов
        Остальное как у faces(); координаты считаются по середине ребра.
        """
        if of is not None:  # грани превращаются в свои рёбра, вершины в рёбра между ними
            g = self._valid(of)
            vs = {v for v in g if isinstance(v, BMVert)}
            of = ([e for e in g if isinstance(e, BMEdge)] + self.edges_of([f for f in g if isinstance(f, BMFace)])
                  + [e for v in vs for e in v.link_edges if e.other_vert(v) in vs])
        out = self._pool(self.bm.edges, BMEdge, of, tag)
        if along is not None:
            d, c = _dir(along), math.cos(math.radians(tol))
            keep = []
            for e in out:
                v = e.verts[1].co - e.verts[0].co
                if v.length > 1e-12 and abs(v.normalized().dot(d)) >= c - 1e-6:
                    keep.append(e)
            out = keep
        if boundary is not None:
            out = [e for e in out if e.is_boundary == bool(boundary)]
        if sharp is not None:
            a = math.radians(sharp)
            out = [e for e in out if len(e.link_faces) == 2 and e.calc_face_angle(0.0) >= a - 1e-6]
        return self._expect(self._spatial(out, x, y, z, near, radius, where, extreme), expect, "edges")

    def verts(self, boundary=None, x=None, y=None, z=None, near=None, radius=None,
              extreme=None, tag=None, of=None, where=None, expect=None):
        """Вершины по смыслу. Параметры как у faces()."""
        if of is not None:
            of = self.verts_of(of)
        out = self._pool(self.bm.verts, BMVert, of, tag)
        if boundary is not None:
            out = [v for v in out if v.is_boundary == bool(boundary)]
        return self._expect(self._spatial(out, x, y, z, near, radius, where, extreme), expect, "verts")

    def verts_of(self, geom):
        """Все вершины, входящие в данную геометрию."""
        out, seen = [], set()
        for g in self._valid(geom):
            for v in ([g] if isinstance(g, BMVert) else g.verts):
                if v not in seen:
                    seen.add(v)
                    out.append(v)
        return out

    def edges_of(self, faces):
        """Все рёбра данных граней."""
        out, seen = [], set()
        for f in self._valid(faces, BMFace):
            for e in f.edges:
                if e not in seen:
                    seen.add(e)
                    out.append(e)
        return out

    def faces_of(self, geom, mode="any"):
        """Грани, касающиеся вершин/рёбер (mode="any") или целиком из них состоящие ("all")."""
        vs = set(self.verts_of(geom))
        out, seen = [], set()
        for v in vs:
            for f in v.link_faces:
                if f in seen:
                    continue
                seen.add(f)
                if mode == "any" or all(fv in vs for fv in f.verts):
                    out.append(f)
        return out

    def border(self, faces):
        """Контур области граней: рёбра, у которых в области ровно одна грань."""
        fs = set(self._valid(faces, BMFace))
        return [e for e in self.edges_of(fs) if sum(1 for f in e.link_faces if f in fs) == 1]

    def between(self, faces_a, faces_b):
        """Рёбра на стыке двух наборов граней."""
        a, b = set(self._valid(faces_a, BMFace)), set(self._valid(faces_b, BMFace))
        return [e for e in self.edges_of(a) if any(f in b for f in e.link_faces)]

    def grow(self, faces, steps=1):
        """Расширить область граней на соседей (Ctrl+Num+)."""
        fs = set(self._valid(faces, BMFace))
        for _ in range(steps):
            fs |= {f for g in list(fs) for v in g.verts for f in v.link_faces}
        return list(fs)

    def linked(self, elem):
        """Весь связный кусок меша, в который входит элемент (L). Возвращает грани."""
        start = self.verts_of(elem)
        seen, stack = set(start), list(start)
        while stack:
            v = stack.pop()
            for e in v.link_edges:
                o = e.other_vert(v)
                if o not in seen:
                    seen.add(o)
                    stack.append(o)
        return self.faces_of(list(seen), "all")

    def loop(self, edge):
        """Петля рёбер через данное ребро (Alt+клик). Идёт по квадам; у граничного ребра идёт по границе."""
        edge = self._need(edge, BMEdge, "loop")[0]

        def step(e, v):
            if e.is_boundary:
                nxt = [e2 for e2 in v.link_edges if e2 is not e and e2.is_boundary]
                return nxt[0] if len(nxt) == 1 else None
            if len(v.link_edges) != 4:
                return None
            fs = set(e.link_faces)
            for e2 in v.link_edges:
                if e2 is not e and not (set(e2.link_faces) & fs):
                    return e2
            return None

        out, seen = [edge], {edge}
        for i, start in enumerate(edge.verts):
            e, v = edge, start
            while True:
                n = step(e, v)
                if n is None or n in seen:
                    break
                seen.add(n)
                out.append(n) if i else out.insert(0, n)
                v, e = n.other_vert(v), n
        return out

    def _ring(self, edge, a=None):
        """Кольцо рёбер с согласованной ориентацией: [(ребро, va, vb), ...]."""
        a = a if a is not None else edge.verts[0]
        b = edge.other_vert(a)
        out, seen = [(edge, a, b)], {edge}
        for i, f0 in enumerate(list(edge.link_faces)[:2]):
            e, va, vb, f = edge, a, b, f0
            while f is not None and len(f.verts) == 4:
                opp = next(x for x in f.edges if va not in x.verts and vb not in x.verts)
                if opp in seen:
                    break
                na = next(x.other_vert(va) for x in f.edges if va in x.verts and x is not e)
                nb = opp.other_vert(na)
                seen.add(opp)
                out.append((opp, na, nb)) if i else out.insert(0, (opp, na, nb))
                nf = [x for x in opp.link_faces if x is not f]
                e, va, vb, f = opp, na, nb, (nf[0] if len(nf) == 1 else None)
        return out

    def ring(self, edge):
        """Кольцо рёбер через данное ребро (Ctrl+Alt+клик): параллельные рёбра поперёк полосы квадов."""
        edge = self._need(edge, BMEdge, "ring")[0]
        return [e for e, _, _ in self._ring(edge)]

    def boundary_loops(self):
        """Все открытые контуры (дыры и края). Список списков рёбер, от нижнего к верхнему по Z."""
        self._fresh()
        left = {e for e in self.bm.edges if e.is_boundary}
        loops = []
        while left:
            e = next(iter(left))
            lp = self.loop(e)
            left -= set(lp)
            left.discard(e)
            loops.append(lp)
        loops.sort(key=lambda lp: self.center(lp).z)
        return loops

    def hole(self, near):
        """Открытый контур, ближайший к точке."""
        loops = self.boundary_loops()
        if not loops:
            raise MeshkitError("hole: в меше нет открытых контуров")
        p = Vector(near)
        return min(loops, key=lambda lp: (self.center(lp) - p).length)

    def center(self, geom):
        """Центр (среднее вершин) геометрии."""
        vs = self.verts_of(geom)
        if not vs:
            raise MeshkitError("center: пустой выбор")
        return sum((v.co for v in vs), Vector()) / len(vs)

    def bounds(self, geom=None):
        """Габариты (lo, hi) геометрии или всего меша."""
        vs = self.verts_of(geom) if geom is not None else list(self.bm.verts)
        if not vs:
            raise MeshkitError("bounds: пустой выбор")
        return (Vector((min(v.co.x for v in vs), min(v.co.y for v in vs), min(v.co.z for v in vs))),
                Vector((max(v.co.x for v in vs), max(v.co.y for v in vs), max(v.co.z for v in vs))))

    # ------------------------------------------------------------ метки

    def _seq(self, g):
        return self.bm.faces if isinstance(g, BMFace) else self.bm.edges if isinstance(g, BMEdge) else self.bm.verts

    def tag(self, geom, name):
        """Поставить именованную метку на грани, рёбра или вершины.

        Метка сохраняется в меше (атрибут mk_<имя>) и доступна в следующих сеансах
        через m.faces(tag=...), а лист видов умеет подсвечивать её красным.
        """
        for g in self._valid(geom):
            lay = self._layer(self._seq(g), name)
            if lay is not None:
                g[lay] = 1
            else:  # новый слой нельзя создать посреди сеанса: это обнуляет все ссылки на элементы
                self._tags.setdefault(name, set()).add(g)
        return geom

    def untag(self, name, geom=None):
        """Снять метку со всей геометрии или с указанной."""
        if geom is None:
            self._tags.pop(name, None)
        else:
            self._tags.get(name, set()).difference_update(self._valid(geom))
        for seq, kind in ((self.bm.verts, BMVert), (self.bm.edges, BMEdge), (self.bm.faces, BMFace)):
            lay = self._layer(seq, name)
            if lay is not None:
                for g in (seq if geom is None else self._valid(geom, kind)):
                    g[lay] = 0

    def _flush_tags(self):
        bm = self.bm
        for seq in (bm.verts, bm.edges, bm.faces):
            seq.index_update()
        todo = []
        for name, elems in self._tags.items():
            for kind, attr in ((BMVert, "verts"), (BMEdge, "edges"), (BMFace, "faces")):
                idx = [e.index for e in elems if e.is_valid and isinstance(e, kind)]
                if idx:
                    todo.append((name, attr, idx))
        for name, attr, idx in todo:
            seq = getattr(bm, attr)
            lay = self._layer(seq, name, create=True)
            seq.ensure_lookup_table()
            for i in idx:
                seq[i][lay] = 1
        self._tags = {}

    # ------------------------------------------------------------ создание геометрии

    def _fix_winding(self, new_faces):
        """Согласовать направление новых граней с соседями."""
        new = set(self._valid(new_faces, BMFace))
        pending, guard = set(new), 0
        while pending and guard < 4:
            guard += 1
            for f in list(pending):
                for l in f.loops:
                    for l2 in l.link_loops:
                        if l2.face in pending:
                            continue
                        if l2.vert is l.vert:
                            f.normal_flip()
                        pending.discard(f)
                        break
                    if f not in pending:
                        break
        self.bm.normal_update()

    def extrude(self, faces, dist=None, offset=None, along="average", individual=False):
        """Экструд граней (E).

        dist           расстояние вдоль нормали (отрицательное = внутрь)
        offset         или явный вектор смещения
        along          "average": вся область по средней нормали; "vertex": каждая вершина
                       по своей нормали (оболочка равной толщины на кривой поверхности)
        individual     каждая грань отдельно по своей нормали
        Возвращает R(top=новые грани-крышки, sides=боковые грани, verts=новые вершины).
        """
        bm = self.bm
        faces = self._need(faces, BMFace, "extrude")
        if dist is None and offset is None:
            raise MeshkitError("extrude: задай dist или offset")
        bm.normal_update()
        names = self._tags_of(faces)
        if individual:
            top = bmesh.ops.extrude_discrete_faces(bm, faces=faces)["faces"]
            for f in top:
                f.normal_update()
                d = Vector(offset) if offset is not None else f.normal * dist
                for v in f.verts:
                    v.co += d
            new_verts = self.verts_of(top)
        else:
            avg = sum((f.normal * f.calc_area() for f in faces), Vector())
            ret = bmesh.ops.extrude_face_region(bm, geom=faces)
            top = [g for g in ret["geom"] if isinstance(g, BMFace)]
            new_verts = [g for g in ret["geom"] if isinstance(g, BMVert)]
            left = [f for f in faces if f.is_valid]
            if left:
                # "FACES" убирает и внутренние рёбра/вершины области; контур держат боковые грани
                bmesh.ops.delete(bm, geom=left, context="FACES")
            if offset is not None:
                for v in new_verts:
                    v.co += Vector(offset)
            elif along == "vertex":
                ts = set(top)
                for f in top:
                    f.normal_update()
                moves = []
                for v in new_verts:
                    ns = [f.normal for f in v.link_faces if f in ts]
                    n = sum(ns, Vector())
                    if n.length < 1e-9:
                        n = avg
                    n.normalize()
                    k = sum(n.dot(x) for x in ns) / max(len(ns), 1)
                    moves.append((v, n * (dist / max(k, 0.3))))
                for v, d in moves:
                    v.co += d
            else:
                if avg.length < 1e-9:
                    raise MeshkitError("extrude: средняя нормаль нулевая (грани смотрят в разные стороны). "
                                       "Используй along='vertex' или offset.")
                d = avg.normalized() * dist
                for v in new_verts:
                    v.co += d
        ts = set(top)
        sides = list({f for v in new_verts for f in v.link_faces if f not in ts})
        for name in names:  # метка исходных граней переходит на весь выступ
            self.tag(top + sides, name)
        bm.normal_update()
        return R(top=top, sides=sides, verts=new_verts)

    def extrude_along(self, faces, path, scale=1.0, circle=False):
        """Вытянуть выступ вдоль осевой линии: носик, ручка, рог, конечность, хвост.

        path     точки, через которые пройдёт ЦЕНТР сечения, по порядку от тела наружу
                 (без стартовой точки: она равна центру выбранных граней)
        scale    размер сечения в каждой точке относительно исходного: число или список
                 той же длины, что path (например [1, 0.8, 0.5] для сужения)
        circle   True делает сечение круглым уже на первом шаге

        Сечение само поворачивается перпендикулярно линии, вручную крутить крышку не надо.
        Изгиб получается плавным, если точек 4 и больше и соседние звенья отличаются
        по направлению не сильнее чем на 30-40 градусов.
        Возвращает R(top=крышка на конце, sides=все боковые грани, verts=вершины крышки).
        """
        faces = self._need(faces, BMFace, "extrude_along")
        pts = [Vector(p) for p in path]
        if not pts:
            raise MeshkitError("extrude_along: пустой path")
        scales = [scale] * len(pts) if isinstance(scale, (int, float)) else list(scale)
        if len(scales) != len(pts):
            raise MeshkitError(f"extrude_along: в scale {len(scales)} значений, а точек в path {len(pts)}")
        self.bm.normal_update()
        d_prev = sum((f.normal * f.calc_area() for f in faces), Vector())
        c = self.center(self.border(faces) or faces)
        if d_prev.length < 1e-9:
            d_prev = pts[0] - c
        d_prev.normalize()
        if (pts[0] - c).dot(d_prev) <= 0:
            print("WARN extrude_along: первая точка path лежит позади выбранных граней (внутри тела). "
                  "Проверь координаты: путь должен уходить наружу по нормали граней.")
        cur, s_prev, sides = faces, 1.0, []
        for i, p in enumerate(pts):
            seg = p - c
            if seg.length < 1e-9:
                raise MeshkitError(f"extrude_along: точка {i} совпадает с предыдущей")
            r = self.extrude(cur, offset=seg)
            d_in = seg.normalized()
            d_new = d_in if i == len(pts) - 1 else (d_in + (pts[i + 1] - p).normalized())
            if d_new.length < 1e-6:
                d_new = d_in
            d_new.normalize()
            ring = self.verts_of(r.top)
            pivot = self.center(self.border(r.top))
            rot = d_prev.rotation_difference(d_new).to_matrix()
            k = scales[i] / s_prev
            for v in ring:
                v.co = pivot + (rot @ (v.co - pivot)) * k
            # выровнять сечение в плоскость, перпендикулярную линии
            for v in ring:
                v.co -= d_new * (v.co - pivot).dot(d_new)
            if circle and i == 0:
                self.circle(self.border(r.top))
            shift = p - self.center(self.border(r.top))
            for v in ring:
                v.co += shift
            sides += r.sides
            cur, c, d_prev, s_prev = r.top, p, d_new, scales[i]
        self.bm.normal_update()
        return R(top=cur, sides=[f for f in sides if f.is_valid], verts=self.verts_of(cur))

    def bridge_faces(self, faces_a, faces_b):
        """Соединить две площадки туннелем или дужкой: грани удаляются, их контуры сшиваются мостом.

        Так замыкается ручка (конец выступа + площадка на теле) и делается сквозное отверстие
        (две площадки на противоположных стенках). В контурах должно быть одинаковое число рёбер.
        Возвращает новые грани.
        """
        fa = self._need(faces_a, BMFace, "bridge_faces (первая площадка)")
        fb = self._need(faces_b, BMFace, "bridge_faces (вторая площадка)")
        if set(fa) & set(fb):
            raise MeshkitError("bridge_faces: площадки пересекаются")
        names = self._tags_of(fa + fb)
        ea, eb = self.border(fa), self.border(fb)
        if set(self.verts_of(fa)) & set(self.verts_of(fb)):
            raise MeshkitError("bridge_faces: площадки соприкасаются (общие вершины). Мост пришьёт кусок меша к самому "
                               "себе. Оставь между площадками хотя бы один ряд граней.")
        bmesh.ops.delete(self.bm, geom=fa + fb, context="FACES")
        ea, eb = [e for e in ea if e.is_valid], [e for e in eb if e.is_valid]
        new = self.bridge(ea, eb)
        for name in names:
            self.tag(new, name)
        return new

    def cleanup(self):
        """Убрать мусор: рёбра без граней и одиночные вершины. Возвращает число удалённых элементов."""
        bm = self.bm
        wire = [e for e in bm.edges if not e.link_faces]
        if wire:
            bmesh.ops.delete(bm, geom=wire, context="EDGES")
        loose = [v for v in bm.verts if not v.link_faces]
        if loose:
            bmesh.ops.delete(bm, geom=loose, context="VERTS")
        return len(wire) + len(loose)

    def _tags_of(self, geom):
        """Имена меток, которые стоят хотя бы на одном из элементов."""
        geom = self._valid(geom)
        names = {n for n, s in self._tags.items() if any(g in s for g in geom)}
        for g in geom[:1]:
            seq = self._seq(g)
            for key in seq.layers.int.keys():
                if key.startswith("mk_"):
                    lay = seq.layers.int[key]
                    if any(x[lay] for x in geom if isinstance(x, type(g))):
                        names.add(key[3:])
        return names

    def extrude_edges(self, edges, offset):
        """Экструд открытых рёбер (E на границе): вытягивает полосу граней. Возвращает R(edges, faces, verts)."""
        bm = self.bm
        edges = self._need(edges, BMEdge, "extrude_edges")
        ret = bmesh.ops.extrude_edge_only(bm, edges=edges)
        nv = [g for g in ret["geom"] if isinstance(g, BMVert)]
        ne = [g for g in ret["geom"] if isinstance(g, BMEdge)]
        nf = [g for g in ret["geom"] if isinstance(g, BMFace)]
        for v in nv:
            v.co += Vector(offset)
        self._fix_winding(nf)
        return R(edges=ne, faces=nf, verts=nv)

    def inset(self, faces, thickness, depth=0.0, individual=False):
        """Инсет (I). Возвращает R(inner=внутренние грани, rim=кольцо новых граней)."""
        faces = self._need(faces, BMFace, "inset")
        # use_interpolate: UV, веса и ключи формы новых вершин берутся по их месту на грани, а не от угла
        if individual:
            ret = bmesh.ops.inset_individual(self.bm, faces=faces, thickness=thickness, depth=depth,
                                             use_even_offset=True, use_interpolate=True)
        else:
            ret = bmesh.ops.inset_region(self.bm, faces=faces, thickness=thickness, depth=depth,
                                         use_even_offset=True, use_boundary=True, use_interpolate=True)
        self.bm.normal_update()
        return R(inner=[f for f in faces if f.is_valid], rim=list(ret["faces"]))

    def bevel(self, geom, width, segments=1, profile=0.5, verts=False):
        """Фаска (Ctrl+B) по рёбрам; verts=True скашивает вершины. Возвращает R(faces, edges, verts)."""
        geom = self._need(geom, None, "bevel")
        ret = bmesh.ops.bevel(self.bm, geom=geom, offset=width, offset_type="OFFSET", segments=segments,
                              profile=profile, affect="VERTICES" if verts else "EDGES", clamp_overlap=True)
        self.bm.normal_update()
        return R(faces=list(ret["faces"]), edges=list(ret["edges"]), verts=list(ret["verts"]))

    def _cut_once(self, edge, pa, pb, factor):
        """Один разрез кольца. pa, pb это координаты концов стартового ребра (от какого конца считать factor)."""
        bm = self.bm
        a = min(edge.verts, key=lambda v: (v.co - pa).length)
        # subdivide_edges обнуляет ссылки на вершины (рёбра и грани живут), поэтому запоминаем координаты
        ring, percents = [], {}
        for e, va, vb in self._ring(edge, a):
            ring.append((e, va.co.copy(), vb.co.copy()))
            percents[e] = factor if e.verts[0] is va else 1.0 - factor
        # edge_percents ставит разрез сразу в нужную долю, и UV, веса, ключи интерполируются там же
        bmesh.ops.subdivide_edges(bm, edges=[e for e, _, _ in ring], cuts=1, use_grid_fill=True,
                                  edge_percents=percents)
        mids, first = set(), None
        for e, ca, cb in ring:
            cut_at = ca.lerp(cb, factor)
            nv = min(e.verts, key=lambda v: (v.co - cut_at).length)
            nv.co = cut_at
            mids.add(nv)
            if e is edge:
                first = nv
        cut = [e for v in mids for e in v.link_edges if e.other_vert(v) in mids]
        return list(dict.fromkeys(cut)), first

    def loop_cut(self, edge, cuts=1, factor=0.5):
        """Петлевой разрез (Ctrl+R) поперёк кольца, в которое входит ребро.

        factor (при cuts=1) это положение разреза вдоль ребра: 0 у конца с меньшей
        координатой по главной оси ребра, 1 у конца с большей.
        При cuts>1 разрезы распределяются равномерно.
        Возвращает список петель, каждая это список рёбер (от меньшей координаты к большей).

        После разреза старые ссылки на ВЕРШИНЫ недействительны (особенность bmesh):
        выбери их заново. Ссылки на рёбра и грани остаются рабочими.
        """
        edge = self._need(edge, BMEdge, "loop_cut")[0]
        v0, v1 = edge.verts
        d = v1.co - v0.co
        ax = max(range(3), key=lambda i: abs(d[i]))
        pa, pb = (v0.co.copy(), v1.co.copy()) if d[ax] >= 0 else (v1.co.copy(), v0.co.copy())
        loops = []
        for k in range(cuts):
            f = factor if cuts == 1 else 1.0 / (cuts - k + 1)
            cut, nv = self._cut_once(edge, pa, pb, f)
            loops.append(cut)
            if k < cuts - 1:
                edge = min(nv.link_edges, key=lambda e: (e.other_vert(nv).co - pb).length)
                pa = nv.co.copy()
        self.bm.normal_update()
        return loops

    def slice(self, x=None, y=None, z=None, co=None, no=None, of=None):
        """Разрез плоскостью (Bisect/Knife по прямой). m.slice(z=0.3) режет меш на высоте 0.3.

        Для произвольной плоскости задай co (точка) и no (нормаль). of ограничивает область.
        Возвращает новые рёбра разреза.
        """
        bm = self.bm
        given = [(i, v) for i, v in enumerate((x, y, z)) if v is not None]
        if co is None:
            if len(given) != 1:
                raise MeshkitError("slice: задай ровно одну из x/y/z или пару co+no")
            i, v = given[0]
            co, no = Vector(), Vector()
            co[i], no[i] = v, 1.0
        if of is None:
            geom = list(bm.verts) + list(bm.edges) + list(bm.faces)
        else:
            fs = self._valid(of, BMFace)
            geom = self.verts_of(fs) + self.edges_of(fs) + fs
        ret = bmesh.ops.bisect_plane(bm, geom=geom, dist=1e-6, plane_co=Vector(co), plane_no=Vector(no),
                                     clear_inner=False, clear_outer=False)
        bm.normal_update()
        return [g for g in ret["geom_cut"] if isinstance(g, BMEdge)]

    def halve(self, axis="X", keep="+"):
        """Оставить половину меша по плоскости axis=0 (подготовка к Mirror). Вершины шва ложатся ровно в 0."""
        bm = self.bm
        i = _axis_index(axis)
        no = Vector()
        no[i] = 1.0
        geom = list(bm.verts) + list(bm.edges) + list(bm.faces)
        bmesh.ops.bisect_plane(bm, geom=geom, dist=1e-6, plane_co=Vector(), plane_no=no,
                               clear_inner=(keep == "+"), clear_outer=(keep != "+"))
        for v in bm.verts:
            if abs(v.co[i]) < 1e-5:
                v.co[i] = 0.0
        bm.normal_update()

    def bridge(self, edges_a, edges_b):
        """Мост между двумя контурами рёбер (Bridge Edge Loops). Возвращает новые грани."""
        ea = self._need(edges_a, BMEdge, "bridge (первый контур)")
        eb = self._need(edges_b, BMEdge, "bridge (второй контур)")
        if set(self.verts_of(ea)) & set(self.verts_of(eb)):
            raise MeshkitError("bridge: контуры соприкасаются (общие вершины). Мост пришьёт кусок меша к самому себе "
                               "и даст одностороннюю поверхность. Оставь между площадками или дырами хотя бы один ряд граней.")
        if len(ea) != len(eb):
            print(f"WARN bridge: в контурах разное число рёбер ({len(ea)} и {len(eb)}), появятся треугольники. "
                  "Лучше сначала выровнять число сегментов.")
        ret = bmesh.ops.bridge_loops(self.bm, edges=ea + eb)
        self._fix_winding(ret["faces"])
        return list(ret["faces"])

    def _ordered_verts(self, edges):
        edges = list(edges)
        es = set(edges)
        v = edges[0].verts[0]
        out, e = [v], edges[0]
        while True:
            v = e.other_vert(v)
            if v is out[0]:
                break
            out.append(v)
            nxt = [x for x in v.link_edges if x in es and x is not e]
            if not nxt:
                break
            e = nxt[0]
        return out

    def cap(self, edges, mode="strip"):
        """Закрыть замкнутый контур (F / Grid Fill).

        "strip"  полосы квадов поперёк (нужно чётное число рёбер). Чистые квады, годится под Subdivision.
        "ngon"   одна многоугольная грань. Для плоских торцов без Subdivision.
        "fan"    веер треугольников из центра. Даёт полюс, избегай под Subdivision.
        Возвращает новые грани.
        """
        bm = self.bm
        edges = self._need(edges, BMEdge, "cap")
        if mode == "strip":
            vs = self._ordered_verts(edges)
            n = len(vs)
            if n != len(edges) or n % 2 or n < 4:
                raise MeshkitError(f"cap strip: нужен один замкнутый контур с чётным числом рёбер, а тут {len(edges)}. "
                                   "Возьми mode='ngon' или добавь сегмент.")
            faces = []
            for i in range(n // 2 - 1):
                faces.append(bm.faces.new((vs[i], vs[i + 1], vs[n - 2 - i], vs[n - 1 - i])))
        else:
            faces = list(bmesh.ops.edgeloop_fill(bm, edges=edges)["faces"])
            if not faces:
                raise MeshkitError("cap: контур не замкнут или уже закрыт")
            if mode == "fan":
                faces = list(bmesh.ops.poke(bm, faces=faces)["faces"])
        self._fix_winding(faces)
        return faces

    def face(self, verts):
        """Создать грань по вершинам (F)."""
        f = self.bm.faces.new(self._need(verts, BMVert, "face"))
        self._fix_winding([f])
        return f

    def connect(self, v1, v2):
        """Соединить две вершины ребром через грань (J). Возвращает новые рёбра."""
        ret = bmesh.ops.connect_vert_pair(self.bm, verts=self._valid([v1, v2], BMVert))
        return list(ret["edges"])

    def subdivide(self, geom=None, cuts=1, smooth=0.0):
        """Подразделить грани или рёбра (Subdivide). Без аргумента подразделяет весь меш."""
        bm = self.bm
        if geom is None:
            edges = list(bm.edges)
        else:
            g = self._valid(geom)
            edges = [e for e in g if isinstance(e, BMEdge)] + self.edges_of([f for f in g if isinstance(f, BMFace)])
        bmesh.ops.subdivide_edges(bm, edges=list(dict.fromkeys(edges)), cuts=cuts, use_grid_fill=True, smooth=smooth)
        bm.normal_update()

    def spin(self, geom, axis="Z", angle=360.0, steps=16, center=(0, 0, 0)):
        """Тело вращения из профиля (Spin). При 360° шов сваривается. Возвращает новые грани."""
        bm = self.bm
        geom = self._need(geom, None, "spin")
        before = set(bm.faces)
        bmesh.ops.spin(bm, geom=geom, cent=Vector(center), axis=_dir(axis), angle=math.radians(angle),
                       steps=steps, use_duplicate=False)
        if abs(angle) >= 359.999:
            bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=1e-5 * self._diag())
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        bm.normal_update()
        return [f for f in bm.faces if f not in before]

    # ------------------------------------------------------------ удаление и слияние

    def delete(self, geom, only_faces=False):
        """Удалить (X). Тип берётся по первому элементу. only_faces оставляет рёбра и вершины граней."""
        geom = self._valid(geom)
        if not geom:
            return
        k = type(geom[0])
        geom = [g for g in geom if isinstance(g, k)]
        ctx = ("FACES_ONLY" if only_faces else "FACES") if k is BMFace else "EDGES" if k is BMEdge else "VERTS"
        bmesh.ops.delete(self.bm, geom=geom, context=ctx)

    def dissolve(self, geom):
        """Растворить (Ctrl+X): убрать рёбра/вершины/границы граней без дыр."""
        geom = self._valid(geom)
        if not geom:
            return
        k = type(geom[0])
        geom = [g for g in geom if isinstance(g, k)]
        if k is BMEdge:
            bmesh.ops.dissolve_edges(self.bm, edges=geom, use_verts=True)
        elif k is BMVert:
            bmesh.ops.dissolve_verts(self.bm, verts=geom)
        else:
            bmesh.ops.dissolve_faces(self.bm, faces=geom)
        self.bm.normal_update()

    def merge(self, geom=None, dist=1e-4):
        """Сварить вершины ближе dist (Merge by Distance). Возвращает число убранных."""
        vs = self.verts_of(geom) if geom is not None else list(self.bm.verts)
        n = len(self.bm.verts)
        bmesh.ops.remove_doubles(self.bm, verts=vs, dist=dist)
        self.bm.normal_update()
        return n - len(self.bm.verts)

    def collapse(self, geom, at=None):
        """Схлопнуть вершины в одну точку (M > At Center)."""
        vs = self._need(self.verts_of(geom), BMVert, "collapse")
        bmesh.ops.pointmerge(self.bm, verts=vs, merge_co=Vector(at) if at is not None else self.center(vs))

    def recalc_normals(self):
        """Пересчитать нормали наружу (Shift+N)."""
        bmesh.ops.recalc_face_normals(self.bm, faces=list(self.bm.faces))
        self.bm.normal_update()

    def flip(self, faces):
        for f in self._valid(faces, BMFace):
            f.normal_flip()

    def tris_to_quads(self, faces=None, angle=40.0):
        """Собрать треугольники в квады (Alt+J). angle это допуск по излому и по форме квада в градусах;
        пары, из которых выйдет слишком кривой квад, остаются треугольниками."""
        fs = self._valid(faces, BMFace) if faces is not None else list(self.bm.faces)
        try:
            bmesh.ops.join_triangles(self.bm, faces=fs, angle_face_threshold=math.radians(angle),
                                     angle_shape_threshold=math.radians(angle))
        except TypeError:
            bmesh.ops.join_triangles(self.bm, faces=fs)
        self.bm.normal_update()

    # ------------------------------------------------------------ трансформации

    def move(self, geom, offset=None, dist=None, falloff=None):
        """Сдвиг (G). offset это вектор; dist двигает каждую вершину по её нормали (Alt+S).

        falloff=радиус включает пропорциональное редактирование: соседние вершины
        тянутся следом с плавным затуханием.
        """
        vs = self._need(self.verts_of(geom), BMVert, "move")
        if dist is not None:
            self.bm.normal_update()
            for v, n in [(v, v.normal.copy()) for v in vs]:
                v.co += n * dist
            return
        off = Vector(offset)
        if falloff:
            sel = set(vs)
            pts = [v.co.copy() for v in vs]
            for v in self.bm.verts:
                if v in sel:
                    continue
                d = min((v.co - p).length for p in pts)
                w = _falloff(d, falloff)
                if w > 0:
                    v.co += off * w
        for v in vs:
            v.co += off

    def scale(self, geom, factor, pivot=None):
        """Масштаб (S). factor это число или (sx, sy, sz); pivot по умолчанию центр выбора."""
        vs = self._need(self.verts_of(geom), BMVert, "scale")
        p = Vector(pivot) if pivot is not None else self.center(vs)
        f = Vector((factor,) * 3) if isinstance(factor, (int, float)) else Vector(factor)
        for v in vs:
            d = v.co - p
            v.co = p + Vector((d.x * f.x, d.y * f.y, d.z * f.z))

    def rotate(self, geom, axis, angle, pivot=None):
        """Поворот (R) на angle градусов вокруг оси; pivot по умолчанию центр выбора."""
        vs = self._need(self.verts_of(geom), BMVert, "rotate")
        p = Vector(pivot) if pivot is not None else self.center(vs)
        m = Matrix.Rotation(math.radians(angle), 3, _dir(axis))
        for v in vs:
            v.co = p + m @ (v.co - p)

    def align(self, geom, x=None, y=None, z=None):
        """Выставить координату всем вершинам (S + ось + 0): m.align(verts, z=0.5)."""
        for v in self.verts_of(geom):
            if x is not None:
                v.co.x = x
            if y is not None:
                v.co.y = y
            if z is not None:
                v.co.z = z

    def circle(self, geom, radius=None):
        """Разложить вершины контура по окружности (LoopTools > Circle). Нужно для круглых отверстий."""
        vs = self._need(self.verts_of(geom), BMVert, "circle")
        c = self.center(vs)
        n = Vector()
        for i in range(len(vs)):
            for j in range(i + 1, len(vs)):
                k = (vs[i].co - c).cross(vs[j].co - c)
                n += k if k.dot(n) >= 0 else -k
        if n.length < 1e-12:
            raise MeshkitError("circle: вершины лежат на одной прямой")
        n.normalize()
        u = (vs[0].co - c)
        u = (u - n * u.dot(n)).normalized()
        w = n.cross(u)
        flat = [(v, (v.co - c) - n * (v.co - c).dot(n)) for v in vs]
        r = radius if radius is not None else sum(p.length for _, p in flat) / len(flat)
        order = sorted(flat, key=lambda t: math.atan2(t[1].dot(w), t[1].dot(u)))
        a0 = math.atan2(order[0][1].dot(w), order[0][1].dot(u))
        for i, (v, _) in enumerate(order):
            a = a0 + 2 * math.pi * i / len(order)
            v.co = c + (u * math.cos(a) + w * math.sin(a)) * r

    def crease(self, edges, value=1.0):
        """Вес складки для Subdivision (Shift+E)."""
        lay = self.bm.edges.layers.float.get("crease_edge") or self.bm.edges.layers.float.new("crease_edge")
        for e in self._valid(edges, BMEdge):
            e[lay] = value

    # ------------------------------------------------------------ кисти (аналог Sculpt Mode)

    def _brush(self, center, radius, symmetry):
        """[(вершина, вес, знак)] для кисти; при симметрии вторая кисть зеркальна, знак = -1."""
        c = Vector(center)
        out = {}
        for v in self.bm.verts:
            w = _falloff((v.co - c).length, radius)
            if w > 0:
                out[v] = [(w, 1)]
        if symmetry:
            i = _axis_index(symmetry)
            c2 = c.copy()
            c2[i] = -c2[i]
            for v in self.bm.verts:
                w = _falloff((v.co - c2).length, radius)
                if w > 0:
                    out.setdefault(v, []).append((w, -1))
        return out

    @staticmethod
    def _points(center):
        if center and isinstance(center[0], (int, float)):
            return [center]
        return list(center)

    def grab(self, center, radius, offset, symmetry=None):
        """Кисть Grab: потянуть область вокруг center на offset с плавным затуханием.

        symmetry="X" зеркально повторяет мазок. Вершины на плоскости симметрии с неё не уходят.
        """
        off = Vector(offset)
        i = _axis_index(symmetry) if symmetry else None
        for v, hits in self._brush(center, radius, symmetry).items():
            tot, acc = 0.0, Vector()
            for w, sign in hits:
                o = off.copy()
                if sign < 0:
                    o[i] = -o[i]
                acc += o * w
                tot += w
            v.co += acc / tot * max(w for w, _ in hits)

    def inflate(self, center, radius, amount, symmetry=None):
        """Кисть Inflate/Draw: выдавить вдоль нормалей (amount<0 вдавить). center может быть списком точек (мазок)."""
        for c in self._points(center):
            self.bm.normal_update()
            for v, hits in self._brush(c, radius, symmetry).items():
                v.co += v.normal * amount * max(w for w, _ in hits)

    def smooth(self, center=None, radius=None, strength=0.5, iterations=1, symmetry=None, of=None):
        """Кисть Smooth. Без center сглаживает весь меш или геометрию `of`."""
        if center is None:
            vs = self.verts_of(of) if of is not None else list(self.bm.verts)
            targets = [{v: 1.0 for v in vs}]
        else:
            targets = [{v: max(w for w, _ in hits) for v, hits in self._brush(c, radius, symmetry).items()}
                       for c in self._points(center)]
        mirror = [i for i in range(3) if symmetry and i == _axis_index(symmetry)]
        for tg in targets:
            for _ in range(iterations):
                new = {}
                for v, w in tg.items():
                    nb = [e.other_vert(v).co for e in v.link_edges]
                    if v.is_boundary:
                        nb = [e.other_vert(v).co for e in v.link_edges if e.is_boundary]
                    if nb:
                        new[v] = v.co.lerp(sum(nb, Vector()) / len(nb), min(1.0, strength * w))
                for v, co in new.items():
                    for i in mirror:
                        if abs(v.co[i]) < 1e-6:
                            co[i] = 0.0
                    v.co = co

    def flatten(self, center, radius, strength=1.0, symmetry=None):
        """Кисть Flatten: прижать область к её средней плоскости."""
        pts = []
        for c in self._points(center):
            pts.append(Vector(c))
            if symmetry:
                c2 = Vector(c)
                c2[_axis_index(symmetry)] *= -1
                if (c2 - Vector(c)).length > 1e-9:
                    pts.append(c2)
        for c in pts:
            self.bm.normal_update()
            hits = {v: max(w for w, _ in h) for v, h in self._brush(c, radius, None).items()}
            if not hits:
                continue
            tot = sum(hits.values())
            p = sum((v.co * w for v, w in hits.items()), Vector()) / tot
            n = sum((v.normal * w for v, w in hits.items()), Vector())
            if n.length < 1e-9:
                continue
            n.normalize()
            for v, w in hits.items():
                v.co -= n * (v.co - p).dot(n) * strength * w

    # ------------------------------------------------------------ обзор

    def describe(self):
        """Напечатать сводку меша: размеры, группы граней по направлениям, открытые контуры, метки."""
        self._fresh()
        bm = self.bm
        print(f"== {self.obj.name}: verts {len(bm.verts)}, edges {len(bm.edges)}, faces {len(bm.faces)} ==")
        if not bm.verts:
            return
        lo, hi = self.bounds()
        print("  габариты: x[%.4g, %.4g] y[%.4g, %.4g] z[%.4g, %.4g]" % (lo.x, hi.x, lo.y, hi.y, lo.z, hi.z))
        c30 = math.cos(math.radians(30))
        groups = {}
        for f in bm.faces:
            key = next((k for k, a in _AXES.items() if f.normal.dot(Vector(a)) >= c30), "косые")
            groups.setdefault(key, []).append(f)
        for key in list(_AXES) + ["косые"]:
            fs = groups.get(key)
            if not fs:
                continue
            glo, ghi = self.bounds(fs)
            area = sum(f.calc_area() for f in fs)
            print("  грани %-5s %4d шт, площадь %.4g, x[%.3g, %.3g] y[%.3g, %.3g] z[%.3g, %.3g]"
                  % (key, len(fs), area, glo.x, ghi.x, glo.y, ghi.y, glo.z, ghi.z))
        for i, lp in enumerate(self.boundary_loops()):
            c = self.center(lp)
            r = sum((v.co - c).length for v in self.verts_of(lp)) / len(lp)
            print("  открытый контур %d: %d рёбер, центр (%.3g, %.3g, %.3g), радиус ~%.3g"
                  % (i, len(lp), c.x, c.y, c.z, r))
        for seq, cls, kind in ((bm.faces, BMFace, "граней"), (bm.edges, BMEdge, "рёбер"), (bm.verts, BMVert, "вершин")):
            names = {k[3:] for k in seq.layers.int.keys() if k.startswith("mk_")} | set(self._tags)
            for name in sorted(names):
                n = len(self._pool(seq, cls, None, name))
                if n:
                    print(f"  метка '{name}': {n} {kind}")


def edit(obj):
    return Edit(obj)


# ================================================================ объекты

def reset_scene():
    """Пустая сцена (для генерации с нуля)."""
    bpy.ops.wm.read_factory_settings(use_empty=True)


def get(name):
    ob = bpy.data.objects.get(name)
    if ob is None:
        raise MeshkitError(f"объект '{name}' не найден. Есть: {[o.name for o in bpy.data.objects]}")
    return ob


def _link(name, mesh):
    ob = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(ob)
    return ob


def new_object(name, prim="cube", location=(0, 0, 0), axis="Z", **kw):
    """Стартовая заготовка, как Shift+A у художника. Геометрия сразу стоит в location, объект остаётся в нуле.

    cube        size=(x, y, z) или число
    plane       size=(x, y)
    grid        size=(x, y), segments=(nx, ny)
    circle      radius, segments (только контур, без граней)
    cylinder    radius, depth, segments, caps="ngon"|"fan"|"none"
    cone        radius1, radius2, depth, segments, caps
    sphere      radius, segments, rings (UV-сфера, с полюсами)
    quadsphere  radius, cuts (сфера из куба, только квады; лучшая база под скульпт и Subdivision)
    empty       пустой меш (геометрия строится через from_points / m.spin)
    axis        куда направить ось Z заготовки ("X", "Y", "Z")
    """
    bm = bmesh.new()
    if prim == "cube":
        s = kw.get("size", 1.0)
        s = (s, s, s) if isinstance(s, (int, float)) else s
        bmesh.ops.create_cube(bm, size=1.0)
        for v in bm.verts:
            v.co = Vector((v.co.x * s[0], v.co.y * s[1], v.co.z * s[2]))
    elif prim in ("plane", "grid"):
        s = kw.get("size", (1.0, 1.0))
        s = (s, s) if isinstance(s, (int, float)) else s
        seg = kw.get("segments", (1, 1)) if prim == "grid" else (1, 1)
        seg = (seg, seg) if isinstance(seg, int) else seg
        bmesh.ops.create_grid(bm, x_segments=seg[0], y_segments=seg[1], size=0.5)
        xs = [v.co.x for v in bm.verts]
        ys = [v.co.y for v in bm.verts]
        kx, ky = s[0] / (max(xs) - min(xs)), s[1] / (max(ys) - min(ys))
        for v in bm.verts:
            v.co = Vector((v.co.x * kx, v.co.y * ky, 0.0))
    elif prim == "circle":
        bmesh.ops.create_circle(bm, cap_ends=False, segments=kw.get("segments", 16), radius=kw.get("radius", 0.5))
    elif prim in ("cylinder", "cone"):
        r1 = kw.get("radius1", kw.get("radius", 0.5))
        r2 = kw.get("radius2", kw.get("radius", 0.5 if prim == "cylinder" else 0.0))
        caps = kw.get("caps", "ngon")
        bmesh.ops.create_cone(bm, cap_ends=caps != "none", cap_tris=caps == "fan",
                              segments=kw.get("segments", 16), radius1=r1, radius2=r2, depth=kw.get("depth", 1.0))
    elif prim == "sphere":
        bmesh.ops.create_uvsphere(bm, u_segments=kw.get("segments", 16), v_segments=kw.get("rings", 8),
                                  radius=kw.get("radius", 0.5))
    elif prim == "quadsphere":
        r = kw.get("radius", 0.5)
        bmesh.ops.create_cube(bm, size=1.0)
        bmesh.ops.subdivide_edges(bm, edges=list(bm.edges), cuts=kw.get("cuts", 3), use_grid_fill=True)
        for v in bm.verts:
            v.co = v.co.normalized() * r
    elif prim != "empty":
        bm.free()
        raise MeshkitError(f"неизвестная заготовка '{prim}'")
    i = _axis_index(axis)
    if i != 2:
        rot = Matrix.Rotation(math.radians(90), 3, "Y" if i == 0 else "X")
        if i == 1:
            rot = Matrix.Rotation(math.radians(-90), 3, "X")
        for v in bm.verts:
            v.co = rot @ v.co
    loc = Vector(location)
    for v in bm.verts:
        v.co += loc
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    return _link(name, me)


def from_points(name, points, closed=False, faces=None):
    """Меш из точек: ломаная-профиль (для m.spin, extrude_edges) или явные грани faces=[(i, j, k, l), ...]."""
    me = bpy.data.meshes.new(name)
    n = len(points)
    edges = [] if faces else [(i, i + 1) for i in range(n - 1)] + ([(n - 1, 0)] if closed else [])
    me.from_pydata([tuple(p) for p in points], edges, faces or [])
    me.update()
    return _link(name, me)


def join(objs, name=None):
    """Слить объекты в первый из них (Ctrl+J, штатный Join). Куски остаются отдельными островами,
    пока их не соединишь через bridge/merge или union().

    Группы вершин и ключи формы объединяются по именам, материалы, UV и метки сохраняются.
    Модификаторы остаются только у первого объекта (модификаторы остальных не применяются).
    """
    objs = list(objs)
    target = objs[0]
    if len(objs) > 1:
        for ob in objs[1:]:
            if ob.modifiers:
                print(f"WARN join: модификаторы объекта '{ob.name}' ({', '.join(md.name for md in ob.modifiers)}) "
                      "не применены и пропадут вместе с ним.")
        if target.data.users > 1:  # не менять сетку, общую с другими объектами
            target.data = target.data.copy()
        bpy.context.view_layer.update()
        with bpy.context.temp_override(active_object=target, object=target, selected_objects=objs,
                                       selected_editable_objects=objs):
            result = bpy.ops.object.join()
        if "FINISHED" not in result:
            raise MeshkitError("join: Blender не объединил объекты. Все должны быть мешами в Object Mode "
                               "и лежать в текущей сцене.")
    if name:
        target.name = name
    return target


def _data_at_risk(obj, weights=False):
    """Что на объекте может пропасть при разрушающей операции: список названий."""
    out = []
    keys = obj.data.shape_keys
    if keys:
        out.append(f"ключи формы ({len(keys.key_blocks)})")
    if any(md.type == "ARMATURE" for md in obj.modifiers) or (obj.parent and obj.parent.type == "ARMATURE"):
        out.append("скелет (Armature)")
    if weights:
        n = sum(1 for v in obj.data.vertices if len(v.groups))
        if n:
            out.append(f"веса вершин ({n})")
    return out


def _guard(op, obj, risk, allow_data_loss):
    if risk and not allow_data_loss:
        raise MeshkitError(f"{op}: отказ, на объекте '{obj.name}' есть {', '.join(risk)}, и операция это сотрёт или "
                           "испортит. Готовый меш правь через mk.edit. Если это копия и потеря задумана, передай "
                           "allow_data_loss=True.")


def apply_modifiers(obj, only=None, allow_data_loss=False):
    """Применить включённые модификаторы объекта (все или только перечисленные в only).

    Остальные модификаторы, в том числе выключенные во вьюпорте, остаются на объекте.
    Отказывается, если на меше есть ключи формы (они пропадут) или среди применяемых есть Armature
    (поза запечётся в геометрию). allow_data_loss=True снимает отказ.
    """
    if only is not None:
        only = [only] if isinstance(only, str) else list(only)
        missing = [n for n in only if n not in obj.modifiers]
        if missing:
            raise MeshkitError(f"apply_modifiers: на '{obj.name}' нет модификаторов {missing}")
    todo = [md.name for md in obj.modifiers if md.show_viewport and (only is None or md.name in only)]
    if not todo:
        return obj
    risk = []
    if obj.data.shape_keys:
        risk.append(f"ключи формы ({len(obj.data.shape_keys.key_blocks)})")
    if any(obj.modifiers[n].type == "ARMATURE" for n in todo):
        risk.append("скелет (Armature) среди применяемых модификаторов")
    _guard("apply_modifiers", obj, risk, allow_data_loss)
    skipped = []
    for md in obj.modifiers:
        if md.name not in todo and md.show_viewport:
            md.show_viewport = False
            skipped.append(md.name)
    try:
        dg = bpy.context.evaluated_depsgraph_get()
        me = bpy.data.meshes.new_from_object(obj.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)
    finally:
        for n in skipped:
            obj.modifiers[n].show_viewport = True
    old = obj.data
    name = old.name
    for n in todo:
        obj.modifiers.remove(obj.modifiers[n])
    obj.data = me
    if old.users == 0:
        bpy.data.meshes.remove(old)
    me.name = name
    return obj


def mirror(obj, axis="X", merge=0.001):
    """Модификатор Mirror с Clipping. Перед этим оставь половину меша через m.halve(axis)."""
    md = obj.modifiers.new("Mirror", "MIRROR")
    i = _axis_index(axis)
    for k in range(3):
        md.use_axis[k] = k == i
    md.use_clip = True
    md.use_mirror_merge = True
    md.merge_threshold = merge
    return md


def subsurf(obj, levels=2):
    """Модификатор Subdivision Surface."""
    md = obj.modifiers.new("Subdivision", "SUBSURF")
    md.levels = md.render_levels = levels
    return md


def solidify(obj, thickness, offset=-1.0):
    """Модификатор Solidify (толщина стенок)."""
    md = obj.modifiers.new("Solidify", "SOLIDIFY")
    md.thickness, md.offset = thickness, offset
    md.use_even_offset = True
    return md


def bevel_modifier(obj, width, segments=2, angle=30.0):
    """Модификатор Bevel по углу (фаски на всех острых рёбрах hard-surface)."""
    md = obj.modifiers.new("Bevel", "BEVEL")
    md.width, md.segments = width, segments
    md.limit_method = "ANGLE"
    md.angle_limit = math.radians(angle)
    return md


def _apply_own(obj, md, allow_data_loss):
    """Применить только что добавленный модификатор к базовой сетке, не трогая остальные."""
    name = md.name
    others = [m.name for m in obj.modifiers if m.name != name and m.show_viewport]
    if others:
        print(f"WARN {obj.name}: операция идёт по базовой сетке, модификаторы {', '.join(others)} остаются "
              "поверх неё. Если резать нужно видимую форму, сначала mk.apply_modifiers.")
    try:
        apply_modifiers(obj, only=[name], allow_data_loss=allow_data_loss)
    finally:
        if name in obj.modifiers:
            obj.modifiers.remove(obj.modifiers[name])
    return obj


def boolean(obj, cutter, operation="DIFFERENCE", keep_cutter=False, allow_data_loss=False):
    """Булева операция (DIFFERENCE, UNION, INTERSECT), применяется сразу.

    Применяется только сама булева: остальные модификаторы остаются. Отказывается, если на меше
    (или на удаляемом cutter) есть ключи формы или скелет; allow_data_loss=True снимает отказ.
    После булевой почти всегда остаются n-гоны и длинные треугольники: их нужно
    вычистить руками (slice, connect, dissolve) или прогнать tris_to_quads.
    """
    _guard("boolean", obj, _data_at_risk(obj), allow_data_loss)
    if not keep_cutter:
        _guard("boolean (cutter будет удалён)", cutter, _data_at_risk(cutter), allow_data_loss)
    md = obj.modifiers.new("_mk_bool", "BOOLEAN")
    md.operation = operation
    md.object = cutter
    try:
        md.solver = "EXACT"
    except TypeError:
        pass
    _apply_own(obj, md, allow_data_loss)
    if not keep_cutter:
        bpy.data.objects.remove(cutter, do_unlink=True)
    return obj


def union(objs, name=None, allow_data_loss=False):
    """Объединить пересекающиеся объёмы в один связный меш (Boolean Union по цепочке)."""
    objs = list(objs)
    for ob in objs:  # проверить всё до первой операции, чтобы не остановиться на полпути
        _guard("union", ob, _data_at_risk(ob), allow_data_loss)
    base = objs[0]
    for other in objs[1:]:
        boolean(base, other, "UNION", allow_data_loss=allow_data_loss)
    if name:
        base.name = name
    return base


def voxel_remesh(obj, voxel_size, smooth=True, allow_data_loss=False):
    """Voxel Remesh (Ctrl+R в Sculpt): сливает объёмы и даёт равномерную сетку под скульпт.

    Сетка получается плотной и без осмысленных петель. Для финальной модели под анимацию
    или Subdivision после скульпта нужна ретопология.
    Применяется только сам remesh. Отказывается, если на меше есть ключи формы, скелет или веса;
    allow_data_loss=True снимает отказ. UV-развёртка пропадает всегда.
    """
    _guard("voxel_remesh", obj, _data_at_risk(obj, weights=True), allow_data_loss)
    if obj.data.uv_layers:
        print(f"WARN voxel_remesh: UV-развёртка объекта '{obj.name}' будет потеряна.")
    md = obj.modifiers.new("_mk_remesh", "REMESH")
    md.mode = "VOXEL"
    md.voxel_size = voxel_size
    md.use_smooth_shade = smooth
    return _apply_own(obj, md, allow_data_loss)


def shade(obj, smooth=True, angle=None):
    """Сглаженное затенение; angle (градусы) оставляет острыми рёбра круче этого угла."""
    me = obj.data
    me.polygons.foreach_set("use_smooth", [smooth] * len(me.polygons))
    if smooth and angle is not None and hasattr(me, "set_sharp_from_angle"):
        me.set_sharp_from_angle(angle=math.radians(angle))
    me.update()


def save(path):
    """Сохранить .blend. Путь должен быть коротким."""
    import os
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=path)
    print("SAVED:", path)


def describe(obj):
    m = Edit(obj)
    try:  # только смотрим: меш не перезаписывается
        m.describe()
    finally:
        m.bm.free()
    mods = [f"{md.type}" for md in obj.modifiers]
    if mods:
        print("  модификаторы:", ", ".join(mods))


# ================================================================ проверка

def _where(elems, limit=4):
    pts = []
    for e in elems[:limit]:
        c = _center(e)
        pts.append("(%.3g, %.3g, %.3g)" % (c.x, c.y, c.z))
    more = f" и ещё {len(elems) - limit}" if len(elems) > limit else ""
    return ", ".join(pts) + more


# ================================================================ контакты: пересечения, мерцание, зависшие куски

_MAX_CONTACT_FACES = 200000


def _fmt(points, limit=4):
    s = ", ".join("(%.3g, %.3g, %.3g)" % tuple(p) for p in points[:limit])
    return s + (f" и ещё {len(points) - limit}" if len(points) > limit else "")


def _islands_of(bm):
    """Номер связного куска для каждой грани и число кусков."""
    bm.verts.index_update()
    vid = [-1] * len(bm.verts)
    n = 0
    for v0 in bm.verts:
        if vid[v0.index] >= 0 or not v0.link_faces:
            continue
        vid[v0.index] = n
        stack = [v0]
        while stack:
            v = stack.pop()
            for e in v.link_edges:
                o = e.other_vert(v)
                if vid[o.index] < 0:
                    vid[o.index] = n
                    stack.append(o)
        n += 1
    return [vid[f.verts[0].index] for f in bm.faces], n


def _tri_cross(a, b, eps):
    """Точка настоящего пересечения двух треугольников или None.

    Каждый должен заходить по обе стороны плоскости другого дальше eps, поэтому касание,
    стыковка вплотную и грани в одной плоскости пересечением не считаются.
    """
    na = (a[1] - a[0]).cross(a[2] - a[0])
    nb = (b[1] - b[0]).cross(b[2] - b[0])
    if na.length < 1e-20 or nb.length < 1e-20:
        return None
    na.normalize()
    nb.normalize()
    axis = na.cross(nb)
    if axis.length < 1e-6:
        return None
    axis.normalize()

    def span(t, origin, n):
        d = [(p - origin).dot(n) for p in t]
        if max(d) <= eps or min(d) >= -eps:
            return None
        pts = [t[i] for i in range(3) if abs(d[i]) <= eps]
        for i in range(3):
            p, q, dp, dq = t[i - 1], t[i], d[i - 1], d[i]
            if (dp > eps and dq < -eps) or (dp < -eps and dq > eps):
                pts.append(p.lerp(q, dp / (dp - dq)))
        pts.sort(key=axis.dot)
        return pts[0], pts[-1]

    sa = span(a, b[0], nb)
    sb = sa and span(b, a[0], na)
    if not sb:
        return None
    lo = max(sa[0].dot(axis), sb[0].dot(axis))
    hi = min(sa[1].dot(axis), sb[1].dot(axis))
    if hi - lo <= eps:
        return None
    length = sa[1].dot(axis) - sa[0].dot(axis)
    return sa[0].lerp(sa[1], ((lo + hi) / 2 - sa[0].dot(axis)) / length)


def _edges_close(ea, eb, gap):
    """Подходят ли какие-нибудь два ребра ближе gap своими серединными участками (крест-накрест).
    Случаи с концами рёбер ловит проверка вершин."""
    if len(ea) > len(eb):
        ea, eb = eb, ea
    if not len(ea) or len(ea) * len(eb) > 5e6:
        return False
    q0, v = eb[:, 0], eb[:, 1] - eb[:, 0]
    c = (v * v).sum(1)
    for p0, p1 in ea:
        u = p1 - p0
        w = p0 - q0
        a, b, d, e = u @ u, v @ u, w @ u, (w * v).sum(1)
        den = a * c - b * b
        ok = den > 1e-10 * a * c
        if not ok.any():
            continue
        s = (b[ok] * e[ok] - c[ok] * d[ok]) / den[ok]
        t = (a * e[ok] - b[ok] * d[ok]) / den[ok]
        inside = (s >= 0) & (s <= 1) & (t >= 0) & (t <= 1)
        if inside.any():
            diff = w[ok][inside] + s[inside, None] * u - t[inside, None] * v[ok][inside]
            if np.sqrt((diff * diff).sum(1)).min() <= gap:
                return True
    return False


def _contacts(bm, gap=None, floating=True, owner=None):
    """Что творится между гранями.

    owner: номер объекта каждой грани (для сборки). Куски одного объекта тогда считаются одним целым.
    Возвращает dict: isl (номер куска каждой грани), intersect и zfight {(i, j): точка},
    floating [dict(faces, center, dist)] для групп кусков, не касающихся самой большой.
    """
    bm.faces.ensure_lookup_table()
    bm.verts.ensure_lookup_table()
    bm.faces.index_update()
    bm.normal_update()
    isl, n_isl = _islands_of(bm)
    out = dict(isl=isl, intersect={}, zfight={}, floating=[])
    if not bm.faces:
        return out
    lo = Vector([min(v.co[i] for v in bm.verts) for i in range(3)])
    hi = Vector([max(v.co[i] for v in bm.verts) for i in range(3)])
    diag = max((hi - lo).length, 1e-9)
    eps = 1e-5 * diag
    tris = [[] for _ in bm.faces]
    for loops in bm.calc_loop_triangles():
        tris[loops[0].face.index].append(tuple(l.vert.co.copy() for l in loops))
    tree = BVHTree.FromBMesh(bm)

    # настоящие пересечения несмежных граней
    for i, j in tree.overlap(tree):
        if i >= j or (i, j) in out["intersect"]:
            continue
        if not set(bm.faces[i].verts).isdisjoint(bm.faces[j].verts):
            continue
        hit = next((p for a in tris[i] for b in tris[j] for p in [_tri_cross(a, b, eps)] if p is not None), None)
        if hit is not None:
            out["intersect"][(i, j)] = hit

    # грани в одной плоскости, смотрящие в одну сторону и лежащие внахлёст
    for f in bm.faces:
        short = min(e.calc_length() for e in f.edges)
        near = min(1e-4 * diag, 0.05 * short)
        if near <= 0:
            continue
        mine = set(f.verts)
        for t in tris[f.index]:
            c = (t[0] + t[1] + t[2]) / 3
            for p in (c, c.lerp(t[0], 0.7), c.lerp(t[1], 0.7), c.lerp(t[2], 0.7)):
                for _, _, j, _ in tree.find_nearest_range(p, near):
                    g = bm.faces[j]
                    if j != f.index and f.normal.dot(g.normal) > 0.999 and mine.isdisjoint(g.verts):
                        out["zfight"].setdefault((min(f.index, j), max(f.index, j)), p)

    if not floating or n_isl < 2:
        return out
    gap = 1e-3 * diag if gap is None else gap

    faces_of = [[] for _ in range(n_isl)]
    for f in bm.faces:
        faces_of[isl[f.index]].append(f)

    def surface(faces):
        verts = list({v for f in faces for v in f.verts})
        local = {v: k for k, v in enumerate(verts)}
        pts = [v.co.copy() for v in verts]
        return pts, BVHTree.FromPolygons(pts, [[local[v] for v in f.verts] for f in faces])

    parts = []
    for faces in faces_of:
        pts, t = surface(faces)
        arr = np.array(pts)
        edges = np.array([[e.verts[0].co, e.verts[1].co] for e in {e for f in faces for e in f.edges}])
        parts.append((pts, t, arr.min(0), arr.max(0), edges))

    root = list(range(n_isl))

    def find(a):
        while root[a] != a:
            root[a] = root[root[a]]
            a = root[a]
        return a

    if owner is not None:
        first = {}
        for f in bm.faces:
            k = first.setdefault(owner[f.index], isl[f.index])
            root[find(isl[f.index])] = find(k)
    for i, j in list(out["intersect"]) + list(out["zfight"]):
        root[find(isl[i])] = find(isl[j])
    for a in range(n_isl):
        for b in range(a + 1, n_isl):
            pa, ta, la, ha, ea = parts[a]
            pb, tb, lb, hb, eb = parts[b]
            if find(a) == find(b) or (la > hb + gap).any() or (lb > ha + gap).any():
                continue
            touch = (any(tb.find_nearest(p, gap)[0] is not None for p in pa)
                     or any(ta.find_nearest(p, gap)[0] is not None for p in pb))
            if not touch:
                xa = ea[((ea.min(1) <= hb + gap) & (ea.max(1) >= lb - gap)).all(1)]
                xb = eb[((eb.min(1) <= ha + gap) & (eb.max(1) >= la - gap)).all(1)]
                touch = _edges_close(xa, xb, gap)
            if touch:
                root[find(a)] = find(b)

    groups = {}
    for k in range(n_isl):
        groups.setdefault(find(k), []).append(k)
    if len(groups) < 2:
        return out

    def size(ks):
        lo_, hi_ = np.min([parts[k][2] for k in ks], 0), np.max([parts[k][3] for k in ks], 0)
        return float(np.linalg.norm(hi_ - lo_)), sum(len(faces_of[k]) for k in ks)

    main = max(groups.values(), key=size)
    for ks in groups.values():
        if ks is main:
            continue
        own = [f for k in ks for f in faces_of[k]]
        pts, mine = surface(own)
        rest_pts, rest = surface([f for k in range(n_isl) if k not in ks for f in faces_of[k]])
        dist = min(min(rest.find_nearest(p)[3] for p in pts), min(mine.find_nearest(p)[3] for p in rest_pts))
        out["floating"].append(dict(faces=[f.index for f in own], center=sum(pts, Vector()) / len(pts), dist=dist))
    return out


def check_assembly(objs=None, gap=None):
    """Проверка сборки из нескольких объектов (после модификаторов, в мировых координатах):
    что висит в воздухе, что пересекается и где грани разных объектов лежат внахлёст.

    objs  объекты или имена (по умолчанию все видимые меши сцены)
    gap   зазор, при котором детали ещё считаются касающимися (по умолчанию 0.1 % размера сборки)
    Это предупреждения: вставка детали в корпус часто задумана. floating здесь значит, что объект
    (или группа объектов) не касается остальной сборки; отдельные куски внутри одного объекта
    ищет mk.check этого объекта. Пол и землю включай в objs, если проверяешь опору.
    """
    if objs is None:
        objs = [o for o in bpy.context.scene.objects if o.type == "MESH" and not o.hide_render]
    objs = [get(o) if isinstance(o, str) else o for o in objs]
    dg = bpy.context.evaluated_depsgraph_get()
    bm = bmesh.new()
    owner = []
    notes = []
    for k, ob in enumerate(objs):
        ev = ob.evaluated_get(dg)
        me = bpy.data.meshes.new_from_object(ev, depsgraph=dg)
        me.transform(ob.matrix_world)
        if ob.matrix_world.determinant() < 0:
            me.flip_normals()
        before = len(bm.faces)
        bm.from_mesh(me)
        bm.faces.ensure_lookup_table()
        owner += [k] * (len(bm.faces) - before)
        bpy.data.meshes.remove(me)
        if len(bm.faces) == before:
            notes.append(f"empty: у '{ob.name}' после модификаторов нет граней, объект не проверен")
        elif ob.hide_viewport and ob.modifiers:
            notes.append(f"hidden: '{ob.name}' отключён во вьюпорте, проверена сетка без модификаторов")
    print(f"== CHECK СБОРКИ: объектов {len(objs)}, граней {len(bm.faces)} (после модификаторов) ==")
    warns, floating, pairs = notes, [], {"intersect": {}, "zfight": {}}
    if len(bm.faces) > _MAX_CONTACT_FACES:
        warns.append(f"contacts: проверка пропущена, граней больше {_MAX_CONTACT_FACES}")
    else:
        c = _contacts(bm, gap, owner=owner)
        for kind, text in (("intersect", "пересекаются"), ("zfight", "грани в одной плоскости внахлёст (мерцание)")):
            for (i, j), p in c[kind].items():
                if owner[i] != owner[j]:
                    key = tuple(sorted((objs[owner[i]].name, objs[owner[j]].name)))
                    pairs[kind].setdefault(key, []).append(p)
            for (a, b), pts in pairs[kind].items():
                warns.append(f"{kind}: '{a}' и '{b}' {text}: пар граней {len(pts)}, напр. {_fmt(pts, 2)}")
        for part in c["floating"]:
            names = sorted({objs[owner[i]].name for i in part["faces"]})
            floating.append(names)
            warns.append("floating: %s (граней %d, центр %s) не касается остальной сборки, зазор %.3g"
                         % (", ".join(f"'{n}'" for n in names), len(part["faces"]), _fmt([part["center"]]),
                            part["dist"]))
    bm.free()
    for w in warns:
        print("  WARN", w)
    print(f"RESULT СБОРКИ: {'WARN' if warns else 'PASS'} (предупреждений {len(warns)})")
    return {"result": "WARN" if warns else "PASS", "warns": warns, "floating": floating,
            "intersect": sorted(pairs["intersect"]), "zfight": sorted(pairs["zfight"])}


# ================================================================ проверка топологии

def check(obj, closed=True, islands=1, quads=None, final=False, holes=None, max_tris=None, gap=None,
          contacts=True):
    """Проверка топологии. Печатает отчёт и возвращает dict; последняя строка RESULT: PASS|FAIL.

    closed    меш должен быть замкнутым (открытые края считаются ошибкой). Шов Mirror ошибкой не считается.
    holes     точное число намеренных открытых контуров (holes=1 для открытого устья носика или горлышка).
              Строже, чем closed=False: лишняя дыра всё равно даст FAIL.
    islands   сколько связных кусков ожидается (1 = единый меш; None = не проверять)
    quads     требовать только квады. По умолчанию включается, если на объекте есть Subdivision.
    final     проверять результат после модификаторов, а не базовую сетку
    max_tris  лимит треугольников после триангуляции (для игровых моделей; с модификаторами бери final=True)
    gap       зазор, при котором куски ещё считаются касающимися (по умолчанию 0.1 % размера модели)
    contacts  искать пересечения, грани внахлёст и зависшие куски (это предупреждения, не ошибки)

    Плоские n-гоны и вытянутые грани отмечаются, только когда нужны квады или есть Subdivision.
    """
    dg = bpy.context.evaluated_depsgraph_get()
    bm = bmesh.new()
    if final:
        bm.from_object(obj, dg)
    else:
        bm.from_mesh(obj.data)
    bm.normal_update()
    has_sub = any(md.type in ("SUBSURF", "MULTIRES") for md in obj.modifiers)
    if quads is None:
        quads = has_sub and not final
    mirror_axes = [] if final else [i for md in obj.modifiers if md.type == "MIRROR"
                                   for i in range(3) if md.use_axis[i]]
    fails, warns = [], []

    nv, ne, nf = len(bm.verts), len(bm.edges), len(bm.faces)
    box = None
    if nv:
        box = [(min(v.co[i] for v in bm.verts), max(v.co[i] for v in bm.verts)) for i in range(3)]
    tris = [f for f in bm.faces if len(f.verts) == 3]
    ngons = [f for f in bm.faces if len(f.verts) > 4]
    nq = nf - len(tris) - len(ngons)

    # острова
    seen, n_islands = set(), 0
    for v0 in bm.verts:
        if v0 in seen:
            continue
        n_islands += 1
        stack = [v0]
        seen.add(v0)
        while stack:
            v = stack.pop()
            for e in v.link_edges:
                o = e.other_vert(v)
                if o not in seen:
                    seen.add(o)
                    stack.append(o)
    if islands is not None and n_islands != islands:
        fails.append(f"islands: связных кусков {n_islands}, а должно быть {islands}. Модель собрана из отдельных "
                     "частей; соедини их (bridge, merge, union) или передай islands=N, если так задумано.")

    def on_seam(e):
        return any(all(abs(v.co[i]) < 1e-5 for v in e.verts) for i in mirror_axes)

    open_edges = [e for e in bm.edges if e.is_boundary and not on_seam(e)]
    n_holes = 0
    left = set(open_edges)
    while left:
        n_holes += 1
        stack = [left.pop()]
        while stack:
            e = stack.pop()
            for v in e.verts:
                for e2 in v.link_edges:
                    if e2 in left:
                        left.discard(e2)
                        stack.append(e2)
    if holes is not None:
        if n_holes != holes:
            fails.append(f"open: открытых контуров {n_holes}, а ожидалось {holes}; "
                         f"открытые рёбра напр. {_where(open_edges) if open_edges else 'нет'}")
    elif open_edges:
        msg = f"open: {len(open_edges)} открытых рёбер в {n_holes} контурах, напр. {_where(open_edges)}"
        (fails if closed else warns).append(msg + ("" if closed else " (допустимо при closed=False)"))
    multi = [e for e in bm.edges if len(e.link_faces) > 2]
    if multi:
        fails.append(f"non_manifold: {len(multi)} рёбер с 3+ гранями (внутренние грани), напр. {_where(multi)}")
    wire = [e for e in bm.edges if not e.link_faces]
    if wire:
        fails.append(f"wire: {len(wire)} рёбер без граней, напр. {_where(wire)}")
    loose = [v for v in bm.verts if not v.link_edges]
    if loose:
        fails.append(f"loose: {len(loose)} одиночных вершин, напр. {_where(loose)}")
    flipped = [e for e in bm.edges if len(e.link_faces) == 2 and not e.is_contiguous]
    if flipped:
        where = _where(flipped)
        probe = bm.copy()
        bmesh.ops.recalc_face_normals(probe, faces=list(probe.faces))
        still = sum(1 for e in probe.edges if len(e.link_faces) == 2 and not e.is_contiguous)
        probe.free()
        if still:
            fails.append(f"twisted: поверхность односторонняя, как лента Мёбиуса ({len(flipped)} рёбер, напр. {where}). "
                         "Пересчёт нормалей это не исправит: мост или экструд пришил кусок меша к самому себе. "
                         "Обычная причина: две площадки или дыры соприкасаются (общие рёбра или вершины) либо "
                         "выступ приходит к площадке с изнанки. Оставь между площадками хотя бы один ряд граней "
                         "и пересобери это место.")
        else:
            fails.append(f"normals: {len(flipped)} рёбер между гранями с разным направлением нормалей, "
                         f"напр. {where}. Вызови m.recalc_normals().")
    elif not open_edges and not mirror_axes and not multi and nf and bm.calc_volume(signed=True) < 0:
        fails.append("normals: все нормали смотрят внутрь. Вызови m.recalc_normals().")
    zero = [f for f in bm.faces if f.calc_area() < 1e-10]
    if zero:
        fails.append(f"zero_area: {len(zero)} вырожденных граней, напр. {_where(zero)}")
    dbl = bmesh.ops.find_doubles(bm, verts=list(bm.verts), dist=1e-5)["targetmap"]
    if dbl:
        fails.append(f"doubles: {len(dbl)} несваренных совпадающих вершин, напр. {_where(list(dbl.keys()))}. "
                     "Вызови m.merge().")
    if ngons:
        if quads:
            fails.append(f"ngons: {len(ngons)} n-гонов, напр. {_where(ngons)}")
        else:  # плоский n-гон на hard-surface допустим, гнутый затеняется криво
            bent = []
            for f in ngons:
                c = f.calc_center_median()
                if max(abs((v.co - c).dot(f.normal)) for v in f.verts) > 0.01 * math.sqrt(max(f.calc_area(), 1e-20)):
                    bent.append(f)
            if bent:
                warns.append(f"ngons: {len(bent)} неплоских n-гонов, напр. {_where(bent)}")
    if tris:
        msg = f"tris: {len(tris)} треугольников ({100 * len(tris) // max(nf, 1)}%), напр. {_where(tris)}"
        if quads:
            fails.append(msg)
        elif len(tris) > 0.1 * nf:
            warns.append(msg)
    for i in mirror_axes:
        near_seam = [v for v in bm.verts if 1e-6 < abs(v.co[i]) < 1e-3]
        if near_seam:
            warns.append(f"mirror_gap: {len(near_seam)} вершин почти на шве Mirror, но не на нём, "
                         f"напр. {_where(near_seam)}. Выставь их через m.align(verts, x=0).")
        over = [v for v in bm.verts if v.co[i] < -1e-6] and [v for v in bm.verts if v.co[i] > 1e-6]
        if over:
            warns.append("mirror_both: геометрия лежит по обе стороны плоскости Mirror. Вызови m.halve().")
    poles = [v for v in bm.verts if len(v.link_edges) >= 6 and not v.is_boundary]
    if poles and has_sub:
        warns.append(f"poles: {len(poles)} вершин с 6+ рёбрами (щипки под Subdivision), напр. {_where(poles)}")
    warped = []
    for f in bm.faces:
        if len(f.verts) == 4:
            a, b, c, d = (v.co for v in f.verts)
            n1, n2 = (b - a).cross(c - a), (c - a).cross(d - a)
            if n1.length > 1e-12 and n2.length > 1e-12 and n1.angle(n2) > math.radians(35):
                warped.append(f)
    if warped:
        warns.append(f"warped: {len(warped)} сильно перекрученных квадов, напр. {_where(warped)}")
    thin = []
    for f in bm.faces:
        ls = [e.calc_length() for e in f.edges]
        if min(ls) > 1e-12 and max(ls) / min(ls) > 20:
            thin.append(f)
    if thin and (quads or has_sub):
        warns.append(f"thin: {len(thin)} очень вытянутых граней (20:1 и хуже), напр. {_where(thin)}")

    tri_total = sum(len(f.verts) - 2 for f in bm.faces)
    if max_tris is not None:
        if tri_total > max_tris:
            fails.append(f"max_tris: треугольников после триангуляции {tri_total}, лимит {max_tris}")
        if not final and obj.modifiers:
            warns.append("max_tris: лимит сверен с базовой сеткой, а на объекте есть модификаторы; "
                         "проверь ещё с final=True")

    found = dict(self_intersect=0, intersect=0, zfight=0, floating=0)
    if contacts and nf > _MAX_CONTACT_FACES:
        warns.append(f"contacts: поиск пересечений пропущен, граней {nf} (больше {_MAX_CONTACT_FACES})")
    elif contacts and nf:
        # половина под Mirror касается своего отражения, поэтому зависшие куски ищутся только с final=True
        c = _contacts(bm, gap, floating=not mirror_axes)
        isl = c["isl"]
        own = [p for (i, j), p in c["intersect"].items() if isl[i] == isl[j]]
        cross = [p for (i, j), p in c["intersect"].items() if isl[i] != isl[j]]
        found.update(self_intersect=len(own), intersect=len(cross), zfight=len(c["zfight"]),
                     floating=len(c["floating"]))
        if own:
            warns.append(f"self_intersect: {len(own)} пар граней проходят друг сквозь друга внутри одного куска, "
                         f"напр. {_fmt(own)}")
        if cross:
            warns.append(f"intersect: {len(cross)} пар граней разных кусков пересекаются (допустимо, если вставка "
                         f"задумана), напр. {_fmt(cross)}")
        if c["zfight"]:
            warns.append(f"zfight: {len(c['zfight'])} пар граней лежат в одной плоскости внахлёст (будут мерцать), "
                         f"напр. {_fmt(list(c['zfight'].values()))}")
        for part in c["floating"][:6]:
            warns.append("floating: кусок (граней %d, центр %s) не касается остальной модели, зазор %.3g: висит в "
                         "воздухе или спрятан внутри" % (len(part["faces"]), _fmt([part["center"]]), part["dist"]))
        if len(c["floating"]) > 6:
            warns.append(f"floating: и ещё {len(c['floating']) - 6} таких кусков")

    bm.free()
    stage = "после модификаторов" if final else "базовая сетка"
    print(f"== CHECK {obj.name} ({stage}) ==")
    print(f"  verts {nv}, edges {ne}, faces {nf}: квады {nq}, треугольники {len(tris)}, n-гоны {len(ngons)}; "
          f"островов {n_islands}; треугольников после триангуляции {tri_total}")
    if box:
        print("  габариты: x[%.4g, %.4g] y[%.4g, %.4g] z[%.4g, %.4g], размер %.4g x %.4g x %.4g"
              % (box[0] + box[1] + box[2] + tuple(b[1] - b[0] for b in box)))
    for m in fails:
        print("  FAIL", m)
    for m in warns:
        print("  WARN", m)
    result = "FAIL" if fails else "PASS"
    print(f"RESULT: {result} (ошибок {len(fails)}, предупреждений {len(warns)})")
    return {"result": result, "fails": fails, "warns": warns, "verts": nv, "faces": nf, "quads": nq,
            "tris": len(tris), "ngons": len(ngons), "islands": n_islands, "tris_total": tri_total, **found}


# ================================================================ правка готового меша: снимок «до» и сравнение «после»

def _array(collection, attr, width, dtype=np.float32):
    out = np.empty(len(collection) * width, dtype)
    collection.foreach_get(attr, out)
    return out.reshape(-1, width) if width > 1 else out


def _zero_uv_faces(me, layer):
    """(граней с нулевой UV-площадью, из них по соседству с развёрнутыми).

    Второе число отличает новые пустые грани посреди развёртки от областей, свёрнутых намеренно.
    """
    if not me.polygons:
        return 0, 0
    uv = (_array(layer.uv, "vector", 2) if hasattr(layer, "uv") else _array(layer.data, "uv", 2)).astype(np.float64)
    start = _array(me.polygons, "loop_start", 1, np.int32)
    total = _array(me.polygons, "loop_total", 1, np.int32)
    rel = uv - np.repeat(uv[start], total, axis=0)  # от первого угла грани, чтобы не терять точность
    nxt = np.arange(len(uv)) + 1
    nxt[start + total - 1] = start
    cross = rel[:, 0] * rel[nxt, 1] - rel[nxt, 0] * rel[:, 1]
    zero = np.abs(np.add.reduceat(cross, start)) < 2e-10
    edge = _array(me.loops, "edge_index", 1, np.int32)
    mapped_edge = np.zeros(len(me.edges), bool)
    mapped_edge[edge[~np.repeat(zero, total)]] = True
    beside = np.logical_or.reduceat(mapped_edge[edge], start)
    return int(zero.sum()), int((zero & beside).sum())


def snapshot(obj):
    """Запомнить всё, что правка готового меша не должна потерять: топологию, базовую форму,
    смещения ключей, веса, UV, модификаторы, материалы. После правки: mk.compare(obj, снимок).
    """
    obj = get(obj) if isinstance(obj, str) else obj
    if obj.mode == "EDIT":
        raise MeshkitError(f"snapshot: '{obj.name}' открыт в Edit Mode, переключи в Object Mode")
    me = obj.data
    keys = me.shape_keys
    co = _array(me.vertices, "co", 3).astype(np.float64)
    shapes = {}
    if keys:
        co = _array(keys.reference_key.data, "co", 3).astype(np.float64)
        shapes = {kb.name: _array(kb.data, "co", 3).astype(np.float64) - co
                  for kb in keys.key_blocks if kb.name != keys.reference_key.name}
    names = [g.name for g in obj.vertex_groups]
    weights = [{names[g.group]: g.weight for g in v.groups if g.group < len(names) and g.weight > 1e-6}
               for v in me.vertices]
    return dict(
        verts=len(me.vertices), edges=len(me.edges), faces=len(me.polygons),
        topology=(_array(me.edges, "vertices", 2, np.int32), _array(me.loops, "vertex_index", 1, np.int32),
                  _array(me.polygons, "loop_total", 1, np.int32)),
        co=co, shapes=shapes, groups=names, weights=weights, unweighted=sum(1 for w in weights if not w),
        uv={layer.name: _zero_uv_faces(me, layer) for layer in me.uv_layers},
        modifiers=[(md.name, md.type) for md in obj.modifiers],
        materials=[mat.name if mat else None for mat in me.materials])


def compare(obj, before, same_topology=True, tol=1e-6):
    """Сравнить меш со снимком mk.snapshot. Печатает отчёт, последняя строка RESULT: PASS|FAIL.

    same_topology=True   число и порядок вершин и граней не должны измениться (правка только формы);
    same_topology=False  топологию меняли намеренно: поштучное сравнение вершин пропускается.
    FAIL: пропали ключи формы, группы, модификаторы, UV или материалы, ключ потерял все смещения,
    стало больше вершин без весов или граней с нулевой UV-площадью, топология изменилась без спроса.
    """
    obj = get(obj) if isinstance(obj, str) else obj
    now = snapshot(obj)
    fails, warns, info = [], [], []
    moved, changed = 0, []

    def lost(title, a, b):
        gone = [x for x in a if x not in b]
        if gone:
            fails.append(f"{title}: пропали {', '.join(str(x) for x in gone[:8])}"
                         + (f" и ещё {len(gone) - 8}" if len(gone) > 8 else ""))
        new = [x for x in b if x not in a]
        if new:
            info.append(f"{title}: добавлены {', '.join(str(x) for x in new[:8])}")
        if [x for x in a if x in b] != [x for x in b if x in a]:
            warns.append(f"{title}: изменился порядок")

    lost("shape_keys", list(before["shapes"]), list(now["shapes"]))
    lost("vertex_groups", before["groups"], now["groups"])
    lost("modifiers", before["modifiers"], now["modifiers"])
    lost("uv_layers", list(before["uv"]), list(now["uv"]))
    lost("materials", before["materials"], now["materials"])
    for name, d in before["shapes"].items():
        e = now["shapes"].get(name)
        if e is not None and len(d) and np.abs(d).max() > tol and (not len(e) or np.abs(e).max() <= tol):
            fails.append(f"shape_keys: ключ '{name}' потерял все смещения")
    for name, (n, beside) in before["uv"].items():
        if name not in now["uv"] or now["uv"][name][0] <= n:
            continue
        text = f"uv: в '{name}' граней с нулевой площадью стало {now['uv'][name][0]} (было {n})"
        if now["uv"][name][1] > beside:
            fails.append(text + ", есть новые посреди развёртки. Экструд не разворачивает боковые грани: задай им UV.")
        else:
            info.append(text + ", все внутри уже свёрнутых областей")
    if before["groups"] and now["unweighted"] > before["unweighted"]:
        fails.append(f"weights: вершин без весов стало {now['unweighted']} (было {before['unweighted']})")

    counts = "вершин %d → %d, рёбер %d → %d, граней %d → %d" % tuple(
        x for k in ("verts", "edges", "faces") for x in (before[k], now[k]))
    identical = all(np.array_equal(a, b) for a, b in zip(before["topology"], now["topology"]))
    if not identical:
        if same_topology:
            fails.append(f"topology: изменились число или порядок элементов ({counts}). Если так задумано, "
                         "сравнивай с same_topology=False.")
        else:
            info.append("topology: " + counts)
    else:
        step = np.linalg.norm(now["co"] - before["co"], axis=1)
        idx = np.nonzero(step > tol)[0]
        moved = int(len(idx))
        if moved:
            top = idx[np.argsort(-step[idx])]
            info.append(f"moved: на базовой форме сдвинуто вершин {moved}, максимум на {step.max():.4g}, "
                        f"напр. {_fmt([now['co'][i] for i in top], 3)}. Проверь, что это только нужное место.")
        for name, d in before["shapes"].items():
            if name in now["shapes"]:
                n = int((np.abs(now["shapes"][name] - d).max(axis=1) > tol).sum()) if len(d) else 0
                if n:
                    changed.append(name)
                    warns.append(f"shape_keys: у ключа '{name}' изменилось смещение {n} вершин")
        w = sum(1 for a, b in zip(before["weights"], now["weights"])
                if a.keys() != b.keys() or any(abs(a[k] - b[k]) > 1e-5 for k in a))
        if w:
            warns.append(f"weights: веса изменились у {w} вершин")

    print(f"== COMPARE {obj.name} ({'топология должна совпадать' if same_topology else 'топологию меняли'}) ==")
    print(f"  {counts}; ключей {len(now['shapes'])}, групп {len(now['groups'])}, без весов {now['unweighted']}")
    for kind, lines in (("FAIL", fails), ("WARN", warns), ("info", info)):
        for line in lines:
            print(f"  {kind} {line}")
    result = "FAIL" if fails else "PASS"
    print(f"RESULT: {result} (ошибок {len(fails)}, предупреждений {len(warns)})")
    return {"result": result, "fails": fails, "warns": warns, "info": info, "moved": moved, "changed_keys": changed}
