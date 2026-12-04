#nullable enable
using System;
using System.Collections.Generic;
using System.Linq;
using ZEngine;

// Everything that moves by itself, simulated by the Cloth component of ZEngine: the hair (bone cloth), the
// breasts and the glutes of both characters (spring bones), and the garments worn by the main figure (mesh
// cloth). Only what is set up here is the application's: which bones and meshes move, how freely, and what
// they collide with.
//
// The engine takes distances in metres, so they are written for a figure one metre tall and follow the height
// chosen. Colliders sit on bones and are scaled with them.
internal sealed class CharacterDynamics : IDisposable
{
    // How long the cloth keeps moving after it starts afresh on a paused figure: it has to settle in the pose.
    const float SettleSeconds = .8f;

    // The pinned part of a garment follows these bones; "Name." stands for the pair Name.L and Name.R.
    static readonly string[] Shoulders = { "UpperChest", "Chest", "Neck", "Head", "Clavicle.", "UpperArm.", "ArmTwist.",
        "Forearm.", "ForearmTwist.", "Bend_Shoulder.", "Bend_Elbow.", "Deltoid.", "Jiggle_Breast.", "Pectoral.", "Lat." };

    // How a garment moves.
    sealed class Weave
    {
        internal Weave(string[] pinned, float travel) { Pinned = pinned; Travel = travel; }
        internal readonly string[] Pinned;
        // How far the freest cloth may leave its skinned place, metres at one metre of height.
        internal readonly float Travel;
        internal float Radius = .0015f;
        internal GameObject[] Colliders = Array.Empty<GameObject>();
        internal ClothCollisionMode Collision = ClothCollisionMode.Point;
    }

    // One Cloth component and what of it follows the height.
    sealed class Part
    {
        internal Cloth Cloth = null!;
        internal Action<Cloth, float> Resize = null!;
        internal bool Second;
    }

    readonly List<Part> parts = new();
    readonly List<(Garment Item, GameObject Owner, Part? Part)> garments = new();
    readonly List<GameObject> made = new();
    readonly List<Part> breasts = new(), glutes = new();
    float scale = 1, secondScale = 1, settle;
    bool paused, frozen;
    string? worn;

    internal CharacterDynamics(GameObject rig, GameObject[] clothes, CharacterShapes shapes)
    {
        var model = rig.transform.parent!;
        var bones = new Dictionary<string, Transform>(StringComparer.Ordinal);
        foreach (var bone in rig.GetComponentsInChildren<Transform>(true)) bones[bone.gameObject.name] = bone;
        Transform Bone(string name) => bones.TryGetValue(name, out var bone) ? bone
            : throw new InvalidOperationException("В риге нет кости " + name);

        AddSoftTissue(rig, new float3(0, .0519f, 0), new float3(0, .0513f, -.0009f), second: false);

        // The hair: a chain of two bones at each side and one at the back; the head, the neck and the shoulders
        // keep the strands outside.
        var head = new[]
        {
            Capsule(Bone("Head"), "череп", new float3(0, .0695f, -.008f), 1, .047f, .149f),
            Capsule(Bone("Neck"), "шея", new float3(0, .0385f, -.004f), 1, .030f, .137f),
            Capsule(Bone("UpperChest"), "плечи", new float3(0, .058f, -.003f), 0, .036f, .214f),
        };
        Add(model, "Cloth • волосы", cloth =>
        {
            cloth.clothType = ClothType.BoneCloth;
            cloth.rootBones = new[] { Bone("Hair1.L"), Bone("Hair1.R"), Bone("Hair1.Back") };
            cloth.colliders = head;
            cloth.collisionMode = ClothCollisionMode.Point;
            cloth.gravity = .35f;
            cloth.damping = .35f;
            cloth.restoration = .12f;
            cloth.restorationTip = .45f;
            cloth.restorationDamping = .5f;
            cloth.angleLimit = 50;
            cloth.inertia = .9f;
        }, (cloth, size) => cloth.radius = .004f * size);

        // The garments: the cloth under the pinned bones hangs free, more the further it is from them. Behind
        // every point of the surface a ball keeps it from going into the body.
        // The upper half of each thigh, which is what a skirt lies over.
        var legs = new[] { ".L", ".R" }.Select(side =>
            Capsule(Bone("Thigh" + side), "бедро", new float3(0, .062f, 0), 1, .052f, .218f, .046f)).ToArray();
        var weaves = new Dictionary<string, Weave>(StringComparer.Ordinal)
        {
            ["Tee"] = new(Shoulders, .012f),
            // Its placket and buttons are separate meshes the engine does not simulate: the cloth under them may
            // move only so far that they stay in place.
            ["Shirt"] = new(Shoulders, .0025f),

            // Trousers keep their cut by skinning: only the ends of the legs swing, and not far.
            ["Shorts"] = new(new[] { "Spine" }, .005f),
            ["Jeans"] = new(new[] { "Spine", "Thigh." }, .005f),
            // The only garment that lies over a moving limb: the thighs push it out, edges included.
            ["Skirt"] = new(new[] { "Spine" }, .040f) { Radius = .004f, Colliders = legs,
                Collision = ClothCollisionMode.Edge },
        };
        for (int i = 0; i < clothes.Length; i++)
        {
            var item = shapes.Garments[i];
            var owner = clothes[i];
            Part? part = null;
            // A garment without an entry here follows the skinning alone.
            if (weaves.TryGetValue(item.id, out var weave))
            {
                // The engine simulates one renderer: the one that draws the cloth itself, the first and largest.
                var main = owner.GetComponentsInChildren<SkinnedMeshRenderer>(true)
                    .OrderByDescending(r => r.vertexCount).First();
                var pinned = weave.Pinned.SelectMany(name => name.EndsWith('.')
                    ? new[] { Bone(name + "L"), Bone(name + "R") } : new[] { Bone(name) }).ToArray();
                part = Add(owner.transform, null, cloth =>
                {
                    cloth.clothType = ClothType.MeshCloth;
                    cloth.targetRenderer = main;
                    cloth.fixedBones = pinned;
                    // Model units: particles two centimetres apart on a figure of 155 cm.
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
                }, (cloth, size) =>
                {
                    cloth.maxDistance = weave.Travel * size;
                    cloth.radius = weave.Radius * size;
                    cloth.backstopRadius = .035f * size;
                    cloth.backstopDistance = .0006f * size;
                    cloth.thickness = .003f * size;
                });
            }
            garments.Add((item, owner, part));
        }
        foreach (var part in parts) part.Resize(part.Cloth, scale);
    }

    // Soft tissue of a figure: breasts and glutes as spring bones on its root object.
    internal void AddSoftTissue(GameObject rig, float3 breastTip, float3 gluteTip, bool second = true)
    {
        var model = rig.transform.parent!;
        var bones = new Dictionary<string, Transform>(StringComparer.Ordinal);
        foreach (var bone in rig.GetComponentsInChildren<Transform>(true)) bones[bone.gameObject.name] = bone;
        Transform Bone(string name) => bones.TryGetValue(name, out var bone) ? bone
            : throw new InvalidOperationException("В риге нет кости " + name);

        // Soft tissue: bones on springs. They only turn, towards a point past their end, as far as their limit.
        Part Soft(string name, string[] roots, float angle, float3 tip) => Add(model, name, cloth =>
        {
            cloth.clothType = ClothType.BoneSpring;
            cloth.rootBones = roots.Select(Bone).ToArray();
            cloth.tipAxis = math.normalizesafe(tip);
            cloth.springLimit = 0;
            cloth.angleLimit = angle;
            // The spring of the former simulation: about 2.4 swings a second, damping ratio 0.6.
            cloth.restoration = .029f;
            cloth.restorationTip = 1;
            cloth.restorationDamping = 0;
            cloth.damping = 1;
            cloth.collisionMode = ClothCollisionMode.None;
        }, (cloth, size) => cloth.tipLength = math.length(tip) * size, second);

        var breast = Soft("Cloth • грудь", new[] { "Jiggle_Breast.L", "Jiggle_Breast.R" }, 16, breastTip);
        var glute = Soft("Cloth • ягодицы", new[] { "Jiggle_Glute.L", "Jiggle_Glute.R" }, 13, gluteTip);
        breasts.Add(breast);
        glutes.Add(glute);
        float size = second ? secondScale : scale;
        breast.Resize(breast.Cloth, size);
        glute.Resize(glute.Cloth, size);
    }

    // A collider on a bone: a capsule along a local axis (0 X, 1 Y), its length from tip to tip.
    GameObject Capsule(Transform bone, string name, float3 center, int axis, float radius, float length,
        float endRadius = 0)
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

    // A component on `owner`, or with a name on a child of it of its own. The motion of that object is what the
    // cloth feels as inertia: it stands and turns with the figure.
    Part Add(Transform owner, string? name, Action<Cloth> set, Action<Cloth, float> resize, bool second = false)
    {
        var holder = owner.gameObject;
        if (name != null)
        {
            holder = new GameObject(name);
            holder.transform.SetParent(owner, false);
            made.Add(holder);
        }
        var part = new Part { Cloth = holder.AddComponent<Cloth>(), Resize = resize, Second = second };
        set(part.Cloth);
        parts.Add(part);
        return part;
    }

    // After a change of the garments worn: a top gives way to the bottom under it, and what has just been put on
    // settles.
    internal void Dress()
    {
        var on = string.Join(",", garments.Where(g => g.Owner.activeSelf).Select(g => g.Item.id));
        if (on == worn) return;
        worn = on;
        settle = SettleSeconds;
        var bottom = garments.Where(g => g.Item.Bottom && g.Part != null && g.Owner.activeSelf)
            .Select(g => g.Owner).ToArray();
        foreach (var (item, _, part) in garments)
            if (!item.Bottom && part != null) part.Cloth.colliders = bottom;
    }

    // How far the bones of the soft tissue follow their springs, 0 holds them still.
    internal void SetSoftness(float breast, float glute)
    {
        foreach (var part in breasts) part.Cloth.blendWeight = breast;
        foreach (var part in glutes) part.Cloth.blendWeight = glute;
    }

    // `height` and `secondHeight` are those of the figures in metres.
    internal void SetPlayback(bool pause, float height, float secondHeight = 0)
    {
        bool resized = false;
        if (height != scale)
        {
            scale = height;
            foreach (var part in parts)
                if (!part.Second) part.Resize(part.Cloth, height);
            resized = true;
        }
        if (secondHeight > 0 && secondHeight != secondScale)
        {
            secondScale = secondHeight;
            foreach (var part in parts)
                if (part.Second) part.Resize(part.Cloth, secondHeight);
            resized = true;
        }
        if (resized) Reset();
        if (pause == paused) return;
        paused = pause;
        settle = 0;
    }

    // Starts everything afresh from the pose of the animation.
    internal void Reset()
    {
        foreach (var part in parts) part.Cloth.ResetCloth();
        settle = SettleSeconds;
    }

    // Once a frame. The engine has no pause of its own for cloth, so the time of the game stands still while
    // the figure is paused and its cloth has settled; the interface runs on unscaled time.
    internal void Tick()
    {
        if (settle > 0) settle -= Time.unscaledDeltaTime;
        bool freeze = paused && settle <= 0;
        if (freeze == frozen) return;
        frozen = freeze;
        Time.timeScale = freeze ? 0 : 1;
        // Turning the stand on pause carries the frozen cloth with the model: every turn counts as a jump that
        // keeps the shape.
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
        foreach (var (_, owner, part) in garments)
            if (part != null && owner != null && part.Cloth != null) ZEngine.Object.Destroy(part.Cloth);
        made.Clear();
        parts.Clear();
        breasts.Clear();
        glutes.Clear();
        garments.Clear();
    }
}
