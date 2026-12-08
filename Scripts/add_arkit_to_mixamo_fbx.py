"""Add the 52 canonical ARKit blendshapes (RGB Mocap compatible) + clean unwelded mouth seam
to ZEngine/Assets/Character/Character_Mixamo.fbx while preserving the exact 101-bone Mixamo rig,
all 42 existing shape keys, 93 Mixamo vertex groups, both UV maps, and all embedded textures.

Run with:
  blender --background --factory-startup --python Scripts/add_arkit_to_mixamo_fbx.py
"""
import os
import shutil
import sys

import bmesh
import bpy
from mathutils import Vector

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)
sys.path.insert(0, SCRIPT_DIR)
sys.path.insert(0, os.path.expanduser(r"~\.gemini\config\skills\blender-mesh-modeling\scripts"))

import build_facial_rig as rig_builder
import meshkit as mk


def clean_fbm(fbx_path: str):
    fbm_dir = os.path.splitext(fbx_path)[0] + ".fbm"
    if os.path.isdir(fbm_dir):
        shutil.rmtree(fbm_dir, ignore_errors=True)


def verify_roundtrip(fbx_path: str, expected_bones: list, expected_bone_heads: dict):
    """Re-import the exported FBX into a fresh scene and verify bones, shape keys, textures, and render."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.fbx(filepath=fbx_path)
    clean_fbm(fbx_path)

    arm = bpy.data.objects["Rig"]
    body = bpy.data.objects["Body"]

    got_bones = [b.name for b in arm.data.bones]
    assert got_bones == expected_bones, f"Bone mismatch: {len(got_bones)} vs {len(expected_bones)}"
    max_bone_err = 0.0
    for b in arm.data.bones:
        err = (b.head_local - expected_bone_heads[b.name]).length
        if err > max_bone_err:
            max_bone_err = err
    assert max_bone_err < 1e-4, f"Bone head drift: {max_bone_err}"

    sk = body.data.shape_keys
    assert sk is not None, "Re-imported Body has no shape keys!"
    names = [kb.name for kb in sk.key_blocks[1:]]
    missing = [k for k in rig_builder.ARKIT_52 if k not in names]
    assert not missing, f"Missing ARKit keys in re-imported FBX: {missing}"

    # Verify every ARKit key has real non-zero deformation
    basis = sk.key_blocks["Basis"]
    zero_keys = []
    for k in rig_builder.ARKIT_52:
        kb = sk.key_blocks[k]
        mx = max((kb.data[i].co - basis.data[i].co).length for i in range(len(basis.data)))
        if mx < 1e-4:
            zero_keys.append(k)
    assert not zero_keys, f"Zero-deformation ARKit keys: {zero_keys}"

    packed_imgs = [img.name for img in bpy.data.images if img.packed_file is not None]
    print(
        f"ROUND-TRIP VERIFY PASS: bones={len(got_bones)} (max_err={max_bone_err:.6f}m), "
        f"verts={len(body.data.vertices)}, shape_keys={len(names)} (52/52 ARKit non-zero), "
        f"vgs={len(body.vertex_groups)}, uvs={len(body.data.uv_layers)}, packed_textures={len(packed_imgs)}"
    )

    # Render 8 verification tiles directly from the re-imported Character_Mixamo.fbx!
    scene = bpy.context.scene
    cam_data = bpy.data.cameras.new("_MixamoCam")
    cam_data.lens = 85.0
    cam_obj = bpy.data.objects.new("_MixamoCam", cam_data)
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj
    target = Vector((0.0, -0.025, 0.903))
    cam_pos = Vector((0.028, -0.34, 0.908))
    cam_obj.location = cam_pos
    cam_obj.rotation_euler = (target - cam_pos).to_track_quat("-Z", "Y").to_euler()

    scene.render.engine = "BLENDER_EEVEE"
    scene.render.resolution_x = 384
    scene.render.resolution_y = 384
    scene.render.image_settings.file_format = "PNG"
    if hasattr(scene.eevee, "taa_render_samples"):
        scene.eevee.taa_render_samples = 16

    for pos, energy in [((0.28, -0.55, 1.12), 14.0), ((-0.35, -0.45, 0.92), 7.0)]:
        ld = bpy.data.lights.new("_L", type="AREA")
        ld.energy = energy
        ld.size = 0.7
        lo = bpy.data.objects.new("_L", ld)
        lo.location = pos
        lo.rotation_euler = (target - Vector(pos)).to_track_quat("-Z", "Y").to_euler()
        scene.collection.objects.link(lo)

    tiles = [
        ("Mixamo · Нейтрально", {}),
        ("Mixamo · eyeBlink L+R", {"eyeBlinkLeft": 1.0, "eyeBlinkRight": 1.0}),
        ("Mixamo · jawOpen = 1", {"jawOpen": 1.0}),
        ("Mixamo · Радость", {
            "mouthSmileLeft": 0.9, "mouthSmileRight": 0.9,
            "cheekSquintLeft": 0.65, "cheekSquintRight": 0.65,
            "eyeSquintLeft": 0.35, "eyeSquintRight": 0.35, "jawOpen": 0.25,
        }),
        ("Mixamo · Удивление", {
            "browInnerUp": 0.9, "browOuterUpLeft": 0.85, "browOuterUpRight": 0.85,
            "eyeWideLeft": 0.95, "eyeWideRight": 0.95, "jawOpen": 0.75, "mouthFunnel": 0.45,
        }),
        ("Mixamo · Подмигивание", {
            "eyeBlinkLeft": 1.0, "cheekSquintLeft": 0.55,
            "mouthSmileLeft": 0.8, "mouthSmileRight": 0.55, "browOuterUpRight": 0.35,
        }),
        ("Mixamo · Злость", {
            "browDownLeft": 1.0, "browDownRight": 1.0,
            "eyeSquintLeft": 0.6, "eyeSquintRight": 0.6,
            "noseSneerLeft": 0.7, "noseSneerRight": 0.7,
            "mouthFrownLeft": 0.65, "mouthFrownRight": 0.65,
        }),
        ("Mixamo · Дразнилка", {
            "eyeBlinkRight": 1.0, "cheekSquintRight": 0.5,
            "jawOpen": 0.72, "tongueOut": 1.0,
            "mouthSmileLeft": 0.55, "mouthSmileRight": 0.55,
        }),
    ]

    tile_dir = os.path.join(os.environ.get("TEMP", "."), "mixamo_arkit_tiles")
    os.makedirs(tile_dir, exist_ok=True)
    import json
    manifest = []
    for idx, (label, spec) in enumerate(tiles):
        for kb in sk.key_blocks[1:]:
            kb.value = 0.0
        for k, v in spec.items():
            sk.key_blocks[k].value = v
        bpy.context.view_layer.update()
        png = os.path.join(tile_dir, f"m{idx:02d}.png")
        scene.render.filepath = png
        bpy.ops.render.render(write_still=True)
        manifest.append({"label": label, "path": png})
    with open(os.path.join(tile_dir, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)


def main():
    fbx_path = os.path.join(ROOT_DIR, "ZEngine", "Assets", "Character", "Character_Mixamo.fbx")
    bak_dir = os.path.join(ROOT_DIR, "Versions", "Face_Rig_Before")
    os.makedirs(bak_dir, exist_ok=True)
    bak_fbx = os.path.join(bak_dir, "Character_Mixamo.fbx")
    if not os.path.exists(bak_fbx):
        shutil.copy2(fbx_path, bak_fbx)
        print(f"Backed up Character_Mixamo.fbx to {bak_fbx}")

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.fbx(filepath=bak_fbx)
    clean_fbm(bak_fbx)

    arm = bpy.data.objects["Rig"]
    body = bpy.data.objects["Body"]

    # Record original Mixamo skeleton before anything touches it
    expected_bones = [b.name for b in arm.data.bones]
    expected_bone_heads = {b.name: b.head_local.copy() for b in arm.data.bones}

    snap = mk.snapshot(body)
    rig_builder.unweld_mouth_seam(body)
    topo = rig_builder.analyze_face_topology(body)
    rig_builder.build_arkit_shape_keys(body, topo)

    print("=== mk.compare on Character_Mixamo Body ===")
    mk.compare(body, snap, same_topology=False)

    # Ensure all shape keys rest at 0.0 before export
    for kb in body.data.shape_keys.key_blocks[1:]:
        kb.value = 0.0

    # Export clean Mixamo FBX (exact 101 bones + Body with 94 shape keys + embedded textures!)
    bpy.ops.object.select_all(action="DESELECT")
    arm.select_set(True)
    body.select_set(True)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.export_scene.fbx(
        filepath=fbx_path,
        use_selection=True,
        object_types={"ARMATURE", "MESH"},
        use_mesh_modifiers=False,
        add_leaf_bones=False,
        bake_anim=False,
        path_mode="COPY",
        embed_textures=True,
    )
    print(f"Exported updated Mixamo FBX: {fbx_path}")

    # Verify by re-importing into an empty Blender scene & rendering proof tiles!
    verify_roundtrip(fbx_path, expected_bones, expected_bone_heads)


if __name__ == "__main__":
    main()
