"""Builds the assets of the kagune (ZEngine/Assets/Kagune) with the standard library only.

The mesh is a straight unit tube along +Y: the application reads its vertices back and bends every copy of it
into a tentacle each frame (ZEngine/Assets/Scripts/Kagune.cs), so only its topology and UVs matter here.

    python Scripts/build_kagune.py
"""
import json
import math
import random
import struct
import zlib
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "ZEngine" / "Assets" / "Kagune"
RINGS, SIDES = 72, 18
WIDTH, HEIGHT = 256, 1024
SCALES_AROUND, SCALES_ALONG = 6, 22

# Fixed identifiers, so that a rebuild keeps the references valid.
GUIDS = {
    "KaguneTube.gltf": "6b1f0c2a9d4e4f7a8c3b5e2d1a907f31",
    "Kagune_Albedo.png": "6b1f0c2a9d4e4f7a8c3b5e2d1a907f32",
    "Kagune_Glow.png": "6b1f0c2a9d4e4f7a8c3b5e2d1a907f33",
    "Kagune.mat": "6b1f0c2a9d4e4f7a8c3b5e2d1a907f34",
    "KaguneTube.bin": "6b1f0c2a9d4e4f7a8c3b5e2d1a907f35",
}
FOLDER_GUID = "6b1f0c2a9d4e4f7a8c3b5e2d1a907f30"


def tube() -> None:
    """KaguneTube.gltf: the tube, skinned to a single joint, which the deformer of the engine requires."""
    columns = SIDES + 1  # the seam is doubled for the UVs
    positions, normals, uvs, indices = [], [], [], []
    for ring in range(RINGS + 1):
        s = ring / RINGS
        for side in range(columns):
            angle = 2 * math.pi * (side % SIDES) / SIDES
            x, z = math.cos(angle), math.sin(angle)
            positions.append((x, s, z))
            normals.append((x, 0.0, z))
            # glTF counts V from the top of the image.
            uvs.append((side / SIDES, 1 - s))
    for ring in range(RINGS):
        for side in range(SIDES):
            a = ring * columns + side
            b, c, d = a + 1, a + columns, a + columns + 1
            # Counter-clockwise seen from outside.
            indices += [a, c, b, b, c, d]
    count = len(positions)

    data, views, accessors = bytearray(), [], []

    def add(values, code, component, kind, bounds=False):
        flat = [v for item in values for v in (item if isinstance(item, tuple) else (item,))]
        while len(data) % 4:
            data.append(0)
        views.append({"buffer": 0, "byteOffset": len(data), "byteLength": len(flat) * struct.calcsize(code)})
        data.extend(struct.pack(f"<{len(flat)}{code}", *flat))
        accessor = {"bufferView": len(views) - 1, "componentType": component, "count": len(values), "type": kind}
        if bounds:
            accessor["min"] = [min(axis) for axis in zip(*values)]
            accessor["max"] = [max(axis) for axis in zip(*values)]
        accessors.append(accessor)
        return len(accessors) - 1

    primitive = {
        "attributes": {
            "POSITION": add(positions, "f", 5126, "VEC3", bounds=True),
            "NORMAL": add(normals, "f", 5126, "VEC3"),
            "TEXCOORD_0": add(uvs, "f", 5126, "VEC2"),
            "JOINTS_0": add([(0, 0, 0, 0)] * count, "B", 5121, "VEC4"),
            "WEIGHTS_0": add([(1.0, 0.0, 0.0, 0.0)] * count, "f", 5126, "VEC4"),
        },
        "indices": add(indices, "H", 5123, "SCALAR"),
    }
    identity = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)
    binds = add([identity], "f", 5126, "MAT4")
    document = {
        "asset": {"version": "2.0", "generator": "Scripts/build_kagune.py"},
        "scene": 0, "scenes": [{"nodes": [0, 1]}],
        "nodes": [{"name": "Joint"}, {"name": "Tube", "mesh": 0, "skin": 0}],
        "skins": [{"joints": [0], "inverseBindMatrices": binds}],
        "meshes": [{"name": "Tube", "primitives": [primitive]}],
        "buffers": [{"uri": "KaguneTube.bin", "byteLength": len(data)}],
        "bufferViews": views, "accessors": accessors,
    }
    (OUT / "KaguneTube.bin").write_bytes(bytes(data))
    (OUT / "KaguneTube.gltf").write_text(json.dumps(document, indent=1) + "\n", encoding="utf-8", newline="\n")


def png(path: Path, rows) -> None:
    raw = b"".join(b"\x00" + bytes(row) for row in rows)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", len(rows[0]) // 3, len(rows), 8, 2, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
                     + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def textures() -> None:
    """Dark scales with glowing red seams between them: cells of a jittered grid that wraps around the tube."""
    random.seed(7)
    points = {}
    for j in range(-1, SCALES_ALONG + 2):
        for i in range(SCALES_AROUND):
            shift = .5 if j % 2 else 0
            points[i, j] = (i + shift + random.uniform(-.22, .22), j + random.uniform(-.28, .28), random.random())
    albedo, glow = [], []
    for row in range(HEIGHT):
        # The first row of the image is the top of the UV square, the tip of a tentacle.
        v = 1 - (row + .5) / HEIGHT
        y = v * SCALES_ALONG
        a_row, g_row = [], []
        for column in range(WIDTH):
            x = (column + .5) / WIDTH * SCALES_AROUND
            near = []
            for j in range(int(y) - 2, int(y) + 3):
                if not -1 <= j <= SCALES_ALONG + 1:
                    continue
                for i in range(SCALES_AROUND):
                    px, py, tone = points[i, j]
                    dx = (x - px + SCALES_AROUND / 2) % SCALES_AROUND - SCALES_AROUND / 2
                    near.append((math.hypot(dx, (y - py) * .85), tone))
            near.sort()
            edge = near[1][0] - near[0][0]
            seam = max(0.0, 1 - edge / .2)
            core = max(0.0, 1 - edge / .07)
            tone = near[0][1]
            heat = .35 + .65 * v  # the colour burns brighter towards the tip
            dark = (34 + 62 * tone * heat, 3 + 6 * tone, 10 + 10 * tone)
            red = (150 + 90 * heat, 8 + 26 * core, 28 + 14 * core)
            a_row += [round(d + (r - d) * seam) for d, r in zip(dark, red)]
            g = seam * seam * heat
            g_row += [min(255, round(255 * g)), round(70 * core * g), round(46 * g * core)]
        albedo.append(a_row)
        glow.append(g_row)
    png(OUT / "Kagune_Albedo.png", albedo)
    png(OUT / "Kagune_Glow.png", glow)


def material() -> dict:
    return {
        "format": "zengine.material", "version": 1, "name": "Kagune", "shader": "Standard",
        "color": [1.0, 1.0, 1.0, 1.0],
        "albedoMap": GUIDS["Kagune_Albedo.png"], "normalMap": "", "normalScale": 1.0,
        "emission": [1.7, 0.55, 0.55, 1.0], "emissionMap": GUIDS["Kagune_Glow.png"],
        "specular": 0.6, "shininess": 32.0, "metallic": 0.15, "roughness": 0.34,
        "metallicRoughnessMap": "", "occlusionMap": "", "occlusionStrength": 1.0,
        "tiling": [1.0, 1.0], "doubleSided": True, "blendMode": "Opaque", "cutoff": 0.5,
    }


def meta(path: Path, guid: str) -> None:
    path.with_name(path.name + ".meta").write_text(
        json.dumps({"fileFormatVersion": 1, "guid": guid}, indent=2) + "\n", encoding="utf-8", newline="\n")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    tube()
    textures()
    (OUT / "Kagune.mat").write_text(json.dumps(material(), indent=2) + "\n", encoding="utf-8", newline="\n")
    for name, guid in GUIDS.items():
        meta(OUT / name, guid)
    meta(OUT, FOLDER_GUID)
    print(f"Written {len(GUIDS)} assets to {OUT}")


if __name__ == "__main__":
    main()
