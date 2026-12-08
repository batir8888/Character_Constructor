// Stylized semi-PBR cel shading in the manner of Zenless Zone Zero, shared by the Anime*.shader files.
// The application draws a material with one of them ("<material>?shader=<shader>", AnimeLook.cs): the engine
// hands the material's maps and values over as the properties below. Each shader file defines one of
// ANIME_SKIN, ANIME_CLOTH, ANIME_HAIR, ANIME_EYE, ANIME_FLAT or ANIME_SHEER before this include, and its
// vertex entries start with ZENGINE_SETUP_SKIN (the engine looks for it in the shader file itself).

// Character-screen lighting inspired by Zenless Zone Zero (3/4 upper-left sun key, cool sky back rim,
// soft lower bounce fill for core-shadow depth).
static const float3 AnimeKey = float3(-0.64, 0.52, -0.56);
static const float3 AnimeRim = float3(0.84, 0.24, 0.48);
static const float3 AnimeBounce = float3(0.46, -0.58, -0.38);

struct AnimeVaryings {
    float4 pos : SV_POSITION;
    float3 wpos : TEXCOORD0;
    float3 nrm : TEXCOORD1;
    float4 uv : TEXCOORD2;   // first and second UV set
    float knit : TEXCOORD3;  // the outline of skin: 1 under a stocking
};

float AnimeLuma(float3 c) { return dot(c, float3(0.2126, 0.7152, 0.0722)); }

float3 AnimeSaturate(float3 c, float amount) { return max(lerp(AnimeLuma(c).xxx, c, amount), 0.0); }

// 1 on the head, falling to 0 around it. _AnimeHead: its centre and radius, set by the application every frame.
// No early return here or branch on a property below: the web translator (naga) rejects a property read in one block
// of the compiled code and used in another.
float AnimeHeadWeight(float3 wpos) {
    float4 head = _AnimeHead;
    float d = length((wpos - head.xyz) * float3(1.0, 0.9, 1.0)) / max(head.w, 1e-5);
    return (1.0 - smoothstep(0.92, 1.24, d)) * step(1e-5, head.w);
}

// The map's coordinates: the set the material asks for (its bit in _Uv1Maps).
float2 AnimeUv(AnimeVaryings i, uint bit) { return ((uint)(_Uv1Maps + 0.5) & bit) != 0u ? i.uv.zw : i.uv.xy; }

// Colour (linear) and opacity of the surface.
float4 AnimeAlbedo(AnimeVaryings i) {
    float2 uv = AnimeUv(i, 1u) * _MainTex_ST.xy + _MainTex_ST.zw;
    // ZZZ keeps garment textures crisp instead of blurring them out.
    float4 t = _MainTex.Sample(sampler_MainTex, uv);
    float3 texel = t.rgb;
#ifdef ANIME_HAIR
    // Cutout ribbon strand maps are painted for realistic lighting; soften only their high-frequency stripes.
    texel = lerp(texel, lerp(float3(0.64, 0.64, 0.64), texel, 0.42), step(1e-5, _Cutoff));
#endif
    float3 colour = ToLinear(_Color.rgb * tint.rgb) * texel;
#ifdef ANIME_SKIN
    // The anatomy map of the skin: twice its stored value over the colour, 0.5 grey leaves it. A custom shader
    // reads the map as an sRGB colour, so the value is encoded back; black: the material has none.
    float3 detail = _DetailAlbedoMap.Sample(sampler_DetailAlbedoMap,
                                            AnimeUv(i, 32u) * _DetailAlbedoMap_ST.xy + _DetailAlbedoMap_ST.zw).rgb;
    float hasDetail = step(0.001, dot(detail, 1.0));
    float3 detailLin = 2.0 * select(detail <= 0.0031308, detail * 12.92, 1.055 * pow(abs(detail), 1.0 / 2.4) - 0.055);
    colour *= lerp(float3(1.0, 1.0, 1.0), detailLin, hasDetail);
#endif
    return float4(colour, _Color.a * tint.a * t.a);
}

// Perturbs N with _BumpMap when the material carries a real normal map (ignoring the neutral 128/255 default).
float3 AnimeBumpNormal(AnimeVaryings i, float3 N, float weight) {
    float2 uv = AnimeUv(i, 2u) * _MainTex_ST.xy + _MainTex_ST.zw;
    float4 s = _BumpMap.Sample(sampler_BumpMap, uv);
    float2 xy = s.xy * 2.0 - 1.0;
    float hasBump = step(0.018, length(xy));
    float2 scaled = xy * (_BumpScale * weight * hasBump);
    float3 tn = float3(scaled, sqrt(saturate(1.0 - dot(scaled, scaled))));
    return normalize(lerp(N, PerturbNormal(N, i.wpos, uv, tn), hasBump));
}

AnimeVaryings AnimeVertex(ZEngineAttributes v) {
    AnimeVaryings o;
    o.wpos = ZEngineObjectToWorld(v.positionOS);
    o.pos = ZEngineObjectToClip(v.positionOS);
    o.nrm = ZEngineObjectToWorldNormal(v.normalOS);
    o.uv = float4(v.uv, ZENGINE_SKIN_UV1(v));
    o.knit = 0.0;
    return o;
}

// ---- outline: thin, crisp ink lines in the manner of ZZZ ------------------------------------------------------------

// widthMetres: world-space line width clamped in 720p pixels so close-ups stay delicate and full-body stays crisp.
AnimeVaryings AnimeOutline(ZEngineAttributes v, float widthMetres, float depthMetres) {
    AnimeVaryings o = AnimeVertex(v);
    float2 screen = max(_AnimeView.xy, float2(1.0, 1.0));
    float w = max(abs(o.pos.w), 1e-4);
    float up = length(float3(viewProj[0][1], viewProj[1][1], viewProj[2][1])) / w;
    float scale = screen.y / 720.0;
    float pixels = clamp(widthMetres * up * screen.y * 0.5, 0.72 * scale, 1.80 * scale);
#ifdef ANIME_SKIN
    pixels *= lerp(1.0, 0.45, AnimeHeadWeight(o.wpos));   // ultra-fine ink line on the face
    o.knit = v.positionOS.y < _AnimeKnit.x && abs(v.positionOS.x) < _AnimeKnit.y ? 1.0 : 0.0;
#endif
    float4 tip = ZEngineWorldToClip(o.wpos + o.nrm * 0.01);
    float2 across = (tip.xy / max(abs(tip.w), 1e-4) - o.pos.xy / w) * screen;
    across /= max(length(across), 1e-6);
    float4 behind = ZEngineWorldToClip(o.wpos + normalize(cameraFwd.xyz) * depthMetres);
    o.pos.z = behind.z / max(abs(behind.w), 1e-4) * o.pos.w;
    o.pos.xy += across * pixels * 2.0 / screen * o.pos.w;
    return o;
}

// Harmonized dark ink tone derived from the surface albedo rather than harsh black.
float4 AnimeOutlineColour(AnimeVaryings i) : SV_Target {
    float4 albedo = AnimeAlbedo(i);
#ifdef ANIME_HAIR
    clip(albedo.a - (_Cutoff > 0.0 ? _Cutoff + 0.25 : 0.0));
#endif
#ifdef ANIME_SKIN
    float head = AnimeHeadWeight(i.wpos);
    float3 skinInk = albedo.rgb * lerp(float3(0.40, 0.20, 0.19), float3(0.48, 0.27, 0.25), head);
    float3 deep = lerp(skinInk, ToLinear(_AnimeKnitColour.rgb) * 0.15, saturate(i.knit));
#elif defined(ANIME_HAIR)
    float3 deep = AnimeSaturate(albedo.rgb, 1.25) * 0.20;
#else
    float3 deep = AnimeSaturate(albedo.rgb, 1.22) * 0.21 + float3(0.004, 0.005, 0.008);
#endif
    return float4(deep + float3(0.002, 0.002, 0.004), 1.0);
}

// ---- surfaces -------------------------------------------------------------------------------------------------------

float4 AnimeSurface(AnimeVaryings i, bool front : SV_IsFrontFace) : SV_Target {
    float4 albedo = AnimeAlbedo(i);
#ifdef ANIME_HAIR
    clip(albedo.a - _Cutoff);
#endif
    float3 base = albedo.rgb;
    float3 N0 = normalize(i.nrm);
    if (!front) N0 = -N0;
    float3 V = normalize(cameraPos.xyz - i.wpos);
    float3 L = normalize(AnimeKey);
    float3 Lrim = normalize(AnimeRim);
    float3 Lbounce = normalize(AnimeBounce);
    float head = AnimeHeadWeight(i.wpos);

#if defined(ANIME_FLAT)
    return float4(base, 1.0);
#elif defined(ANIME_EYE)
    // ZZZ eyes: upper-eyelid shadow band across sclera & iris, luminous lower iris crescent, crisp catchlights.
    float luma = AnimeLuma(base);
    float chroma = max(base.r, max(base.g, base.b)) - min(base.r, min(base.g, base.b));
    float isIris = smoothstep(0.04, 0.14, chroma) * smoothstep(0.03, 0.10, luma);
    float3 eye = lerp(base * 0.90, AnimeSaturate(base, 1.22) * 1.04, isIris);
    // Eye geometry normals vary gently vertically (~ -0.25..+0.25): capture the upper lid shadow cleanly.
    float upperLid = smoothstep(-0.02, 0.24, N0.y);
    eye *= lerp(float3(1.0, 1.0, 1.0), float3(0.68, 0.71, 0.83), upperLid * 0.82);
    // Luminous crescent in the lower half of the iris.
    float lowerGlow = smoothstep(0.04, -0.20, N0.y) * isIris;
    eye += AnimeSaturate(base, 1.25) * lowerGlow * 0.34;
    // Crisp primary catchlight + subtle secondary sparkle.
    float3 H = normalize(L + V);
    float3 H2 = normalize(normalize(float3(0.55, -0.35, -0.75)) + V);
    eye += smoothstep(0.986, 0.993, dot(N0, H)) * 0.92;
    eye += smoothstep(0.994, 0.998, dot(N0, H2)) * 0.38 * isIris;
    return float4(eye, 1.0);
#else
    float ao = lerp(1.0, _OcclusionMap.SampleBias(sampler_OcclusionMap, AnimeUv(i, 8u), 1.0).r, _OcclusionStrength * 0.82);
    float3 radial = normalize(i.wpos - _AnimeHead.xyz + float3(0.0, 0.0, 1e-5));

    // Detailed normal (with normal map on cloth/sheer) and smoothed cel normal N.
    float3 Ndetail = N0;
#if defined(ANIME_CLOTH) || defined(ANIME_SHEER)
    Ndetail = AnimeBumpNormal(i, N0, 0.60);
    float3 N = normalize(lerp(N0, Ndetail, 0.62));
#elif defined(ANIME_SKIN)
    // Smooth stylized ovoid normal on the face: clean ZZZ shadow plane on the far cheek, spotless lit cheek.
    float3 faceN = normalize(radial * float3(1.0, 0.72, 1.0) + V * 0.04);
    float3 N = normalize(lerp(N0, faceN, head * 0.72));
#elif defined(ANIME_HAIR)
    // Preserve sculpted lock volume while gently uniting the overall head form.
    float3 N = normalize(lerp(N0, radial, head * 0.26));
#else
    float3 N = N0;
#endif

    // Stylized real-time directional cast shadow (chin on neck, hair on forehead, skirt on thighs).
    float rawShadow = params.y > 0.5 ? SampleShadow(i.wpos, N0) : 1.0;
    float castShadow = smoothstep(0.24, 0.70, rawShadow);
#ifdef ANIME_SKIN
    // Keep cheeks spotless while letting cast shadows fall cleanly onto the neck and body.
    castShadow = lerp(castShadow, 1.0, head * 0.80);
    // Crisp geometric chin shadow on the neck right under the head (works even without shadow maps).
    float3 fromHead = (i.wpos - _AnimeHead.xyz) / max(_AnimeHead.w, 1e-4);
    float underChin = smoothstep(-0.75, -1.02, fromHead.y) * (1.0 - smoothstep(-1.45, -1.92, fromHead.y))
                    * (1.0 - smoothstep(0.48, 0.95, length(fromHead.xz))) * step(1e-5, _AnimeHead.w);
    castShadow = min(castShadow, 1.0 - underChin * 0.78);
#elif defined(ANIME_HAIR)
    castShadow = lerp(1.0, castShadow, 0.45);
#endif

    float halfL = dot(N, L) * 0.5 + 0.5;
    float aoMul = lerp(0.56, 1.0, ao);
    float shade = halfL * aoMul * lerp(0.52, 1.0, castShadow);

    // ---- ZZZ Multi-Band Ramp Parameters per material type -----------------------------------------------------------
#ifdef ANIME_SKIN
    float threshold = 0.525, soft = 0.025;
    float3 litLow = float3(0.90, 0.88, 0.87);
    float3 litHigh = float3(1.03, 1.00, 0.98);
    float3 shadow1 = base * float3(0.76, 0.59, 0.58);
    float3 shadow2 = base * float3(0.61, 0.45, 0.48);
    float3 seam = AnimeSaturate(base, 1.24) * float3(0.92, 0.64, 0.56);
    float seamWidth = 0.042, seamStrength = 0.32;
    float bounceStrength = 0.14;
    float3 bounceTint = float3(0.96, 0.88, 0.92);
#elif defined(ANIME_HAIR)
    // Distinct top-to-bottom tone gradient across the hair mass (bright crown, richer deep lower locks).
    float hairGrad = saturate((i.wpos.y - (_AnimeHead.y - _AnimeHead.w * 1.15)) / max(_AnimeHead.w * 2.25, 1e-4));
    float hairTone = lerp(0.82, 1.08, lerp(0.5, hairGrad, step(1e-5, _AnimeHead.w)));
    base *= hairTone;
    float threshold = 0.53, soft = 0.025;
    float3 litLow = float3(0.89, 0.88, 0.90);
    float3 litHigh = float3(1.08, 1.05, 1.01);
    float3 shadow1 = AnimeSaturate(base, 1.14) * float3(0.50, 0.45, 0.54);
    float3 shadow2 = AnimeSaturate(base, 1.20) * float3(0.35, 0.31, 0.41);
    float3 seam = AnimeSaturate(base, 1.28) * float3(0.82, 0.68, 0.68);
    float seamWidth = 0.038, seamStrength = 0.24;
    float bounceStrength = 0.15;
    float3 bounceTint = float3(0.74, 0.83, 0.98);
#else
    // Cloth, leather, sheer and metal: crisp graphic ZZZ shadow palette with controlled dark-material lift
    // so black leather/shorts/stockings always keep sculpted volume.
    float darkLift = saturate(1.0 - AnimeLuma(base) * 8.0);
    float3 liftCol = float3(0.014, 0.017, 0.026) * darkLift;
    float threshold = 0.525, soft = 0.020;
    float3 litLow = float3(0.86, 0.87, 0.90);
    float3 litHigh = float3(1.06, 1.04, 1.01);
    float3 shadow1 = AnimeSaturate(base, 1.08) * float3(0.49, 0.53, 0.64) + liftCol * 0.55;
    float3 shadow2 = AnimeSaturate(base, 1.14) * float3(0.33, 0.37, 0.48) + liftCol * 0.30;
    float3 seam = AnimeSaturate(base, 1.16) * float3(0.72, 0.70, 0.78) + liftCol * 0.68;
    float seamWidth = 0.032, seamStrength = 0.15;
    float bounceStrength = 0.20;
    float3 bounceTint = float3(0.72, 0.82, 0.96);
#endif

    // Smooth lit volume gradient + firm stylized ZZZ terminator + deep core shadow + bounce fill.
    float lit = smoothstep(threshold - soft, threshold + soft, shade);
    float litGrad = smoothstep(threshold - soft, 0.92, shade);
    float3 litCol = base * lerp(litLow, litHigh, litGrad);
#if defined(ANIME_CLOTH) || defined(ANIME_SHEER)
    litCol += liftCol * (0.48 + 0.52 * litGrad);
#endif

    float deepMask = 1.0 - smoothstep(0.18, 0.36, shade * aoMul);
    float3 shadowCol = lerp(shadow1, shadow2, deepMask);

    // Core-shadow bounce fill: lightens the far shadowed edge slightly for ZZZ sculpted depth.
    float bounce = saturate(dot(N, Lbounce) * 0.5 + 0.5) * (1.0 - lit) * (1.0 - deepMask * 0.55);
    shadowCol += (base * 0.22 + float3(0.012, 0.015, 0.022)) * bounceTint * bounce * bounceStrength;

    float3 colour = lerp(shadowCol, litCol, lit);

    // Subtle warm/saturated SSS band along the light-shadow terminator.
    float edge = saturate(1.0 - abs(shade - threshold) / seamWidth);
    colour = lerp(colour, seam, edge * edge * (1.0 - lit * 0.65) * seamStrength);

    // ---- Material-specific ZZZ specular, sheen & reflections --------------------------------------------------------
    float3 H = normalize(L + V);
    float ndh = saturate(dot(N, H));
    float ndhDetail = saturate(dot(Ndetail, H));
    float ndv = saturate(dot(Ndetail, V));

#ifdef ANIME_SKIN
    // Soft silky highlight on body skin (thighs, shoulders, collarbone), suppressed on the face.
    float skinBroad = pow(ndh, 18.0) * 0.055 + smoothstep(0.955, 0.988, ndh) * 0.04;
    colour += (base * 0.55 + float3(0.16, 0.13, 0.11)) * skinBroad * lit * (1.0 - head * 0.90);
    // Crisp, delicate underside accents on the face: under the nose tip, upper lip and chin.
    float underFace = smoothstep(0.40, 0.70, -N0.y) * head;
    colour = lerp(colour, shadow1 * 0.92, underFace * 0.56);
#elif defined(ANIME_HAIR)
    // ZZZ stylized anisotropic hair highlight: clean ribbon following head curvature and key light.
    float3 hairUp = float3(0.0, 1.0, 0.0);
    float3 T = normalize(hairUp - N0 * dot(hairUp, N0) + float3(1e-5, 0.0, 0.0));
    float around = atan2(radial.x, -radial.z);
    float strand = _MainTex.Sample(sampler_MainTex, AnimeUv(i, 1u) * float2(1.0, 0.05)).r;
    float shift = 0.24 + sin(around * 5.0) * 0.045 + (strand - 0.5) * 0.13;
    float tdh = dot(T, H) - shift;
    float aniso = sqrt(saturate(1.0 - tdh * tdh));
    float height = (i.wpos.y - _AnimeHead.y) / max(_AnimeHead.w, 1e-4);
    float crownMask = smoothstep(0.15, 0.52, height) * (1.0 - smoothstep(1.16, 1.48, height));
    float lockBreak = smoothstep(0.12, 0.60, dot(N0, normalize(V + float3(0.0, 0.45, 0.0))));
    float bandSoft = pow(aniso, 12.0) * 0.24;
    float bandCrisp = smoothstep(0.946, 0.972, aniso) * 0.62;
    float waveBreak = saturate(0.62 + 0.38 * sin(around * 13.0 + 0.6));
    float hairSpec = (bandSoft + bandCrisp * waveBreak) * crownMask * lockBreak * lerp(0.22, 1.0, lit)
                   * step(1e-5, _AnimeHead.w);
    colour += (AnimeSaturate(base, 0.72) * 1.25 + float3(0.075, 0.068, 0.06)) * hairSpec;
#elif defined(ANIME_SHEER)
    // Nylon / sheer stockings: silky highlight along the lit thigh/calf ridge (like Caesar's thigh-highs).
    float nylonSheen = pow(ndhDetail, 12.0) * 0.24 * lit + pow(1.0 - ndv, 3.0) * 0.06;
    colour += (base * 0.55 + float3(0.16, 0.17, 0.22)) * nylonSheen;
#else
    float4 surface = _MetallicGlossMap.Sample(sampler_MetallicGlossMap, AnimeUv(i, 4u));
    float metal = saturate(_Metallic * surface.b);
    float rough = saturate(_Roughness * surface.g);
    float smoothFactor = saturate(1.0 - rough);

    // Separate truly matte fabric (tee, jeans, shorts, skirt, shirt: rough >= 0.60) from leather/glossy (rough <= 0.45).
    float leatherMask = smoothstep(0.45, 0.62, smoothFactor);
    // Matte fabrics get a subtle, albedo-tinted velvety sheen (never a white plastic spot).
    float clothVelvet = pow(1.0 - ndv, 3.2) * (1.0 - leatherMask) * 0.11 * (0.35 + 0.65 * lit);
    colour += (base * 0.75 + float3(0.012, 0.015, 0.022)) * clothVelvet;

    // Leather / glossy synthetics get ZZZ's signature dual-layer stylized GGX highlight + studio Fresnel.
    float broadSpec = pow(ndhDetail, lerp(14.0, 26.0, smoothFactor)) * leatherMask * 0.24;
    float crispEdge = lerp(0.960, 0.922, smoothFactor);
    float crispSpec = smoothstep(crispEdge, crispEdge + 0.026, ndhDetail) * leatherMask * 0.40;
    float envFresnel = pow(1.0 - ndv, 3.4) * leatherMask * 0.20;
    float3 specTint = lerp(float3(0.92, 0.95, 1.0), base * 0.5 + float3(0.48, 0.49, 0.54), 0.35);
    colour += specTint * (broadSpec + crispSpec) * lit * ao;
    colour += (float3(0.14, 0.18, 0.25) + base * 0.22) * envFresnel * (0.45 + 0.55 * lit);

    // ZZZ Stylized Metal: high-contrast stylized sky/horizon/ground reflection band + sharp metallic highlight.
    float3 R = reflect(-V, Ndetail);
    float horizon = smoothstep(-0.08, 0.06, R.y);
    float zenith = smoothstep(0.36, 0.52, R.y);
    float3 metalBase = base * (0.20 + 1.42 * horizon - 0.52 * zenith)
                     + base * pow(1.0 - ndv, 2.5) * 0.44
                     + (base * 0.85 + float3(0.34, 0.32, 0.27)) * smoothstep(0.91, 0.955, ndhDetail) * 1.20 * lit;
    metalBase *= lerp(0.55, 1.0, ao) * lerp(0.60, 1.0, castShadow);
    colour = lerp(colour, metalBase, saturate((metal - 0.22) * 1.6));

    // Emissive maps (e.g. kagune glow) preserved in cel-shaded mode.
    float2 emUv = AnimeUv(i, 16u) * _MainTex_ST.xy + _MainTex_ST.zw;
    float3 emCol = ToLinear(_EmissionColor.rgb) * _EmissionMap.Sample(sampler_EmissionMap, emUv).rgb;
    colour += emCol;
#endif

    // ---- ZZZ Crisp Dual Rim Light (razor-thin warm key edge + cool sky shadow edge) ---------------------------------
    float rimFacing = 1.0 - saturate(dot(N0, V));
    float faceDamp = 1.0 - head * 0.72;

    float keyRimBand = smoothstep(0.69, 0.77, rimFacing) * smoothstep(0.02, 0.48, dot(N0, L)) * lerp(0.35, 1.0, castShadow);
    float coolRimBand = smoothstep(0.71, 0.80, rimFacing) * smoothstep(0.05, 0.52, dot(N0, Lrim));
#ifdef ANIME_HAIR
    float keyRimStr = 0.58, coolRimStr = 0.48;
#elif defined(ANIME_SKIN)
    float keyRimStr = 0.48, coolRimStr = 0.30;
#elif defined(ANIME_SHEER)
    float keyRimStr = 0.56, coolRimStr = 0.42;
#else
    float keyRimStr = 0.46, coolRimStr = 0.38;
#endif
    float3 keyRimCol = (base * 0.68 + float3(0.13, 0.12, 0.10)) * float3(1.08, 1.01, 0.92);
    float3 coolRimCol = (base * 0.48 + float3(0.08, 0.12, 0.18)) * float3(0.72, 0.88, 1.18);
    colour += keyRimCol * keyRimBand * keyRimStr * faceDamp;
    colour += coolRimCol * coolRimBand * coolRimStr * faceDamp;

#ifdef ANIME_SHEER
    // Sheer stockings show skin in the middle and grow denser & deeper towards the curved edges.
    float cover = max(saturate(albedo.a + rimFacing * rimFacing * 0.48), smoothstep(0.48, 0.78, rimFacing));
    return float4(colour, cover);
#else
    return float4(colour, 1.0);
#endif
#endif
}
