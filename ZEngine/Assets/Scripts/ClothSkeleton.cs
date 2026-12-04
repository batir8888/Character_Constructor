using System.Collections.Generic;
using ZEngine;

// Bone binds of the exported model (extras.clothBones), in the space of the engine.
internal sealed class ClothBoneData
{
    public string name { get; set; }
    public float[] bind { get; set; }
}

// The matrices the bones skin with in the current pose: for the stockings, whose vertices the application moves
// itself, and for the wardrobe checks.
internal sealed class ClothSkeleton
{
    readonly Transform[] bones;
    readonly float4x4[] inverseBind, pose;
    readonly int[] frames;
    internal ClothSkeleton(ClothBoneData[] data, Dictionary<string, Transform> hierarchy)
    {
        bones = new Transform[data.Length];
        inverseBind = new float4x4[data.Length];
        pose = new float4x4[data.Length];
        frames = new int[data.Length];
        System.Array.Fill(frames, -1);
        for (int i = 0; i < bones.Length; i++)
        {
            bones[i] = hierarchy[data[i].name];
            var v = data[i].bind;
            float4 Col(int j) => new float4(v[j], v[j+1], v[j+2], v[j+3]);
            inverseBind[i] = new float4x4(Col(0), Col(4), Col(8), Col(12));
        }
    }
    internal float4x4 Pose(int joint, int frame)
    {
        if (frames[joint] != frame)
        {
            pose[joint] = math.mul(bones[joint].localToWorldMatrix, inverseBind[joint]);
            frames[joint] = frame;
        }
        return pose[joint];
    }
}
