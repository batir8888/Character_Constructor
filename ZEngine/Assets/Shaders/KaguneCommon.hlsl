// The living flesh of the kagune, shared by the Kagune*.shader files. The application draws Assets/Kagune/Kagune.mat
// with one of them (Kagune.cs): the material hands over its two maps as _MainTex and _BumpMap.
//
// _MainTex     R height of the scales, G veins between them, B a tone of its own for every scale
// _KaguneColour  the dye chosen in the application, set by Kagune.cs for all shaders
// _KaguneTime    x seconds (standing still on pause), y heartbeat 0..1, z how roused the kagune is 0..1,
//                w metres per unit of the model
// tint (the colour of a renderer)  x how far it has grown 0..1, y the flash of a strike 0..1,
//                z a phase of its own, w 1 a tentacle, 0 a thin filament

struct KaguneVaryings {
    float4 pos : SV_POSITION;
    float3 wpos : TEXCOORD0;
    float3 nrm : TEXCOORD1;
    float2 uv : TEXCOORD2;
};

KaguneVaryings KaguneVertex(ZEngineAttributes v) {
    KaguneVaryings o;
    o.wpos = ZEngineObjectToWorld(v.positionOS);
    o.pos = ZEngineObjectToClip(v.positionOS);
    o.nrm = ZEngineObjectToWorldNormal(v.normalOS);
    o.uv = v.uv;
    return o;
}

float KaguneHash(float3 p) {
    p = frac(p * 0.3183099 + float3(0.11, 0.17, 0.23));
    p *= 17.0;
    return frac(p.x * p.y * p.z * (p.x + p.y + p.z));
}

float KaguneNoise(float3 p) {
    float3 i = floor(p), f = frac(p);
    f = f * f * (3.0 - 2.0 * f);
    return lerp(lerp(lerp(KaguneHash(i), KaguneHash(i + float3(1, 0, 0)), f.x),
                     lerp(KaguneHash(i + float3(0, 1, 0)), KaguneHash(i + float3(1, 1, 0)), f.x), f.y),
                lerp(lerp(KaguneHash(i + float3(0, 0, 1)), KaguneHash(i + float3(1, 0, 1)), f.x),
                     lerp(KaguneHash(i + float3(0, 1, 1)), KaguneHash(i + float3(1, 1, 1)), f.x), f.y), f.z);
}

// The dye in linear light, and the same at full strength.
float3 KaguneDye() { return ToLinear(_KaguneColour.rgb); }
float3 KagunePure() {
    float3 dye = KaguneDye();
    return dye / max(max(dye.r, max(dye.g, dye.b)), 1e-4);
}

struct KaguneFlesh {
    float height, vein, tone;
    float s;        // 0 at the root, 1 at the tip
    float pulse;    // the RC cells running from the root to the tip
    float3 glow;    // light the flesh gives off by itself
};

KaguneFlesh KaguneSample(KaguneVaryings i) {
    KaguneFlesh f;
    float3 map = _MainTex.Sample(sampler_MainTex, i.uv).rgb;
    f.height = map.r;
    f.vein = map.g;
    f.tone = map.b;
    f.s = saturate(1.0 - i.uv.y);

    float time = _KaguneTime.x, beat = _KaguneTime.y, roused = _KaguneTime.z;
    float growth = saturate(tint.x), strike = saturate(tint.y), phase = tint.z;
    float filament = 1.0 - saturate(tint.w);

    // Two trains of light run along the veins: slow broad swells and quick short sparks.
    float swell = frac(f.s * 1.9 - time * (0.52 + 0.4 * roused) - phase + f.tone * 0.05);
    swell = exp(-pow((swell - 0.5) * 6.5, 2.0));
    float spark = frac(f.s * 6.0 - time * 1.9 - phase * 3.0 + KaguneNoise(float3(i.uv.x * 14.0, i.uv.y * 3.0, 0.0)));
    spark = exp(-pow((spark - 0.5) * 13.0, 2.0));
    f.pulse = saturate(swell + spark * 0.8);

    float3 pure = KagunePure();
    float3 hot = lerp(pure, float3(1.0, 0.62, 0.50), 0.42);
    float vein = pow(saturate(f.vein), 2.1);
    float power = 0.16 + 1.9 * swell + 1.4 * spark + beat * 0.65 * (1.0 - f.s * 0.5) + roused * 0.35;
    f.glow = lerp(pure, hot, saturate(f.pulse * f.vein)) * vein * power;
    // A glow deep under the thin skin between the scales, stirring slowly.
    float stir = KaguneNoise(float3(i.uv.x * 11.0, i.uv.y * 38.0 + time * 0.9, time * 0.35 + phase * 7.0));
    f.glow += pure * pow(saturate(1.0 - f.height * 1.35), 2.0) * stir * stir * (0.08 + 0.22 * beat);
    // The point burns, and brighter while it strikes.
    float tip = smoothstep(0.84, 1.0, f.s);
    f.glow += hot * tip * (0.22 + 0.45 * beat + 2.4 * strike);
    f.glow += pure * strike * (vein * 1.8 + 0.07);
    // Fresh out of the back it still glows with the heat of it, most at the leading end.
    float young = 1.0 - growth;
    f.glow += lerp(pure, hot, 0.45) * young * young * (vein * 2.4 + 0.06 + smoothstep(0.65, 1.0, f.s) * 2.8);
    // Filaments are translucent: the cells show through all of them.
    f.glow += pure * filament * (0.03 + 0.85 * f.pulse + 0.12 * beat);
    // Where it leaves the skin it is still dark.
    f.glow *= smoothstep(0.0, 0.09, f.s) * 0.9 + 0.1;
    return f;
}

float3 KaguneNormal(KaguneVaryings i, float strength) {
    float3 N = normalize(i.nrm);
    float3 tn = ZEngineUnpackNormal(_BumpMap.Sample(sampler_BumpMap, i.uv));
    tn.xy *= strength;
    return PerturbNormal(N, i.wpos, i.uv, normalize(tn));
}

// ---- lit as a real surface ------------------------------------------------------------------------------------------

float4 KaguneSurface(KaguneVaryings i) : SV_Target {
    KaguneFlesh f = KaguneSample(i);
    float3 dye = KaguneDye(), pure = KagunePure();
    float beat = _KaguneTime.y, roused = _KaguneTime.z, strike = saturate(tint.y);

    float3 N = KaguneNormal(i, 0.7);
    float3 V = normalize(cameraPos.xyz - i.wpos);
    float NdV = saturate(dot(N, V));

    // Black blood hardened to chitin, reddening up the scales and towards the point.
    float flush = saturate(f.height * f.height * (0.07 + 0.75 * f.s * f.s * f.s) * (0.25 + 1.4 * f.tone * f.tone));
    float3 base = lerp(pure * 0.004 + 0.0022, dye * 0.22, flush);
    float roughness = lerp(0.52, 0.25, saturate(f.height * 1.2));
    float3 colour = ZEnginePBR(base, 0.30, roughness, 0.20 + 0.80 * f.height, 0.5, N, i.wpos);

    // Two lights of its own that stand by the camera, so the wet gloss reads from every side of the stand.
    float3 key = normalize(float3(-0.62, 0.50, -0.60)), fill = normalize(float3(0.75, 0.05, -0.45));
    float gloss = pow(saturate(dot(N, normalize(key + V))), 110.0) * 0.28
                  + pow(saturate(dot(N, normalize(fill + V))), 24.0) * 0.045;
    colour += (0.35 + 0.65 * pure) * gloss * saturate(f.height * 1.6);

    // The edge shimmers, shifting between the neighbours of the dye like oil on water.
    float rim = pow(1.0 - NdV, 3.2);
    float3 shift = 0.5 + 0.5 * cos(6.2831853 * (NdV * 1.4 + f.tone * 0.35 + float3(0.0, 0.33, 0.67)));
    colour += lerp(pure, shift * (0.35 + pure), 0.22) * rim * (0.13 + 0.38 * beat + 0.32 * roused + 1.4 * strike);

    colour += f.glow;
    return float4(ZEngineApplyFog(colour, i.wpos), 1.0);
}

// ---- cel shaded, beside the characters in the anime look ------------------------------------------------------------

float4 KaguneCelSurface(KaguneVaryings i) : SV_Target {
    KaguneFlesh f = KaguneSample(i);
    float3 dye = KaguneDye(), pure = KagunePure();
    float3 N = KaguneNormal(i, 0.55);
    float3 V = normalize(-cameraFwd.xyz);
    float3 L = normalize(float3(-0.62, 0.50, -0.60));

    float plate = smoothstep(0.40, 0.46, f.height);
    float shade = dot(N, L) * 0.5 + 0.5;
    float lit = smoothstep(0.50, 0.52, shade);
    float3 dark = pure * 0.008 + 0.002;
    float3 colour = lerp(dark, dye * lerp(0.035, 0.13 + 0.16 * f.s, lit), plate);
    colour += (pure * 0.5 + 0.45) * smoothstep(0.955, 0.965, dot(N, normalize(L + V))) * plate;
    float rimFacing = 1.0 - saturate(dot(normalize(i.nrm), V));
    colour += pure * smoothstep(0.66, 0.72, rimFacing) * (0.55 + 0.5 * _KaguneTime.y);
    // Flat bands of light in place of the soft glow.
    colour += f.glow * (0.35 + 0.65 * smoothstep(0.22, 0.34, f.vein));
    return float4(colour, 1.0);
}

// The line round it: the back faces pushed out across the screen, as for the characters (AnimeCommon.hlsl).
KaguneVaryings KaguneOutlineVertex(ZEngineAttributes v) {
    KaguneVaryings o = KaguneVertex(v);
    float2 screen = max(_AnimeView.xy, float2(1.0, 1.0));
    float w = max(abs(o.pos.w), 1e-4);
    float scale = screen.y / 720.0;
    float4 tip = ZEngineWorldToClip(o.wpos + o.nrm * 0.01);
    float2 across = (tip.xy / max(abs(tip.w), 1e-4) - o.pos.xy / w) * screen;
    across /= max(length(across), 1e-6);
    float4 behind = ZEngineWorldToClip(o.wpos + normalize(cameraFwd.xyz) * 0.014);
    o.pos.z = behind.z / max(abs(behind.w), 1e-4) * o.pos.w;
    o.pos.xy += across * (2.2 * scale) * 2.0 / screen * o.pos.w;
    return o;
}

float4 KaguneOutlineColour(KaguneVaryings i) : SV_Target {
    return float4(KaguneDye() * 0.045 + 0.001, 1.0);
}

// ---- the haze of RC cells around it ---------------------------------------------------------------------------------

struct KaguneHazeVaryings {
    float4 pos : SV_POSITION;
    float3 wpos : TEXCOORD0;
    float3 nrm : TEXCOORD1;
    float2 uv : TEXCOORD2;
    float flicker : TEXCOORD3;
};

// A shell standing off the surface, boiling upwards.
KaguneHazeVaryings KaguneHazeVertex(ZEngineAttributes v) {
    KaguneHazeVaryings o;
    float3 wpos = ZEngineObjectToWorld(v.positionOS);
    float3 N = ZEngineObjectToWorldNormal(v.normalOS);
    float size = max(_KaguneTime.w, 0.2);
    float time = _KaguneTime.x;
    float boil = KaguneNoise(wpos * (34.0 / size) - float3(0.0, time * 3.4, time * 0.7));
    float lick = KaguneNoise(wpos * (13.0 / size) - float3(time * 0.4, time * 1.6, 0.0));
    float reach = size * (0.004 + 0.017 * boil * lick + 0.007 * _KaguneTime.z + 0.012 * saturate(tint.y));
    reach *= 1.0 - smoothstep(0.88, 1.0, 1.0 - v.uv.y) * 0.6;
    wpos += N * reach + float3(0.0, reach * boil * 0.9, 0.0);
    o.wpos = wpos;
    o.pos = ZEngineWorldToClip(wpos);
    o.nrm = N;
    o.uv = v.uv;
    o.flicker = lick;
    return o;
}

float4 KaguneHaze(KaguneHazeVaryings i) : SV_Target {
    float3 V = normalize(cameraPos.xyz - i.wpos);
    // Only the far side of the shell is drawn: it shows around the silhouette, thinning out towards its edge.
    float depth = pow(saturate(abs(dot(normalize(i.nrm), V))), 1.7);
    float s = saturate(1.0 - i.uv.y);
    float size = max(_KaguneTime.w, 0.2);
    float wisp = KaguneNoise(i.wpos * (58.0 / size) - float3(0.0, _KaguneTime.x * 5.0, 0.0));
    float strength = 0.025 + 0.13 * _KaguneTime.y + 0.14 * _KaguneTime.z + 0.9 * saturate(tint.y)
                     + 0.6 * (1.0 - saturate(tint.x));
    strength *= smoothstep(0.03, 0.2, s) * (0.25 + 1.5 * wisp * i.flicker);
    return float4(KagunePure() * depth * strength, 1.0);
}
