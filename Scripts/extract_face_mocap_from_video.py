"""Extract 52 ARKit facial blendshapes from an RGB dance/performance video into
an RGB MoCap TSV track (compatible with ZEngine RgbMocapFaceClip and Blender import_rgb_mocap_face.py).

Combines MediaPipe FaceLandmarker (3D face alignment, eyes, gaze, brows, cheeks) with
canonical face-aligned computer-vision measurements for stylized/anime mouths and eyelids
where generic human-face landmarkers under-predict jaw opening, lip curvature, and full blinks.

Usage:
  python Scripts/extract_face_mocap_from_video.py \
      --video "C:/Users/arvin/Downloads/Download (6).mp4" \
      --model path/to/face_landmarker.task \
      --output ZEngine/Assets/Mocap/CryForMe.txt \
      --fps 30
"""
import argparse
import math
import os
import sys
import cv2
import numpy as np
from scipy.signal import savgol_filter
import mediapipe as mp
from mediapipe.tasks import python as mp_python
from mediapipe.tasks.python import vision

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
ARKIT_IDX = {k: i for i, k in enumerate(ARKIT_52)}


def clamp01(x: float) -> float:
    return 0.0 if x < 0.0 else (1.0 if x > 1.0 else x)


def smoothstep(a: float, b: float, x: float) -> float:
    if abs(b - a) < 1e-8:
        return 1.0 if x >= b else 0.0
    t = clamp01((x - a) / (b - a))
    return t * t * (3.0 - 2.0 * t)


def make_detector(model_path: str):
    base_options = mp_python.BaseOptions(model_asset_path=model_path)
    options = vision.FaceLandmarkerOptions(
        base_options=base_options,
        output_face_blendshapes=True,
        output_facial_transformation_matrixes=True,
        num_faces=1,
        min_face_detection_confidence=0.28,
        min_face_presence_confidence=0.28,
        min_tracking_confidence=0.28,
    )
    return vision.FaceLandmarker.create_from_options(options)


def warp_canonical(frame_bgr: np.ndarray, pts: np.ndarray):
    """Affine-align face into canonical 256x256 frame.
    Image-left eye (lm 33/133, anatomical Right) -> (82, 108)
    Image-right eye (lm 362/263, anatomical Left) -> (174, 108)
    Chin (lm 152) -> (128, 224)
    """
    le = 0.5 * (pts[33, :2] + pts[133, :2])
    re = 0.5 * (pts[362, :2] + pts[263, :2])
    chin = pts[152, :2]
    src = np.float32([le, re, chin])
    dst = np.float32([[82.0, 108.0], [174.0, 108.0], [128.0, 224.0]])
    M = cv2.getAffineTransform(src, dst)
    warped = cv2.warpAffine(frame_bgr, M, (256, 256), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    return warped


def is_valid_face(frame_bgr: np.ndarray, pts: np.ndarray, mat, prev_box, style: str = "anime"):
    H, W = frame_bgr.shape[:2]
    xs, ys = pts[:, 0], pts[:, 1]
    fw = float(xs.max() - xs.min())
    fh = float(ys.max() - ys.min())
    cx = 0.5 * float(xs.min() + xs.max())
    cy = 0.5 * float(ys.min() + ys.max())

    # Face size & upper-body location bounds (relative to frame size)
    min_frac = 0.040 if style == "realistic" else 0.050
    if fw < W * min_frac or fh < H * min_frac or fw > W * 0.28 or fh > H * 0.28:
        return False
    if cy < H * 0.03 or cy > H * 0.52:
        return False
    aspect = fw / max(fh, 1.0)
    if aspect < 0.48 or aspect > 1.45:
        return False

    # Reject extreme head yaw (profile / back-turn)
    if mat is not None:
        R = np.asarray(mat, dtype=np.float32)[:3, :3]
        yaw_deg = math.degrees(math.atan2(float(R[0, 2]), float(R[2, 2])))
        if abs(yaw_deg) > 64.0:
            return False

    # Appearance check in canonical space: sample inner cheeks (avoids side hair locks framing cheeks)
    warped = warp_canonical(frame_bgr, pts)
    cheek_l = warped[142:166, 74:100].astype(np.float32)
    cheek_r = warped[142:166, 156:182].astype(np.float32)
    cheek = np.concatenate([cheek_l.reshape(-1, 3), cheek_r.reshape(-1, 3)], axis=0)
    med_b, med_g, med_r = np.median(cheek, axis=0)
    if style == "anime":
        if med_r < 145 or med_g < 120 or (med_b - med_r) > 22:
            return False
    else:
        # Reject dark blue background (B >> R) or pure black clothing while allowing tanned/shadowed skin
        if med_r < 60 or (med_b - med_r) > 25:
            return False

    # Check eyes have dark lash/iris/socket contrast (rejects featureless hand/arm)
    eye_l_roi = warped[90:126, 52:112]
    eye_r_roi = warped[90:126, 144:204]
    gray_l = cv2.cvtColor(eye_l_roi, cv2.COLOR_BGR2GRAY)
    gray_r = cv2.cvtColor(eye_r_roi, cv2.COLOR_BGR2GRAY)
    dark_l = float(np.mean(gray_l < 135))
    dark_r = float(np.mean(gray_r < 135))
    if max(dark_l, dark_r) < 0.030 or min(dark_l, dark_r) < 0.010:
        return False
    if np.percentile(gray_l, 10) > 185 and np.percentile(gray_r, 10) > 185:
        return False

    return True


def detect_in_crop(detector, frame_bgr, x0, y0, x1, y1, prev_box=None, size=512, style: str = "anime"):
    H, W = frame_bgr.shape[:2]
    x0, y0 = max(0, int(x0)), max(0, int(y0))
    x1, y1 = min(W, int(x1)), min(H, int(y1))
    if x1 - x0 < 48 or y1 - y0 < 48:
        return None
    crop = frame_bgr[y0:y1, x0:x1]
    resized = cv2.resize(crop, (size, size), interpolation=cv2.INTER_CUBIC)
    rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB)
    res = detector.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb))
    if not res.face_landmarks:
        return None
    lms = res.face_landmarks[0]
    pts = np.array([[x0 + lm.x * (x1 - x0), y0 + lm.y * (y1 - y0), lm.z] for lm in lms], dtype=np.float32)
    mat = res.facial_transformation_matrixes[0] if res.facial_transformation_matrixes else None
    if not is_valid_face(frame_bgr, pts, mat, prev_box, style=style):
        return None
    bs = {c.category_name: float(c.score) for c in res.face_blendshapes[0]}
    return pts, bs, mat


def find_face(detector, frame_bgr, prev_box=None, style: str = "anime"):
    H, W = frame_bgr.shape[:2]
    candidates = []
    if prev_box is not None:
        cx, cy, span = prev_box
        candidates.append((cx - span * 1.25, cy - span * 1.25, cx + span * 1.25, cy + span * 1.25))
        candidates.append((cx - span * 1.95, cy - span * 1.95, cx + span * 1.95, cy + span * 1.95))

    # Multi-tile upper-body fallback search scaled to frame dimensions
    candidates.extend([
        (W * 0.28, H * 0.03, W * 0.68, H * 0.42),
        (W * 0.16, H * 0.03, W * 0.56, H * 0.42),
        (W * 0.40, H * 0.03, W * 0.80, H * 0.42),
        (W * 0.25, H * 0.12, W * 0.72, H * 0.54),
        (W * 0.08, H * 0.03, W * 0.48, H * 0.42),
        (W * 0.52, H * 0.03, W * 0.92, H * 0.42),
        (W * 0.18, H * 0.01, W * 0.82, H * 0.52),
    ])
    for (x0, y0, x1, y1) in candidates:
        out = detect_in_crop(detector, frame_bgr, x0, y0, x1, y1, prev_box=prev_box, style=style)
        if out is not None:
            pts, bs, mat = out
            xs, ys = pts[:, 0], pts[:, 1]
            cx = 0.5 * float(xs.min() + xs.max())
            cy = 0.5 * float(ys.min() + ys.max())
            span = max(float(xs.max() - xs.min()), float(ys.max() - ys.min()), 85.0)
            half = span * 1.15
            refined = detect_in_crop(detector, frame_bgr, cx - half, cy - half, cx + half, cy + half, prev_box=prev_box, style=style)
            if refined is not None:
                pts2, bs2, mat2 = refined
                xs2, ys2 = pts2[:, 0], pts2[:, 1]
                box2 = (0.5 * float(xs2.min() + xs2.max()), 0.5 * float(ys2.min() + ys2.max()),
                        max(float(xs2.max() - xs2.min()), float(ys2.max() - ys2.min()), 85.0))
                return refined, box2
            return out, (cx, cy, span)
    return None, None


def analyze_canonical_features(warped_bgr: np.ndarray):
    """Measure anime-accurate mouth geometry and eye openness directly in canonical 256x256 space."""
    # --- 1. Mouth analysis (x=[88..168], y=[152..200]) ---
    mx0, my0, mx1, my1 = 88, 152, 168, 200
    mroi = warped_bgr[my0:my1, mx0:mx1]
    b = mroi[:, :, 0].astype(np.float32)
    g = mroi[:, :, 1].astype(np.float32)
    r = mroi[:, :, 2].astype(np.float32)

    skin_patch = np.concatenate([mroi[:8, :14].reshape(-1, 3), mroi[:8, -14:].reshape(-1, 3)], axis=0).astype(np.float32)
    sb, sg, sr = np.median(skin_patch, axis=0)
    lum_drop = 0.30 * (sr - r) + 0.50 * (sg - g) + 0.20 * (sb - b)

    yy, xx = np.mgrid[0:mroi.shape[0], 0:mroi.shape[1]]
    center_ell = ((xx - 40.0) ** 2 / (33.0 ** 2) + (yy - 22.0) ** 2 / (18.0 ** 2)) <= 1.0

    # Thin mouth contour + dark lip shadow
    mouth_dark = (lum_drop > 28.0) & (g < sg - 24.0) & center_ell
    # True dark inner mouth cavity (deep drop in G & brightness)
    cavity_dark = (lum_drop > 54.0) & (g < sg - 50.0) & center_ell

    # Keep central mouth connected components
    num, labels, stats, centroids = cv2.connectedComponentsWithStats(mouth_dark.astype(np.uint8))
    main_mouth = np.zeros_like(mouth_dark, dtype=bool)
    for cid in range(1, num):
        area = stats[cid, cv2.CC_STAT_AREA]
        cx_c, cy_c = centroids[cid]
        if area >= 6 and abs(cx_c - 40.0) < 22.0 and abs(cy_c - 22.0) < 13.0:
            main_mouth |= (labels == cid)

    # Strictly enclosed teeth: bright neutral pixels lying vertically BETWEEN upper and lower dark mouth pixels
    enclosed_teeth = np.zeros_like(main_mouth, dtype=bool)
    if np.any(main_mouth):
        for col in range(mroi.shape[1]):
            col_dark = np.where(main_mouth[:, col])[0]
            if len(col_dark) >= 2:
                y_top, y_bot = int(col_dark[0]), int(col_dark[-1])
                if y_bot - y_top >= 4:
                    # Interior band between top lip and bottom cavity
                    for row in range(y_top + 1, y_bot):
                        # Teeth are cooler/whiter than skin (B closer to R)
                        if b[row, col] > sb + 2.0 and g[row, col] > sg - 5.0 and r[row, col] > 215.0:
                            enclosed_teeth[row, col] = True

    open_mask = (cavity_dark & main_mouth) | enclosed_teeth
    full_mask = main_mouth | enclosed_teeth

    # Cavity metrics: only count interior columns where vertical span >= 3 px (rejects 1-2px closed lip line)
    ys, xs = np.where(full_mask)
    if len(xs) >= 6:
        m_width = float(xs.max() - xs.min() + 1)
        m_height = float(ys.max() - ys.min() + 1)
        m_cx = float(np.mean(xs)) - 40.0  # horizontal shift (+ right on image = anatomical Left)
        # Cavity vertical thickness per column (strictly measures open gap)
        col_heights = []
        for col in range(int(xs.min()), int(xs.max()) + 1):
            c_rows = np.where(open_mask[:, col])[0]
            if len(c_rows) > 0:
                col_heights.append(float(c_rows.max() - c_rows.min() + 1))
        cavity_area = float(np.sum(open_mask))
        # Effective cavity height: 80th percentile of open column spans (robust to thin corners)
        cavity_h = float(np.percentile(col_heights, 80)) if len(col_heights) >= 4 else 0.0
        # Subtract closed-line baseline thickness (~3.5px)
        gap_h = max(0.0, cavity_h - 3.8)
        gap_area = max(0.0, cavity_area - m_width * 2.6)

        # Curvature: compare left corner Y, right corner Y vs center Y
        xmin, xmax = int(xs.min()), int(xs.max())
        span = max(1.0, float(xmax - xmin))
        l_pts = ys[xs <= xmin + 0.22 * span]
        r_pts = ys[xs >= xmax - 0.22 * span]
        m_pts = ys[(xs >= xmin + 0.35 * span) & (xs <= xmax - 0.35 * span)]
        if len(l_pts) > 0 and len(r_pts) > 0 and len(m_pts) > 0:
            # Use upper lip / vertical midpoint at corners vs bottom-weighted middle for smile lift
            mid_y = float(np.mean(m_pts))
            # Image-left corner = anatomical Right; Image-right corner = anatomical Left
            curve_right = mid_y - float(np.mean(l_pts))
            curve_left = mid_y - float(np.mean(r_pts))
        else:
            curve_right = curve_left = 0.0
    else:
        m_width = m_height = m_cx = cavity_area = cavity_h = gap_h = gap_area = 0.0
        curve_left = curve_right = 0.0

    # --- 2. Eye openness in canonical space ---
    # Image-left eye (anatomical Right): x=[54..110], y=[90..128]
    # Image-right eye (anatomical Left): x=[146..202], y=[90..128]
    def eye_open_metric(x0, x1):
        eroi = warped_bgr[90:128, x0:x1]
        hsv = cv2.cvtColor(eroi, cv2.COLOR_BGR2HSV)
        eb = eroi[:, :, 0].astype(np.float32)
        eg = eroi[:, :, 1].astype(np.float32)
        er = eroi[:, :, 2].astype(np.float32)
        # Strictly exclude pale peach eyelid skin and overhanging hair bangs.
        # Measure vivid iris of any color + dark pupil strictly inside central lower eye aperture.
        iris_purple = (eb > eg + 10.0) & (hsv[:, :, 2] > 50) & (hsv[:, :, 2] < 235)
        iris_blue = (eb > er + 14.0) & (hsv[:, :, 2] > 45) & (hsv[:, :, 2] < 220)
        iris_red = (er > eg + 38.0) & (eg < 168.0) & (hsv[:, :, 2] > 50)
        iris_sat = (hsv[:, :, 1] > 78) & (hsv[:, :, 2] > 55) & (hsv[:, :, 2] < 220)
        # Tight central-lower eye ellipse (below forehead bangs)
        eyy, exx = np.mgrid[0:eroi.shape[0], 0:eroi.shape[1]]
        ec = ((exx - 28.0) ** 2 / (18.0 ** 2) + (eyy - 22.5) ** 2 / (9.5 ** 2)) <= 1.0
        eye_vis = (iris_purple | iris_blue | iris_red | iris_sat) & ec
        vis_area = float(np.sum(eye_vis))
        eys = np.where(eye_vis)[0]
        vis_h = float(np.percentile(eys, 92) - np.percentile(eys, 8)) if len(eys) >= 10 else 0.0
        return vis_area, vis_h

    eye_r_area, eye_r_h = eye_open_metric(54, 110)   # image-left = anatomical Right
    eye_l_area, eye_l_h = eye_open_metric(146, 202)  # image-right = anatomical Left

    return dict(
        m_width=m_width, m_height=m_height, m_cx=m_cx,
        cavity_area=cavity_area, cavity_h=cavity_h, gap_h=gap_h, gap_area=gap_area,
        curve_left=curve_left, curve_right=curve_right,
        eye_l_area=eye_l_area, eye_l_h=eye_l_h,
        eye_r_area=eye_r_area, eye_r_h=eye_r_h,
    )


def build_arkit_sequence_realistic(raw_records, n_frames: int, fps: float):
    """Calibrate native 52 MediaPipe ARKit blendshapes for realistic / semi-realistic 3D characters."""
    valid_idx = [i for i, r in enumerate(raw_records) if r is not None]
    if not valid_idx:
        raise RuntimeError("No valid face frames detected in video!")

    def pct(vals, q, default=0.0):
        arr = np.asarray(vals, dtype=np.float32)
        return float(np.percentile(arr, q)) if len(arr) > 0 else default

    mp_bl_lo = pct([raw_records[i]["mp"].get("eyeBlinkLeft", 0.0) for i in valid_idx], 10)
    mp_br_lo = pct([raw_records[i]["mp"].get("eyeBlinkRight", 0.0) for i in valid_idx], 10)
    mp_bu_lo = pct([raw_records[i]["mp"].get("browInnerUp", 0.0) for i in valid_idx], 10)
    mp_jaw_p98 = pct([raw_records[i]["mp"].get("jawOpen", 0.0) for i in valid_idx], 98)
    # Fallback canonical mouth-opening calibration when dark lipstick/stylization causes MediaPipe jawOpen to under-read
    use_cv_jaw = mp_jaw_p98 < 0.14 and all(raw_records[i]["cv"] is not None for i in valid_idx)
    cv_gap_lo = pct([raw_records[i]["cv"]["cavity_h"] for i in valid_idx], 25) if use_cv_jaw else 0.0
    cv_gap_hi = max(cv_gap_lo + 4.5, pct([raw_records[i]["cv"]["cavity_h"] for i in valid_idx], 97)) if use_cv_jaw else 1.0
    cv_area_lo = pct([raw_records[i]["cv"]["cavity_area"] for i in valid_idx], 30) if use_cv_jaw else 0.0
    cv_area_hi = max(cv_area_lo + 110.0, pct([raw_records[i]["cv"]["cavity_area"] for i in valid_idx], 97)) if use_cv_jaw else 1.0
    print(f"Realistic calibration ({len(valid_idx)}/{n_frames} tracked = {100.0*len(valid_idx)/n_frames:.1f}%): "
          f"blink_lo=({mp_bl_lo:.2f},{mp_br_lo:.2f}) brow_lo={mp_bu_lo:.2f} jaw_p98={mp_jaw_p98:.2f}"
          + (f" cv_jaw_h=[{cv_gap_lo:.1f}..{cv_gap_hi:.1f}] area=[{cv_area_lo:.0f}..{cv_area_hi:.0f}]" if use_cv_jaw else ""))

    W = np.zeros((n_frames, len(ARKIT_52)), dtype=np.float32)
    states = ["missing"] * n_frames

    # Per-channel calibration gains tuned for our ZEngine rigs (expressive without extreme mouth/lip artifacts)
    gains = {
        "jawOpen": min(0.75, 0.44 / max(mp_jaw_p98, 0.35)) if mp_jaw_p98 > 0.45 else 0.72,
        "jawForward": 0.45, "jawLeft": 0.45, "jawRight": 0.45,
        "mouthSmileLeft": 0.88, "mouthSmileRight": 0.88,
        "mouthFrownLeft": 0.72, "mouthFrownRight": 0.72,
        "mouthFunnel": 0.55, "mouthPucker": 0.65, "mouthClose": 0.40,
        "mouthLeft": 0.35, "mouthRight": 0.35,
        "mouthUpperUpLeft": 0.42, "mouthUpperUpRight": 0.42,
        "mouthLowerDownLeft": 0.42, "mouthLowerDownRight": 0.42,
        "mouthStretchLeft": 0.50, "mouthStretchRight": 0.50,
        "mouthDimpleLeft": 0.55, "mouthDimpleRight": 0.55,
        "mouthPressLeft": 0.55, "mouthPressRight": 0.55,
        "mouthRollUpper": 0.45, "mouthRollLower": 0.45,
        "mouthShrugUpper": 0.50, "mouthShrugLower": 0.50,
        "cheekSquintLeft": 0.65, "cheekSquintRight": 0.65, "cheekPuff": 0.55,
        "noseSneerLeft": 0.45, "noseSneerRight": 0.45,
        "browDownLeft": 0.82, "browDownRight": 0.82,
        "browOuterUpLeft": 0.82, "browOuterUpRight": 0.82,
        "eyeSquintLeft": 0.65, "eyeSquintRight": 0.65,
        "eyeWideLeft": 0.70, "eyeWideRight": 0.70,
        "tongueOut": 0.85,
    }

    for i in valid_idx:
        states[i] = "tracked"
        mp_bs = raw_records[i]["mp"]

        # Eyes: crisp blink detection preserving winks and full closures
        bl_raw = clamp01((mp_bs.get("eyeBlinkLeft", 0.0) - mp_bl_lo) / max(0.35, 0.72 - mp_bl_lo))
        br_raw = clamp01((mp_bs.get("eyeBlinkRight", 0.0) - mp_br_lo) / max(0.35, 0.72 - mp_br_lo))
        if bl_raw > 0.72:
            bl_raw = min(1.0, 0.72 + (bl_raw - 0.72) * 1.15)
        if br_raw > 0.72:
            br_raw = min(1.0, 0.72 + (br_raw - 0.72) * 1.15)
        if bl_raw < 0.08: bl_raw = 0.0
        if br_raw < 0.08: br_raw = 0.0
        W[i, ARKIT_IDX["eyeBlinkLeft"]] = bl_raw
        W[i, ARKIT_IDX["eyeBlinkRight"]] = br_raw

        # Gaze dampened while blinking
        gaze_scale = 0.65 * (1.0 - 0.85 * max(bl_raw, br_raw))
        for k in ("eyeLookDownLeft", "eyeLookDownRight", "eyeLookInLeft", "eyeLookInRight",
                  "eyeLookOutLeft", "eyeLookOutRight", "eyeLookUpLeft", "eyeLookUpRight"):
            val = max(0.0, (mp_bs.get(k, 0.0) - 0.08) / 0.92) * gaze_scale
            W[i, ARKIT_IDX[k]] = clamp01(val)

        # Brow inner up (baseline removed)
        bu = clamp01((mp_bs.get("browInnerUp", 0.0) - mp_bu_lo) / max(0.35, 0.85 - mp_bu_lo))
        W[i, ARKIT_IDX["browInnerUp"]] = clamp01(bu * 0.78)

        # All other ARKit channels
        for k, gain in gains.items():
            raw = mp_bs.get(k, 0.0)
            dead = 0.04 if k == "jawOpen" else 0.06
            val = max(0.0, (raw - dead) / (1.0 - dead)) * gain
            if k == "jawOpen":
                if use_cv_jaw:
                    cv_f = raw_records[i]["cv"]
                    jh = smoothstep(cv_gap_lo + 1.4, cv_gap_hi, cv_f["cavity_h"])
                    ja = smoothstep(cv_area_lo + 45.0, cv_area_hi, cv_f["cavity_area"])
                    cv_jaw = (0.55 * jh + 0.45 * ja) * 0.42
                    val = max(val, cv_jaw)
                val = min(val, 0.46)
            W[i, ARKIT_IDX[k]] = clamp01(val)

    # Smooth gap filling (neutral rest pose for long turn-aways)
    rest_pose = np.zeros(len(ARKIT_52), dtype=np.float32)
    # Subtle median smile for rest pose so turning back around feels seamless
    rest_pose[ARKIT_IDX["mouthSmileLeft"]] = min(0.25, float(np.median(W[valid_idx, ARKIT_IDX["mouthSmileLeft"]])))
    rest_pose[ARKIT_IDX["mouthSmileRight"]] = min(0.25, float(np.median(W[valid_idx, ARKIT_IDX["mouthSmileRight"]])))

    valid_set = set(valid_idx)
    i = 0
    while i < n_frames:
        if i in valid_set:
            i += 1
            continue
        j = i
        while j < n_frames and j not in valid_set:
            j += 1
        gap_len = j - i
        left_val = W[i - 1] if i > 0 else (W[j] if j < n_frames else rest_pose)
        right_val = W[j] if j < n_frames else left_val
        if gap_len <= int(round(0.45 * fps)):
            for k in range(gap_len):
                u = (k + 1) / (gap_len + 1)
                a = 0.5 - 0.5 * math.cos(math.pi * u)
                W[i + k] = (1.0 - a) * left_val + a * right_val
        else:
            fade = min(int(round(0.25 * fps)), gap_len // 2)
            for k in range(gap_len):
                if k < fade:
                    u = (k + 1) / max(1, fade)
                    a = 0.5 - 0.5 * math.cos(math.pi * u)
                    W[i + k] = (1.0 - a) * left_val + a * rest_pose
                elif k >= gap_len - fade:
                    u = (k - (gap_len - fade) + 1) / max(1, fade)
                    a = 0.5 - 0.5 * math.cos(math.pi * u)
                    W[i + k] = (1.0 - a) * rest_pose + a * right_val
                else:
                    W[i + k] = rest_pose
        i = j

    # Temporal smoothing
    blink_cols = {ARKIT_IDX["eyeBlinkLeft"], ARKIT_IDX["eyeBlinkRight"]}
    for c in range(len(ARKIT_52)):
        col = W[:, c]
        if np.max(col) < 1e-4:
            continue
        win = 5 if c in blink_cols else 7
        if n_frames >= win:
            W[:, c] = np.clip(savgol_filter(col, window_length=win, polyorder=2), 0.0, 1.0)

    # Seamless loop blend
    if n_frames > 12:
        loop_n = 5
        for k in range(loop_n):
            u = (k + 1) / loop_n
            a = 0.5 - 0.5 * math.cos(math.pi * u)
            W[n_frames - loop_n + k] = (1.0 - a) * W[n_frames - loop_n + k] + a * W[0]

    return W, states


def build_arkit_sequence(raw_records, n_frames: int, fps: float):
    """Calibrate raw MediaPipe + Anime-CV measurements into smooth 52 ARKit weights [n_frames, 52]."""
    valid_idx = [i for i, r in enumerate(raw_records) if r is not None]
    if not valid_idx:
        raise RuntimeError("No valid face frames detected in video!")

    # Compute percentile baselines across all tracked frames for self-calibration
    def pct(vals, q, default=0.0):
        arr = np.asarray(vals, dtype=np.float32)
        return float(np.percentile(arr, q)) if len(arr) > 0 else default

    eye_l_open_ref = max(120.0, pct([raw_records[i]["cv"]["eye_l_area"] for i in valid_idx], 88))
    eye_r_open_ref = max(120.0, pct([raw_records[i]["cv"]["eye_r_area"] for i in valid_idx], 88))
    eye_l_h_ref = max(10.0, pct([raw_records[i]["cv"]["eye_l_h"] for i in valid_idx], 88))
    eye_r_h_ref = max(10.0, pct([raw_records[i]["cv"]["eye_r_h"] for i in valid_idx], 88))

    gap_area_hi = max(180.0, pct([raw_records[i]["cv"]["gap_area"] for i in valid_idx], 97))
    gap_h_hi = max(8.0, pct([raw_records[i]["cv"]["gap_h"] for i in valid_idx], 97))
    w_lo = pct([raw_records[i]["cv"]["m_width"] for i in valid_idx], 10, 34.0)
    w_hi = max(w_lo + 12.0, pct([raw_records[i]["cv"]["m_width"] for i in valid_idx], 95, 56.0))

    # MediaPipe baseline offsets (subtract resting floor so neutral doesn't stay biased)
    mp_brow_up_lo = pct([raw_records[i]["mp"].get("browInnerUp", 0.0) for i in valid_idx], 12)
    mp_brow_up_hi = max(mp_brow_up_lo + 0.18, pct([raw_records[i]["mp"].get("browInnerUp", 0.0) for i in valid_idx], 96))
    mp_blink_l_lo = pct([raw_records[i]["mp"].get("eyeBlinkLeft", 0.0) for i in valid_idx], 12)
    mp_blink_r_lo = pct([raw_records[i]["mp"].get("eyeBlinkRight", 0.0) for i in valid_idx], 12)

    print(f"Calibration baselines ({len(valid_idx)}/{n_frames} tracked frames = {100.0*len(valid_idx)/n_frames:.1f}%):")
    print(f"  eye_L ref area={eye_l_open_ref:.0f} h={eye_l_h_ref:.1f} | eye_R ref area={eye_r_open_ref:.0f} h={eye_r_h_ref:.1f}")
    print(f"  mouth gap_area_hi={gap_area_hi:.0f} gap_h_hi={gap_h_hi:.1f} width=[{w_lo:.1f}, {w_hi:.1f}]")
    print(f"  mp_brow_up=[{mp_brow_up_lo:.2f}, {mp_brow_up_hi:.2f}] mp_blink_lo=({mp_blink_l_lo:.2f}, {mp_blink_r_lo:.2f})")

    W = np.zeros((n_frames, len(ARKIT_52)), dtype=np.float32)
    states = ["missing"] * n_frames

    for i in valid_idx:
        states[i] = "tracked"
        mp_bs = raw_records[i]["mp"]
        cv_f = raw_records[i]["cv"]

        # --- 1. Eyes: fuse MediaPipe blink with canonical anime iris visibility ---
        open_l = 0.65 * (cv_f["eye_l_area"] / eye_l_open_ref) + 0.35 * (cv_f["eye_l_h"] / eye_l_h_ref)
        open_r = 0.65 * (cv_f["eye_r_area"] / eye_r_open_ref) + 0.35 * (cv_f["eye_r_h"] / eye_r_h_ref)
        cv_blink_l = smoothstep(0.74, 0.16, open_l)
        cv_blink_r = smoothstep(0.74, 0.16, open_r)

        mp_bl = clamp01((mp_bs.get("eyeBlinkLeft", 0.0) - mp_blink_l_lo) / max(0.28, 0.68 - mp_blink_l_lo))
        mp_br = clamp01((mp_bs.get("eyeBlinkRight", 0.0) - mp_blink_r_lo) / max(0.28, 0.68 - mp_blink_r_lo))

        # Blend both signals: iris-free closed eyelids reach 0.95-1.00 cleanly; half-lids sit at 0.50-0.68
        blink_l = 0.48 * mp_bl + 0.52 * cv_blink_l
        blink_r = 0.48 * mp_br + 0.52 * cv_blink_r
        if open_l > 0.78 and mp_bl < 0.35:
            blink_l *= 0.12
        if open_r > 0.78 and mp_br < 0.35:
            blink_r *= 0.12
        # Push genuine full eye closures cleanly to 0.95-1.00 (even with tiny eyeshadow/lash tint)
        if (cv_blink_l > 0.72 and mp_bl > 0.78) or (cv_blink_l > 0.85 and mp_bl > 0.55):
            blink_l = max(blink_l, 0.96)
        if (cv_blink_r > 0.72 and mp_br > 0.78) or (cv_blink_r > 0.85 and mp_br > 0.55):
            blink_r = max(blink_r, 0.96)
        # Soft coupling when both eyes are nearly equally blinking/half-closed (avoid tiny noise asymmetry)
        if abs(blink_l - blink_r) < 0.22 and min(blink_l, blink_r) > 0.30:
            avg_b = 0.5 * (blink_l + blink_r)
            blink_l = 0.78 * avg_b + 0.22 * blink_l
            blink_r = 0.78 * avg_b + 0.22 * blink_r

        W[i, ARKIT_IDX["eyeBlinkLeft"]] = clamp01(blink_l)
        W[i, ARKIT_IDX["eyeBlinkRight"]] = clamp01(blink_r)

        # Eye squint (dreamy half-lids & happy smiling cheeks)
        mp_sql = mp_bs.get("eyeSquintLeft", 0.0)
        mp_sqr = mp_bs.get("eyeSquintRight", 0.0)
        W[i, ARKIT_IDX["eyeSquintLeft"]] = clamp01(0.45 * mp_sql + 0.20 * (1.0 - abs(blink_l - 0.55) * 2.0) * (blink_l > 0.25))
        W[i, ARKIT_IDX["eyeSquintRight"]] = clamp01(0.45 * mp_sqr + 0.20 * (1.0 - abs(blink_r - 0.55) * 2.0) * (blink_r > 0.25))

        # Eye wide (sparkling wide-open eyes when not blinking)
        wide_l = smoothstep(0.92, 1.15, open_l) * (1.0 - blink_l)
        wide_r = smoothstep(0.92, 1.15, open_r) * (1.0 - blink_r)
        W[i, ARKIT_IDX["eyeWideLeft"]] = clamp01(0.55 * wide_l + 0.35 * mp_bs.get("eyeWideLeft", 0.0) * (1.0 - blink_l))
        W[i, ARKIT_IDX["eyeWideRight"]] = clamp01(0.55 * wide_r + 0.35 * mp_bs.get("eyeWideRight", 0.0) * (1.0 - blink_r))

        # Eye gaze (scaled gently and dampened while blinking)
        gaze_scale = 0.65 * (1.0 - 0.85 * max(blink_l, blink_r))
        for k in ("eyeLookDownLeft", "eyeLookDownRight", "eyeLookInLeft", "eyeLookInRight",
                  "eyeLookOutLeft", "eyeLookOutRight", "eyeLookUpLeft", "eyeLookUpRight"):
            val = mp_bs.get(k, 0.0)
            # Deadzone small noise < 0.08
            val = max(0.0, (val - 0.08) / 0.92) * gaze_scale
            W[i, ARKIT_IDX[k]] = clamp01(val)

        # --- 2. Brows ---
        brow_in = clamp01((mp_bs.get("browInnerUp", 0.0) - mp_brow_up_lo) / (mp_brow_up_hi - mp_brow_up_lo))
        W[i, ARKIT_IDX["browInnerUp"]] = clamp01(brow_in * 0.72)
        W[i, ARKIT_IDX["browOuterUpLeft"]] = clamp01(mp_bs.get("browOuterUpLeft", 0.0) * 0.75 + brow_in * 0.22)
        W[i, ARKIT_IDX["browOuterUpRight"]] = clamp01(mp_bs.get("browOuterUpRight", 0.0) * 0.75 + brow_in * 0.22)
        W[i, ARKIT_IDX["browDownLeft"]] = clamp01(mp_bs.get("browDownLeft", 0.0) * 0.70)
        W[i, ARKIT_IDX["browDownRight"]] = clamp01(mp_bs.get("browDownRight", 0.0) * 0.70)

        # --- 3. Mouth & Jaw (from canonical anime mouth ROI) ---
        open_area_norm = smoothstep(22.0, gap_area_hi, cv_f["gap_area"])
        open_h_norm = smoothstep(1.2, gap_h_hi, cv_f["gap_h"])
        open_raw = 0.55 * open_area_norm + 0.45 * open_h_norm
        # Calibrate max jawOpen to 0.42 so both Main and Anime rigs show clean, cute singing smiles
        jaw_open = clamp01(open_raw * 0.42)
        W[i, ARKIT_IDX["jawOpen"]] = jaw_open

        width_norm = smoothstep(w_lo, w_hi, cv_f["m_width"])
        # Smile lift from upward corner curvature + width
        smile_l_raw = smoothstep(0.6, 4.4, cv_f["curve_left"]) * 0.65 + width_norm * 0.35
        smile_r_raw = smoothstep(0.6, 4.4, cv_f["curve_right"]) * 0.65 + width_norm * 0.35
        # Keep mild symmetry coupling so camera yaw doesn't distort a symmetric smile
        avg_sm = 0.5 * (smile_l_raw + smile_r_raw)
        smile_l = clamp01((0.70 * avg_sm + 0.30 * smile_l_raw) * 0.80)
        smile_r = clamp01((0.70 * avg_sm + 0.30 * smile_r_raw) * 0.80)

        W[i, ARKIT_IDX["mouthSmileLeft"]] = smile_l
        W[i, ARKIT_IDX["mouthSmileRight"]] = smile_r

        # Frown if corners curve downward
        frown_l = smoothstep(-0.3, -2.5, cv_f["curve_left"]) * 0.65
        frown_r = smoothstep(-0.3, -2.5, cv_f["curve_right"]) * 0.65
        W[i, ARKIT_IDX["mouthFrownLeft"]] = clamp01(frown_l)
        W[i, ARKIT_IDX["mouthFrownRight"]] = clamp01(frown_r)

        # Roundness vs wide open mouth shape
        aspect_open = cv_f["gap_h"] / max(cv_f["m_width"], 12.0)
        funnel = smoothstep(0.16, 0.38, aspect_open) * smoothstep(0.10, 0.35, jaw_open) * 0.35
        pucker = smoothstep(0.24, 0.45, aspect_open) * (1.0 - width_norm) * 0.28
        W[i, ARKIT_IDX["mouthFunnel"]] = clamp01(funnel)
        W[i, ARKIT_IDX["mouthPucker"]] = clamp01(pucker)

        # Upper/lower lip parting and stretch when singing/smiling wide (kept gentle so Main lip seam stays clean)
        W[i, ARKIT_IDX["mouthUpperUpLeft"]] = clamp01(jaw_open * 0.18 * (0.5 + 0.5 * width_norm))
        W[i, ARKIT_IDX["mouthUpperUpRight"]] = clamp01(jaw_open * 0.18 * (0.5 + 0.5 * width_norm))
        W[i, ARKIT_IDX["mouthLowerDownLeft"]] = clamp01(jaw_open * 0.20)
        W[i, ARKIT_IDX["mouthLowerDownRight"]] = clamp01(jaw_open * 0.20)
        W[i, ARKIT_IDX["mouthStretchLeft"]] = clamp01(smile_l * jaw_open * 0.35)
        W[i, ARKIT_IDX["mouthStretchRight"]] = clamp01(smile_r * jaw_open * 0.35)

        # Dimples & cheek squint follow genuine smile naturally
        W[i, ARKIT_IDX["mouthDimpleLeft"]] = clamp01(smile_l * 0.26)
        W[i, ARKIT_IDX["mouthDimpleRight"]] = clamp01(smile_r * 0.26)
        W[i, ARKIT_IDX["cheekSquintLeft"]] = clamp01(max(smile_l * 0.44, mp_bs.get("cheekSquintLeft", 0.0) * 0.45))
        W[i, ARKIT_IDX["cheekSquintRight"]] = clamp01(max(smile_r * 0.44, mp_bs.get("cheekSquintRight", 0.0) * 0.45))

        # Subtle mouth horizontal shift (high deadzone to avoid perspective yaw drift on head turns)
        m_shift = cv_f["m_cx"] / 20.0
        if m_shift > 0.38:
            W[i, ARKIT_IDX["mouthLeft"]] = clamp01((m_shift - 0.38) * 0.22)
        elif m_shift < -0.38:
            W[i, ARKIT_IDX["mouthRight"]] = clamp01((-m_shift - 0.38) * 0.22)

        # Subtle press when closed and relaxed
        if jaw_open < 0.03 and avg_sm < 0.35:
            W[i, ARKIT_IDX["mouthPressLeft"]] = 0.12
            W[i, ARKIT_IDX["mouthPressRight"]] = 0.12

        # Subtle nose sneer from MediaPipe
        W[i, ARKIT_IDX["noseSneerLeft"]] = clamp01(mp_bs.get("noseSneerLeft", 0.0) * 0.25)
        W[i, ARKIT_IDX["noseSneerRight"]] = clamp01(mp_bs.get("noseSneerRight", 0.0) * 0.25)

    # --- 4. Fill missing/occluded gaps smoothly ---
    # Rest pose for long back-turns (gentle neutral smile so turning back around feels alive)
    rest_pose = np.zeros(len(ARKIT_52), dtype=np.float32)
    rest_pose[ARKIT_IDX["mouthSmileLeft"]] = 0.25
    rest_pose[ARKIT_IDX["mouthSmileRight"]] = 0.25
    rest_pose[ARKIT_IDX["cheekSquintLeft"]] = 0.10
    rest_pose[ARKIT_IDX["cheekSquintRight"]] = 0.10

    valid_set = set(valid_idx)
    # Find contiguous missing runs
    i = 0
    while i < n_frames:
        if i in valid_set:
            i += 1
            continue
        j = i
        while j < n_frames and j not in valid_set:
            j += 1
        gap_len = j - i
        left_val = W[i - 1] if i > 0 else (W[j] if j < n_frames else rest_pose)
        right_val = W[j] if j < n_frames else left_val
        if gap_len <= int(round(0.45 * fps)):
            # Smooth cosine interpolation across short occlusions (e.g. hand crossing face)
            for k in range(gap_len):
                u = (k + 1) / (gap_len + 1)
                a = 0.5 - 0.5 * math.cos(math.pi * u)
                W[i + k] = (1.0 - a) * left_val + a * right_val
        else:
            # Longer turn-away: ease out to rest_pose, hold, ease back in
            fade = min(int(round(0.25 * fps)), gap_len // 2)
            for k in range(gap_len):
                if k < fade:
                    u = (k + 1) / max(1, fade)
                    a = 0.5 - 0.5 * math.cos(math.pi * u)
                    W[i + k] = (1.0 - a) * left_val + a * rest_pose
                elif k >= gap_len - fade:
                    u = (k - (gap_len - fade) + 1) / max(1, fade)
                    a = 0.5 - 0.5 * math.cos(math.pi * u)
                    W[i + k] = (1.0 - a) * rest_pose + a * right_val
                else:
                    W[i + k] = rest_pose
        i = j

    # --- 5. Temporal smoothing (preserve sharp blinks, smooth mouth/brows/gaze) ---
    blink_cols = {ARKIT_IDX["eyeBlinkLeft"], ARKIT_IDX["eyeBlinkRight"]}
    for c in range(len(ARKIT_52)):
        col = W[:, c]
        if np.max(col) < 1e-4:
            continue
        win = 5 if c in blink_cols else 7
        if n_frames >= win:
            W[:, c] = np.clip(savgol_filter(col, window_length=win, polyorder=2), 0.0, 1.0)

    # Ensure seamless loop between frame 0 and frame -1 (blend last 4 frames gently toward frame 0)
    if n_frames > 12:
        loop_n = 5
        for k in range(loop_n):
            u = (k + 1) / loop_n
            a = 0.5 - 0.5 * math.cos(math.pi * u)
            W[n_frames - loop_n + k] = (1.0 - a) * W[n_frames - loop_n + k] + a * W[0]

    return W, states


def write_tsv(out_path: str, W: np.ndarray, states, fps: float, src_frames):
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    header = ["export_frame", "export_seconds", "source_frame", "source_seconds", "state"] + ARKIT_52
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\t".join(header) + "\n")
        for i in range(W.shape[0]):
            sec = i / fps
            sf, ssec = src_frames[i]
            # Write "tracked" for interpolated frames too so RgbMocapFaceClip uses our smooth interpolated curves
            st = "reference" if i == 0 else "tracked"
            vals = "\t".join(f"{float(W[i, c]):.5f}" for c in range(W.shape[1]))
            f.write(f"{i}\t{sec:.6f}\t{sf}\t{ssec:.6f}\t{st}\t{vals}\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--style", choices=("anime", "realistic"), default="anime")
    ap.add_argument("--fps", type=float, default=30.0)
    ap.add_argument("--duration", type=float, default=30.0)
    ap.add_argument("--frames", type=int, default=0, help="Exact number of output frames (overrides duration*fps+1)")
    ap.add_argument("--diag-grid", default="")
    args = ap.parse_args()

    detector = make_detector(args.model)
    cap = cv2.VideoCapture(args.video)
    if not cap.isOpened():
        raise RuntimeError(f"Cannot open video: {args.video}")
    v_fps = cap.get(cv2.CAP_PROP_FPS) or 60.0
    v_total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    n_frames = args.frames if args.frames > 0 else (int(round(args.duration * args.fps)) + 1)

    raw_records = [None] * n_frames
    src_frames = []
    prev_box = None
    last_src_idx = -1
    cached_frame = None
    diag_samples = {}
    diag_targets = {min(n_frames - 1, int(round(i * 1.2 * args.fps))) for i in range(25)}

    for i in range(n_frames):
        t = i / args.fps
        sf = min(v_total - 1, int(round(t * v_fps)))
        src_frames.append((sf, sf / v_fps))
        if sf != last_src_idx:
            if last_src_idx >= 0 and sf > last_src_idx and (sf - last_src_idx) <= 4:
                for _ in range(sf - last_src_idx):
                    ok, cached_frame = cap.read()
                    if not ok:
                        break
            else:
                cap.set(cv2.CAP_PROP_POS_FRAMES, sf)
                ok, cached_frame = cap.read()
            last_src_idx = sf
        frame = cached_frame
        if frame is None:
            continue

        res, box = find_face(detector, frame, prev_box=prev_box, style=args.style)
        if res is not None:
            pts, bs, mat = res
            prev_box = box
            warped = warp_canonical(frame, pts)
            cv_f = analyze_canonical_features(warped)
            raw_records[i] = {"mp": bs, "cv": cv_f}
            if args.diag_grid and i in diag_targets:
                diag_samples[i] = (warped, True)
        else:
            prev_box = None
            if args.diag_grid and i in diag_targets:
                H_f, W_f = frame.shape[:2]
                diag_samples[i] = (cv2.resize(frame[int(H_f * 0.05):int(H_f * 0.35), int(W_f * 0.30):int(W_f * 0.70)], (256, 256)), False)

        if (i + 1) % 300 == 0 or i == n_frames - 1:
            tracked_so_far = sum(1 for r in raw_records[:i + 1] if r is not None)
            print(f"Progress: {i + 1}/{n_frames} frames ({tracked_so_far} tracked)")

    cap.release()
    if args.style == "realistic":
        W, states = build_arkit_sequence_realistic(raw_records, n_frames, args.fps)
    else:
        W, states = build_arkit_sequence(raw_records, n_frames, args.fps)
    write_tsv(args.output, W, states, args.fps, src_frames)
    print(f"Wrote {n_frames} frames -> {args.output}")

    # Print summary statistics of active channels
    print("Channel max/mean/p90 summary (active channels):")
    for c, name in enumerate(ARKIT_52):
        mx = float(np.max(W[:, c]))
        if mx > 0.05:
            print(f"  {name:22s}: mean={float(np.mean(W[:,c])):.3f}  p90={float(np.percentile(W[:,c],90)):.3f}  max={mx:.3f}")

    if args.diag_grid:
        tiles = []
        for idx_k in range(25):
            fi = min(n_frames - 1, int(round(idx_k * 1.2 * args.fps)))
            img, ok_flag = diag_samples.get(fi, (np.zeros((256, 256, 3), dtype=np.uint8), False))
            tile = cv2.resize(img, (240, 240))
            col = (0, 255, 0) if ok_flag else (0, 140, 255)
            tag = "OK" if ok_flag else "INTERP"
            bl = W[fi, ARKIT_IDX["eyeBlinkLeft"]]
            br = W[fi, ARKIT_IDX["eyeBlinkRight"]]
            jo = W[fi, ARKIT_IDX["jawOpen"]]
            sm = 0.5 * (W[fi, ARKIT_IDX["mouthSmileLeft"]] + W[fi, ARKIT_IDX["mouthSmileRight"]])
            bu = W[fi, ARKIT_IDX["browInnerUp"]]
            cv2.putText(tile, f"{fi/args.fps:.1f}s {tag}", (6, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.55, col, 2)
            cv2.putText(tile, f"Blk:{bl:.2f}/{br:.2f} Jaw:{jo:.2f}", (6, 214), cv2.FONT_HERSHEY_SIMPLEX, 0.44, (255, 255, 0), 1)
            cv2.putText(tile, f"Sml:{sm:.2f} Brw:{bu:.2f}", (6, 232), cv2.FONT_HERSHEY_SIMPLEX, 0.44, (255, 255, 0), 1)
            tiles.append(tile)
        rows = [np.hstack(tiles[r * 5:(r + 1) * 5]) for r in range(5)]
        cv2.imwrite(args.diag_grid, np.vstack(rows), [cv2.IMWRITE_JPEG_QUALITY, 92])
        print("Saved diagnostic grid:", args.diag_grid)


if __name__ == "__main__":
    main()
