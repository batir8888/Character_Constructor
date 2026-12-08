"""Import RGB MoCap face tracking data (.txt TSV from toyxyz_RGBMocap or Unreal Live Link Face .csv)
onto the character's 52 ARKit shape keys in Blender.

Usage:
  blender --background Character_Constructor.blend --python Scripts/import_rgb_mocap_face.py -- \\
      --input path/to/face.txt [--fps 30] [--start-frame 1] [--mesh Тело] [--save out.blend]
"""
import argparse
import csv
import os
import sys

import bpy


def parse_rgb_mocap_file(path: str):
    """Parse either toyxyz_RGBMocap tab-separated .txt or Unreal Live Link Face .csv.

    Returns list of (seconds_or_None, frame_index, {channel_lower: float}).
    """
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        sample = f.read(4096)
        f.seek(0)
        delim = "\t" if "\t" in sample.splitlines()[0] else ","
        reader = csv.DictReader(f, delimiter=delim)
        if not reader.fieldnames:
            raise ValueError("Empty RGB Mocap file")

        meta_cols = {
            "export_frame", "export_seconds", "source_frame", "source_seconds",
            "state", "timecode", "blendshapecount", "frame", "time", "timestamp",
        }
        channel_cols = [c for c in reader.fieldnames if c and c.strip().lower() not in meta_cols]

        frames = []
        for idx, row in enumerate(reader):
            state = (row.get("state") or row.get("State") or "").strip().lower()
            if state == "missing":
                continue
            sec = None
            for k in ("export_seconds", "source_seconds", "time", "seconds"):
                val = row.get(k)
                if val is not None and val.strip() != "":
                    try:
                        sec = float(val)
                        break
                    except ValueError:
                        pass
            weights = {}
            for c in channel_cols:
                raw = row.get(c)
                if raw is None or raw.strip() == "":
                    continue
                try:
                    w = float(raw)
                except ValueError:
                    continue
                weights[c.strip().lower()] = max(0.0, min(1.0, w))
            frames.append((sec, idx, weights))
        return frames


def apply_mocap_to_mesh(mesh_obj, frames, fps: float = 30.0, start_frame: int = 1):
    sk = mesh_obj.data.shape_keys
    if sk is None:
        raise RuntimeError(f"Mesh '{mesh_obj.name}' has no shape keys")

    # Map lowercase ARKit channel name -> key_block
    by_lower = {kb.name.lower(): kb for kb in sk.key_blocks[1:]}
    matched_keys = set()

    # Mute ARKit drivers so keyframed mocap values drive the mesh directly
    if sk.animation_data:
        for fc in sk.animation_data.drivers:
            for kb in by_lower.values():
                if f'["{kb.name}"]' in fc.data_path:
                    fc.mute = True
                    break

    for sec, idx, weights in frames:
        frame_num = start_frame + (round(sec * fps) if sec is not None else idx)
        for ch_lower, val in weights.items():
            kb = by_lower.get(ch_lower)
            if kb is None:
                continue
            kb.value = val
            kb.keyframe_insert(data_path="value", frame=frame_num)
            matched_keys.add(kb.name)

    return sorted(matched_keys)


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser(description="Import RGB MoCap / Live Link Face into Blender ARKit shape keys.")
    ap.add_argument("--input", required=True, help="Path to RGB MoCap .txt (TSV) or Live Link Face .csv")
    ap.add_argument("--mesh", default="Тело", help="Target mesh object name (default: Тело)")
    ap.add_argument("--fps", type=float, default=30.0, help="Frame rate when converting timestamps")
    ap.add_argument("--start-frame", type=int, default=1, help="Starting Blender frame")
    ap.add_argument("--save", default="", help="Optional output .blend path to save")
    args = ap.parse_args(argv)

    frames = parse_rgb_mocap_file(args.input)
    mesh_obj = bpy.data.objects[args.mesh]
    matched = apply_mocap_to_mesh(mesh_obj, frames, fps=args.fps, start_frame=args.start_frame)
    print(f"Imported {len(frames)} RGB Mocap frames across {len(matched)} ARKit shape keys onto '{mesh_obj.name}'.")

    if args.save:
        os.makedirs(os.path.dirname(os.path.abspath(args.save)), exist_ok=True)
        bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath(args.save))
        print(f"Saved: {args.save}")


if __name__ == "__main__":
    main()
