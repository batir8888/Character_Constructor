#nullable enable
using System;
using System.Collections.Generic;
using ZEngine;

// A pose correction of a garment: its weight follows the angle at the middle one of three bones.
internal sealed class FoldDriverData
{
    public string name { get; set; } = "";
    public string[] bones { get; set; } = Array.Empty<string>();
    public float low { get; set; }
    public float high { get; set; }
}

// The folds of the garments at the bent joints: shape keys that follow the pose, as the drivers of the Blender
// scene do. Set after the animation of the frame, before the cloth reads the shapes.
internal sealed class PoseFolds
{
    sealed class Fold
    {
        internal GameObject Owner = null!;
        internal Transform A = null!, B = null!, C = null!;
        internal float Low, High;
        internal readonly List<(SkinnedMeshRenderer Mesh, int Index)> Channels = new();
    }

    readonly List<Fold> folds = new();

    internal PoseFolds(GameObject rig, GameObject[] garments, CharacterShapes shapes)
    {
        AddCharacter(rig, garments, shapes);
    }

    internal void AddCharacter(GameObject rig, GameObject[] garments, CharacterShapes shapes)
    {
        var bones = new Dictionary<string, Transform>(StringComparer.Ordinal);
        foreach (var bone in rig.GetComponentsInChildren<Transform>(true)) bones[bone.gameObject.name] = bone;
        foreach (var owner in garments)
        {
            if (!shapes.FoldDrivers.TryGetValue(owner.name + "Surface", out var drivers)) continue;
            foreach (var d in drivers)
            {
                var fold = new Fold
                {
                    Owner = owner, A = bones[d.bones[0]], B = bones[d.bones[1]], C = bones[d.bones[2]],
                    Low = d.low, High = d.high,
                };
                foreach (var renderer in owner.GetComponentsInChildren<SkinnedMeshRenderer>(true))
                {
                    int index = renderer.GetBlendShapeIndex(d.name);
                    if (index >= 0) fold.Channels.Add((renderer, index));
                }
                if (fold.Channels.Count > 0) folds.Add(fold);
            }
        }
    }

    internal void Tick()
    {
        foreach (var fold in folds)
        {
            if (!fold.Owner.activeInHierarchy) continue;
            var a = math.normalizesafe(fold.A.position - fold.B.position);
            var c = math.normalizesafe(fold.C.position - fold.B.position);
            float weight = math.saturate((math.dot(a, c) - fold.Low) / (fold.High - fold.Low));
            foreach (var (mesh, index) in fold.Channels) mesh.SetBlendShapeWeight(index, weight);
        }
    }
}
