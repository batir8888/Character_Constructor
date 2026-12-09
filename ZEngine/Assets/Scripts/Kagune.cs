#nullable enable
using System;
using System.Collections.Generic;
using System.Threading.Tasks;
using ZEngine;

// The kagune of the main character: four rinkaku tentacles growing out of the lower back, in the manner of
// Tokyo Ghoul, thin filaments winding round them and a tangle of short ones where they break the skin. Every strand
// is a copy of a straight tube of Assets/Kagune (Scripts/build_kagune.py) that is bent and sculpted every frame
// through the deformer of its renderer, one node per vertex. Positions are those of the model, which is one unit
// tall, so the kagune follows the height, the stand and the lower back of the pose.
internal sealed class Kagune
{
    const string Assets = "6b1f0c2a9d4e4f7a8c3b5e2d1a907f3";
    const string TubeMesh = Assets + "1#m0.0", FilamentMesh = Assets + "6#m0.0", Material = Assets + "4";
    const string Flesh = "?shader=Assets/Shaders/Kagune.shader", Cel = "?shader=Assets/Shaders/KaguneAnime.shader",
        Haze = "?shader=Assets/Shaders/KaguneAura.shader";
    // The grids of the two tubes, as in Scripts/build_kagune.py.
    const int TubeRings = 150, TubeSides = 32, FilamentRings = 70, FilamentSides = 8;
    const float GrowSeconds = 1.3f, DelaySpan = .22f;
    // One strike of a tentacle with the wait after it, and the moment of it at which the point arrives.
    const float StrikeCycle = 2.8f, StrikeHit = .66f;

    // How the kagune carries itself.
    internal const int Calm = 0, Threat = 1, Attack = 2, Shield = 3, Poses = 4;

    // The four control points of a cubic Bezier curve.
    internal struct Curve
    {
        internal float3 P0, P1, P2, P3;

        internal float3 At(float u)
        {
            float v = 1 - u;
            return P0 * (v * v * v) + P1 * (3 * v * v * u) + P2 * (3 * v * u * u) + P3 * (u * u * u);
        }

        internal static Curve Lerp(in Curve a, in Curve b, float k) => new()
        {
            P0 = math.lerp(a.P0, b.P0, k), P1 = math.lerp(a.P1, b.P1, k),
            P2 = math.lerp(a.P2, b.P2, k), P3 = math.lerp(a.P3, b.P3, k),
        };
    }

    // The poses of a tentacle of the left side of the model, in its rest pose: curves from the back (-Z)
    // outwards. The tentacle of the other side is the mirror image.
    sealed class Spec
    {
        internal Curve Calm, Threat, Shield, Wound, Hit;
        internal float Radius, Phase, Delay, Side;
        // The turn of this tentacle in the round of strikes.
        internal int Turn;
    }

    static Curve Bend(float side, float3 root, float3 a, float3 b, float3 tip)
    {
        float3 M(float3 p) => new(p.x * side, p.y, p.z);
        return new Curve { P0 = M(root), P1 = M(a), P2 = M(b), P3 = M(tip) };
    }

    static Spec[] MakeSpecs()
    {
        var upperLeft = new float3(.018f, .648f, -.030f);
        var lowerLeft = new float3(.015f, .612f, -.032f);
        Spec Upper(float side, float3 a, float3 b, float3 tip, float radius, float phase, float delay, int turn,
            float cross) => new()
        {
            Calm = Bend(side, upperLeft, a, b, tip),
            Threat = Bend(side, upperLeft, new(.12f, .76f, -.30f), new(.56f, .99f, -.20f), new(.27f, 1.07f, .20f)),
            Shield = Bend(side, upperLeft, new(.23f, .82f, -.23f), new(.47f, .90f + cross, .20f),
                new(-.17f, .66f + cross * 1.6f, .24f + cross)),
            Wound = Bend(side, upperLeft, new(.12f, .72f, -.31f), new(.52f, .92f, -.30f), new(.47f, .93f, -.12f)),
            Hit = Bend(side, upperLeft, new(.14f, .74f, -.28f), new(.45f, .88f, .14f), new(.08f, .76f, .60f)),
            Radius = radius, Phase = phase, Delay = delay, Side = side, Turn = turn,
        };
        Spec Lower(float side, float3 a, float3 b, float3 tip, float radius, float phase, float delay, int turn,
            float cross) => new()
        {
            Calm = Bend(side, lowerLeft, a, b, tip),
            Threat = Bend(side, lowerLeft, new(.14f, .50f, -.31f), new(.55f, .30f, -.20f), new(.39f, .46f, .27f)),
            Shield = Bend(side, lowerLeft, new(.24f, .50f, -.23f), new(.46f, .35f - cross, .20f),
                new(-.17f, .50f - cross * 1.6f, .26f + cross)),
            Wound = Bend(side, lowerLeft, new(.15f, .50f, -.30f), new(.52f, .36f, -.30f), new(.48f, .30f, -.10f)),
            Hit = Bend(side, lowerLeft, new(.16f, .50f, -.27f), new(.46f, .40f, .15f), new(.09f, .56f, .58f)),
            Radius = radius, Phase = phase, Delay = delay, Side = side, Turn = turn,
        };
        return new[]
        {
            Upper(-1, new(.07f, .66f, -.30f), new(.50f, .76f, -.20f), new(.35f, 1.06f, .03f), .038f, 0f, 0f, 0, 0f),
            Upper(1, new(.08f, .70f, -.31f), new(.46f, .83f, -.17f), new(.39f, 1.02f, .07f), .036f, 2.1f, .08f, 2,
                .028f),
            Lower(-1, new(.10f, .57f, -.28f), new(.47f, .40f, -.16f), new(.36f, .16f, .08f), .034f, 3.9f, .16f, 3, 0f),
            Lower(1, new(.12f, .54f, -.27f), new(.43f, .35f, -.19f), new(.40f, .21f, .03f), .036f, 5.2f, .22f, 1,
                .028f),
        };
    }

    // One bent copy of a tube.
    sealed class Strand
    {
        internal SkinnedMeshRenderer Renderer = null!;
        internal SkinnedMeshRenderer? Aura;
        internal int Rings, Sides;
        // Where each vertex of the mesh lies on the grid of rings and sides.
        internal int[] Cell = Array.Empty<int>();
        internal float3[] Base = Array.Empty<float3>(), BaseNormals = Array.Empty<float3>();
        internal float3[] Offsets = Array.Empty<float3>(), NormalOffsets = Array.Empty<float3>();
        internal float3[] Grid = Array.Empty<float3>(), GridNormals = Array.Empty<float3>();
        internal float[] Cos = Array.Empty<float>(), Sin = Array.Empty<float>();
        internal float3[] Centre = Array.Empty<float3>(), Normal = Array.Empty<float3>(),
            Binormal = Array.Empty<float3>();
        internal bool Ready;
    }

    sealed class Tentacle
    {
        internal Spec Spec = null!;
        internal Strand Body = null!;
        internal Curve Curve;
        internal float Grown, Flash, Cycle = -1;
        internal float Width;
    }

    // A thin strand: wound round a tentacle, or one of the short ones of the root.
    sealed class Filament
    {
        internal Strand Body = null!;
        internal Tentacle? Parent;
        internal float Phase, Reach, Turns, Radius, Angle, Own;
    }

    readonly Transform model, spine;
    readonly GameObject holder;
    readonly Light light;
    readonly List<Tentacle> tentacles = new();
    readonly List<Filament> filaments = new();
    // The lower back in the space of the spine bone, taken in the rest pose.
    readonly float3 anchor, right, up;
    readonly float3 restAnchor;
    Action<int>? shapeTentacle, shapeFilament;
    float3 lag, lagVelocity;
    float grown, time, beatPhase, strikeClock, beat, roused, size = 1;
    readonly float[] weights = { 1, 0, 0, 0 };
    int pose;
    bool wanted;
    // This frame's lower back.
    float3 at, axisX, axisY, axisZ;

    // The point of a tentacle has arrived at the end of a strike: its number and where, in the world.
    internal event Action<int, float3>? Struck;

    internal int Count => tentacles.Count;
    internal bool Visible => grown > 0;
    // The glow of the whole of it, 0..1: for what shines along with it.
    internal float Beat => beat;

    // Where it breaks out of the back, in the world.
    internal float3 Back => World(Turn(new float3(0, .63f, -.045f)));

    // The curve a tentacle was last shaped along, in the world.
    internal Curve WorldCurve(int i)
    {
        var c = tentacles[i].Curve;
        return new Curve { P0 = World(c.P0), P1 = World(c.P1), P2 = World(c.P2), P3 = World(c.P3) };
    }
    internal float GrownOf(int i) => tentacles[i].Grown;

    float3 World(float3 p) => (float3)model.TransformPoint(p);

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
        var specs = MakeSpecs();
        for (int i = 0; i < specs.Length; i++)
        {
            var body = MakeStrand("Kagune_" + i, TubeMesh, TubeRings, TubeSides, Flesh);
            body.Aura = MakeRenderer("KaguneAura_" + i, TubeMesh, Haze);
            body.Aura.castShadows = false;
            tentacles.Add(new Tentacle { Spec = specs[i], Body = body });
        }
        // Two filaments round each tentacle, winding against each other.
        for (int i = 0; i < specs.Length; i++)
            for (int k = 0; k < 2; k++)
                filaments.Add(new Filament
                {
                    Body = MakeStrand($"KaguneFilament_{i}_{k}", FilamentMesh, FilamentRings, FilamentSides, Flesh),
                    Parent = tentacles[i], Phase = specs[i].Phase + k * 2.9f + .4f, Reach = k == 0 ? .76f : .54f,
                    Turns = k == 0 ? 1.7f : -2.3f, Radius = k == 0 ? .0062f : .0048f,
                });
        // And short ones whipping about the place where they all break out.
        for (int k = 0; k < 8; k++)
            filaments.Add(new Filament
            {
                Body = MakeStrand("KaguneRoot_" + k, FilamentMesh, FilamentRings, FilamentSides, Flesh),
                Phase = k * 1.73f, Reach = .8f + .45f * Hash(k), Radius = .0075f + .004f * Hash(k + 11),
                Angle = (k + .5f) / 8 * 2 * math.PI + .25f * (Hash(k + 23) - .5f),
            });
        var glow = new GameObject("KaguneLight");
        glow.transform.SetParent(holder.transform, false);
        light = glow.AddComponent<Light>();
        light.type = LightType.Point;
        light.shadows = false;
        holder.SetActive(false);
    }

    static float Hash(int n)
    {
        float v = MathF.Sin(n * 12.9898f + 4.1f) * 43758.547f;
        return v - MathF.Floor(v);
    }

    SkinnedMeshRenderer MakeRenderer(string name, string mesh, string shader)
    {
        var item = new GameObject(name);
        item.transform.SetParent(holder.transform, false);
        var renderer = item.AddComponent<SkinnedMeshRenderer>();
        renderer.mesh = mesh;
        // The tube is skinned to one joint, which stands for the space of the model.
        renderer.bones = new[] { holder.transform };
        renderer.material = Material + shader;
        return renderer;
    }

    Strand MakeStrand(string name, string mesh, int rings, int sides, string shader)
    {
        var strand = new Strand
        {
            Renderer = MakeRenderer(name, mesh, shader), Rings = rings, Sides = sides,
            Grid = new float3[(rings + 1) * sides], GridNormals = new float3[(rings + 1) * sides],
            Centre = new float3[rings + 1], Normal = new float3[rings + 1], Binormal = new float3[rings + 1],
            Cos = new float[sides], Sin = new float[sides],
        };
        for (int k = 0; k < sides; k++)
        {
            float angle = 2 * math.PI * k / sides;
            strand.Cos[k] = MathF.Cos(angle);
            strand.Sin[k] = MathF.Sin(angle);
        }
        return strand;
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

    internal void SetPose(int value)
    {
        if (value == pose) return;
        pose = value;
        // The round of strikes starts from its beginning.
        if (value == Attack) strikeClock = 0;
    }

    // The cel shading swaps the shader the way it does for the rest of the character.
    internal void Shade(bool cel)
    {
        string shader = cel ? Cel : Flesh;
        foreach (var t in tentacles) t.Body.Renderer.material = Material + shader;
        foreach (var f in filaments) f.Body.Renderer.material = Material + shader;
    }

    // Once a frame, after the animation. Growing runs on the time of the interface; everything else stands still
    // with the figure on pause.
    internal void Tick(float interfaceStep, float step, Color dye)
    {
        grown = Math.Clamp(grown + (wanted ? 1 : -1.6f) * interfaceStep / GrowSeconds, 0, 1);
        bool visible = grown > 0;
        if (holder.activeSelf != visible)
        {
            holder.SetActive(visible);
            lag = default;
            lagVelocity = default;
            strikeClock = 0;
            // It comes out already standing the way it was asked to.
            for (int i = 0; i < Poses; i++) weights[i] = i == pose ? 1 : 0;
        }
        if (!visible) return;
        step = Math.Min(step, .05f);
        time += step;

        // One pose melts into the next.
        float blend = 1 - MathF.Exp(-4.2f * step), total = 0;
        for (int i = 0; i < Poses; i++)
        {
            weights[i] = math.lerp(weights[i], i == pose ? 1 : 0, blend);
            total += weights[i];
        }
        for (int i = 0; i < Poses; i++) weights[i] /= total;
        float wantedRouse = pose switch { Threat => 1, Attack => .65f, Shield => .25f, _ => 0 };
        roused = math.lerp(roused, wantedRouse, blend);
        if (pose == Attack) strikeClock += step;

        // A heart beating twice and resting, faster when roused.
        beatPhase += step * math.lerp(.85f, 1.75f, roused);
        beatPhase -= MathF.Floor(beatPhase);
        beat = Bump(beatPhase, .10f, .055f) + .65f * Bump(beatPhase, .30f, .07f);
        beat = Math.Min(beat, 1);

        // Where the lower back is now, and how it has turned, in the space of the model.
        float3 In(float3 p) => (float3)model.InverseTransformPoint(spine.TransformPoint(p));
        at = In(anchor);
        axisX = math.normalize(In(anchor + right) - at);
        axisY = In(anchor + up) - at;
        axisY = math.normalize(axisY - axisX * math.dot(axisX, axisY));
        axisZ = math.cross(axisX, axisY);
        // The mirrored axes of the engine keep this frame the one of the rest pose.
        float3 restZ = math.cross(new float3(1, 0, 0), new float3(0, 1, 0));
        if (restZ.z < 0) axisZ = -axisZ;
        size = math.length((float3)model.TransformPoint(new float3(0, 1, 0)) - (float3)model.TransformPoint(default));

        // The tips trail behind the movements of the body.
        float3 moved = at - restAnchor;
        lagVelocity += ((moved - lag) * 60f - lagVelocity * 9f) * step;
        lag += lagVelocity * step;

        Shader.SetGlobalColor("_KaguneColour", dye);
        Shader.SetGlobalVector("_KaguneTime", new float4(time, beat, roused, size));

        float flash = 0;
        for (int i = 0; i < tentacles.Count; i++)
        {
            var t = tentacles[i];
            float own = Math.Clamp((grown - t.Spec.Delay) / (1 - DelaySpan), 0, 1);
            t.Grown = own * own * (3 - 2 * own);
            var curve = Posed(t, i, step);
            // It uncoils out of the back and swings past where it is going before it settles.
            float k = own - 1;
            float open = math.lerp(.28f, 1, 1 + 2.9f * k * k * k + 1.9f * k * k);
            curve.P1 = curve.P0 + (curve.P1 - curve.P0) * open;
            curve.P2 = curve.P0 + (curve.P2 - curve.P0) * open;
            curve.P3 = curve.P0 + (curve.P3 - curve.P0) * open;
            // The curve turns with the lower back.
            curve.P0 = Turn(curve.P0);
            curve.P1 = Turn(curve.P1);
            curve.P2 = Turn(curve.P2) + (lag - moved) * .55f;
            curve.P3 = Turn(curve.P3) + (lag - moved) * 1.1f;
            t.Curve = curve;
            flash = Math.Max(flash, t.Flash);
            if (!t.Body.Ready && !Prepare(t.Body)) continue;
            var state = new Color(own, t.Flash, i * .27f, 1);
            t.Body.Renderer.color = state;
            if (t.Body.Aura != null) t.Body.Aura.color = state;
        }
        // The tubes are shaped side by side and then handed to their renderers; the filaments come second, as they
        // wind round the tentacles shaped just before. On browser-wasm run inline so Parallel.For does not exhaust
        // the fixed pthread pool on the main thread.
        if (OperatingSystem.IsBrowser())
            for (int i = 0; i < tentacles.Count; i++) ShapeTentacle(i);
        else
            Parallel.For(0, tentacles.Count, shapeTentacle ??= ShapeTentacle);
        foreach (var t in tentacles)
            if (t.Body.Ready) Send(t.Body);
        foreach (var f in filaments)
        {
            if (!f.Body.Ready) Prepare(f.Body);
            f.Own = f.Parent?.Grown ?? Math.Clamp(grown * 1.6f, 0, 1);
        }
        if (OperatingSystem.IsBrowser())
            for (int i = 0; i < filaments.Count; i++) ShapeFilament(i);
        else
            Parallel.For(0, filaments.Count, shapeFilament ??= ShapeFilament);
        foreach (var f in filaments)
        {
            if (!f.Body.Ready) continue;
            Send(f.Body);
            f.Body.Renderer.color = new Color(f.Parent == null ? Math.Clamp(grown * 1.2f, 0, 1) : f.Own,
                f.Parent?.Flash ?? flash * .6f, f.Phase * .31f, 0);
        }

        // The red light it throws on the back, the hair and the floor.
        float emerging = grown < 1 && wanted ? MathF.Sin(grown * math.PI) : 0;
        light.transform.localPosition = Turn(new float3(0, .67f, -.17f));
        light.color = dye;
        light.range = 1.15f * size;
        light.intensity = grown * (.28f + .38f * beat + .32f * roused) + emerging * 1.8f + flash * 1.2f;
    }

    void ShapeTentacle(int i)
    {
        var t = tentacles[i];
        if (!t.Body.Ready) return;
        Line(t);
        Sculpt(t);
    }

    void ShapeFilament(int i)
    {
        var f = filaments[i];
        if (!f.Body.Ready) return;
        if (f.Parent != null) Wind(f, f.Parent);
        else Whip(f, f.Own);
        Draw(f, f.Own);
    }

    static float Bump(float x, float centre, float width)
    {
        float k = (x - centre) / width;
        return MathF.Exp(-k * k);
    }

    // A point of the rest pose carried along with the lower back.
    float3 Turn(float3 p)
    {
        var d = p - restAnchor;
        return at + axisX * d.x + axisY * d.y + axisZ * d.z;
    }

    // The curve of a tentacle in the rest pose of the model: the poses in their present shares, and the life in it.
    Curve Posed(Tentacle t, int index, float step)
    {
        var s = t.Spec;
        float sway = time * 1.35f + s.Phase;

        var calm = s.Calm;
        calm.P1 += new float3(.012f * MathF.Sin(sway * .8f), .020f * MathF.Sin(sway), 0);
        calm.P2 += new float3(.028f * s.Side * MathF.Sin(sway * .9f + 1.3f), .035f * MathF.Sin(sway + 1.9f),
            .030f * MathF.Cos(sway * .7f));
        calm.P3 += new float3(.045f * s.Side * MathF.Sin(sway + 2.8f), .040f * MathF.Sin(sway * 1.2f + .6f),
            .055f * MathF.Sin(sway * .85f + 3.4f));

        // Spread wide and quivering.
        var threat = s.Threat;
        float quiver = .007f * MathF.Sin(time * 27 + s.Phase * 3) * Math.Max(0, MathF.Sin(time * 2.1f + s.Phase));
        threat.P2 += new float3(.025f * MathF.Sin(sway * 1.7f), .022f * MathF.Sin(sway * 2.1f + 1) + quiver,
            .020f * MathF.Cos(sway * 1.4f));
        threat.P3 += new float3(.034f * MathF.Sin(sway * 1.9f + 2) + quiver, .030f * MathF.Sin(sway * 2.4f),
            .045f * MathF.Sin(sway * 1.6f + 4) - quiver);

        // Closed round the body, breathing.
        var shield = s.Shield;
        float breath = .012f * MathF.Sin(time * 1.7f + s.Phase * .4f);
        shield.P2 += new float3(s.Side * breath, breath * .5f, breath);
        shield.P3 += new float3(0, breath, breath * .6f);

        // Drawn back, thrown at what stands in front, held there shuddering, and drawn back again.
        var strike = Curve.Lerp(s.Calm, s.Wound, .55f);
        strike.P2 += new float3(0, .018f * MathF.Sin(sway * 2.3f), .018f * MathF.Cos(sway * 1.9f));
        strike.P3 += new float3(.016f * MathF.Sin(sway * 2.7f), .026f * MathF.Sin(sway * 2.3f + 1), 0);
        float flash = 0, before = t.Cycle;
        float since = strikeClock - .35f - s.Turn * StrikeCycle / Count;
        t.Cycle = pose == Attack && since >= 0 ? since % StrikeCycle : -1;
        if (t.Cycle >= 0)
        {
            float c = t.Cycle;
            if (c < .5f) strike = Curve.Lerp(strike, s.Wound, math.smoothstep(0, .5f, c));
            else if (c < StrikeHit)
            {
                float k = (c - .5f) / (StrikeHit - .5f);
                strike = Curve.Lerp(s.Wound, s.Hit, k * k);
                flash = k;
            }
            else if (c < 1.05f)
            {
                float fade = 1 - (c - StrikeHit) / (1.05f - StrikeHit);
                var hit = s.Hit;
                hit.P3 += new float3(MathF.Sin(c * 70), MathF.Cos(c * 83), MathF.Sin(c * 59)) * (.014f * fade * fade);
                strike = hit;
                flash = .35f + .65f * fade;
            }
            else if (c < 1.85f)
            {
                float k = math.smoothstep(1.05f, 1.85f, c);
                strike = Curve.Lerp(s.Hit, strike, k);
                flash = .35f * (1 - k);
            }
        }
        t.Flash = flash * weights[Attack];

        var result = new Curve
        {
            P0 = s.Calm.P0,
            P1 = calm.P1 * weights[Calm] + threat.P1 * weights[Threat] + strike.P1 * weights[Attack]
                 + shield.P1 * weights[Shield],
            P2 = calm.P2 * weights[Calm] + threat.P2 * weights[Threat] + strike.P2 * weights[Attack]
                 + shield.P2 * weights[Shield],
            P3 = calm.P3 * weights[Calm] + threat.P3 * weights[Threat] + strike.P3 * weights[Attack]
                 + shield.P3 * weights[Shield],
        };
        if (step > 0 && t.Cycle >= StrikeHit && before >= 0 && before < StrikeHit)
            Struck?.Invoke(index, World(Turn(result.P3)));
        return result;
    }

    // Reads the tube back once the renderer has its mesh.
    static bool Prepare(Strand s)
    {
        int count = s.Renderer.vertexCount;
        if (count == 0 || s.Aura != null && s.Aura.vertexCount == 0) return false;
        s.Base = new float3[count];
        s.BaseNormals = new float3[count];
        s.Renderer.GetVertices(s.Base);
        s.Renderer.GetNormals(s.BaseNormals);
        s.Cell = new int[count];
        s.Offsets = new float3[count];
        s.NormalOffsets = new float3[count];
        var indices = new int[count];
        var shares = new float[count];
        for (int i = 0; i < count; i++)
        {
            int ring = Math.Clamp((int)MathF.Round(s.Base[i].y * s.Rings), 0, s.Rings);
            int side = (int)MathF.Round(MathF.Atan2(s.Base[i].z, s.Base[i].x) / (2 * math.PI) * s.Sides);
            s.Cell[i] = ring * s.Sides + (side % s.Sides + s.Sides) % s.Sides;
            indices[i] = i;
            shares[i] = 1;
        }
        s.Renderer.SetDeformer(count, indices, indices, shares);
        s.Aura?.SetDeformer(count, indices, indices, shares);
        s.Ready = true;
        return true;
    }

    // The centre line of a tentacle: its curve, waves running from the root to the tip and a hook at the end.
    void Line(Tentacle t)
    {
        var s = t.Body;
        float calm = 1 - .8f * t.Flash;
        float lively = (1 + .5f * roused) * calm * (1 - .45f * weights[Shield]);
        for (int i = 0; i <= s.Rings; i++)
        {
            float u = i / (float)s.Rings, v = u * t.Grown;
            float wave = .026f * u * u * MathF.Sin(u * 8.5f - time * 2.6f + t.Spec.Phase);
            float curl = .018f * u * u * MathF.Cos(u * 6.5f - time * 2.1f + t.Spec.Phase * 1.7f);
            // The last of it keeps curling and uncurling.
            float end = math.smoothstep(.68f, 1, u);
            float hook = end * end * .030f * (MathF.Sin(time * 1.9f + t.Spec.Phase * 2.3f) + .4f) * calm;
            var offset = new float3(curl * t.Spec.Side - hook * t.Spec.Side * .5f, wave, curl * .6f + hook);
            // Coiled tight while it comes out.
            float coil = (1 - t.Grown) * .075f * u;
            offset += new float3(MathF.Cos(u * 13 + t.Spec.Phase) * t.Spec.Side, MathF.Sin(u * 13 + t.Spec.Phase), 0)
                      * coil;
            s.Centre[i] = t.Curve.At(v) + offset * lively;
        }
        Frame(s);
    }

    // A frame along the centre line that does not twist.
    static void Frame(Strand s)
    {
        float3 previous = new float3(0, 0, -1);
        for (int i = 0; i <= s.Rings; i++)
        {
            float3 along = Along(s, i);
            float3 normal = math.normalizesafe(previous - along * math.dot(previous, along), new float3(1, 0, 0));
            previous = normal;
            s.Normal[i] = normal;
            // As Z stands to X and Y in the straight tube, so the faces keep their winding.
            s.Binormal[i] = math.cross(normal, along);
        }
    }

    static float3 Along(Strand s, int i) =>
        math.normalizesafe(s.Centre[Math.Min(i + 1, s.Rings)] - s.Centre[Math.Max(i - 1, 0)], new float3(0, 1, 0));

    // Thin where it leaves the skin, thickest in the first third, flaring into a blade before the point.
    static float Profile(float s)
    {
        float swell = .72f + .38f * MathF.Sin(math.PI * Math.Min(s / .66f, 1));
        float point = 1 - math.smoothstep(.58f, 1, s);
        float blade = 1 + .55f * Bump(s, .85f, .075f);
        return swell * MathF.Pow(Math.Max(point, 0), .8f) * blade + .012f * (1 - s);
    }

    // The flesh over the centre line: overlapping scales, braided muscle, swells of blood running along, hooked
    // thorns on the outer side and flanks, and a flat scythe at the end.
    void Sculpt(Tentacle t)
    {
        var s = t.Body;
        float phase = t.Spec.Phase;
        float width = t.Spec.Radius * math.smoothstep(0, .45f, t.Grown) * (1 + .045f * MathF.Sin(time * 3.1f + phase))
                      * (1 + .05f * beat + .06f * roused);
        t.Width = width;
        // The side of the tube that faces away from the body.
        float outer = -t.Spec.Side * math.PI * .5f;
        float run = time * (.42f + .35f * roused) + phase * .16f;
        run = (run - MathF.Floor(run)) * 1.35f - .18f;
        // Thorns stand up further when it is roused.
        float bristle = 1 + .55f * roused + .35f * t.Flash;
        Span<float> crest = stackalloc float[TubeSides];
        Span<float> flank = stackalloc float[TubeSides];
        for (int k = 0; k < s.Sides; k++)
        {
            float angle = 2 * math.PI * k / s.Sides;
            crest[k] = MathF.Pow(Math.Max(0, MathF.Cos(angle - outer)), 16);
            flank[k] = MathF.Pow(Math.Max(0, MathF.Cos(angle - outer - 2.15f)), 24)
                       + MathF.Pow(Math.Max(0, MathF.Cos(angle - outer + 2.15f)), 24);
        }
        for (int i = 0; i <= s.Rings; i++)
        {
            float u = i / (float)s.Rings;
            float blade = math.smoothstep(.66f, .86f, u);
            float profile = Profile(u) * (1 + .17f * Bump(u, run, .045f));
            float thorns = math.smoothstep(.07f, .2f, u) * (1 - math.smoothstep(.76f, .93f, u));
            float sharp = Tooth(u * 11 + .15f), small = Tooth(u * 16 + .6f);
            float3 centre = s.Centre[i], normal = s.Normal[i], binormal = s.Binormal[i], along = Along(s, i);
            // A little flattened; towards the end as flat as a blade, seen broadside from the front.
            float thick = math.lerp(1.10f, .42f, blade), broad = math.lerp(.90f, 1.62f, blade);
            for (int k = 0; k < s.Sides; k++)
            {
                float angle = 2 * math.PI * k / s.Sides;
                float sector = k / (float)s.Sides * 8;
                sector -= MathF.Floor(sector);
                // Rows of scales, pointed like chevrons.
                float row = u * 22 + .55f * Math.Abs(2 * sector - 1);
                float step = row - MathF.Floor(row);
                float lip = (1 - step) * math.smoothstep(0, .17f, step);
                float plate = 1 + (.17f * lip + .045f * MathF.Sin(math.PI * sector)) * (1 - .75f * blade);
                float braid = 1 + .11f * (1 - u) * MathF.Sqrt(Math.Abs(MathF.Sin(1.5f * angle + u * 17)));
                float spike = (1.3f * crest[k] * sharp + .48f * flank[k] * small) * thorns * bristle;
                // The edges of the blade are drawn out, the outer one into barbs.
                float edge = MathF.Pow(Math.Abs(s.Sin[k]), 8) * blade * (1 - math.smoothstep(.93f, 1, u));
                float barb = 1 + edge * (.16f + .55f * crest[k] * Tooth(u * 24));
                float radius = width * profile * plate * braid * barb;
                float3 spread = normal * (s.Cos[k] * thick) + binormal * (s.Sin[k] * broad);
                s.Grid[i * s.Sides + k] = centre + spread * (radius * (1 + spike)) + along * (spike * radius * .95f);
            }
        }
        Upload(s);
    }

    // A thorn rising out of its row and cut off sharp.
    static float Tooth(float row)
    {
        float k = row - MathF.Floor(row);
        float rise = math.smoothstep(.28f, .84f, k) * (1 - math.smoothstep(.84f, .98f, k));
        return rise * rise;
    }

    // The centre line of a filament wound round its tentacle, its end whipping free.
    void Wind(Filament f, Tentacle t)
    {
        var s = f.Body;
        var parent = t.Body;
        for (int i = 0; i <= s.Rings; i++)
        {
            float u = i / (float)s.Rings;
            float where = u * f.Reach * parent.Rings;
            int a = Math.Min((int)where, parent.Rings - 1);
            float k = where - a, v = u * f.Reach;
            float3 centre = math.lerp(parent.Centre[a], parent.Centre[a + 1], k);
            float3 normal = math.lerp(parent.Normal[a], parent.Normal[a + 1], k);
            float3 binormal = math.lerp(parent.Binormal[a], parent.Binormal[a + 1], k);
            float angle = f.Turns * 2 * math.PI * u + f.Phase + time * (f.Turns > 0 ? .75f : -1.05f);
            float loose = math.smoothstep(.62f, 1, u);
            float away = t.Width * Profile(v) * (1.55f + .3f * MathF.Sin(u * 17 - time * 3 + f.Phase))
                         + .004f * math.smoothstep(0, .1f, u) + loose * loose * (.055f + .03f * roused);
            float3 whip = new float3(MathF.Sin(time * 4.3f + u * 11 + f.Phase),
                MathF.Cos(time * 3.7f + u * 9 + f.Phase * 2), MathF.Sin(time * 3.1f + u * 7)) * (.026f * loose * loose);
            s.Centre[i] = centre + (normal * MathF.Cos(angle) + binormal * MathF.Sin(angle)) * away + whip;
        }
        Frame(s);
    }

    // The centre line of one of the short filaments at the root.
    void Whip(Filament f, float own)
    {
        var s = f.Body;
        float c = MathF.Cos(f.Angle), d = MathF.Sin(f.Angle);
        float lash = time * (2.2f + 1.6f * roused) + f.Phase;
        float reach = f.Reach * own;
        var curve = new Curve
        {
            P0 = new float3(c * .012f, .630f + d * .020f, -.030f),
            P1 = new float3(c * .045f, .630f + d * .050f, -.030f - .085f * reach),
            P2 = new float3(c * .115f * reach + .022f * MathF.Sin(lash), .630f + d * .100f * reach
                + .026f * MathF.Cos(lash * .8f), -.032f - .125f * reach),
            P3 = new float3(c * .165f * reach + .045f * MathF.Sin(lash * 1.3f + 1), .630f + d * .150f * reach
                + .045f * MathF.Sin(lash * 1.1f + 2), -.032f - .095f * reach + .045f * MathF.Cos(lash * .9f)),
        };
        for (int i = 0; i <= s.Rings; i++)
        {
            float u = i / (float)s.Rings;
            var wriggle = new float3(MathF.Sin(u * 12 - lash * 2) * -d, MathF.Sin(u * 12 - lash * 2) * c,
                MathF.Cos(u * 10 - lash * 1.7f)) * (.013f * u);
            s.Centre[i] = Turn(curve.At(u) + wriggle) + (lag - (at - restAnchor)) * (.5f * u);
        }
        Frame(s);
    }

    // A filament tapers to a thread, with knots of blood moving along it.
    void Draw(Filament f, float own)
    {
        var s = f.Body;
        float width = f.Radius * math.smoothstep(0, .5f, own);
        for (int i = 0; i <= s.Rings; i++)
        {
            float u = i / (float)s.Rings;
            float knot = MathF.Max(0, MathF.Sin(u * 31 - time * 5.5f + f.Phase * 3));
            knot *= knot * knot;
            float taper = (1 - u * u * u * .96f) * (f.Parent == null ? 1.25f - .55f * u : 1);
            float radius = width * taper * (1 + (.55f + .3f * beat) * knot * knot);
            for (int k = 0; k < s.Sides; k++)
                s.Grid[i * s.Sides + k] = s.Centre[i]
                    + (s.Normal[i] * s.Cos[k] + s.Binormal[i] * s.Sin[k]) * radius;
        }
        Upload(s);
    }

    // Normals from the neighbours on the grid, then everything to the vertices of the mesh. Calls nothing of the
    // engine: it runs beside the other strands.
    static void Upload(Strand s)
    {
        for (int i = 0; i <= s.Rings; i++)
        {
            // The root and the point close into nothing: they take the normals of the rings next to them.
            int middle = Math.Clamp(i, 1, s.Rings - 2);
            for (int k = 0; k < s.Sides; k++)
            {
                float3 along = s.Grid[(middle + 1) * s.Sides + k] - s.Grid[(middle - 1) * s.Sides + k];
                float3 around = s.Grid[middle * s.Sides + (k + 1) % s.Sides]
                                - s.Grid[middle * s.Sides + (k + s.Sides - 1) % s.Sides];
                s.GridNormals[i * s.Sides + k] = math.normalizesafe(math.cross(along, around), new float3(0, 1, 0));
            }
        }
        for (int v = 0; v < s.Base.Length; v++)
        {
            int cell = s.Cell[v];
            s.Offsets[v] = s.Grid[cell] - s.Base[v];
            s.NormalOffsets[v] = s.GridNormals[cell] - s.BaseNormals[v];
        }
    }

    static void Send(Strand s)
    {
        s.Renderer.SetDeformerOffsets(s.Offsets, s.NormalOffsets);
        s.Aura?.SetDeformerOffsets(s.Offsets, s.NormalOffsets);
    }
}
