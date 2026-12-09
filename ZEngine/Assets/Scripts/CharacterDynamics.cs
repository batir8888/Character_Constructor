#nullable enable
using System;
using System.Collections.Generic;
using System.Linq;
using ZEngine;

// Everything that moves by itself, simulated by the Cloth component of ZEngine: hair (bone cloth),
// breasts and glutes (spring bones), and garments (mesh cloth) for any number of registered CharacterActors.
// Distances are authored for a unit-height figure (1 m) and resized whenever an actor's height changes.
internal sealed class CharacterDynamics : IDisposable
{
    const float SettleSeconds = .8f;

    // The pinned part of a garment follows these bones; "Name." stands for the pair Name.L and Name.R.
    static readonly string[] Shoulders = { "UpperChest", "Chest", "Neck", "Head", "Clavicle.", "UpperArm.", "ArmTwist.",
        "Forearm.", "ForearmTwist.", "Bend_Shoulder.", "Bend_Elbow.", "Deltoid.", "Jiggle_Breast.", "Pectoral.", "Lat." };

    sealed class Weave
    {
        internal Weave(string[] pinned, float travel) { Pinned = pinned; Travel = travel; }
        internal readonly string[] Pinned;
        internal readonly float Travel;
        internal float Radius = .0015f;
        internal GameObject[] Colliders = Array.Empty<GameObject>();
        internal ClothCollisionMode Collision = ClothCollisionMode.Point;
    }

    sealed class Part
    {
        internal int ActorId;
        internal Cloth Cloth = null!;
        internal Action<Cloth, float> Resize = null!;
    }

    readonly List<Part> parts = new();
    readonly List<(int ActorId, Garment Item, GameObject Owner, Part? Part)> garments = new();
    readonly List<GameObject> made = new();
    readonly List<Part> breasts = new(), glutes = new();
    readonly Dictionary<int, float> scales = new();
    readonly List<int> actorIds = new();
    float settle;
    bool paused, frozen;
    string? worn;

    internal void RegisterActor(int actorId, CharacterActor actor)
    {
        actorIds.Add(actorId);
        scales[actorId] = actor.Size;

        var rig = actor.Rig;
        var model = rig.transform.parent!;
        var bones = new Dictionary<string, Transform>(StringComparer.Ordinal);
        foreach (var bone in rig.GetComponentsInChildren<Transform>(true)) bones[bone.gameObject.name] = bone;
        Transform Bone(string name) => bones.TryGetValue(name, out var bone) ? bone
            : throw new InvalidOperationException("В риге нет кости " + name);

        AddSoftTissue(actorId, model, Bone, actor.Spec.BreastTip, actor.Spec.GluteTip, actor.Size);

        if (actor.Spec.HasHairCloth)
            AddHairCloth(actorId, model, Bone, actor.Size);

        AddGarments(actorId, actor, Bone, actor.Size);
    }

    void AddHairCloth(int actorId, Transform model, Func<string, Transform> bone, float size)
    {
        var head = new[]
        {
            Capsule(bone("Head"), "череп", new float3(0, .0695f, -.008f), 1, .047f, .149f),
            Capsule(bone("Neck"), "шея", new float3(0, .0385f, -.004f), 1, .030f, .137f),
            Capsule(bone("UpperChest"), "плечи", new float3(0, .058f, -.003f), 0, .036f, .214f),
        };
        var part = Add(actorId, model, "Cloth • волосы", cloth =>
        {
            cloth.clothType = ClothType.BoneCloth;
            cloth.rootBones = new[] { bone("Hair1.L"), bone("Hair1.R"), bone("Hair1.Back") };
            cloth.colliders = head;
            cloth.collisionMode = ClothCollisionMode.Point;
            cloth.gravity = .35f;
            cloth.damping = .35f;
            cloth.restoration = .12f;
            cloth.restorationTip = .45f;
            cloth.restorationDamping = .5f;
            cloth.angleLimit = 50;
            cloth.inertia = .9f;
        }, (cloth, sz) => cloth.radius = .004f * sz);
        part.Resize(part.Cloth, size);
    }

    void AddGarments(int actorId, CharacterActor actor, Func<string, Transform> bone, float size)
    {
        var legs = new[] { ".L", ".R" }.Select(side =>
            Capsule(bone("Thigh" + side), "бедро", new float3(0, .062f, 0), 1,
                actor.Spec.ThighTopRadius, .218f, actor.Spec.ThighBottomRadius)).ToArray();

        var weaves = new Dictionary<string, Weave>(StringComparer.Ordinal)
        {
            ["Tee"] = new(Shoulders, .012f),
            ["Shirt"] = new(Shoulders, .0025f),
            ["Shorts"] = new(new[] { "Spine" }, .005f),
            ["CanvasShorts"] = new(new[] { "Spine" }, .005f),
            ["Jeans"] = new(new[] { "Spine", "Thigh." }, .005f),
            ["Skirt"] = new(new[] { "Spine" }, .040f) { Radius = .004f, Colliders = legs, Collision = ClothCollisionMode.Edge },
        };

        var staticSet = new HashSet<string>(actor.Spec.StaticGarmentIds, StringComparer.Ordinal);
        for (int i = 0; i < actor.Garments.Length; i++)
        {
            var item = actor.Shapes.Garments[i];
            var owner = actor.Garments[i];
            Part? part = null;

            if (!staticSet.Contains(item.id) && weaves.TryGetValue(item.id, out var weave))
            {
                var main = actor.GarmentRenderers[i].OrderByDescending(r => r.vertexCount).First();
                var pinned = weave.Pinned.SelectMany(name => name.EndsWith('.')
                    ? new[] { bone(name + "L"), bone(name + "R") } : new[] { bone(name) }).ToArray();
                part = Add(actorId, owner.transform, null, cloth =>
                {
                    cloth.clothType = ClothType.MeshCloth;
                    cloth.targetRenderer = main;
                    cloth.fixedBones = pinned;
                    cloth.reduction = .012f;
                    cloth.colliders = weave.Colliders;
                    cloth.collisionMode = weave.Collision;
                    cloth.gravity = .15f;
                    cloth.damping = .3f;
                    cloth.stiffness = .8f;
                    cloth.bendStiffness = .3f;
                    cloth.restoration = .08f;
                    cloth.restorationTip = .5f;
                    cloth.restorationDamping = .6f;
                    cloth.angleLimit = 45;
                    cloth.inertia = .7f;
                    cloth.friction = .2f;
                    cloth.particleSpeedLimit = 3;
                }, (cloth, sz) =>
                {
                    cloth.maxDistance = weave.Travel * sz;
                    cloth.radius = weave.Radius * sz;
                    cloth.backstopRadius = .035f * sz;
                    cloth.backstopDistance = .0006f * sz;
                    cloth.thickness = .003f * sz;
                });
                part.Resize(part.Cloth, size);
            }
            garments.Add((actorId, item, owner, part));
        }
    }

    void AddSoftTissue(int actorId, Transform model, Func<string, Transform> bone, float3 breastTip, float3 gluteTip, float size)
    {
        Part Soft(string name, string[] roots, float angle, float3 tip) => Add(actorId, model, name, cloth =>
        {
            cloth.clothType = ClothType.BoneSpring;
            cloth.rootBones = roots.Select(bone).ToArray();
            cloth.tipAxis = math.normalizesafe(tip);
            cloth.springLimit = 0;
            cloth.angleLimit = angle;
            cloth.restoration = .029f;
            cloth.restorationTip = 1;
            cloth.restorationDamping = 0;
            cloth.damping = 1;
            cloth.collisionMode = ClothCollisionMode.None;
        }, (cloth, sz) => cloth.tipLength = math.length(tip) * sz);

        var breast = Soft("Cloth • грудь", new[] { "Jiggle_Breast.L", "Jiggle_Breast.R" }, 16, breastTip);
        var glute = Soft("Cloth • ягодицы", new[] { "Jiggle_Glute.L", "Jiggle_Glute.R" }, 13, gluteTip);
        breasts.Add(breast);
        glutes.Add(glute);
        breast.Resize(breast.Cloth, size);
        glute.Resize(glute.Cloth, size);
    }

    GameObject Capsule(Transform bone, string name, float3 center, int axis, float radius, float length, float endRadius = 0)
    {
        var item = new GameObject("Collider • " + name);
        item.transform.SetParent(bone, false);
        var capsule = item.AddComponent<ClothCapsuleCollider>();
        capsule.center = center;
        capsule.direction = axis;
        capsule.radius = radius;
        capsule.endRadius = endRadius;
        capsule.height = length;
        made.Add(item);
        return item;
    }

    Part Add(int actorId, Transform owner, string? name, Action<Cloth> set, Action<Cloth, float> resize)
    {
        var holder = owner.gameObject;
        if (name != null)
        {
            holder = new GameObject(name);
            holder.transform.SetParent(owner, false);
            made.Add(holder);
        }
        var part = new Part { ActorId = actorId, Cloth = holder.AddComponent<Cloth>(), Resize = resize };
        set(part.Cloth);
        parts.Add(part);
        return part;
    }

    internal void Dress()
    {
        var on = string.Join(",", garments.Where(g => g.Owner.activeInHierarchy).Select(g => $"{g.ActorId}:{g.Item.id}"));
        if (on == worn) return;
        worn = on;
        settle = SettleSeconds;
        foreach (int actorId in actorIds)
        {
            var bottom = garments.Where(g => g.ActorId == actorId && g.Item.Bottom && g.Part != null && g.Owner.activeSelf)
                .Select(g => g.Owner).ToArray();
            foreach (var (id, item, _, part) in garments)
                if (id == actorId && !item.Bottom && part != null) part.Cloth.colliders = bottom;
        }
    }

    internal void SetSoftness(float breast, float glute)
    {
        foreach (var part in breasts) part.Cloth.blendWeight = breast;
        foreach (var part in glutes) part.Cloth.blendWeight = glute;
    }

    internal void SetPlayback(bool pause, IReadOnlyList<CharacterActor> actors)
    {
        bool resized = false;
        for (int i = 0; i < actors.Count; i++)
        {
            float size = actors[i].Size;
            if (!scales.TryGetValue(i, out float prev) || MathF.Abs(size - prev) > 1e-5f)
            {
                scales[i] = size;
                foreach (var part in parts)
                    if (part.ActorId == i) part.Resize(part.Cloth, size);
                resized = true;
            }
        }
        if (resized) Reset();
        if (pause == paused) return;
        paused = pause;
        settle = 0;
    }

    internal void Reset()
    {
        foreach (var part in parts) part.Cloth.ResetCloth();
        settle = SettleSeconds;
    }

    internal void Tick()
    {
        if (settle > 0) settle -= Time.unscaledDeltaTime;
        bool freeze = paused && settle <= 0;
        if (freeze == frozen) return;
        frozen = freeze;
        Time.timeScale = freeze ? 0 : 1;
        foreach (var part in parts)
        {
            part.Cloth.teleportMode = freeze ? ClothTeleportMode.Keep : ClothTeleportMode.Reset;
            part.Cloth.teleportAngle = freeze ? .001f : 90;
        }
    }

    public void Dispose()
    {
        Time.timeScale = 1;
        foreach (var item in made)
            if (item != null) ZEngine.Object.Destroy(item);
        foreach (var (_, _, owner, part) in garments)
            if (part != null && owner != null && part.Cloth != null) ZEngine.Object.Destroy(part.Cloth);
        made.Clear();
        parts.Clear();
        breasts.Clear();
        glutes.Clear();
        garments.Clear();
    }
}
