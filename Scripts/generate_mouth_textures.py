"""Generate high-resolution PBR textures (BaseColor, Normal, Roughness/MR) for teeth and tongue.

UV conventions:
  Teeth (1024x1024):
    u in [0, 1] along dental arch (0 = right molar, 0.5 = central incisor midline, 1 = left molar)
    v in [0.00, 0.50] = upper arch (v=0.00 upper gum root -> v=0.16 gumline -> v=0.49 biting edge)
    v in [0.50, 1.00] = lower arch (v=0.51 biting edge -> v=0.84 gumline -> v=1.00 lower gum root)
  Tongue (1024x1024):
    u in [0, 1] across tongue width (0.5 = median sulcus midline)
    v in [0, 1] along tongue length (v=0 = front tip, v=1 = back root)

Run with:
  python Scripts/generate_mouth_textures.py
"""
import os
import math
import numpy as np
import cv2

OUT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Textures")


def smoothstep(a, b, x):
    t = np.clip((x - a) / np.maximum(b - a, 1e-8), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def fbm_noise(h, w, octaves=(8, 16, 32, 64, 128), weights=(0.35, 0.25, 0.20, 0.12, 0.08), seed=42):
    rng = np.random.default_rng(seed)
    acc = np.zeros((h, w), dtype=np.float32)
    for freq, wt in zip(octaves, weights):
        grid = rng.standard_normal((max(2, freq), max(2, freq))).astype(np.float32)
        up = cv2.resize(grid, (w, h), interpolation=cv2.INTER_CUBIC)
        acc += up * wt
    mn, mx = acc.min(), acc.max()
    return (acc - mn) / max(mx - mn, 1e-6)


def height_to_normal(height: np.ndarray, strength: float = 2.0) -> np.ndarray:
    """Convert scalar heightfield [0..1] to OpenGL tangent-space RGB normal map (uint8 BGR for cv2)."""
    gx = cv2.Sobel(height.astype(np.float32), cv2.CV_32F, 1, 0, ksize=3) * strength
    gy = cv2.Sobel(height.astype(np.float32), cv2.CV_32F, 0, 1, ksize=3) * strength
    # glTF normal map: +X right, +Y down in image -> flip gy for OpenGL (+Y up)
    nx = -gx
    ny = gy
    nz = np.ones_like(nx)
    inv_l = 1.0 / np.sqrt(nx * nx + ny * ny + nz * nz + 1e-12)
    nx *= inv_l
    ny *= inv_l
    nz *= inv_l
    r = np.clip((nx * 0.5 + 0.5) * 255.0, 0, 255).astype(np.uint8)
    g = np.clip((ny * 0.5 + 0.5) * 255.0, 0, 255).astype(np.uint8)
    b = np.clip((nz * 0.5 + 0.5) * 255.0, 0, 255).astype(np.uint8)
    return cv2.merge([b, g, r])


def build_teeth_textures(size=1024):
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    u = (xx + 0.5) / size
    v = (yy + 0.5) / size

    # Anatomical tooth boundary positions along u in [0, 1] (symmetric around u = 0.5)
    # Upper: wider central incisors (0.068 each), narrower laterals (0.056), canines (0.058), premolars/molars
    upper_half = [0.0, 0.068, 0.124, 0.182, 0.242, 0.308, 0.382, 0.460, 0.55]
    # Lower: slimmer central & lateral incisors (0.052 each), canines (0.056), premolars/molars
    lower_half = [0.0, 0.052, 0.104, 0.160, 0.222, 0.290, 0.368, 0.452, 0.55]

    noise_fine = fbm_noise(size, size, octaves=(16, 32, 64, 128), weights=(0.3, 0.3, 0.25, 0.15), seed=101)
    noise_vein = fbm_noise(size, size, octaves=(6, 12, 24, 48), weights=(0.4, 0.3, 0.2, 0.1), seed=202)
    # Subtle vertical enamel striations
    striations = cv2.resize(
        np.random.default_rng(303).standard_normal((16, 256)).astype(np.float32),
        (size, size), interpolation=cv2.INTER_CUBIC
    )
    striations = (striations - striations.min()) / max(striations.max() - striations.min(), 1e-6)

    def eval_arch(u_arr, t_from_root, half_bounds, is_upper: bool):
        """t_from_root: 0 at gum root, ~0.34 at gumline, 1.0 at biting edge."""
        du = np.abs(u_arr - 0.5)
        bounds = np.array(half_bounds, dtype=np.float32)
        idx = np.clip(np.searchsorted(bounds, du, side="right") - 1, 0, len(bounds) - 2)
        b0 = bounds[idx]
        b1 = bounds[idx + 1]
        # Local normalized coordinate across individual tooth [0..1], 0.5 = tooth center
        tu = np.clip((du - b0) / np.maximum(b1 - b0, 1e-5), 0.0, 1.0)
        dist_edge = np.minimum(tu, 1.0 - tu)  # 0 at interdental seam, 0.5 at tooth center

        # Scalloped gingival arch at the root edge so visible crowns show clean enamel without gummy look
        arch_curve = np.sin(np.pi * tu) ** 0.75
        gumline = 0.19 - 0.038 * arch_curve + 0.012 * smoothstep(0.18, 0.42, du)

        # Smooth mask: 0 = gum, 1 = tooth enamel
        enamel_mask = smoothstep(gumline - 0.022, gumline + 0.026, t_from_root)
        # Gingival margin crease right at the gum-tooth junction
        gum_crease = np.exp(-((t_from_root - gumline) / 0.022) ** 2)

        # Local vertical position along tooth crown [0 = neck at gumline, 1 = incisal edge]
        crown_t = np.clip((t_from_root - gumline) / np.maximum(1.0 - gumline, 0.2), 0.0, 1.0)

        # Interdental groove (sharp near seam, softening slightly near top & biting embrasure)
        gap_width = 0.095 + 0.045 * (crown_t ** 2)
        interdental = 1.0 - smoothstep(0.0, gap_width, dist_edge)
        # Gentle embrasure notch at biting tips between teeth
        embrasure = (1.0 - smoothstep(0.0, 0.16, dist_edge)) * smoothstep(0.84, 1.0, crown_t)

        # Back-of-mouth natural depth darkening (molars recede into shadow)
        back_ao = 1.0 - 0.22 * smoothstep(0.24, 0.48, du)

        # --- Enamel color (RGB 0..1) ---
        # Warm creamy ivory near gumline -> luminous pearl white mid-crown -> subtle translucent pearl at tip
        c_neck = np.array([0.935, 0.892, 0.822], dtype=np.float32) if is_upper else np.array([0.910, 0.868, 0.802], dtype=np.float32)
        c_mid = np.array([0.985, 0.975, 0.952], dtype=np.float32) if is_upper else np.array([0.960, 0.948, 0.922], dtype=np.float32)
        c_tip = np.array([0.955, 0.962, 0.968], dtype=np.float32)

        w_mid = smoothstep(0.0, 0.45, crown_t)[..., None]
        w_tip = smoothstep(0.76, 1.0, crown_t)[..., None] * 0.42
        tooth_col = c_neck * (1.0 - w_mid) + c_mid * w_mid
        tooth_col = tooth_col * (1.0 - w_tip) + c_tip * w_tip

        # Subtle enamel striation & warm organic variation
        tooth_col *= (0.975 + 0.035 * striations[..., None] + 0.02 * (noise_fine[..., None] - 0.5))

        # Soft interdental & gumline crevice shading (gentle warm-pearl shadow, never harsh picket-fence)
        crevice_col = np.array([0.74, 0.65, 0.61], dtype=np.float32)
        gap_shade = np.clip(interdental * 0.34 + embrasure * 0.32, 0.0, 0.55)[..., None]
        tooth_col = tooth_col * (1.0 - gap_shade) + crevice_col * gap_shade

        # Slight warm blush right at the gum-tooth collar
        collar = gum_crease[..., None] * 0.14
        tooth_col = tooth_col * (1.0 - collar) + np.array([0.82, 0.52, 0.53], dtype=np.float32) * collar

        # --- Gum color (RGB 0..1) ---
        c_gum_margin = np.array([0.855, 0.515, 0.530], dtype=np.float32)
        c_gum_deep = np.array([0.660, 0.320, 0.355], dtype=np.float32)
        gum_grad = smoothstep(0.0, 0.20, t_from_root)[..., None]
        gum_col = c_gum_deep * (1.0 - gum_grad) + c_gum_margin * gum_grad
        # Subtle vascular mottling + papilla highlights between teeth
        papilla = (1.0 - arch_curve)[..., None] * smoothstep(0.10, 0.20, t_from_root)[..., None] * 0.07
        gum_col = gum_col * (0.92 + 0.14 * noise_vein[..., None]) + papilla
        # Darken gum-tooth margin gently
        gum_col *= (1.0 - 0.22 * gum_crease[..., None])

        # Blend gum & teeth + back-of-mouth AO
        em = enamel_mask[..., None]
        col = (gum_col * (1.0 - em) + tooth_col * em) * back_ao[..., None]
        col = np.clip(col, 0.0, 1.0)

        # --- Heightfield for normal map ---
        # Each tooth is gently convex horizontally & vertically; interdental grooves dip in
        tooth_pillow = (np.sin(np.pi * tu) ** 0.55) * (0.65 + 0.35 * np.sin(np.pi * np.clip(crown_t, 0.0, 1.0)))
        tooth_h = 0.58 + 0.28 * tooth_pillow - 0.24 * interdental + 0.025 * striations
        # Gums bulge slightly above the enamel collar, with a recessed sulcus crease
        gum_h = 0.62 + 0.14 * smoothstep(0.05, 0.30, t_from_root) - 0.18 * gum_crease + 0.03 * noise_vein
        height = gum_h * (1.0 - enamel_mask) + tooth_h * enamel_mask

        # --- Roughness (green channel of glTF metallicRoughnessTexture) ---
        # Shiny wet enamel (0.16..0.24), matte-ish crevice (0.42), moist smooth gums (0.26..0.34)
        rough_tooth = 0.17 + 0.05 * (1.0 - crown_t) + 0.24 * interdental + 0.03 * noise_fine
        rough_gum = 0.27 + 0.06 * noise_vein + 0.08 * gum_crease
        rough = np.clip(rough_gum * (1.0 - enamel_mask) + rough_tooth * enamel_mask, 0.12, 0.65)
        return col, height, rough

    is_up = v < 0.50
    t_up = np.clip(v / 0.49, 0.0, 1.0)
    t_lo = np.clip((1.0 - v) / 0.49, 0.0, 1.0)

    col_u, h_u, r_u = eval_arch(u, t_up, upper_half, True)
    col_l, h_l, r_l = eval_arch(u, t_lo, lower_half, False)

    col = np.where(is_up[..., None], col_u, col_l)
    height = np.where(is_up, h_u, h_l)
    rough = np.where(is_up, r_u, r_l)

    # Save BaseColor (BGR for OpenCV)
    base_bgr = cv2.merge([
        np.clip(col[:, :, 2] * 255.0, 0, 255).astype(np.uint8),
        np.clip(col[:, :, 1] * 255.0, 0, 255).astype(np.uint8),
        np.clip(col[:, :, 0] * 255.0, 0, 255).astype(np.uint8),
    ])
    nrm_bgr = height_to_normal(cv2.GaussianBlur(height, (3, 3), 0.7), strength=2.2)
    # glTF metallicRoughness: R=255, G=roughness, B=metallic(0)
    mr_bgr = cv2.merge([
        np.zeros((size, size), dtype=np.uint8),
        np.clip(rough * 255.0, 0, 255).astype(np.uint8),
        np.full((size, size), 255, dtype=np.uint8),
    ])
    return base_bgr, nrm_bgr, mr_bgr


def build_tongue_textures(size=1024):
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    u = (xx + 0.5) / size
    v = (yy + 0.5) / size  # 0 = front tip, 1 = back root

    du = np.abs(u - 0.5) * 2.0  # 0 at midline, 1 at side edge

    # Multi-scale organic papillae noise (fine velvety stipple + medium soft tonal mottling)
    n_broad = fbm_noise(size, size, octaves=(6, 12, 24), weights=(0.5, 0.3, 0.2), seed=404)
    n_med = fbm_noise(size, size, octaves=(24, 48, 96), weights=(0.4, 0.35, 0.25), seed=505)
    # Fine papillae dots
    rng = np.random.default_rng(606)
    p_fine = cv2.resize(rng.random((220, 220)).astype(np.float32), (size, size), interpolation=cv2.INTER_CUBIC)
    p_fine = smoothstep(0.35, 0.82, p_fine)

    # Dorsal papillae zone (stronger in central body, fading to smooth rosy flesh at tip & margins)
    dorsum = (1.0 - smoothstep(0.55, 0.92, du)) * smoothstep(0.10, 0.30, v) * (1.0 - smoothstep(0.82, 0.98, v))

    # Median sulcus (delicate central groove along u=0.5, v in [0.14..0.88])
    sulcus_len = smoothstep(0.12, 0.26, v) * (1.0 - smoothstep(0.80, 0.96, v))
    sulcus = np.exp(-((du / 0.085) ** 2)) * sulcus_len

    # Base colors (RGB 0..1): appealing rosy-coral pink tip -> natural rose mid -> deeper berry root
    c_tip = np.array([0.925, 0.515, 0.545], dtype=np.float32)
    c_mid = np.array([0.855, 0.435, 0.475], dtype=np.float32)
    c_root = np.array([0.560, 0.220, 0.265], dtype=np.float32)
    c_edge = np.array([0.895, 0.475, 0.510], dtype=np.float32)
    c_sulcus = np.array([0.665, 0.280, 0.330], dtype=np.float32)

    w_mid = smoothstep(0.05, 0.45, v)[..., None]
    w_root = smoothstep(0.58, 0.98, v)[..., None]
    col = c_tip * (1.0 - w_mid) + c_mid * w_mid
    col = col * (1.0 - w_root) + c_root * w_root

    # Slightly warmer/brighter glossy margins
    w_edge = smoothstep(0.62, 0.95, du)[..., None] * (1.0 - 0.65 * w_root)
    col = col * (1.0 - w_edge * 0.45) + c_edge * (w_edge * 0.45)

    # Organic broad mottling + delicate pale-pink velvety papillae sheen on dorsum
    col *= (0.93 + 0.13 * n_broad[..., None])
    velvet = (0.045 * n_med + 0.040 * p_fine) * dorsum
    col = col + np.array([0.08, 0.06, 0.06], dtype=np.float32) * (velvet[..., None] * 2.2)

    # Median sulcus shading
    col = col * (1.0 - 0.38 * sulcus[..., None]) + c_sulcus * (0.38 * sulcus[..., None])

    # Subtle moisture specular tint near front tip
    col = np.clip(col, 0.0, 1.0)

    # Heightfield for normal map: two softly pillowed halves split by median sulcus + delicate papillae
    lobe = np.sin(np.pi * np.clip((du - 0.04) / 0.88, 0.0, 1.0)) * (1.0 - smoothstep(0.85, 1.0, du))
    height = 0.55 + 0.16 * lobe - 0.28 * sulcus + (0.045 * p_fine + 0.03 * n_med) * dorsum
    nrm_bgr = height_to_normal(cv2.GaussianBlur(height, (3, 3), 0.8), strength=2.0)

    # Wet glossy roughness: extra glossy on tip, edges, and sulcus moisture; softer velvet on central dorsum
    rough = 0.18 + 0.12 * dorsum + 0.05 * p_fine * dorsum - 0.05 * sulcus + 0.03 * n_broad
    rough = np.clip(rough, 0.14, 0.38)

    base_bgr = cv2.merge([
        np.clip(col[:, :, 2] * 255.0, 0, 255).astype(np.uint8),
        np.clip(col[:, :, 1] * 255.0, 0, 255).astype(np.uint8),
        np.clip(col[:, :, 0] * 255.0, 0, 255).astype(np.uint8),
    ])
    mr_bgr = cv2.merge([
        np.zeros((size, size), dtype=np.uint8),
        np.clip(rough * 255.0, 0, 255).astype(np.uint8),
        np.full((size, size), 255, dtype=np.uint8),
    ])
    return base_bgr, nrm_bgr, mr_bgr


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    t_col, t_nrm, t_mr = build_teeth_textures(1024)
    cv2.imwrite(os.path.join(OUT_DIR, "Teeth_BaseColor.png"), t_col)
    cv2.imwrite(os.path.join(OUT_DIR, "Teeth_Normal.png"), t_nrm)
    cv2.imwrite(os.path.join(OUT_DIR, "Teeth_Roughness.png"), t_mr)

    g_col, g_nrm, g_mr = build_tongue_textures(1024)
    cv2.imwrite(os.path.join(OUT_DIR, "Tongue_BaseColor.png"), g_col)
    cv2.imwrite(os.path.join(OUT_DIR, "Tongue_Normal.png"), g_nrm)
    cv2.imwrite(os.path.join(OUT_DIR, "Tongue_Roughness.png"), g_mr)
    print(f"Generated 6 teeth & tongue PBR textures in {OUT_DIR}")


if __name__ == "__main__":
    main()
