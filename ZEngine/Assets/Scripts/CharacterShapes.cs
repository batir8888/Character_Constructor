#nullable enable
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;

// Reads shape names, wardrobe metadata, hair styles, fold drivers, cloth bones, and material tags
// from a character's glTF + Wardrobe.json + Materials.json.
internal sealed class CharacterShapes
{
    internal readonly string[] Names;
    internal readonly List<(string Node, string Label)> HairStyles = new();
    internal readonly Garment[] Garments;
    internal readonly Dictionary<string, FoldDriverData[]> FoldDrivers = new();
    internal readonly ClothBoneData[] ClothBones;
    // Names of the shape keys of every mesh of the model.
    readonly Dictionary<string, string[]> targets = new(StringComparer.Ordinal);
    internal readonly MaterialTag[] MaterialTags;
    // Garments that cover the skin drawn with a material: it is not drawn while one of them is worn.
    internal readonly string[][] CoveredBy;
    internal readonly string[] Materials;
    // The keys the user can set: they change the clothes only. The body is always shown as it was modelled.
    internal readonly string[] Adjustments;
    static readonly string[] AdjustmentKeys = { "Подъём низа над бедром.L", "Подъём низа над бедром.R" };
    readonly Dictionary<string, float> current = new(StringComparer.Ordinal);

    internal CharacterShapes(string folder, string gltfFile = "Character.gltf")
    {
        using var gltf = JsonDocument.Parse(File.ReadAllText(Path.Combine(folder, gltfFile)));
        var doc = gltf.RootElement;
        Garments = Wardrobe.Load(folder);
        var materialCatalog = MaterialCatalog.Load(folder);

        foreach (var node in doc.GetProperty("nodes").EnumerateArray())
            if (node.TryGetProperty("extras", out var metadata) && metadata.TryGetProperty("hairStyle", out var label))
                HairStyles.Add((node.GetProperty("name").GetString()!, label.GetString()!));

        ClothBones = doc.TryGetProperty("extras", out var rootExtras) && rootExtras.TryGetProperty("clothBones", out var cb)
            ? cb.Deserialize<ClothBoneData[]>()!
            : Array.Empty<ClothBoneData>();

        foreach (var mesh in doc.GetProperty("meshes").EnumerateArray())
        {
            if (!mesh.TryGetProperty("extras", out var extras)) continue;
            string name = mesh.GetProperty("name").GetString()!;
            if (extras.TryGetProperty("foldDrivers", out var folds))
                FoldDrivers.Add(name, folds.Deserialize<FoldDriverData[]>()!);
            if (extras.TryGetProperty("targetNames", out var keys))
                targets.Add(name, keys.EnumerateArray().Select(n => n.GetString()!).ToArray());
        }

        Names = (targets.TryGetValue("BodySurface", out var bodyTargets) ? bodyTargets : Array.Empty<string>())
            .Concat(targets.Values.SelectMany(n => n)).Distinct()
            .Where(n => !n.StartsWith("Колено 140°", StringComparison.Ordinal)
                     && !n.StartsWith("Fold.", StringComparison.Ordinal)
                     && !n.StartsWith("ClothFit.", StringComparison.Ordinal)
                     && !FaceCatalog.IsArkit(n))
            .ToArray();

        var materials = doc.GetProperty("materials").EnumerateArray().ToArray();
        Materials = new string[materials.Length];
        MaterialTags = new MaterialTag[materials.Length];
        CoveredBy = new string[materials.Length][];

        for (int i = 0; i < materials.Length; i++)
        {
            var m = materials[i];
            string matName = m.GetProperty("name").GetString()!;
            Materials[i] = matName;

            string? extrasRole = null, extrasShader = null;
            string[] covered = Array.Empty<string>();
            if (m.TryGetProperty("extras", out var extras))
            {
                if (extras.TryGetProperty("role", out var rProp) && rProp.ValueKind == JsonValueKind.String)
                    extrasRole = rProp.GetString();
                if (extras.TryGetProperty("shader", out var sProp) && sProp.ValueKind == JsonValueKind.String)
                    extrasShader = sProp.GetString();
                if (extras.TryGetProperty("coveredBy", out var cover))
                    covered = cover.EnumerateArray().Select(n => n.GetString()!).ToArray();
            }

            MaterialTags[i] = materialCatalog.Resolve(matName, extrasRole, extrasShader);
            CoveredBy[i] = covered;
        }

        Adjustments = AdjustmentKeys.Where(Names.Contains).ToArray();
    }

    internal MaterialRole RoleOf(int materialIndex) =>
        (uint)materialIndex < (uint)MaterialTags.Length ? MaterialTags[materialIndex].Role : MaterialRole.Cloth;

    internal AnimeShaderKind ShaderOf(int materialIndex) =>
        (uint)materialIndex < (uint)MaterialTags.Length ? MaterialTags[materialIndex].Shader : AnimeShaderKind.Cloth;

    // Whether a garment has a shape key of that name.
    internal bool Has(string garment, string key) =>
        targets.TryGetValue(garment + "Surface", out var names) && names.Contains(key);

    internal static float Default(string name) =>
        name.StartsWith("Подъём низа над бедром", StringComparison.Ordinal) ? .52f : 0f;

    internal float Value(string name) => current.TryGetValue(name, out var value) ? value : Default(name);

    internal void Edit(string name, float value)
    {
        if (!Adjustments.Contains(name)) throw new ArgumentException("Форму «" + name + "» изменить нельзя.");
        current[name] = Math.Clamp(value, 0f, 1f);
    }

    internal static int MaterialIndex(string material)
    {
        int q = material.IndexOf('?');
        ReadOnlySpan<char> span = q >= 0 ? material.AsSpan(0, q) : material.AsSpan();
        int idx = span.LastIndexOf("#mat", StringComparison.Ordinal);
        if (idx < 0) return -1;
        return int.Parse(span.Slice(idx + 4));
    }
}
