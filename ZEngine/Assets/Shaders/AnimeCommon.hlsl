// Cel shading of the characters in the manner of Zenless Zone Zero, shared by the Anime*.shader files.
// The application draws a material with one of them ("<material>?shader=<shader>", AnimeLook.cs): the engine
// hands the material's maps and values over as the properties below. Each shader file defines one of
// ANIME_SKIN, ANIME_CLOTH, ANIME_HAIR, ANIME_EYE, ANIME_FLAT or ANIME_SHEER before this include, and its
// vertex entries start with ZENGINE_SETUP_SKIN (the engine looks for it in the shader file itself).

// The lights are those of a character screen: they stand still next to the camera, so the face and the
// silhouette read the same whichever way the stand is turned. World space; the camera looks along +Z.
static const float3 AnimeKey = float3(-0.62, 0.50, -0.60);
static const float3 AnimeRim = float3(0.88, 0.22, 0.42);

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
    return (1.0 - smoothstep(0.95, 1.25, d)) * step(1e-5, head.w);
}

// The map's coordinates: the set the material asks for (its bit in _Uv1Maps).
float2 AnimeUv(AnimeVaryings i, uint bit) { return ((uint)(_Uv1Maps + 0.5) & bit) != 0u ? i.uv.zw : i.uv.xy; }

// Colour (linear) and opacity of the surface.
float4 AnimeAlbedo(AnimeVaryings i) {
    float2 uv = AnimeUv(i, 1u) * _MainTex_ST.xy + _MainTex_ST.zw;
#ifdef ANIME_CLOTH
    // Flat colour: a coarser mip level keeps the seams and the wash and drops the weave.
    float4 t = _MainTex.SampleBias(sampler_MainTex, uv, 1.4);
#else
    float4 t = _MainTex.Sample(sampler_MainTex, uv);
#endif
    float3 texel = t.rgb;
#ifdef ANIME_HAIR
    // The strand maps of cutout ribbons are made for a lit surface; flat tones keep only a hint of their stripes.
    // Opaque hair has maps painted for this look and takes them as they are.
    texel = lerp(texel, lerp(float3(0.62, 0.62, 0.62), texel, 0.32), step(1e-5, _Cutoff));
#endif
    float3 colour = ToLinear(_Color.rgb * tint.rgb) * texel;
#ifdef ANIME_SKIN
    // The anatomy map of the skin: twice its stored value over the colour, 0.5 grey leaves it. A custom shader
    // reads the map as an sRGB colour, so the value is encoded back; black: the material has none.
    float3 detail = _DetailAlbedoMap.Sample(sampler_DetailAlbedoMap,
                                            AnimeUv(i, 32u) * _DetailAlbedoMap_ST.xy + _DetailAlbedoMap_ST.zw).rgb;
    if (dot(detail, 1.0) > 0.001)
        colour *= 2.0 * select(detail <= 0.0031308, detail * 12.92, 1.055 * pow(abs(detail), 1.0 / 2.4) - 0.055);
#endif
    return float4(colour, _Color.a * tint.a * t.a);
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

// ---- outline: the back faces pushed out across the screen ---------------------------------------------------------

// widthMetres: the line's width on the figure, kept between 1 and 2.6 pixels of a 720p screen; depthMetres: how far
// the line stands behind its surface, so that it shows around shapes rather than over what lies close to them.
AnimeVaryings AnimeOutline(ZEngineAttributes v, float widthMetres, float depthMetres) {
    AnimeVaryings o = AnimeVertex(v);
    float2 screen = max(_AnimeView.xy, float2(1.0, 1.0));
    // NDC units per metre up the screen at this vertex's depth (works for both perspective and orthographic).
    float w = max(abs(o.pos.w), 1e-4);
    float up = length(float3(viewProj[0][1], viewProj[1][1], viewProj[2][1])) / w;
    float scale = screen.y / 720.0;
    float pixels = clamp(widthMetres * up * screen.y * 0.5, 0.9 * scale, 2.6 * scale);
#ifdef ANIME_SKIN
    pixels *= lerp(1.0, 0.62, AnimeHeadWeight(o.wpos));   // finer lines on the face
    // _AnimeKnit: in the rest pose, the height the stockings reach and how far to the sides (0: none are worn).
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

// The line takes a deep, saturated shade of the surface rather than plain black.
float4 AnimeOutlineColour(AnimeVaryings i) : SV_Target {
    float4 albedo = AnimeAlbedo(i);
#ifdef ANIME_HAIR
    // Only round the solid part of a strand: its fading tip would leave a line of crumbs.
    clip(albedo.a - (_Cutoff > 0.0 ? _Cutoff + 0.25 : 0.0));
#endif
    float3 deep = AnimeSaturate(albedo.rgb, 1.35) * 0.16;
#ifdef ANIME_SKIN
    // Under a stocking the line is the stocking's: nylon has none of its own, which would show through clothes.
    deep = lerp(albedo.rgb * float3(0.30, 0.12, 0.11), ToLinear(_AnimeKnitColour.rgb) * 0.14, saturate(i.knit));
#endif
    return float4(deep + float3(0.002, 0.001, 0.003), 1.0);
}

// ---- surfaces -------------------------------------------------------------------------------------------------------

float4 AnimeSurface(AnimeVaryings i, bool front : SV_IsFrontFace) : SV_Target {
    float4 albedo = AnimeAlbedo(i);
#ifdef ANIME_HAIR
    clip(albedo.a - _Cutoff);
#endif
    float3 base = albedo.rgb;
    float3 N = normalize(i.nrm);
    if (!front) N = -N;
    float3 V = normalize(-cameraFwd.xyz);
    float3 L = normalize(AnimeKey);
    float head = AnimeHeadWeight(i.wpos);

#if defined(ANIME_FLAT)
    return float4(base, 1.0);
#elif defined(ANIME_EYE)
    // Bright, saturated eyes with the catch light of the key on them.
    float3 eye = AnimeSaturate(base, 1.25) * 1.08;
    float3 H = normalize(L + V);
    eye += smoothstep(0.992, 0.996, dot(N, H)) * 0.7;
    return float4(eye, 1.0);
#else
    // Baked occlusion moves the edge of the shadow a little; its coarse level keeps that edge smooth.
    float ao = lerp(1.0, _OcclusionMap.SampleBias(sampler_OcclusionMap, AnimeUv(i, 8u), 2.5).r, _OcclusionStrength * 0.7);
    float3 N0 = N;
    float3 radial = normalize(i.wpos - _AnimeHead.xyz + float3(0.0, 0.0, 1e-5));
#ifdef ANIME_SKIN
    // The face is lit like a smooth egg: no blotches of shadow around the nose and the mouth.
    N = normalize(lerp(N, normalize(radial + V * 0.9), head * 0.82));
#endif
#ifdef ANIME_HAIR
    N = normalize(lerp(N, radial, head * 0.6));
#endif
    float shade = dot(N, L) * 0.5 + 0.5 - (1.0 - ao) * 0.22;
#ifdef ANIME_SKIN
    shade += head * 0.05;
    float threshold = 0.50, soft = 0.018;
    float3 shadow = base * float3(0.80, 0.54, 0.53);
    float3 seam = base * float3(1.02, 0.60, 0.48);   // the warm edge between light and shadow
    float seamWidth = 0.055, seamStrength = 0.85;
#elif defined(ANIME_HAIR)
    float threshold = 0.52, soft = 0.025;
    float3 shadow = AnimeSaturate(base, 1.15) * float3(0.52, 0.42, 0.56);
    float3 seam = AnimeSaturate(base, 1.4) * float3(0.86, 0.66, 0.70);
    float seamWidth = 0.05, seamStrength = 0.6;
#else
    float threshold = 0.50, soft = 0.014;
    float3 shadow = AnimeSaturate(base, 1.18) * float3(0.50, 0.46, 0.62);
    float3 seam = AnimeSaturate(base, 1.3) * float3(0.78, 0.66, 0.74);
    float seamWidth = 0.04, seamStrength = 0.55;
#endif
    float lit = smoothstep(threshold - soft, threshold + soft, shade);
    float3 colour = lerp(shadow, base * 1.04, lit);
    // A second, deeper step where the surface turns far from the light.
    colour *= lerp(0.80, 1.0, smoothstep(0.23, 0.27, shade));
    float edge = saturate(1.0 - abs(shade - (threshold - soft)) / seamWidth);
    colour = lerp(colour, seam, edge * (1.0 - lit) * seamStrength);

    float3 H = normalize(L + V);
    float ndh = saturate(dot(N, H));
#ifdef ANIME_SKIN
    colour += smoothstep(0.975, 0.995, ndh) * lit * (1.0 - head) * 0.045;
    // What the smooth face leaves out: the shadows under the nose, the lips and the chin.
    colour = lerp(colour, seam * 0.94, smoothstep(0.38, 0.64, -N0.y) * head * 0.72);
#elif defined(ANIME_HAIR)
    // The ring of light on the dome of the head, above the hairline: lower it would cross the temples, the cheeks
    // and the tails. It is drawn as strokes of changing width with pointed ends, riding a slow wave.
    float height = (i.wpos.y - _AnimeHead.y) / max(_AnimeHead.w, 1e-4);
    float strand = _MainTex.Sample(sampler_MainTex, AnimeUv(i, 1u) * float2(1.0, 0.02)).r;
    float around = atan2(radial.x, -radial.z);
    float at = 0.98 + sin(around * 5.0) * 0.022 + (strand - 0.4) * 0.07;
    float stroke = saturate(0.72 + sin(around * 11.0 + 0.7) * 0.46 + sin(around * 29.0) * 0.30);
    float width = 0.070 * stroke;
    // Only the sides of the locks turned up towards the viewer catch it, which parts it lock by lock.
    float catching = smoothstep(0.30, 0.72, dot(N0, normalize(V + float3(0.0, 0.55, 0.0))));
    float ring = (1.0 - smoothstep(width * 0.45, width + 0.004, abs(height - at))) * smoothstep(0.04, 0.22, stroke)
                 * smoothstep(0.35, 0.75, dot(N, V)) * catching;
    colour += (AnimeSaturate(base, 0.75) * 1.5 + 0.035) * ring * lerp(0.35, 1.0, lit) * step(0.0, _AnimeHead.w - 1e-5);
#else
    float4 surface = _MetallicGlossMap.Sample(sampler_MetallicGlossMap, AnimeUv(i, 4u));
    float metal = saturate(_Metallic * surface.b);
    float rough = saturate(_Roughness * surface.g);
    // Glossy cloth and rubber get a crisp spot; metal a banded reflection of the sky and the floor.
    float gloss = saturate((0.62 - rough) * 2.5);
    colour += smoothstep(0.955, 0.975, ndh) * gloss * (base * 0.8 + 0.06);
    float3 R = reflect(-V, N);
    float3 chrome = base * (0.28 + 1.35 * smoothstep(-0.05, 0.05, R.y) - 0.55 * smoothstep(0.42, 0.50, R.y))
                    + smoothstep(0.93, 0.95, ndh) * (base + 0.25);
    colour = lerp(colour, chrome, saturate((metal - 0.25) * 1.6));
#endif

    // A thin cool light along the far edge and a faint warm one on the lit edge.
    float rimFacing = 1.0 - saturate(dot(N0, V));
#ifndef ANIME_SHEER
    float band = smoothstep(0.73, 0.79, rimFacing);
    float far = smoothstep(0.15, 0.55, dot(N0, normalize(AnimeRim)));
    float3 rim = (base * 0.9 + 0.08) * float3(0.55, 0.74, 1.15);
#ifdef ANIME_HAIR
    float rimStrength = 0.55;
#else
    float rimStrength = 0.38;
#endif
    colour += rim * band * far * rimStrength * (1.0 - head * 0.6);
    colour += base * float3(0.18, 0.11, 0.06) * band * smoothstep(0.4, 0.8, dot(N0, L)) * (1.0 - head);
#endif

#ifdef ANIME_SHEER
    // Nylon shows more of itself where it turns away.
    float cover = max(saturate(albedo.a + rimFacing * rimFacing * 0.45), smoothstep(0.50, 0.78, rimFacing));
    return float4(colour, cover);
#else
    return float4(colour, 1.0);
#endif
#endif
}
