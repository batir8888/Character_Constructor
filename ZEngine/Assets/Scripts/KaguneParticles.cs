#nullable enable
using System;
using ZEngine;
using ZEngine.VFX;

// Tokyo Ghoul Rinkaku kagune built entirely from GPU particle systems (VisualEffect) attached to the main
// character's lower back (Spine): four sculpted, writhing crimson-obsidian tentacles with a pulsing incandescent
// RC-cell core, a lower-back emergence aura, and world-space floating RC embers.
// The embers and the aura also escort the mesh kagune (Kagune.cs), along its own tentacles, with sprays of RC cells
// where it breaks out of the back and where its points strike.
internal sealed class KaguneParticles
{
    const int Count = 4;

    readonly struct TailSpec
    {
        internal readonly float3 P0, P1, P2, P3;
        internal readonly float Thickness;
        internal readonly float Speed;
        internal readonly float Phase;
        internal readonly float SwayX, SwayY, SwayZ;

        internal TailSpec(float3 p0, float3 p1, float3 p2, float3 p3, float thickness, float speed, float phase,
            float swayX, float swayY, float swayZ)
        {
            P0 = p0; P1 = p1; P2 = p2; P3 = p3;
            Thickness = thickness;
            Speed = speed;
            Phase = phase;
            SwayX = swayX; SwayY = swayY; SwayZ = swayZ;
        }
    }

    // Four iconic Rinkaku tails emerging from the lower lumbar back (Spine local space, unit-height character:
    // +Y up, -Z backward behind the back, -X left, +X right). Shaped as dramatic S-curve scythes that frame the
    // character cleanly inside the camera view with all four razor tips visible.
    static readonly TailSpec[] Tails =
    {
        // Upper-left predator arc arching cleanly past the left shoulder and hooking inward/forward.
        new(new(-0.020f, 0.036f, -0.050f), new(-0.22f, 0.10f, -0.22f), new(-0.45f, 0.32f, -0.09f), new(-0.23f, 0.33f, 0.14f),
            1.12f, 1.85f, 0.0f, 0.032f, 0.034f, 0.036f),
        // Upper-right predator arc sweeping slightly higher for natural feral asymmetry.
        new(new(0.020f, 0.040f, -0.050f), new(0.24f, 0.13f, -0.22f), new(0.47f, 0.36f, -0.08f), new(0.26f, 0.36f, 0.13f),
            1.16f, 1.68f, 1.7f, 0.034f, 0.036f, 0.034f),
        // Lower-left sinuous flanking tail sweeping wide around hip/rib height and curling forward.
        new(new(-0.024f, 0.008f, -0.049f), new(-0.22f, -0.05f, -0.20f), new(-0.46f, 0.02f, -0.04f), new(-0.33f, 0.11f, 0.16f),
            1.04f, 2.05f, 3.1f, 0.036f, 0.030f, 0.038f),
        // Lower-right sinuous flanking tail with a slightly lower sweeping curl.
        new(new(0.024f, 0.004f, -0.049f), new(0.23f, -0.07f, -0.21f), new(0.48f, -0.01f, -0.05f), new(0.35f, 0.08f, 0.15f),
            1.00f, 1.92f, 4.6f, 0.034f, 0.032f, 0.036f),
    };

    readonly GameObject? root;
    readonly Transform? spine;
    readonly VisualEffect?[] bodies = new VisualEffect?[Count];
    readonly VisualEffect?[] cores = new VisualEffect?[Count];
    readonly VisualEffect?[] embers = new VisualEffect?[Count];
    readonly VisualEffect? rootGlow;
    readonly VisualEffect?[] bursts = new VisualEffect?[Count];

    // Full: the kagune of particles. Escorting: embers and sprays around the mesh one.
    bool active;
    bool escorting;
    bool paused;
    float scale = 1.55f;
    float animTime;
    Color tint = new Color32(0xD8, 0x16, 0x28, 255);

    // Smoothed world-space motion inertia so the tails lag organically behind turns and locomotion.
    float3 lastSpinePos;
    float3 lastSpineForward;
    float3 inertiaLocal;
    bool hasMotionSample;

    internal bool Available => root != null;

    internal KaguneParticles(GameObject rig)
    {
        spine = FindTransform(rig.transform, "Spine");
        var container = spine?.Find("Kagune");
        if (container == null) return;
        root = container.gameObject;
        for (int i = 0; i < Count; i++)
        {
            bodies[i] = container.Find("Body_" + i)?.GetComponent<VisualEffect>();
            cores[i] = container.Find("Core_" + i)?.GetComponent<VisualEffect>();
            embers[i] = container.Find("Embers_" + i)?.GetComponent<VisualEffect>();
            bursts[i] = container.Find("Burst_" + i)?.GetComponent<VisualEffect>();
        }
        rootGlow = container.Find("RootGlow")?.GetComponent<VisualEffect>();
        ShowParts();
        ApplyColors();
        PushPose(0f);
    }

    // Which of the effects take part: none of them, the whole kagune of particles, or the escort of the mesh one.
    void ShowParts()
    {
        if (root == null) return;
        root.SetActive(active || escorting);
        for (int i = 0; i < Count; i++)
        {
            bodies[i]?.gameObject.SetActive(active);
            cores[i]?.gameObject.SetActive(active);
            bursts[i]?.gameObject.SetActive(escorting);
        }
    }

    // Once a frame, after the mesh kagune has been shaped: the embers drift off its tentacles.
    internal void Escort(Kagune mesh)
    {
        if (root == null) return;
        bool show = mesh.Visible && !active;
        if (show != escorting)
        {
            escorting = show;
            ShowParts();
            if (show)
            {
                SetPaused(paused);
                ApplyColors();
                // A spray of blood and cells where it breaks through.
                float3 back = Local(mesh.Back);
                for (int i = 0; i < Count; i++)
                {
                    embers[i]?.Reinit();
                    bursts[i]?.SetVector3("Center", back);
                    bursts[i]?.SetFloat("Scale", scale);
                    bursts[i]?.Reinit();
                }
                rootGlow?.Reinit();
            }
        }
        if (!escorting) return;
        for (int i = 0; i < Count && i < mesh.Count; i++)
        {
            var curve = mesh.WorldCurve(i);
            float grown = mesh.GrownOf(i);
            float3 p0 = Local(curve.P0);
            ApplyTail(embers[i], p0, math.lerp(p0, Local(curve.P1), grown), math.lerp(p0, Local(curve.P2), grown),
                math.lerp(p0, Local(curve.P3), grown), 1.35f * grown, 0f);
            // Finer than those of the particle kagune.
            embers[i]?.SetFloat("Scale", scale * .5f);
        }
        rootGlow?.SetVector3("Center", Local(mesh.Back));
        rootGlow?.SetFloat("Scale", scale * (.55f + .35f * mesh.Beat));
    }

    // The point of a tentacle of the mesh kagune has struck.
    internal void Burst(int i, float3 world)
    {
        if (!escorting || i < 0 || i >= Count || bursts[i] is not { } burst) return;
        burst.SetVector3("Center", Local(world));
        burst.SetFloat("Scale", scale);
        burst.Reinit();
    }

    // From the world to the space the effects are given their points in.
    float3 Local(float3 world) => (float3)root!.transform.InverseTransformPoint(world);

    static Transform? FindTransform(Transform from, string name)
    {
        if (from.name == name) return from;
        for (int i = 0; i < from.childCount; i++)
            if (FindTransform(from.GetChild(i), name) is { } found)
                return found;
        return null;
    }

    internal void SetState(bool enabled, Color color, float worldScale, bool isPaused)
    {
        if (root == null) return;
        bool turnedOn = enabled && !active;
        active = enabled;
        if (enabled) escorting = false;
        paused = isPaused;
        scale = Math.Max(0.2f, worldScale);
        ShowParts();
        SetPaused(isPaused);

        if (color.r != tint.r || color.g != tint.g || color.b != tint.b)
        {
            tint = color;
            ApplyColors();
        }
        else if (turnedOn)
        {
            ApplyColors();
        }

        if (turnedOn)
        {
            hasMotionSample = false;
            inertiaLocal = float3.zero;
            ReinitAll();
            PushPose(0f);
        }
        else if (enabled)
        {
            PushScale();
        }
    }

    internal void Tick(float dt)
    {
        if (root == null || !active || !root.activeInHierarchy) return;
        if (paused) return;
        float step = Math.Clamp(dt, 0f, 0.05f);
        animTime += step;
        UpdateInertia(step);
        PushPose(step);
    }

    void UpdateInertia(float dt)
    {
        if (spine == null || dt <= 1e-5f) return;
        float3 pos = spine.position;
        float3 fwd = spine.forward;
        if (!hasMotionSample)
        {
            lastSpinePos = pos;
            lastSpineForward = fwd;
            hasMotionSample = true;
            return;
        }
        float3 worldVel = (pos - lastSpinePos) / dt;
        float3 turnVel = (fwd - lastSpineForward) / dt;
        lastSpinePos = pos;
        lastSpineForward = fwd;

        // Project world velocity & turn swing into Spine local space so tails trail naturally.
        float3 right = spine.right;
        float3 up = spine.up;
        float3 localVel = new float3(math.dot(worldVel, right), math.dot(worldVel, up), math.dot(worldVel, fwd));
        float yawSwing = math.dot(turnVel, right);
        float3 target = new float3(
            Math.Clamp(-localVel.x * 0.025f - yawSwing * 0.022f, -0.09f, 0.09f),
            Math.Clamp(-localVel.y * 0.022f, -0.07f, 0.07f),
            Math.Clamp(-localVel.z * 0.025f, -0.07f, 0.07f)
        );
        float blend = 1f - MathF.Exp(-7.5f * dt);
        inertiaLocal = math.lerp(inertiaLocal, target, blend);
    }

    void PushPose(float _)
    {
        float t = animTime;
        for (int i = 0; i < Count; i++)
        {
            var s = Tails[i];
            float w = t * s.Speed + s.Phase;

            // Layered traveling sine waves: P1 leads, P2 follows, P3 whips at the tip.
            float3 d1 = new float3(
                MathF.Sin(w) * s.SwayX * 0.35f,
                MathF.Cos(w * 0.85f + 0.5f) * s.SwayY * 0.35f,
                MathF.Sin(w * 0.72f + 1.1f) * s.SwayZ * 0.30f
            );
            float3 d2 = new float3(
                MathF.Sin(w - 0.85f) * s.SwayX + MathF.Sin(w * 1.9f + 0.4f) * s.SwayX * 0.22f,
                MathF.Cos(w * 0.85f - 0.45f) * s.SwayY + MathF.Sin(w * 1.55f) * s.SwayY * 0.20f,
                MathF.Sin(w * 0.72f - 0.55f) * s.SwayZ
            ) + inertiaLocal * 0.6f;
            float3 d3 = new float3(
                MathF.Sin(w - 1.75f) * s.SwayX * 1.35f + MathF.Cos(w * 2.15f + 0.7f) * s.SwayX * 0.32f,
                MathF.Cos(w * 0.85f - 1.30f) * s.SwayY * 1.25f + MathF.Sin(w * 1.85f - 0.3f) * s.SwayY * 0.28f,
                MathF.Sin(w * 0.72f - 1.45f) * s.SwayZ * 1.25f
            ) + inertiaLocal;

            float3 p0 = s.P0;
            float3 p1 = s.P1 + d1;
            float3 p2 = s.P2 + d2;
            float3 p3 = s.P3 + d3;
            float pulsePhase = t * 5.2f + s.Phase * 1.4f;

            ApplyTail(bodies[i], p0, p1, p2, p3, s.Thickness, pulsePhase);
            ApplyTail(cores[i], p0, p1, p2, p3, s.Thickness, pulsePhase);
            ApplyTail(embers[i], p0, p1, p2, p3, s.Thickness, pulsePhase);
        }
        if (rootGlow != null)
        {
            rootGlow.SetVector3("Center", new float3(0f, 0.024f, -0.050f));
            rootGlow.SetFloat("Scale", scale);
        }
    }

    void ApplyTail(VisualEffect? vfx, float3 p0, float3 p1, float3 p2, float3 p3, float thickness, float pulsePhase)
    {
        if (vfx == null) return;
        vfx.SetVector3("P0", p0);
        vfx.SetVector3("P1", p1);
        vfx.SetVector3("P2", p2);
        vfx.SetVector3("P3", p3);
        vfx.SetFloat("Scale", scale);
        vfx.SetFloat("Thickness", thickness);
        vfx.SetFloat("PulsePhase", pulsePhase);
    }

    void PushScale()
    {
        for (int i = 0; i < Count; i++)
        {
            bodies[i]?.SetFloat("Scale", scale);
            cores[i]?.SetFloat("Scale", scale);
            embers[i]?.SetFloat("Scale", scale);
        }
        rootGlow?.SetFloat("Scale", scale);
    }

    static float3 ToLinear(Color c) => new(
        MathF.Pow(Math.Clamp(c.r, 0f, 1f), 2.2f),
        MathF.Pow(Math.Clamp(c.g, 0f, 1f), 2.2f),
        MathF.Pow(Math.Clamp(c.b, 0f, 1f), 2.2f)
    );

    void ApplyColors()
    {
        // Convert sRGB tint to linear HDR colours for dark obsidian-crimson biomass + glowing RC core & sparks.
        float3 lin = ToLinear(tint);
        float maxC = Math.Max(lin.x, Math.Max(lin.y, lin.z));
        float3 pure = maxC > 1e-4f ? lin / maxC : new float3(1f, 0.04f, 0.08f);

        float4 bodyRoot = new(lin.x * 0.09f + 0.014f, lin.y * 0.07f + 0.002f, lin.z * 0.08f + 0.004f, 0.92f);
        float4 bodyTip = new(lin.x * 0.72f, lin.y * 0.46f, lin.z * 0.52f, 0.90f);

        float4 coreRoot = new(pure.x * 1.45f, pure.y * 0.95f, pure.z * 1.05f, 0.46f);
        float4 coreTip = new(pure.x * 4.4f + 0.25f, pure.y * 2.8f + 0.10f, pure.z * 3.0f + 0.10f, 0.82f);

        float4 emberRoot = new(pure.x * 3.0f, pure.y * 2.1f, pure.z * 2.2f, 0.90f);
        float4 emberTip = new(pure.x * 4.8f + 0.50f, pure.y * 3.2f + 0.28f, pure.z * 3.0f + 0.14f, 0.98f);

        float4 rootAura = new(lin.x * 0.42f, lin.y * 0.22f, lin.z * 0.26f, 0.22f);

        for (int i = 0; i < Count; i++)
        {
            if (bodies[i] is { } b)
            {
                b.SetVector4("ColorRoot", bodyRoot);
                b.SetVector4("ColorTip", bodyTip);
            }
            if (cores[i] is { } c)
            {
                c.SetVector4("ColorRoot", coreRoot);
                c.SetVector4("ColorTip", coreTip);
            }
            if (embers[i] is { } e)
            {
                e.SetVector4("ColorRoot", emberRoot);
                e.SetVector4("ColorTip", emberTip);
            }
        }
        rootGlow?.SetVector4("ColorCore", rootAura);
        for (int i = 0; i < Count; i++)
            bursts[i]?.SetVector4("ColorCore", new float4(pure.x * 3.6f + .25f, pure.y * 2.4f + .08f,
                pure.z * 2.6f + .08f, 1f));
    }

    void SetPaused(bool value)
    {
        for (int i = 0; i < Count; i++)
        {
            if (bodies[i] is { } b) b.pause = value;
            if (cores[i] is { } c) c.pause = value;
            if (embers[i] is { } e) e.pause = value;
            if (bursts[i] is { } s) s.pause = value;
        }
        if (rootGlow != null) rootGlow.pause = value;
    }

    void ReinitAll()
    {
        for (int i = 0; i < Count; i++)
        {
            bodies[i]?.Reinit();
            cores[i]?.Reinit();
            embers[i]?.Reinit();
        }
        rootGlow?.Reinit();
    }
}
