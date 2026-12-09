#nullable enable
using System;
using System.Collections.Generic;
using System.Linq;
using ZEngine;
using ZEngine.UIElements;

// Central colour registry for all character, garment, hair, underwear, stocking, and kagune dyes.
// Replaces parallel dyeNames[]/dyes[]/swatches[]/colorRows[] arrays and linear Array.IndexOf lookups
// with O(1) dictionary lookups.
internal sealed class DyePalette
{
    sealed class Entry
    {
        internal readonly string Key;
        internal readonly int DefaultRgb;
        internal Color Value;
        internal ColorField? Field;
        internal VisualElement? Row;
        internal (Button Button, int Rgb)[] Buttons = Array.Empty<(Button, int)>();

        internal Entry(string key, int defaultRgb)
        {
            Key = key;
            DefaultRgb = defaultRgb;
            Value = FromRgb(defaultRgb);
        }
    }

    internal static readonly int[] GarmentPresets = { 0xFFC49C, 0xA8C4FF, 0xFFA8BC, 0x8C8C8C };
    internal static readonly int[] PlainGarmentPresets = { 0xEFE9E2, 0x9A3B3F, 0x3D6B57, 0x6A4C86 };
    internal static readonly int[] SkinPresets = { 0xFFE6D6, 0xF2CBB0, 0xD9A98C };
    internal static readonly int[] HairPresets = { 0x1E1814, 0xD9B56A, 0x9A3B22, 0x9C9691, 0x45589A };
    internal static readonly int[] KagunePresets = { 0x8E0A1C, 0xA8146A, 0xFF3318, 0x3D46D8 };
    internal static readonly int[] UnderwearPresets = { 0xEFE9E2, 0x242428, 0x34466E, 0x7C9A86 };
    internal static readonly int[] AnimeUnderwearPresets = { 0x242428, 0x9A3B3F, 0x34466E, 0x7C9A86 };
    internal static readonly int[] StockingPresets = { 0x4A4046, 0xB98267, 0xF3EEEA, 0x8F1D30, 0x27335E };
    internal static readonly int[] EyePresets = { 0x7FB2FF, 0x8FD39A, 0xD6A56A, 0x8C8C8C };
    internal static readonly int[] NailPresets = { 0xFF8C96, 0xC0405C, 0x7A6AA8, 0x505058 };

    readonly List<Entry> entries = new();
    readonly Dictionary<string, Entry> byKey = new(StringComparer.Ordinal);
    readonly Action<string?, string> onChanged;

    internal DyePalette(Action<string?, string> onChanged)
    {
        this.onChanged = onChanged;
    }

    internal static Color FromRgb(int rgb) => new Color32((byte)(rgb >> 16), (byte)(rgb >> 8), (byte)rgb, 255);
    internal static int ToRgb(Color color) { Color32 c = color; return (c.r << 16) | (c.g << 8) | c.b; }

    internal static int DefaultRgb(string key) => key switch
    {
        "hairColor" => 0x693C28,
        "kaguneColor" => 0xD81628,
        "underwearColor" => 0xA85666,
        "stockingColor" or "animeStockingColor" => 0x1E191D,
        "animeTopColor" => 0x2C4670,
        "animeShortsColor" => 0x2A2C34,
        _ => 0xFFFFFF,
    };

    internal void Register(string key, int? defaultRgbOverride = null)
    {
        if (byKey.ContainsKey(key)) return;
        var entry = new Entry(key, defaultRgbOverride ?? DefaultRgb(key));
        entries.Add(entry);
        byKey[key] = entry;
    }

    internal Color Get(string key) => byKey.TryGetValue(key, out var e) ? e.Value : Color.white;

    internal VisualElement AddRow(VisualElement container, string key, string caption, int[] presets)
    {
        Register(key);
        var entry = byKey[key];

        var row = new VisualElement();
        row.AddToClassList("colorRow");
        var label = new Label(caption);
        label.AddToClassList("caption");
        row.Add(label);

        var field = new ColorField { name = "color_" + key, label = "Свой" };
        field.AddToClassList("custom");

        void Pick(int rgb)
        {
            entry.Value = FromRgb(rgb);
            field.SetValueWithoutNotify(entry.Value);
            onChanged(null, "Цвет");
        }

        entry.Buttons = presets.Prepend(entry.DefaultRgb).Select((rgb, i) =>
        {
            var button = new Button { name = "dye_" + key + i, text = i == 0 ? "Исх." : "" };
            button.AddToClassList(i == 0 ? "original" : "dye");
            if (i > 0) button.style.backgroundColor = FromRgb(rgb);
            button.clicked += () => Pick(rgb);
            row.Add(button);
            return (button, rgb);
        }).ToArray();

        field.SetValueWithoutNotify(entry.Value);
        field.RegisterValueChangedCallback<Color>(e =>
        {
            entry.Value = new Color(e.newValue.r, e.newValue.g, e.newValue.b, 1f);
            onChanged("color:" + key, "Цвет");
        });
        row.Add(field);
        container.Add(row);

        entry.Field = field;
        entry.Row = row;
        return row;
    }

    internal void SetRowVisible(string key, bool visible)
    {
        if (byKey.TryGetValue(key, out var e) && e.Row != null)
            e.Row.style.display = visible ? DisplayStyle.Flex : DisplayStyle.None;
    }

    internal void SyncSelectionHighlight()
    {
        foreach (var e in entries)
        {
            int cur = ToRgb(e.Value);
            foreach (var (button, rgb) in e.Buttons)
                button.EnableInClassList("selected", cur == rgb);
        }
    }

    internal void ExportTo(Dictionary<string, int> dst)
    {
        dst.Clear();
        foreach (var e in entries)
            dst[e.Key] = ToRgb(e.Value);
    }

    internal void ImportFrom(Dictionary<string, int> src)
    {
        foreach (var e in entries)
        {
            int rgb = src.TryGetValue(e.Key, out int saved) ? saved : e.DefaultRgb;
            e.Value = FromRgb(rgb);
            e.Field?.SetValueWithoutNotify(e.Value);
        }
    }
}
