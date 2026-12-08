#nullable enable
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;
using ZEngine;

// The constructor reads shape names from the same glTF that supplies the rig and the garments.
internal sealed class CharacterShapes
{
    internal readonly string[] Names;
    internal readonly List<(string Node, string Label)> HairStyles = new();
    internal readonly Garment[] Garments;
    internal readonly Dictionary<string,FoldDriverData[]> FoldDrivers = new();
    internal readonly ClothBoneData[] ClothBones;
    // Names of the shape keys of every mesh of the model.
    readonly Dictionary<string,string[]> targets = new(StringComparer.Ordinal);
    internal readonly bool[] IsSkinMaterial;
    // Garments that cover the skin drawn with a material: it is not drawn while one of them is worn.
    internal readonly string[][] CoveredBy;
    internal readonly string[] Materials;
    // The keys the user can set: they change the clothes only. The body is always shown as it was modelled.
    internal readonly string[] Adjustments;
    static readonly string[] AdjustmentKeys = { "Подъём низа над бедром.L", "Подъём низа над бедром.R" };
    readonly Dictionary<string,float> current = new(StringComparer.Ordinal);

    internal CharacterShapes(string folder)
    {
        using var gltf = JsonDocument.Parse(File.ReadAllText(Path.Combine(folder,"Character.gltf")));
        var doc = gltf.RootElement;
        Garments = Wardrobe.Load(folder);
        foreach (var node in doc.GetProperty("nodes").EnumerateArray())
            if (node.TryGetProperty("extras", out var metadata) && metadata.TryGetProperty("hairStyle", out var label))
                HairStyles.Add((node.GetProperty("name").GetString()!, label.GetString()!));
        ClothBones = doc.GetProperty("extras").GetProperty("clothBones").Deserialize<ClothBoneData[]>()!;
        foreach (var mesh in doc.GetProperty("meshes").EnumerateArray())
        {
            if (!mesh.TryGetProperty("extras", out var extras)) continue;
            string name = mesh.GetProperty("name").GetString()!;
            if (extras.TryGetProperty("foldDrivers", out var folds))
                FoldDrivers.Add(name,folds.Deserialize<FoldDriverData[]>()!);
            if (extras.TryGetProperty("targetNames", out var keys))
                targets.Add(name, keys.EnumerateArray().Select(n => n.GetString()!).ToArray());
        }
        Names = targets["BodySurface"].Concat(targets.Values.SelectMany(n => n)).Distinct()
            .Where(n => !n.StartsWith("Колено 140°",StringComparison.Ordinal) && !n.StartsWith("Fold.",StringComparison.Ordinal) && !n.StartsWith("ClothFit.",StringComparison.Ordinal) && !FaceCatalog.IsArkit(n)).ToArray();
        var materials = doc.GetProperty("materials").EnumerateArray().ToArray();
        Materials = materials.Select(m => m.GetProperty("name").GetString()!).ToArray();
        // "name#N" is the part of a skin material that lies under one set of garments.
        IsSkinMaterial = materials.Select(m => m.GetProperty("name").GetString()!.Split('#')[0] is "Porcelain skin").ToArray();
        CoveredBy = materials.Select(m =>
            m.TryGetProperty("extras",out var extras) && extras.TryGetProperty("coveredBy",out var cover)
                ? cover.EnumerateArray().Select(n => n.GetString()!).ToArray() : Array.Empty<string>()).ToArray();
        Adjustments = AdjustmentKeys.Where(Names.Contains).ToArray();
    }

    // Whether a garment has a shape key of that name.
    internal bool Has(string garment,string key) =>
        targets.TryGetValue(garment+"Surface",out var names) && names.Contains(key);

    internal static float Default(string name) => name=="Свобода посадки" ? .3f :
        name.StartsWith("Подъём низа над бедром",StringComparison.Ordinal) ? .52f : 0;
    internal float Value(string name) => current.TryGetValue(name,out var value) ? value : Default(name);

    internal void Edit(string name,float value)
    {
        if(!Adjustments.Contains(name)) throw new ArgumentException("Форму «"+name+"» изменить нельзя.");
        current[name]=Math.Clamp(value,0,1);
    }

    internal string Save()
    {
        var doc=new JsonObject();
        foreach(var entry in current) doc[entry.Key]=entry.Value;
        return doc.ToJsonString();
    }

    // Takes the adjustments from a saved look; whatever is missing or unreadable keeps its default. Looks saved
    // while the body could be shaped hold the values of its shapes too, and those are left out.
    internal void Restore(string encoded)
    {
        current.Clear();
        JsonObject? saved;
        try { saved=encoded.Length==0 ? null : JsonNode.Parse(encoded) as JsonObject; }
        catch(JsonException){return;}
        if(saved==null) return;
        foreach(string name in Adjustments)
            if(saved[name] is JsonValue number && number.TryGetValue<float>(out var value) && float.IsFinite(value))
                current[name]=Math.Clamp(value,0,1);
    }
}
