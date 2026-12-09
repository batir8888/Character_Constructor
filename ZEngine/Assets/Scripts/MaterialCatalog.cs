#nullable enable
using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;

internal enum MaterialRole
{
    Cloth,
    Skin,
    Eyes,
    Brows,
    Nails,
    UnderwearBand,
    Hardware,
    Hair,
}

internal enum AnimeShaderKind
{
    Cloth,
    Skin,
    Eye,
    Flat,
    Sheer,
    Hair,
}

internal readonly record struct MaterialTag(MaterialRole Role, AnimeShaderKind Shader);

// Data-driven material classification loaded from per-character Materials.json and/or glTF material extras.
// Eliminates hardcoded localized material names across C# appearance, skin-press, and cel-shading systems.
internal sealed class MaterialCatalog
{
    sealed class FileSchema
    {
        public Dictionary<string, EntrySchema>? materials { get; set; }
    }

    sealed class EntrySchema
    {
        public string? role { get; set; }
        public string? shader { get; set; }
    }

    readonly Dictionary<string, MaterialTag> byBaseName;

    internal int Count => byBaseName.Count;

    MaterialCatalog(Dictionary<string, MaterialTag> map) => byBaseName = map;

    internal static MaterialCatalog Empty { get; } = new(new Dictionary<string, MaterialTag>(StringComparer.Ordinal));

    internal static MaterialCatalog Load(string folder)
    {
        string path = Path.Combine(folder, "Materials.json");
        if (!File.Exists(path)) return Empty;
        return ParseJson(File.ReadAllText(path));
    }

    internal static MaterialCatalog ParseJson(string json)
    {
        var file = JsonSerializer.Deserialize<FileSchema>(json);
        var map = new Dictionary<string, MaterialTag>(StringComparer.Ordinal);
        if (file?.materials == null) return new MaterialCatalog(map);

        foreach (var (name, entry) in file.materials)
        {
            if (string.IsNullOrWhiteSpace(name) || entry == null) continue;
            var role = ParseRole(entry.role, MaterialRole.Cloth);
            var shader = ParseShader(entry.shader, DefaultShaderFor(role));
            map[name] = new MaterialTag(role, shader);
        }
        return new MaterialCatalog(map);
    }

    internal MaterialTag Resolve(string materialName, string? extrasRole = null, string? extrasShader = null)
    {
        string baseName = BaseName(materialName);
        var tag = byBaseName.TryGetValue(baseName, out var found)
            ? found
            : new MaterialTag(MaterialRole.Cloth, AnimeShaderKind.Cloth);

        var role = !string.IsNullOrWhiteSpace(extrasRole)
            ? ParseRole(extrasRole, tag.Role)
            : tag.Role;
        var shader = !string.IsNullOrWhiteSpace(extrasShader)
            ? ParseShader(extrasShader, tag.Shader)
            : (!string.IsNullOrWhiteSpace(extrasRole) && !byBaseName.ContainsKey(baseName)
                ? DefaultShaderFor(role)
                : tag.Shader);
        return new MaterialTag(role, shader);
    }

    internal static string BaseName(string materialName)
    {
        int hash = materialName.IndexOf('#');
        return hash >= 0 ? materialName.Substring(0, hash) : materialName;
    }

    internal static string ShaderFileName(AnimeShaderKind kind) => $"Assets/Shaders/Anime{kind}.shader";

    static MaterialRole ParseRole(string? text, MaterialRole fallback) =>
        !string.IsNullOrWhiteSpace(text) && Enum.TryParse<MaterialRole>(text.Trim(), ignoreCase: true, out var role)
            ? role
            : fallback;

    static AnimeShaderKind ParseShader(string? text, AnimeShaderKind fallback) =>
        !string.IsNullOrWhiteSpace(text) && Enum.TryParse<AnimeShaderKind>(text.Trim(), ignoreCase: true, out var kind)
            ? kind
            : fallback;

    static AnimeShaderKind DefaultShaderFor(MaterialRole role) => role switch
    {
        MaterialRole.Skin or MaterialRole.Nails => AnimeShaderKind.Skin,
        MaterialRole.Eyes => AnimeShaderKind.Eye,
        MaterialRole.Brows => AnimeShaderKind.Flat,
        MaterialRole.Hair => AnimeShaderKind.Hair,
        _ => AnimeShaderKind.Cloth,
    };
}
