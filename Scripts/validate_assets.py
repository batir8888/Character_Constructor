#!/usr/bin/env python3
"""Fast zero-dependency asset integrity validator for Character Constructor.

Verifies cross-layer consistency between:
  - Wardrobe.json <-> glTF nodes <-> Main.scene GameObjects
  - Materials.json <-> glTF material list & coveredBy references
  - Stockings.bin (magic 0x324B5453, garment bitmask table, leg nodes, grid completeness)
  - Kagune glTF meshes, Kagune.mat, and .meta GUID references
  - RGB MoCap tracks in ZEngine/Assets/Mocap
  - Studio.uxml element IDs expected by runtime C# controllers

Usage:
    python Scripts/validate_assets.py
"""
import json
import re
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ZENGINE = ROOT / "ZEngine" / "Assets"
MAIN_SCENE = ZENGINE / "Scenes" / "Main.scene"
STUDIO_UXML = ZENGINE / "Studio" / "Studio.uxml"

VALID_ROLES = {"Cloth", "Skin", "Eyes", "Brows", "Nails", "UnderwearBand", "Hardware", "Hair"}
VALID_SHADERS = {"Cloth", "Skin", "Eye", "Flat", "Sheer", "Hair"}

ARKIT_52 = {
    "browdownleft", "browdownright", "browinnerup", "browouterupleft", "browouterupright",
    "cheekpuff", "cheeksquintleft", "cheeksquintright",
    "eyeblinkleft", "eyeblinkright", "eyelookdownleft", "eyelookdownright",
    "eyelookinleft", "eyelookinright", "eyelookoutleft", "eyelookoutright",
    "eyelookupleft", "eyelookupright", "eyesquintleft", "eyesquintright",
    "eyewideleft", "eyewideright",
    "jawforward", "jawleft", "jawright", "jawopen",
    "mouthclose", "mouthdimpleleft", "mouthdimpleright", "mouthfrownleft", "mouthfrownright",
    "mouthfunnel", "mouthleft", "mouthlowerdownleft", "mouthlowerdownright",
    "mouthpressleft", "mouthpressright", "mouthpucker", "mouthright",
    "mouthrolllower", "mouthrollupper", "mouthshruglower", "mouthshrugupper",
    "mouthsmileleft", "mouthsmileright", "mouthstretchleft", "mouthstretchright",
    "mouthupperupleft", "mouthupperupright",
    "nosesneerleft", "nosesneerright", "tongueout",
}


class Reporter:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.checks = 0

    def check(self, condition: bool, message: str) -> None:
        self.checks += 1
        if not condition:
            self.errors.append(message)
            print(f"[FAIL] {message}")


def read_dotnet_string(buf: bytes, offset: int) -> tuple[str, int]:
    """Reads a .NET BinaryWriter 7-bit-encoded length-prefixed UTF-8 string."""
    length = 0
    shift = 0
    while True:
        b = buf[offset]
        offset += 1
        length |= (b & 0x7F) << shift
        if (b & 0x80) == 0:
            break
        shift += 7
    s = buf[offset : offset + length].decode("utf-8")
    return s, offset + length


def load_scene_object_names() -> set[str]:
    text = MAIN_SCENE.read_text(encoding="utf-8")
    return set(re.findall(r'"name"\s*:\s*"([^"]+)"', text))


def validate_character(
    rep: Reporter,
    label: str,
    folder: Path,
    gltf_name: str,
    scene_root: str,
    bra_name: str,
    briefs_name: str,
    scene_names: set[str],
) -> None:
    gltf_path = folder / gltf_name
    wardrobe_path = folder / "Wardrobe.json"
    materials_path = folder / "Materials.json"
    stockings_path = folder / "Stockings.bin"

    rep.check(gltf_path.is_file(), f"{label}: missing {gltf_path}")
    rep.check(wardrobe_path.is_file(), f"{label}: missing {wardrobe_path}")
    rep.check(materials_path.is_file(), f"{label}: missing {materials_path}")
    rep.check(stockings_path.is_file(), f"{label}: missing {stockings_path}")
    rep.check(scene_root in scene_names, f"{label}: scene root '{scene_root}' not in Main.scene")
    if not (gltf_path.is_file() and wardrobe_path.is_file() and materials_path.is_file()):
        return

    gltf = json.loads(gltf_path.read_text(encoding="utf-8"))
    wardrobe = json.loads(wardrobe_path.read_text(encoding="utf-8"))
    materials_cfg = json.loads(materials_path.read_text(encoding="utf-8"))

    node_names = {n["name"] for n in gltf.get("nodes", []) if "name" in n}
    rep.check(bra_name in node_names and bra_name in scene_names, f"{label}: missing bra node '{bra_name}'")
    rep.check(briefs_name in node_names and briefs_name in scene_names, f"{label}: missing briefs node '{briefs_name}'")
    rep.check("Head" in node_names and "Neck" in node_names and "Spine" in node_names, f"{label}: missing core rig bones")

    # 1. Wardrobe.json <-> glTF <-> Main.scene
    garments = wardrobe.get("garments", [])
    rep.check(len(garments) > 0, f"{label}: Wardrobe.json has no garments")
    garment_ids: set[str] = set()
    for g in garments:
        gid = g.get("id", "")
        slot = g.get("slot", "")
        dye = g.get("dye", "")
        rep.check(bool(gid) and gid not in garment_ids, f"{label}: empty or duplicate garment id '{gid}'")
        rep.check(slot in ("top", "bottom"), f"{label}: garment '{gid}' has invalid slot '{slot}'")
        rep.check(bool(dye), f"{label}: garment '{gid}' missing dye key")
        rep.check(gid in node_names, f"{label}: garment '{gid}' missing from {gltf_name} nodes")
        rep.check(gid in scene_names, f"{label}: garment '{gid}' missing from Main.scene")
        garment_ids.add(gid)

    # 2. Hairstyles in glTF extras <-> Main.scene
    for n in gltf.get("nodes", []):
        extras = n.get("extras") or {}
        if "hairStyle" in extras:
            hname = n["name"]
            rep.check(hname in scene_names, f"{label}: hairstyle node '{hname}' missing from Main.scene")

    # 3. Materials.json <-> glTF materials & coveredBy references
    gltf_mat_base_names = {m["name"].split("#")[0] for m in gltf.get("materials", [])}
    cfg_mats = materials_cfg.get("materials", {})
    rep.check(len(cfg_mats) > 0, f"{label}: Materials.json has no entries")
    for base_name, entry in cfg_mats.items():
        rep.check(base_name in gltf_mat_base_names, f"{label}: Materials.json references unknown material '{base_name}'")
        rep.check(entry.get("role", "Cloth") in VALID_ROLES, f"{label}: invalid role for '{base_name}'")
        rep.check(entry.get("shader", "Cloth") in VALID_SHADERS, f"{label}: invalid shader for '{base_name}'")

    for m in gltf.get("materials", []):
        covered_by = (m.get("extras") or {}).get("coveredBy", [])
        for gid in covered_by:
            rep.check(gid in garment_ids, f"{label}: material '{m['name']}' coveredBy unknown garment '{gid}'")

    # 4. Stockings.bin integrity
    if stockings_path.is_file():
        data = stockings_path.read_bytes()
        magic, = struct.unpack_from("<I", data, 0)
        rep.check(magic == 0x324B5453, f"{label}: Stockings.bin bad magic 0x{magic:08X}")
        off = 4
        g_count, = struct.unpack_from("<i", data, off)
        off += 4
        st_garments = []
        for _ in range(g_count):
            s, off = read_dotnet_string(data, off)
            st_garments.append(s)
        for sg in st_garments:
            rep.check(sg in garment_ids, f"{label}: Stockings.bin references unknown garment '{sg}'")
        leg_count, = struct.unpack_from("<i", data, off)
        off += 4
        rep.check(leg_count == 2, f"{label}: Stockings.bin expected 2 legs, got {leg_count}")
        for _ in range(leg_count):
            leg_name, off = read_dotnet_string(data, off)
            rep.check(leg_name in node_names, f"{label}: stocking leg '{leg_name}' missing from {gltf_name}")
            rep.check(leg_name in scene_names, f"{label}: stocking leg '{leg_name}' missing from Main.scene")
            rings, sectors, n_verts = struct.unpack_from("<iii", data, off)
            off += 12
            rep.check(rings > 2 and sectors > 4 and n_verts > 0, f"{label}: invalid stocking grid on {leg_name}")
            # Skip vertex records: 3*4 (pos) + 4 (joints) + 4*4 (weights) + 2*2 (ring, sector) = 36 bytes each
            off += n_verts * 36
            n_tris, = struct.unpack_from("<i", data, off)
            off += 4
            rep.check(n_tris > 0, f"{label}: stocking {leg_name} has 0 triangles")
            # Each triangle: 3*4 (corners) + 4 (cover) + 4 (under) = 20 bytes
            off += n_tris * 20
            n_keys, = struct.unpack_from("<i", data, off)
            off += 4
            for _ in range(n_keys):
                _, off = read_dotnet_string(data, off)
                cnt, = struct.unpack_from("<i", data, off)
                off += 4 + cnt * 16
        rep.check(off == len(data), f"{label}: Stockings.bin trailing bytes ({off} != {len(data)})")


def validate_kagune(rep: Reporter) -> None:
    kdir = ZENGINE / "Kagune"
    tube = json.loads((kdir / "KaguneTube.gltf").read_text(encoding="utf-8"))
    fil = json.loads((kdir / "KaguneFilament.gltf").read_text(encoding="utf-8"))
    rep.check(tube["accessors"][0]["count"] == 4983, "KaguneTube vertex count must be 4983 (150x32)")
    rep.check(tube["accessors"][5]["count"] == 28800, "KaguneTube index count must be 28800")
    rep.check(fil["accessors"][0]["count"] == 639, "KaguneFilament vertex count must be 639 (70x8)")
    rep.check(fil["accessors"][5]["count"] == 3360, "KaguneFilament index count must be 3360")

    guids = {}
    for meta_file in kdir.glob("*.meta"):
        m = json.loads(meta_file.read_text(encoding="utf-8"))
        guids[m["guid"]] = meta_file.name[:-5]
    mat = json.loads((kdir / "Kagune.mat").read_text(encoding="utf-8"))
    rep.check(mat["albedoMap"] in guids, f"Kagune.mat albedoMap GUID {mat['albedoMap']} missing")
    rep.check(mat["normalMap"] in guids, f"Kagune.mat normalMap GUID {mat['normalMap']} missing")


def validate_mocap(rep: Reporter) -> None:
    mdir = ZENGINE / "Mocap"
    files = list(mdir.glob("*.txt")) + list(mdir.glob("*.csv"))
    rep.check(len(files) > 0, "Assets/Mocap has no facial mocap files")
    for p in files:
        lines = p.read_text(encoding="utf-8-sig").splitlines()
        rep.check(len(lines) >= 2, f"Mocap {p.name}: too few lines")
        sep = "\t" if "\t" in lines[0] else ","
        headers = [h.strip().lower() for h in lines[0].split(sep)]
        matched = sum(1 for h in headers if h in ARKIT_52)
        rep.check(matched >= 40, f"Mocap {p.name}: only {matched}/52 ARKit channels matched")


def validate_uxml(rep: Reporter) -> None:
    uxml = STUDIO_UXML.read_text(encoding="utf-8")
    ids = set(re.findall(r'name="([^"]+)"', uxml))
    required = {
        "turntableSurface", "inspector", "tabs", "slotCounter", "collapsePanel", "expandPanel",
        "pageTitle", "dirty", "pageLook", "pageWardrobe", "pagePose", "pageEmotions", "pageSlots",
        "figureBlock", "figureChoices", "shadingChoices", "heightSlider", "height",
        "softBreast", "softBreastValue", "softGlute", "softGluteValue",
        "kaguneBlock", "kaguneChoices", "kaguneMoveBlock", "kaguneMoves", "kaguneColors",
        "hairBlock", "hairChoices", "hairColors", "toneChoices", "skinColors", "detailColors",
        "topChoices", "topColors", "bottomChoices", "bottomColors", "adjustBlock", "adjustList",
        "underwearChoices", "underwearColors", "stockingChoices", "stockingColors", "stockingTools", "mend",
        "paletteChoices", "poseModes", "poseMirror", "poseResetAll", "posePresets", "poseGroups", "poseSliders",
        "faceFocusCam", "faceResetAll", "facePresets", "mocapPrev", "mocapClip", "mocapNext", "mocapPlay", "mocapStatus",
        "faceGroups", "faceSliders", "slotInfo", "load", "save", "deleteSlot", "slotGrid", "status",
        "topbar", "undoBtn", "redoBtn", "quickSlotBtn", "quickSaveBtn", "companion",
        "hintbar", "hint", "viewbar", "viewChoices", "motionPrev", "motion", "motionNext", "pause", "resetView",
        "companionBar", "companionNote", "companionBack", "companionMotionPrev", "companionMotion",
        "companionMotionNext", "companionPause", "companionLook", "companionWave",
    }
    for elem_id in sorted(required):
        rep.check(elem_id in ids, f"Studio.uxml missing required element name='{elem_id}'")


def main() -> int:
    rep = Reporter()
    scene_names = load_scene_object_names()

    validate_character(
        rep, "Main", ZENGINE / "Character", "Character.gltf", "Character",
        "Underwear_Bra", "Underwear_Briefs", scene_names,
    )
    validate_character(
        rep, "Anime", ZENGINE / "Characters" / "Anime", "Anime.gltf", "Anime",
        "Bra", "Briefs", scene_names,
    )
    validate_kagune(rep)
    validate_mocap(rep)
    validate_uxml(rep)

    if rep.errors:
        print(f"\nAsset validation FAILED: {len(rep.errors)} error(s) across {rep.checks} checks.")
        return 1
    print(f"Asset validation PASSED: {rep.checks} checks succeeded with 0 errors.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
