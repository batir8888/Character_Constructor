#nullable enable
using System;
using System.Collections.Generic;
using ZEngine;

// The kagune of the main character: four rinkaku tentacles growing out of the lower back, in the manner of
// Tokyo Ghoul. Each one is a copy of the straight tube of Assets/Kagune (Scripts/build_kagune.py) that is bent
// into shape every frame through the deformer of its renderer, one node per vertex. Positions are those of the
// model, which is one unit tall, so the tentacles follow the height, the stand and the lower back of the pose.
internal sealed class Kagune
{
    const string Mesh = "6b1f0c2a9d4e4f7a8c3b5e2d1a907f31#m0.0", Material = "6b1f0c2a9d4e4f7a8c3b5e2d1a907f34";
    const float GrowSeconds = 1.1f;

    // The curve of a tentacle on the left side of the model, in its rest pose: a cubic Bezier from the back
    // (-Z) outwards. The tentacle of the other side is its mirror image.
    sealed class Spec
    {
        internal float3 Root, Out, Far, Tip;
        internal float Radius, Phase, Delay, Side;
    }

    static Spec Make(float side, float3 root, float3 outward, float3 far, float3 tip,
        float radius, float phase, float delay)
    {
        float3 M(float3 p) => new(p.x * side, p.y, p.z);
        return new Spec
        {
            Root = M(root), Out = M(outward), Far = M(far), Tip = M(tip),
            Radius = radius, Phase = phase, Delay = delay, Side = side,
        };
    }

    static readonly Spec[] specs =
    {
        Make(-1, new(.018f, .648f, -.030f), new(.07f, .66f, -.30f), new(.50f, .76f, -.20f), new(.35f, 1.06f, .03f),
            .036f, 0f, 0f),
        Make(1, new(.018f, .648f, -.030f), new(.08f, .70f, -.31f), new(.46f, .83f, -.17f), new(.39f, 1.02f, .07f),
            .034f, 2.1f, .08f),
        Make(-1, new(.015f, .612f, -.032f), new(.10f, .57f, -.28f), new(.47f, .40f, -.16f), new(.36f, .16f, .08f),
            .032f, 3.9f, .16f),
        Make(1, new(.015f, .612f, -.032f), new(.12f, .54f, -.27f), new(.43f, .35f, -.19f), new(.40f, .21f, .03f),
            .034f, 5.2f, .22f),
    };

    sealed class Tentacle
    {
        internal Spec Spec = null!;
        internal SkinnedMeshRenderer Renderer = null!;
        // Each vertex of the tube: how far along it lies (0..1) and its angle around it.
        internal float[] Along = Array.Empty<float>(), Around = Array.Empty<float>();
        internal float3[] Base = Array.Empty<float3>(), BaseNormals = Array.Empty<float3>();
        internal float3[] Offsets = Array.Empty<float3>(), NormalOffsets = Array.Empty<float3>();
        internal readonly float3[] Centre = new float3[Samples + 1], Normal = new float3[Samples + 1],
            Binormal = new float3[Samples + 1];
        internal bool Ready;
    }

    const int Samples = 96;

    readonly Transform model, spine;
    readonly GameObject holder;
    readonly List<Tentacle> tentacles = new();
    // The lower back in the space of the spine bone, taken in the rest pose.
    readonly float3 anchor, right, up;
    readonly float3 restAnchor;
    float3 lag, lagVelocity;
    float grown, time;
    bool wanted;

    // To be made while the rig still stands in its rest pose.
    internal Kagune(GameObject character)
    {
        model = character.transform;
        spine = Find(model, "Spine") ?? throw new InvalidOperationException("У модели нет кости Spine.");
        restAnchor = new float3(0, .63f, -.031f);
        float3 Local(float3 p) => (float3)spine.InverseTransformPoint(model.TransformPoint(p));
        anchor = Local(restAnchor);
        right = Local(restAnchor + new float3(.1f, 0, 0)) - anchor;
        up = Local(restAnchor + new float3(0, .1f, 0)) - anchor;
        holder = new GameObject("Kagune");
        holder.transform.SetParent(model, false);
        for (int i = 0; i < specs.Length; i++)
        {
            var item = new GameObject("Kagune_" + i);
            item.transform.SetParent(holder.transform, false);
            var renderer = item.AddComponent<SkinnedMeshRenderer>();
            renderer.mesh = Mesh;
            // The tube is skinned to one joint, which stands for the space of the model.
            renderer.bones = new[] { holder.transform };
            renderer.material = Material;
            tentacles.Add(new Tentacle { Spec = specs[i], Renderer = renderer });
        }
        holder.SetActive(false);
    }

    static Transform? Find(Transform from, string name)
    {
        if (from.name == name) return from;
        for (int i = 0; i < from.childCount; i++)
            if (Find(from.GetChild(i), name) is { } found)
                return found;
        return null;
    }

    // Grows the tentacles out of the back or draws them in.
    internal void Show(bool show) => wanted = show;

    // The cel shading swaps the shader of a material the way it does for the rest of the character.
    internal void Shade(bool cel)
    {
        foreach (var t in tentacles)
            t.Renderer.material = cel ? Material + "?shader=Assets/Shaders/AnimeCloth.shader" : Material;
    }

    // Once a frame, after the animation. Growing runs on the time of the interface; the waving stands still
    // with the figure on pause.
    internal void Tick(float interfaceStep, float step)
    {
        grown = Math.Clamp(grown + (wanted ? 1 : -1.6f) * interfaceStep / GrowSeconds, 0, 1);
        bool visible = grown > 0;
        if (holder.activeSelf != visible)
        {
            holder.SetActive(visible);
            lag = default;
            lagVelocity = default;
        }
        if (!visible) return;
        step = Math.Min(step, .05f);
        time += step;

        // Where the lower back is now, and how it has turned, in the space of the model.
        float3 In(float3 p) => (float3)model.InverseTransformPoint(spine.TransformPoint(p));
        float3 at = In(anchor);
        float3 x = math.normalize(In(anchor + right) - at);
        float3 y = In(anchor + up) - at;
        y = math.normalize(y - x * math.dot(x, y));
        float3 z = math.cross(x, y);
        // The mirrored axes of the engine keep this frame the one of the rest pose.
        float3 restZ = math.cross(new float3(1, 0, 0), new float3(0, 1, 0));
        if (restZ.z < 0) z = -z;

        // The tips trail behind the movements of the body.
        float3 moved = at - restAnchor;
        lagVelocity += ((moved - lag) * 60f - lagVelocity * 9f) * step;
        lag += lagVelocity * step;

        foreach (var t in tentacles)
        {
            if (!t.Ready && !Prepare(t)) continue;
            var s = t.Spec;
            float own = Math.Clamp((grown - s.Delay) / (1 - .22f), 0, 1);
            own = own * own * (3 - 2 * own);
            // The curve turns with the lower back.
            float3 Turn(float3 p) { var d = p - restAnchor; return at + x * d.x + y * d.y + z * d.z; }
            float sway = time * 1.35f + s.Phase;
            float3 p0 = Turn(s.Root);
            float3 p1 = Turn(s.Out + new float3(.012f * MathF.Sin(sway * .8f), .020f * MathF.Sin(sway), 0));
            float3 p2 = Turn(s.Far + new float3(.028f * s.Side * MathF.Sin(sway * .9f + 1.3f),
                .035f * MathF.Sin(sway + 1.9f), .030f * MathF.Cos(sway * .7f))) + (lag - moved) * .55f;
            float3 p3 = Turn(s.Tip + new float3(.045f * s.Side * MathF.Sin(sway + 2.8f),
                .040f * MathF.Sin(sway * 1.2f + .6f), .055f * MathF.Sin(sway * .85f + 3.4f))) + (lag - moved) * 1.1f;
            Shape(t, p0, p1, p2, p3, own);
            Bend(t, own);
        }
    }

    // Reads the tube back once the renderer has its mesh.
    static bool Prepare(Tentacle t)
    {
        int count = t.Renderer.vertexCount;
        if (count == 0) return false;
        t.Base = new float3[count];
        t.BaseNormals = new float3[count];
        t.Renderer.GetVertices(t.Base);
        t.Renderer.GetNormals(t.BaseNormals);
        t.Along = new float[count];
        t.Around = new float[count];
        t.Offsets = new float3[count];
        t.NormalOffsets = new float3[count];
        var indices = new int[count];
        var weights = new float[count];
        for (int i = 0; i < count; i++)
        {
            t.Along[i] = Math.Clamp(t.Base[i].y, 0, 1);
            t.Around[i] = MathF.Atan2(t.Base[i].z, t.Base[i].x);
            indices[i] = i;
            weights[i] = 1;
        }
        t.Renderer.SetDeformer(count, indices, indices, weights);
        t.Ready = true;
        return true;
    }

    // The centre line of the tentacle and a frame along it that does not twist.
    void Shape(Tentacle t, float3 p0, float3 p1, float3 p2, float3 p3, float own)
    {
        float3 Curve(float u)
        {
            float v = 1 - u;
            return p0 * (v * v * v) + p1 * (3 * v * v * u) + p2 * (3 * v * u * u) + p3 * (u * u * u);
        }
        for (int i = 0; i <= Samples; i++)
        {
            float u = i / (float)Samples;
            // A wave running from the root to the tip.
            float wave = .026f * u * u * MathF.Sin(u * 8.5f - time * 2.6f + t.Spec.Phase);
            float curl = .018f * u * u * MathF.Cos(u * 6.5f - time * 2.1f + t.Spec.Phase * 1.7f);
            t.Centre[i] = Curve(u * own) + new float3(curl * t.Spec.Side, wave, curl * .6f);
        }
        float3 previous = new float3(0, 0, -1);
        for (int i = 0; i <= Samples; i++)
        {
            float3 along = math.normalizesafe(t.Centre[Math.Min(i + 1, Samples)] - t.Centre[Math.Max(i - 1, 0)],
                new float3(0, 1, 0));
            float3 normal = math.normalizesafe(previous - along * math.dot(previous, along), new float3(1, 0, 0));
            previous = normal;
            t.Normal[i] = normal;
            // As Z stands to X and Y in the straight tube, so the faces keep their winding.
            t.Binormal[i] = math.cross(normal, along);
        }
    }

    // Thin where it leaves the skin, thickest in the first third, drawn out to a point, with overlapping scales
    // and a ridge of spikes along one side.
    static float Radius(float s, float angle)
    {
        float swell = .72f + .38f * MathF.Sin(math.PI * Math.Min(s / .66f, 1));
        float point = 1 - math.smoothstep(.52f, 1, s);
        float radius = swell * MathF.Pow(Math.Max(point, 0), .85f);
        float step = s * 15 - MathF.Floor(s * 15);
        float scale = 1 + .17f * (1 - step) * math.smoothstep(0, .12f, step);
        float crest = MathF.Pow(Math.Max(0, MathF.Cos(angle)), 14);
        float spike = 1 + 1.05f * crest * step * step * math.smoothstep(.08f, .2f, s);
        return radius * scale * spike;
    }

    void Bend(Tentacle t, float own)
    {
        float width = t.Spec.Radius * math.smoothstep(0, .45f, own);
        float breath = 1 + .045f * MathF.Sin(time * 3.1f + t.Spec.Phase);
        float3 Point(float s, float angle)
        {
            float f = s * Samples;
            int i = Math.Min((int)f, Samples - 1);
            float k = f - i;
            float3 centre = math.lerp(t.Centre[i], t.Centre[i + 1], k);
            float3 normal = math.lerp(t.Normal[i], t.Normal[i + 1], k);
            float3 binormal = math.lerp(t.Binormal[i], t.Binormal[i + 1], k);
            float radius = width * breath * Radius(s, angle);
            // A little flattened, like a blade.
            return centre + (normal * (MathF.Cos(angle) * 1.12f) + binormal * (MathF.Sin(angle) * .86f)) * radius;
        }
        const float ds = .006f, da = .12f;
        for (int v = 0; v < t.Base.Length; v++)
        {
            float s = t.Along[v], angle = t.Around[v];
            float3 position = Point(s, angle);
            float middle = Math.Clamp(s, ds, 1 - ds * 2);
            float3 alongSurface = Point(middle + ds, angle) - Point(middle - ds, angle);
            float3 aroundSurface = Point(middle, angle + da) - Point(middle, angle - da);
            float3 normal = math.normalizesafe(math.cross(alongSurface, aroundSurface), new float3(0, 1, 0));
            t.Offsets[v] = position - t.Base[v];
            t.NormalOffsets[v] = normal - t.BaseNormals[v];
        }
        t.Renderer.SetDeformerOffsets(t.Offsets, t.NormalOffsets);
    }
}
