#nullable enable
using System;
using System.Collections.Generic;

// Canonical 52 Apple ARKit / MediaPipe / RGB MoCap facial blendshapes, their Russian UI labels,
// anatomical groups, and composite emotion presets.
internal static class FaceCatalog
{
    internal sealed record Entry(string Key, string Label, string Group);
    internal sealed record Preset(string Name, (string Key, float Value)[] Weights);

    internal static readonly string[] Groups = { "Все", "Брови", "Глаза", "Щёки и нос", "Челюсть", "Рот", "Язык" };

    internal static readonly Entry[] All =
    {
        // Брови (5)
        new("browInnerUp",      "Брови: поднять центр",     "Брови"),
        new("browDownLeft",     "Бровь вниз (лев.)",        "Брови"),
        new("browDownRight",    "Бровь вниз (прав.)",       "Брови"),
        new("browOuterUpLeft",  "Бровь край вверх (лев.)",  "Брови"),
        new("browOuterUpRight", "Бровь край вверх (прав.)", "Брови"),

        // Глаза (14)
        new("eyeBlinkLeft",     "Моргание (лев.)",          "Глаза"),
        new("eyeBlinkRight",    "Моргание (прав.)",         "Глаза"),
        new("eyeWideLeft",      "Широкий взгляд (лев.)",    "Глаза"),
        new("eyeWideRight",     "Широкий взгляд (прав.)",   "Глаза"),
        new("eyeSquintLeft",    "Прищур (лев.)",            "Глаза"),
        new("eyeSquintRight",   "Прищур (прав.)",           "Глаза"),
        new("eyeLookUpLeft",    "Взгляд вверх (лев.)",      "Глаза"),
        new("eyeLookUpRight",   "Взгляд вверх (прав.)",     "Глаза"),
        new("eyeLookDownLeft",  "Взгляд вниз (лев.)",       "Глаза"),
        new("eyeLookDownRight", "Взгляд вниз (прав.)",      "Глаза"),
        new("eyeLookInLeft",    "Взгляд к носу (лев.)",     "Глаза"),
        new("eyeLookInRight",   "Взгляд к носу (прав.)",    "Глаза"),
        new("eyeLookOutLeft",   "Взгляд наружу (лев.)",     "Глаза"),
        new("eyeLookOutRight",  "Взгляд наружу (прав.)",    "Глаза"),

        // Щёки и нос (5)
        new("cheekPuff",        "Надуть щёки",              "Щёки и нос"),
        new("cheekSquintLeft",  "Подъём щеки (лев.)",       "Щёки и нос"),
        new("cheekSquintRight", "Подъём щеки (прав.)",      "Щёки и нос"),
        new("noseSneerLeft",    "Сморщить нос (лев.)",      "Щёки и нос"),
        new("noseSneerRight",   "Сморщить нос (прав.)",     "Щёки и нос"),

        // Челюсть (4)
        new("jawOpen",          "Открыть рот (челюсть)",    "Челюсть"),
        new("jawForward",       "Челюсть вперёд",           "Челюсть"),
        new("jawLeft",          "Челюсть влево",            "Челюсть"),
        new("jawRight",         "Челюсть вправо",           "Челюсть"),

        // Рот и губы (23)
        new("mouthSmileLeft",       "Улыбка (лев.)",            "Рот"),
        new("mouthSmileRight",      "Улыбка (прав.)",           "Рот"),
        new("mouthFrownLeft",       "Уголок вниз (лев.)",       "Рот"),
        new("mouthFrownRight",      "Уголок вниз (прав.)",      "Рот"),
        new("mouthFunnel",          "Губы воронкой «О»",        "Рот"),
        new("mouthPucker",          "Губы трубочкой",           "Рот"),
        new("mouthClose",           "Смыкание губ",             "Рот"),
        new("mouthLeft",            "Рот влево",                "Рот"),
        new("mouthRight",           "Рот вправо",               "Рот"),
        new("mouthUpperUpLeft",     "Верхняя губа вверх (л.)",  "Рот"),
        new("mouthUpperUpRight",    "Верхняя губа вверх (п.)",  "Рот"),
        new("mouthLowerDownLeft",   "Нижняя губа вниз (л.)",    "Рот"),
        new("mouthLowerDownRight",  "Нижняя губа вниз (п.)",    "Рот"),
        new("mouthStretchLeft",     "Растянуть угол (лев.)",    "Рот"),
        new("mouthStretchRight",    "Растянуть угол (прав.)",   "Рот"),
        new("mouthDimpleLeft",      "Ямочка (лев.)",            "Рот"),
        new("mouthDimpleRight",     "Ямочка (прав.)",           "Рот"),
        new("mouthPressLeft",       "Сжать губы (лев.)",        "Рот"),
        new("mouthPressRight",      "Сжать губы (прав.)",       "Рот"),
        new("mouthRollUpper",       "Подвернуть верхнюю губу",  "Рот"),
        new("mouthRollLower",       "Подвернуть нижнюю губу",   "Рот"),
        new("mouthShrugUpper",      "Приподнять верх. губу",    "Рот"),
        new("mouthShrugLower",      "Выпятить нижнюю губу",     "Рот"),

        // Язык (1)
        new("tongueOut",        "Высунуть язык",            "Язык"),
    };

    static readonly Dictionary<string, int> byName = BuildIndex(StringComparer.Ordinal);
    static readonly Dictionary<string, int> byNameIgnoreCase = BuildIndex(StringComparer.OrdinalIgnoreCase);

    static Dictionary<string, int> BuildIndex(StringComparer cmp)
    {
        var map = new Dictionary<string, int>(All.Length, cmp);
        for (int i = 0; i < All.Length; i++) map[All[i].Key] = i;
        return map;
    }

    internal static bool IsArkit(string name) => byName.ContainsKey(name);
    internal static int IndexOf(string name) => byName.TryGetValue(name, out int idx) ? idx : -1;
    internal static int IndexOfIgnoreCase(string name) => byNameIgnoreCase.TryGetValue(name, out int idx) ? idx : -1;

    internal static readonly Preset[] Presets =
    {
        new("Нейтрально", Array.Empty<(string, float)>()),
        new("Радость", new[]
        {
            ("mouthSmileLeft", 0.90f), ("mouthSmileRight", 0.90f),
            ("cheekSquintLeft", 0.65f), ("cheekSquintRight", 0.65f),
            ("eyeSquintLeft", 0.35f), ("eyeSquintRight", 0.35f),
            ("jawOpen", 0.25f), ("browOuterUpLeft", 0.25f), ("browOuterUpRight", 0.25f),
        }),
        new("Удивление", new[]
        {
            ("browInnerUp", 0.90f), ("browOuterUpLeft", 0.85f), ("browOuterUpRight", 0.85f),
            ("eyeWideLeft", 0.95f), ("eyeWideRight", 0.95f),
            ("jawOpen", 0.75f), ("mouthFunnel", 0.45f),
        }),
        new("Злость", new[]
        {
            ("browDownLeft", 1.00f), ("browDownRight", 1.00f),
            ("eyeSquintLeft", 0.60f), ("eyeSquintRight", 0.60f),
            ("noseSneerLeft", 0.70f), ("noseSneerRight", 0.70f),
            ("mouthFrownLeft", 0.65f), ("mouthFrownRight", 0.65f),
            ("mouthPressLeft", 0.50f), ("mouthPressRight", 0.50f),
        }),
        new("Грусть", new[]
        {
            ("browInnerUp", 0.95f), ("browDownLeft", 0.25f), ("browDownRight", 0.25f),
            ("eyeLookDownLeft", 0.45f), ("eyeLookDownRight", 0.45f),
            ("mouthFrownLeft", 0.85f), ("mouthFrownRight", 0.85f),
            ("mouthShrugLower", 0.45f),
        }),
        new("Подмигивание", new[]
        {
            ("eyeBlinkLeft", 1.00f), ("cheekSquintLeft", 0.55f),
            ("mouthSmileLeft", 0.80f), ("mouthSmileRight", 0.55f),
            ("browOuterUpRight", 0.35f),
        }),
        new("Ухмылка", new[]
        {
            ("mouthSmileLeft", 0.90f), ("mouthDimpleLeft", 0.50f),
            ("mouthPressRight", 0.40f), ("browOuterUpLeft", 0.65f),
            ("browDownRight", 0.45f), ("eyeSquintRight", 0.40f),
        }),
        new("Страх", new[]
        {
            ("browInnerUp", 1.00f), ("eyeWideLeft", 0.90f), ("eyeWideRight", 0.90f),
            ("jawOpen", 0.55f), ("mouthStretchLeft", 0.80f), ("mouthStretchRight", 0.80f),
            ("mouthFrownLeft", 0.40f), ("mouthFrownRight", 0.40f),
        }),
        new("Дразнилка", new[]
        {
            ("eyeBlinkRight", 1.00f), ("cheekSquintRight", 0.50f),
            ("jawOpen", 0.72f), ("tongueOut", 1.00f),
            ("mouthSmileLeft", 0.55f), ("mouthSmileRight", 0.55f),
        }),
    };
}
