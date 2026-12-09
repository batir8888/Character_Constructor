#nullable enable
using System;
using System.IO;
using System.Linq;
using System.Text.Json;

// One garment of the wardrobe loaded from Wardrobe.json alongside the character glTF.
internal sealed class Garment
{
    public string id { get; set; } = "";
    public string label { get; set; } = "";
    public string slot { get; set; } = "";
    public int order { get; set; }
    public string dye { get; set; } = "";
    public bool showBriefs { get; set; }
    // Plain-textured garments take their dye colour directly without multiplying by the wardrobe palette tint.
    public bool plainColor { get; set; }
    internal bool Bottom => slot == "bottom";
}

internal static class Wardrobe
{
    sealed class File_
    {
        public Garment[] garments { get; set; } = Array.Empty<Garment>();
    }

    // In the order of the switches: tops, then bottoms.
    internal static Garment[] Load(string folder)
    {
        var read = JsonSerializer.Deserialize<File_>(File.ReadAllText(Path.Combine(folder, "Wardrobe.json")));
        var garments = read?.garments ?? Array.Empty<Garment>();
        foreach (var garment in garments)
            if (garment.id.Length == 0 || garment.slot is not ("top" or "bottom"))
                throw new InvalidDataException("Некорректное описание одежды: " + garment.id);
        return garments.OrderBy(g => g.Bottom).ThenBy(g => g.order).ToArray();
    }
}
