#nullable enable
using System;
using System.Collections.Generic;

// Catalog of poseable humanoid joints, anatomical angle limits, L/R mirror metadata, and starter pose presets.
// Shared by both the Main and Anime characters, which use the exact same rig bone names and Idle frame-0 axes.
// Axes are calibrated for ZEngine's left-handed coordinate system and verified visually via headless renders.
internal static class PoseCatalog
{
    internal sealed record AxisDef(string Label, int Component, float Min, float Max, float Sign = 1f, float MirrorSign = 1f);

    internal sealed record JointDef(
        string Bone,
        string Label,
        string Group,
        string MirrorBone,
        AxisDef[] Axes);

    internal sealed record PresetDef(
        string Name,
        float RootY,
        (string Bone, float X, float Y, float Z)[] Angles);

    internal static readonly string[] Groups =
    {
        "Все", "Корпус", "Л. рука", "П. рука", "Ноги"
    };

    internal const float RootYMin = -0.35f, RootYMax = 0.25f;

    // Stored poseAngles[joint, 0..2] are raw local Euler deltas (X, Y, Z) in degrees applied via quaternion.AxisAngle.
    // AxisDef.Sign maps intuitive UI directions (e.g. positive = bend elbow/knee, raise arm outward, step forward)
    // to the bone's native left-handed local axis sign.
    internal static readonly JointDef[] Joints =
    {
        // Корпус и голова
        new("Root", "Таз (корпус)", "Корпус", "Root", new[]
        {
            new AxisDef("Наклон", 0, -45f, 45f, 1f, 1f),
            new AxisDef("Поворот", 2, -90f, 90f, 1f, -1f),
            new AxisDef("Крен", 1, -35f, 35f, 1f, -1f),
        }),
        new("Spine", "Поясница", "Корпус", "Spine", new[]
        {
            new AxisDef("Наклон", 0, -40f, 50f, 1f, 1f),
            new AxisDef("Поворот", 1, -45f, 45f, 1f, -1f),
            new AxisDef("Крен", 2, -35f, 35f, 1f, -1f),
        }),
        new("Chest", "Грудь", "Корпус", "Chest", new[]
        {
            new AxisDef("Наклон", 0, -35f, 45f, 1f, 1f),
            new AxisDef("Поворот", 1, -45f, 45f, 1f, -1f),
            new AxisDef("Крен", 2, -30f, 30f, 1f, -1f),
        }),
        new("Neck", "Шея", "Корпус", "Neck", new[]
        {
            new AxisDef("Наклон", 0, -35f, 35f, 1f, 1f),
            new AxisDef("Поворот", 1, -45f, 45f, 1f, -1f),
            new AxisDef("Крен", 2, -30f, 30f, 1f, -1f),
        }),
        new("Head", "Голова", "Корпус", "Head", new[]
        {
            new AxisDef("Наклон", 0, -40f, 40f, 1f, 1f),
            new AxisDef("Поворот", 1, -65f, 65f, 1f, -1f),
            new AxisDef("Крен", 2, -35f, 35f, 1f, -1f),
        }),

        // Левая рука
        new("Clavicle.L", "Ключица (Л)", "Л. рука", "Clavicle.R", new[]
        {
            new AxisDef("Подъём", 2, -25f, 35f, -1f, -1f),
            new AxisDef("Вперёд", 0, -25f, 25f, 1f, 1f),
        }),
        new("UpperArm.L", "Плечо (Л)", "Л. рука", "UpperArm.R", new[]
        {
            new AxisDef("Вперёд / назад", 0, -135f, 135f, 1f, 1f),
            new AxisDef("В сторону", 2, -35f, 145f, -1f, -1f),
            new AxisDef("Поворот", 1, -90f, 90f, 1f, -1f),
        }),
        new("Forearm.L", "Локоть (Л)", "Л. рука", "Forearm.R", new[]
        {
            new AxisDef("Сгиб", 0, -15f, 140f, 1f, 1f),
            new AxisDef("Поворот", 1, -90f, 90f, 1f, -1f),
        }),
        new("Hand.L", "Кисть (Л)", "Л. рука", "Hand.R", new[]
        {
            new AxisDef("Сгиб", 0, -70f, 70f, 1f, 1f),
            new AxisDef("Наклон", 2, -45f, 45f, 1f, -1f),
        }),

        // Правая рука
        new("Clavicle.R", "Ключица (П)", "П. рука", "Clavicle.L", new[]
        {
            new AxisDef("Подъём", 2, -25f, 35f, 1f, -1f),
            new AxisDef("Вперёд", 0, -25f, 25f, 1f, 1f),
        }),
        new("UpperArm.R", "Плечо (П)", "П. рука", "UpperArm.L", new[]
        {
            new AxisDef("Вперёд / назад", 0, -135f, 135f, 1f, 1f),
            new AxisDef("В сторону", 2, -35f, 145f, 1f, -1f),
            new AxisDef("Поворот", 1, -90f, 90f, -1f, -1f),
        }),
        new("Forearm.R", "Локоть (П)", "П. рука", "Forearm.L", new[]
        {
            new AxisDef("Сгиб", 0, -15f, 140f, 1f, 1f),
            new AxisDef("Поворот", 1, -90f, 90f, -1f, -1f),
        }),
        new("Hand.R", "Кисть (П)", "П. рука", "Hand.L", new[]
        {
            new AxisDef("Сгиб", 0, -70f, 70f, 1f, 1f),
            new AxisDef("Наклон", 2, -45f, 45f, -1f, -1f),
        }),

        // Ноги
        new("Thigh.L", "Бедро (Л)", "Ноги", "Thigh.R", new[]
        {
            new AxisDef("Вперёд / назад", 0, -90f, 120f, 1f, 1f),
            new AxisDef("В сторону", 2, -35f, 75f, -1f, -1f),
            new AxisDef("Поворот", 1, -60f, 60f, 1f, -1f),
        }),
        new("Shin.L", "Колено (Л)", "Ноги", "Shin.R", new[]
        {
            new AxisDef("Сгиб", 0, -10f, 145f, -1f, 1f),
        }),
        new("Foot.L", "Стопа (Л)", "Ноги", "Foot.R", new[]
        {
            new AxisDef("Носок", 0, -55f, 55f, 1f, 1f),
            new AxisDef("Крен", 2, -35f, 35f, 1f, -1f),
        }),
        new("Thigh.R", "Бедро (П)", "Ноги", "Thigh.L", new[]
        {
            new AxisDef("Вперёд / назад", 0, -90f, 120f, 1f, 1f),
            new AxisDef("В сторону", 2, -35f, 75f, 1f, -1f),
            new AxisDef("Поворот", 1, -60f, 60f, -1f, -1f),
        }),
        new("Shin.R", "Колено (П)", "Ноги", "Shin.L", new[]
        {
            new AxisDef("Сгиб", 0, -10f, 145f, -1f, 1f),
        }),
        new("Foot.R", "Стопа (П)", "Ноги", "Foot.L", new[]
        {
            new AxisDef("Носок", 0, -55f, 55f, 1f, 1f),
            new AxisDef("Крен", 2, -35f, 35f, -1f, -1f),
        }),
    };

    static readonly Dictionary<string, int> byBone = BuildIndex();

    static Dictionary<string, int> BuildIndex()
    {
        var map = new Dictionary<string, int>(StringComparer.Ordinal);
        for (int i = 0; i < Joints.Length; i++) map[Joints[i].Bone] = i;
        return map;
    }

    internal static int IndexOf(string bone) => byBone.TryGetValue(bone, out int i) ? i : -1;

    // Starter poses in raw local bone Euler degrees (X, Y, Z) calibrated to ZEngine LH space.
    internal static readonly PresetDef[] Presets =
    {
        new("Исходная", 0f, Array.Empty<(string, float, float, float)>()),
        new("Руки на поясе", 0f, new[]
        {
            ("Chest", -4f, 0f, 0f),
            ("Head", -3f, 8f, -5f),
            ("UpperArm.L", -14f, -38f, -40f),
            ("Forearm.L", 78f, 0f, 0f),
            ("Hand.L", -20f, 0f, 0f),
            ("UpperArm.R", -14f, 38f, 40f),
            ("Forearm.R", 78f, 0f, 0f),
            ("Hand.R", -20f, 0f, 0f),
            ("Thigh.L", 6f, -6f, -7f),
            ("Thigh.R", -4f, 6f, 7f),
            ("Shin.R", -8f, 0f, 0f),
        }),
        new("Приветствие", 0f, new[]
        {
            ("Spine", 0f, -6f, -4f),
            ("Head", -4f, 10f, 7f),
            ("Clavicle.R", 0f, 0f, 14f),
            ("UpperArm.R", 20f, -30f, 105f),
            ("Forearm.R", 78f, 18f, 0f),
            ("Hand.R", -10f, 0f, 10f),
            ("UpperArm.L", -8f, -18f, -20f),
            ("Forearm.L", 32f, 0f, 0f),
            ("Thigh.L", 5f, -5f, -6f),
            ("Thigh.R", -3f, 5f, 6f),
        }),
        new("Задумчивая", 0f, new[]
        {
            ("Spine", 4f, 8f, 3f),
            ("Head", 8f, -10f, -9f),
            ("UpperArm.R", 58f, 22f, 18f),
            ("Forearm.R", 108f, -18f, 0f),
            ("Hand.R", -14f, 0f, 0f),
            ("UpperArm.L", 28f, -35f, -18f),
            ("Forearm.L", 82f, 0f, 0f),
            ("Thigh.L", 8f, -6f, -5f),
            ("Shin.L", -12f, 0f, 0f),
            ("Thigh.R", -4f, 5f, 5f),
        }),
        new("Динамичная", -0.04f, new[]
        {
            ("Root", 6f, 0f, -16f),
            ("Spine", 8f, 14f, 0f),
            ("Chest", 6f, 12f, 0f),
            ("Head", -8f, -18f, 5f),
            ("UpperArm.L", 42f, -20f, -48f),
            ("Forearm.L", 76f, 0f, 0f),
            ("UpperArm.R", -32f, 20f, 54f),
            ("Forearm.R", 64f, 0f, 0f),
            ("Thigh.L", 30f, -10f, -14f),
            ("Shin.L", -34f, 0f, 0f),
            ("Foot.L", 6f, 0f, 0f),
            ("Thigh.R", -22f, 12f, 14f),
            ("Shin.R", -28f, 0f, 0f),
            ("Foot.R", 18f, 0f, 0f),
        }),
        new("Присед", -0.22f, new[]
        {
            ("Root", 12f, 0f, 0f),
            ("Spine", 10f, 0f, 0f),
            ("Chest", 6f, 0f, 0f),
            ("Head", -18f, 0f, 0f),
            ("UpperArm.L", 42f, -10f, -22f),
            ("Forearm.L", 58f, 0f, 0f),
            ("UpperArm.R", 42f, 10f, 22f),
            ("Forearm.R", 58f, 0f, 0f),
            ("Thigh.L", 68f, -10f, -12f),
            ("Shin.L", -105f, 0f, 0f),
            ("Foot.L", 34f, 0f, 0f),
            ("Thigh.R", 68f, 10f, 12f),
            ("Shin.R", -105f, 0f, 0f),
            ("Foot.R", 34f, 0f, 0f),
        }),
    };

    // Mirrors a full pose angle table (Joints.Length x 3 raw degrees) left <-> right cleanly.
    internal static float[,] Mirror(float[,] source)
    {
        int n = Joints.Length;
        var dst = new float[n, 3];
        for (int i = 0; i < n; i++)
        {
            var j = Joints[i];
            int target = IndexOf(j.MirrorBone);
            if (target < 0) target = i;
            dst[target, 0] = source[i, 0];
            dst[target, 1] = source[i, 1];
            dst[target, 2] = source[i, 2];
            foreach (var axis in j.Axes)
                dst[target, axis.Component] = source[i, axis.Component] * axis.MirrorSign;
        }
        return dst;
    }

    internal static float ClampAxis(JointDef joint, int component, float rawDegrees)
    {
        if (!float.IsFinite(rawDegrees)) return 0f;
        foreach (var axis in joint.Axes)
        {
            if (axis.Component != component) continue;
            float ui = rawDegrees * axis.Sign;
            ui = Math.Clamp(ui, axis.Min, axis.Max);
            return ui * axis.Sign;
        }
        return Math.Clamp(rawDegrees, -150f, 150f);
    }
}
