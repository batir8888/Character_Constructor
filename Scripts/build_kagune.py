"""Builds the kagune assets (ZEngine/Assets/Kagune) using the Python standard library only.

Synced with ZEngine/Assets/Scripts/Kagune.cs and ZEngine/Assets/Shaders/KaguneCommon.hlsl:
  - KaguneTube.gltf / .bin     : 150 rings x 32 sides (4983 vertices, 28800 indices)
  - KaguneFilament.gltf / .bin :  70 rings x  8 sides ( 639 vertices,  3360 indices)
  - Kagune_Mask.png            : R = scale height, G = glowing veins, B = per-scale tone
  - Kagune_Normal.png          : tangent-space normal map derived from the scale height field
  - Kagune.mat + fixed .meta GUIDs

Usage:
    python Scripts/build_kagune.py [--meshes-only]
"""
import argparse
import json
import math
import random
import struct
import zlib
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "ZEngine" / "Assets" / "Kagune"

# Exact grid dimensions expected by ZEngine/Assets/Scripts/Kagune.cs
TUBE_RINGS, TUBE_SIDES = 150, 32
FILAMENT_RINGS, FILAMENT_SIDES = 70, 8

WIDTH, HEIGHT = 512, 2048
SCALES_AROUND, SCALES_ALONG = 6, 22

# Fixed identifiers, so that a rebuild keeps every ZEngine reference valid.
GUIDS = {
    "KaguneTube.gltf": "6b1f0c2a9d4e4f7a8c3b5e2d1a907f31",
    "Kagune_Mask.png": "6b1f0c2a9d4e4f7a8c3b5e2d1a907f32",
    "Kagune_Normal.png": "6b1f0c2a9d4e4f7a8c3b5e2d1a907f33",
    "Kagune.mat": "6b1f0c2a9d4e4f7a8c3b5e2d1a907f34",
    "KaguneTube.bin": "6b1f0c2a9d4e4f7a8c3b5e2d1a907f35",
    "KaguneFilament.gltf": "6b1f0c2a9d4e4f7a8c3b5e2d1a907f36",
    "KaguneFilament.bin": "6b1f0c2a9d4e4f7a8c3b5e2d1a907f37",
}
FOLDER_GUID = "6b1f0c2a9d4e4f7a8c3b5e2d1a907f30"


def build_tube(stem: str, rings: int, sides: int) -> None:
    """Writes <stem>.gltf + <stem>.bin: a unit tube along +Y skinned to a single joint."""
    columns = sides + 1  # the UV seam is doubled
    positions, normals, uvs, indices = [], [], [], []
    for ring in range(rings + 1):
        s = ring / rings
        for side in range(columns):
            angle = 2 * math.pi * (side % sides) / sides
            x, z = math.cos(angle), math.sin(angle)
            positions.append((x, s, z))
            normals.append((x, 0.0, z))
            uvs.append((side / sides, 1.0 - s))
    for ring in range(rings):
        for side in range(sides):
            a = ring * columns + side
            b, c, d = a + 1, a + columns, a + columns + 1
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
        "scene": 0,
        "scenes": [{"nodes": [0, 1]}],
        "nodes": [{"name": "Joint"}, {"name": "Tube", "mesh": 0, "skin": 0}],
        "skins": [{"joints": [0], "inverseBindMatrices": binds}],
        "meshes": [{"name": "Tube", "primitives": [primitive]}],
        "buffers": [{"uri": f"{stem}.bin", "byteLength": len(data)}],
        "bufferViews": views,
        "accessors": accessors,
    }
    (OUT / f"{stem}.bin").write_bytes(bytes(data))
    (OUT / f"{stem}.gltf").write_text(json.dumps(document, indent=1) + "\n", encoding="utf-8", newline="\n")


def write_png(path: Path, rows) -> None:
    raw = b"".join(b"\x00" + bytes(row) for row in rows)

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))

    header = struct.pack(">IIBBBBB", len(rows[0]) // 3, len(rows), 8, 2, 0, 0, 0)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")
    )


def build_textures() -> None:
    """Generates Kagune_Mask.png (R=height, G=vein, B=tone) and Kagune_Normal.png."""
    random.seed(7)
    points = {}
    for j in range(-1, SCALES_ALONG + 2):
        for i in range(SCALES_AROUND):
            shift = 0.5 if j % 2 else 0.0
            points[i, j] = (i + shift + random.uniform(-0.22, 0.22), j + random.uniform(-0.28, 0.28), random.random())

    heights = [[0.0] * WIDTH for _ in range(HEIGHT)]
    mask_rows = []
    for row in range(HEIGHT):
        v = 1.0 - (row + 0.5) / HEIGHT
        y = v * SCALES_ALONG
        m_row = []
        for col in range(WIDTH):
            x = (col + 0.5) / WIDTH * SCALES_AROUND
            near = []
            for j in range(int(y) - 2, int(y) + 3):
                if not -1 <= j <= SCALES_ALONG + 1:
                    continue
                for i in range(SCALES_AROUND):
                    px, py, tone = points[i, j]
                    dx = (x - px + SCALES_AROUND / 2) % SCALES_AROUND - SCALES_AROUND / 2
                    near.append((math.hypot(dx, (y - py) * 0.85), tone))
            near.sort()
            edge = near[1][0] - near[0][0]
            vein = max(0.0, 1.0 - edge / 0.20)
            h = max(0.0, min(1.0, 1.0 - vein * 0.85 - near[0][0] * 0.35))
            tone = near[0][1]
            heights[row][col] = h
            m_row.extend((round(h * 255), round(vein * 255), round(tone * 255)))
        mask_rows.append(m_row)

    normal_rows = []
    strength = 4.0
    for row in range(HEIGHT):
        up = (row - 1) % HEIGHT
        dn = (row + 1) % HEIGHT
        n_row = []
        for col in range(WIDTH):
            lt = (col - 1) % WIDTH
            rt = (col + 1) % WIDTH
            dx = (heights[row][rt] - heights[row][lt]) * strength
            dy = (heights[dn][col] - heights[up][col]) * strength
            nx, ny, nz = -dx, -dy, 1.0
            inv = 1.0 / math.sqrt(nx * nx + ny * ny + nz * nz)
            n_row.extend((
                max(0, min(255, round((nx * inv * 0.5 + 0.5) * 255))),
                max(0, min(255, round((ny * inv * 0.5 + 0.5) * 255))),
                max(0, min(255, round((nz * inv * 0.5 + 0.5) * 255))),
            ))
        normal_rows.append(n_row)

    write_png(OUT / "Kagune_Mask.png", mask_rows)
    write_png(OUT / "Kagune_Normal.png", normal_rows)


def build_material() -> dict:
    return {
        "format": "zengine.material",
        "version": 1,
        "name": "Kagune",
        "shader": "Standard",
        "color": [1.0, 1.0, 1.0, 1.0],
        "albedoMap": GUIDS["Kagune_Mask.png"],
        "normalMap": GUIDS["Kagune_Normal.png"],
        "normalScale": 1.0,
        "emission": [0.0, 0.0, 0.0, 1.0],
        "emissionMap": "",
        "specular": 0.6,
        "shininess": 32.0,
        "metallic": 0.3,
        "roughness": 0.3,
        "metallicRoughnessMap": "",
        "occlusionMap": "",
        "occlusionStrength": 1.0,
        "tiling": [1.0, 1.0],
        "doubleSided": True,
        "blendMode": "Opaque",
        "cutoff": 0.5,
    }


def write_meta(path: Path, guid: str, importer: dict | None = None) -> None:
    payload: dict = {"fileFormatVersion": 1, "guid": guid}
    if importer is not None:
        payload["importer"] = importer
    path.with_name(path.name + ".meta").write_text(
        json.dumps(payload, indent=2) + "\n", encoding="utf-8", newline="\n"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Kagune glTF meshes, mask/normal textures, material, and meta files.")
    parser.add_argument("--meshes-only", action="store_true", help="Rebuild only glTF/bin meshes and material; keep existing PNGs.")
    args = parser.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    build_tube("KaguneTube", TUBE_RINGS, TUBE_SIDES)
    build_tube("KaguneFilament", FILAMENT_RINGS, FILAMENT_SIDES)
    if not args.meshes_only:
        build_textures()
    (OUT / "Kagune.mat").write_text(json.dumps(build_material(), indent=2) + "\n", encoding="utf-8", newline="\n")

    importers = {
        "Kagune_Mask.png": {
            "textureType": "Default",
            "sRGB": False,
            "generateMipMaps": True,
            "wrapMode": "Repeat",
            "filterMode": "Trilinear",
            "anisoLevel": 8,
        },
        "Kagune_Normal.png": {
            "textureType": "NormalMap",
            "sRGB": False,
            "generateMipMaps": True,
            "wrapMode": "Repeat",
            "filterMode": "Trilinear",
            "anisoLevel": 8,
            "compression": "Normal",
        },
    }
    for name, guid in GUIDS.items():
        write_meta(OUT / name, guid, importers.get(name))
    write_meta(OUT, FOLDER_GUID)
    print(f"Written {len(GUIDS)} kagune assets to {OUT}")


if __name__ == "__main__":
    main()
