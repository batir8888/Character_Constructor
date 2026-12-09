#nullable enable
using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;

// Complete serializable snapshot of every user-editable character setting in the studio.
// Used identically by the 20-slot persistence system and the Undo/Redo history stack.
internal sealed class StudioSnapshot
{
    public int Version { get; set; } = 1;
    public string Summary { get; set; } = "";
    public string SavedUtc { get; set; } = "";

    // Figure & shading
    public int Figure { get; set; }
    public int Shading { get; set; }

    // Main character look & physics
    public float Height { get; set; } = 1f;
    public float SoftBreast { get; set; } = 0.64f;
    public float SoftGlute { get; set; } = 0.57f;
    public int Tone { get; set; }
    public string HairId { get; set; } = "";
    public int KaguneChoice { get; set; }
    public int KaguneMove { get; set; }

    // Main character wardrobe
    public string TopId { get; set; } = "";
    public string BottomId { get; set; } = "";
    public int Underwear { get; set; }
    public int Hosiery { get; set; }
    public int Palette { get; set; }
    public Dictionary<string, float> Shapes { get; set; } = new(StringComparer.Ordinal);
    public string StockingsTears { get; set; } = "";

    // Second (Anime) character
    public float SecondHeight { get; set; } = 1f;
    public int SecondTop { get; set; }
    public int SecondBottom { get; set; }
    public string SecondTopId { get; set; } = "";
    public string SecondBottomId { get; set; } = "";
    public int SecondUnderwear { get; set; }
    public int SecondHosiery { get; set; }
    public int SecondPalette { get; set; }
    public string SecondStockingsTears { get; set; } = "";
    public Dictionary<string, float> SecondShapes { get; set; } = new(StringComparer.Ordinal);

    // Colors (dye name -> 24-bit RGB)
    public Dictionary<string, int> Dyes { get; set; } = new(StringComparer.Ordinal);

    // Facial emotions (ARKit 52 non-zero weights)
    public int FacePreset { get; set; }
    public Dictionary<string, float> FaceWeights { get; set; } = new(StringComparer.Ordinal);

    // Custom pose (bone name -> [x, y, z] degrees)
    public bool CustomPoseEnabled { get; set; }
    public int PosePreset { get; set; }
    public float PoseRootY { get; set; }
    public Dictionary<string, float[]> PoseAngles { get; set; } = new(StringComparer.Ordinal);

    // Playback / framing metadata (preserved in save slots; excluded from Signature so camera moves don't mark dirty)
    public string MotionClip { get; set; } = "Idle";
    public int View { get; set; }
    public float Angle { get; set; } = -14f;

    static readonly JsonSerializerOptions JsonOptions = new()
    {
        WriteIndented = true,
        DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull,
    };

    internal StudioSnapshot Clone()
    {
        var copy = new StudioSnapshot
        {
            Version = Version,
            Summary = Summary,
            SavedUtc = SavedUtc,
            Figure = Figure,
            Shading = Shading,
            Height = Height,
            SoftBreast = SoftBreast,
            SoftGlute = SoftGlute,
            Tone = Tone,
            HairId = HairId,
            KaguneChoice = KaguneChoice,
            KaguneMove = KaguneMove,
            TopId = TopId,
            BottomId = BottomId,
            Underwear = Underwear,
            Hosiery = Hosiery,
            Palette = Palette,
            Shapes = new Dictionary<string, float>(Shapes, StringComparer.Ordinal),
            StockingsTears = StockingsTears,
            SecondHeight = SecondHeight,
            SecondTop = SecondTop,
            SecondBottom = SecondBottom,
            SecondTopId = SecondTopId,
            SecondBottomId = SecondBottomId,
            SecondUnderwear = SecondUnderwear,
            SecondHosiery = SecondHosiery,
            SecondPalette = SecondPalette,
            SecondStockingsTears = SecondStockingsTears,
            SecondShapes = new Dictionary<string, float>(SecondShapes, StringComparer.Ordinal),
            Dyes = new Dictionary<string, int>(Dyes, StringComparer.Ordinal),
            FacePreset = FacePreset,
            FaceWeights = new Dictionary<string, float>(FaceWeights, StringComparer.Ordinal),
            CustomPoseEnabled = CustomPoseEnabled,
            PosePreset = PosePreset,
            PoseRootY = PoseRootY,
            PoseAngles = new Dictionary<string, float[]>(StringComparer.Ordinal),
            MotionClip = MotionClip,
            View = View,
            Angle = Angle,
        };
        foreach (var kv in PoseAngles)
        {
            var src = kv.Value;
            copy.PoseAngles[kv.Key] = src != null && src.Length >= 3
                ? new[] { src[0], src[1], src[2] }
                : new[] { 0f, 0f, 0f };
        }
        return copy;
    }

    // Canonical content signature of every editable setting (ignores Summary, SavedUtc, camera View/Angle).
    internal string Signature()
    {
        var sb = new StringBuilder(512);
        sb.Append(Figure).Append('|').Append(Shading).Append('|')
          .Append(Q(Height)).Append('|').Append(Q(SoftBreast)).Append('|').Append(Q(SoftGlute)).Append('|')
          .Append(Tone).Append('|').Append(HairId).Append('|')
          .Append(KaguneChoice).Append('|').Append(KaguneMove).Append('|')
          .Append(TopId).Append('|').Append(BottomId).Append('|')
          .Append(Underwear).Append('|').Append(Hosiery).Append('|').Append(Palette).Append('|')
          .Append(SecondTop).Append('|').Append(SecondBottom).Append('|')
          .Append(SecondTopId).Append('|').Append(SecondBottomId).Append('|')
          .Append(SecondUnderwear).Append('|').Append(SecondHosiery).Append('|').Append(SecondPalette).Append('|')
          .Append(Q(SecondHeight)).Append('|')
          .Append(StockingsTears).Append('|').Append(SecondStockingsTears).Append('|')
          .Append(FacePreset).Append('|')
          .Append(CustomPoseEnabled ? 1 : 0).Append('|').Append(PosePreset).Append('|').Append(Q(PoseRootY));

        sb.Append("#S:");
        foreach (var kv in Shapes.OrderBy(k => k.Key, StringComparer.Ordinal))
            sb.Append(kv.Key).Append('=').Append(Q(kv.Value)).Append(';');
        sb.Append("#S2:");
        foreach (var kv in SecondShapes.OrderBy(k => k.Key, StringComparer.Ordinal))
            sb.Append(kv.Key).Append('=').Append(Q(kv.Value)).Append(';');

        sb.Append("#D:");
        foreach (var kv in Dyes.OrderBy(k => k.Key, StringComparer.Ordinal))
            sb.Append(kv.Key).Append('=').Append(kv.Value).Append(';');

        sb.Append("#F:");
        foreach (var kv in FaceWeights.OrderBy(k => k.Key, StringComparer.Ordinal))
        {
            int q = Q(kv.Value);
            if (q != 0) sb.Append(kv.Key).Append('=').Append(q).Append(';');
        }

        sb.Append("#P:");
        foreach (var kv in PoseAngles.OrderBy(k => k.Key, StringComparer.Ordinal))
        {
            var a = kv.Value;
            if (a == null || a.Length < 3) continue;
            int x = Q10(a[0]), y = Q10(a[1]), z = Q10(a[2]);
            if (x != 0 || y != 0 || z != 0)
                sb.Append(kv.Key).Append('=').Append(x).Append(',').Append(y).Append(',').Append(z).Append(';');
        }

        return sb.ToString();
    }

    static int Q(float v) => float.IsFinite(v) ? (int)MathF.Round(v * 1000f) : 0;
    static int Q10(float v) => float.IsFinite(v) ? (int)MathF.Round(v * 10f) : 0;

    internal string ToJson() => JsonSerializer.Serialize(this, JsonOptions);

    internal static StudioSnapshot? FromJson(string json)
    {
        if (string.IsNullOrWhiteSpace(json)) return null;
        try
        {
            var snap = JsonSerializer.Deserialize<StudioSnapshot>(json);
            if (snap == null) return null;
            snap.Summary ??= "";
            snap.SavedUtc ??= "";
            snap.HairId ??= "";
            snap.TopId ??= "";
            snap.BottomId ??= "";
            snap.SecondTopId ??= "";
            snap.SecondBottomId ??= "";
            snap.StockingsTears ??= "";
            snap.SecondStockingsTears ??= "";
            snap.MotionClip ??= "Idle";
            snap.Shapes ??= new Dictionary<string, float>(StringComparer.Ordinal);
            snap.SecondShapes ??= new Dictionary<string, float>(StringComparer.Ordinal);
            snap.Dyes ??= new Dictionary<string, int>(StringComparer.Ordinal);
            snap.FaceWeights ??= new Dictionary<string, float>(StringComparer.Ordinal);
            snap.PoseAngles ??= new Dictionary<string, float[]>(StringComparer.Ordinal);
            return snap;
        }
        catch (JsonException)
        {
            return null;
        }
    }

    internal string FormatLocalTime()
    {
        if (string.IsNullOrEmpty(SavedUtc)) return "";
        if (DateTime.TryParse(SavedUtc, CultureInfo.InvariantCulture,
                DateTimeStyles.AdjustToUniversal | DateTimeStyles.AssumeUniversal, out var utc))
            return utc.ToLocalTime().ToString("dd.MM HH:mm", CultureInfo.InvariantCulture);
        return "";
    }
}
