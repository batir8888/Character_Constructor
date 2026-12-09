#nullable enable
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using ZEngine;
using ZEngine.UIElements;

internal sealed record CharacterSpec(
    string Id,
    string Label,
    string SceneObjectName,
    string AssetSubdir,
    string GltfFile,
    string BraNodeName,
    string BriefsNodeName,
    string UnderwearDye,
    string StockingDye,
    int[] UnderwearPresets,
    float3 BreastTip,
    float3 GluteTip,
    bool HasHairCloth,
    bool HasKagune,
    bool HasUnderwearSkinPress,
    bool HasBriefsClothFit,
    bool HasBrowsDye,
    bool HasNailsDye,
    float FaceDetailCenter,
    float OutfitDetailCenter,
    float ThighTopRadius,
    float ThighBottomRadius,
    string[] StaticGarmentIds,
    string UiPrefix);

// Unified character actor encapsulating one playable/editable figure on the studio stand:
// its scene hierarchy, cached renderers, wardrobe, hair, underwear, tearable stockings,
// shape keys, skin-press deformer, and its slice of the unified wardrobe UI.
internal sealed class CharacterActor
{
    internal static readonly string[] UnderwearOptions = { "Комплект", "Только трусы", "Без белья" };
    internal static readonly string[] StockingOptions = { "Без чулок", "Чулки" };
    internal static readonly string[] Palettes = { "Оригинал", "Терракота", "Графит" };

    internal static readonly CharacterSpec[] DefaultSpecs =
    {
        new(
            Id: "Main",
            Label: "Основной",
            SceneObjectName: "Character",
            AssetSubdir: "Character",
            GltfFile: "Character.gltf",
            BraNodeName: "Underwear_Bra",
            BriefsNodeName: "Underwear_Briefs",
            UnderwearDye: "underwearColor",
            StockingDye: "stockingColor",
            UnderwearPresets: DyePalette.UnderwearPresets,
            BreastTip: new float3(0f, .0519f, 0f),
            GluteTip: new float3(0f, .0513f, -.0009f),
            HasHairCloth: true,
            HasKagune: true,
            HasUnderwearSkinPress: true,
            HasBriefsClothFit: true,
            HasBrowsDye: true,
            HasNailsDye: true,
            FaceDetailCenter: .89f,
            OutfitDetailCenter: .67f,
            ThighTopRadius: .052f,
            ThighBottomRadius: .046f,
            StaticGarmentIds: Array.Empty<string>(),
            UiPrefix: ""),
        new(
            Id: "Anime",
            Label: "Аниме",
            SceneObjectName: "Anime",
            AssetSubdir: Path.Combine("Characters", "Anime"),
            GltfFile: "Anime.gltf",
            BraNodeName: "Bra",
            BriefsNodeName: "Briefs",
            UnderwearDye: "animeUnderwearColor",
            StockingDye: "animeStockingColor",
            UnderwearPresets: DyePalette.AnimeUnderwearPresets,
            BreastTip: new float3(0f, .0610f, 0f),
            GluteTip: new float3(0f, .0794f, 0f),
            HasHairCloth: false,
            HasKagune: false,
            HasUnderwearSkinPress: false,
            HasBriefsClothFit: false,
            HasBrowsDye: false,
            HasNailsDye: false,
            FaceDetailCenter: .928f,
            OutfitDetailCenter: .69f,
            ThighTopRadius: .062f,
            ThighBottomRadius: .054f,
            StaticGarmentIds: new[] { "Shorts" },
            UiPrefix: "anime_"),
    };

    internal readonly record struct BodyPart(
        SkinnedMeshRenderer Renderer,
        int MaterialIndex,
        MaterialRole Role,
        string[] CoveredBy);

    readonly record struct BriefsClothFitTarget(
        SkinnedMeshRenderer Renderer,
        int UnderTopIndex,
        int UnderSkirtIndex);

    internal readonly CharacterSpec Spec;
    internal readonly GameObject Root;
    internal readonly GameObject Rig;
    internal readonly Animator Animator;
    internal readonly CharacterShapes Shapes;
    internal readonly ShapeRenderer ShapeRenderer;
    internal readonly Stockings Stockings;
    internal readonly SkinPress SkinPress;

    // Cached scene references & renderer arrays (eliminates repeated GetComponentsInChildren in Refresh).
    internal readonly SkinnedMeshRenderer[] AllRenderers;
    internal readonly GameObject[] Garments;
    internal readonly SkinnedMeshRenderer[][] GarmentRenderers;
    internal readonly int[] TopItems;
    internal readonly int[] BottomItems;
    internal readonly string[] TopLabels;
    internal readonly string[] BottomLabels;
    internal readonly GameObject[] HairMeshes;
    internal readonly SkinnedMeshRenderer[] HairRenderers;
    internal readonly string[] HairLabels;
    internal readonly GameObject Bra;
    internal readonly GameObject Briefs;
    readonly SkinnedMeshRenderer[] braDyeRenderers;
    readonly SkinnedMeshRenderer[] briefsDyeRenderers;
    readonly BriefsClothFitTarget[] briefsClothFit;
    internal readonly BodyPart[] BodyParts;
    internal readonly Transform? HeadBone;
    internal readonly Transform? NeckBone;
    internal readonly float StandardHeight;

    // Mutable appearance state.
    internal float Height = 1f;
    internal int Top;
    internal int Bottom;
    internal int Underwear;
    internal int Hosiery;
    internal int Palette;
    internal int Hairstyle;

    // Unified wardrobe UI controls belonging to this actor.
    readonly List<VisualElement> wardrobeHosts = new();
    ChoiceGroup? topChoice, bottomChoice, underwearChoice, stockingChoice, paletteChoice;
    ChoiceGroup? hairChoice;
    GarmentSliders? garmentSliders;
    readonly HashSet<string> hairNodeNames;

    internal float Size => Height * StandardHeight;
    internal bool HasHairStyles => HairMeshes.Length > 0;
    internal bool BraShown => Underwear == 0 && Top == TopItems.Length;
    internal bool BriefsShown => Underwear < 2 &&
        (Bottom == BottomItems.Length || Shapes.Garments[BottomItems[Bottom]].showBriefs);

    const int BraPiece = 0, BriefsPiece = 1;

    CharacterActor(CharacterSpec spec, GameObject root)
    {
        Spec = spec;
        Root = root;
        StandardHeight = root.transform.localScale.y;
        Rig = root.transform.Find("Rig")!.gameObject;
        Animator = root.GetComponent<Animator>()!;
        Bra = Rig.transform.Find(spec.BraNodeName)!.gameObject;
        Briefs = Rig.transform.Find(spec.BriefsNodeName)!.gameObject;

        string folder = Path.Combine(Application.dataPath, spec.AssetSubdir);
        Shapes = new CharacterShapes(folder, spec.GltfFile);

        var wardrobe = Shapes.Garments;
        Garments = wardrobe.Select(g => Rig.transform.Find(g.id)!.gameObject).ToArray();
        GarmentRenderers = Garments.Select(g => g.GetComponentsInChildren<SkinnedMeshRenderer>(true)).ToArray();
        TopItems = Enumerable.Range(0, wardrobe.Length).Where(i => !wardrobe[i].Bottom).ToArray();
        BottomItems = Enumerable.Range(0, wardrobe.Length).Where(i => wardrobe[i].Bottom).ToArray();
        TopLabels = TopItems.Select(i => wardrobe[i].label).Append("Без верха").ToArray();
        BottomLabels = BottomItems.Select(i => wardrobe[i].label).Append("Без низа").ToArray();

        HairMeshes = new GameObject[Shapes.HairStyles.Count];
        HairRenderers = new SkinnedMeshRenderer[Shapes.HairStyles.Count];
        HairLabels = new string[Shapes.HairStyles.Count + 1];
        hairNodeNames = new HashSet<string>(StringComparer.Ordinal);
        for (int i = 0; i < Shapes.HairStyles.Count; i++)
        {
            var style = Shapes.HairStyles[i];
            HairMeshes[i] = Rig.transform.Find(style.Node)!.gameObject;
            HairRenderers[i] = HairMeshes[i].GetComponent<SkinnedMeshRenderer>()!;
            HairLabels[i] = style.Label;
            hairNodeNames.Add(style.Node);
        }
        HairLabels[^1] = "Без волос";

        var bodyRenderers = Rig.transform.Find("Body")!.gameObject.GetComponentsInChildren<SkinnedMeshRenderer>(true);
        BodyParts = bodyRenderers.Select(r =>
        {
            int idx = CharacterShapes.MaterialIndex(r.material);
            return new BodyPart(r, idx, Shapes.RoleOf(idx), idx >= 0 && idx < Shapes.CoveredBy.Length ? Shapes.CoveredBy[idx] : Array.Empty<string>());
        }).ToArray();

        var braAll = Bra.GetComponentsInChildren<SkinnedMeshRenderer>(true);
        var briefsAll = Briefs.GetComponentsInChildren<SkinnedMeshRenderer>(true);
        braDyeRenderers = braAll.Where(r => Shapes.RoleOf(CharacterShapes.MaterialIndex(r.material)) != MaterialRole.Hardware).ToArray();
        briefsDyeRenderers = briefsAll.Where(r => Shapes.RoleOf(CharacterShapes.MaterialIndex(r.material)) != MaterialRole.Hardware).ToArray();
        briefsClothFit = briefsAll.Select(r => new BriefsClothFitTarget(
            r, r.GetBlendShapeIndex("ClothFit.UnderTop"), r.GetBlendShapeIndex("ClothFit.UnderSkirt"))).ToArray();

        AllRenderers = root.GetComponentsInChildren<SkinnedMeshRenderer>(true);
        ShapeRenderer = new ShapeRenderer(AllRenderers, Shapes);
        ShapeRenderer.ApplyAll();

        Stockings = new Stockings(folder, Rig, Shapes);
        SkinPress.Cloth[] underwearPieces = spec.HasUnderwearSkinPress
            ? new[]
            {
                BuildSkinPressCloth(braAll, .7495f, .45f, 1f),
                BuildSkinPressCloth(briefsAll, .598f, 1f, .7f, parting: .024f),
            }
            : Array.Empty<SkinPress.Cloth>();
        SkinPress = new SkinPress(bodyRenderers, underwearPieces, Stockings.Squeeze);

        HeadBone = FindBone(Rig.transform, "Head");
        NeckBone = FindBone(Rig.transform, "Neck");
    }

    internal static CharacterActor? TryCreate(CharacterSpec spec)
    {
        var go = GameObject.Find(spec.SceneObjectName);
        return go != null ? new CharacterActor(spec, go) : null;
    }

    SkinPress.Cloth BuildSkinPressCloth(SkinnedMeshRenderer[] meshes, float border, float upper, float lower, float parting = 0f) => new()
    {
        Meshes = meshes,
        Band = r => Shapes.RoleOf(CharacterShapes.MaterialIndex(r.material)) == MaterialRole.UnderwearBand,
        Border = border,
        Upper = upper,
        Lower = lower,
        Parting = parting,
    };

    internal static Transform? FindBone(Transform from, string name)
    {
        if (from.name == name) return from;
        for (int i = 0; i < from.childCount; i++)
            if (FindBone(from.GetChild(i), name) is { } found)
                return found;
        return null;
    }

    internal AnimeShaderKind ShaderKindFor(SkinnedMeshRenderer renderer)
    {
        if (hairNodeNames.Contains(renderer.gameObject.name))
            return AnimeShaderKind.Hair;
        return Shapes.ShaderOf(CharacterShapes.MaterialIndex(renderer.material));
    }

    internal void RegisterDyes(DyePalette dyes)
    {
        foreach (var g in Shapes.Garments) dyes.Register(g.dye);
        dyes.Register(Spec.UnderwearDye);
        dyes.Register(Spec.StockingDye);
    }

    internal void BindWardrobeUi(
        VisualElement root,
        DyePalette dyes,
        Action<string?, string> onChanged,
        Action<string> onStatus,
        Action onStopPulling)
    {
        string suffix = Spec.Id == "Main" ? "" : $" ({Spec.Label})";

        VisualElement HostIn(string containerId, bool choicesRow)
        {
            var host = new VisualElement();
            host.AddToClassList(choicesRow ? "choices" : "block");
            root.Q<VisualElement>(containerId)!.Add(host);
            wardrobeHosts.Add(host);
            return host;
        }

        topChoice = ChoiceGroup.InParent(HostIn("topChoices", true), Spec.UiPrefix + "topChoices", TopLabels,
            i => { Top = i; onChanged(null, "Верх" + suffix); });
        bottomChoice = ChoiceGroup.InParent(HostIn("bottomChoices", true), Spec.UiPrefix + "bottomChoices", BottomLabels,
            i => { Bottom = i; onChanged(null, "Низ" + suffix); });
        underwearChoice = ChoiceGroup.InParent(HostIn("underwearChoices", true), Spec.UiPrefix + "underwearChoices", UnderwearOptions, i =>
        {
            Underwear = i;
            onStatus(i < 2 && !BraShown && !BriefsShown ? "Бельё видно без верха и низа" : "");
            onChanged(null, "Бельё" + suffix);
        });
        stockingChoice = ChoiceGroup.InParent(HostIn("stockingChoices", true), Spec.UiPrefix + "stockingChoices", StockingOptions, i =>
        {
            onStopPulling();
            Hosiery = i;
            onChanged(null, "Чулки" + suffix);
        });
        paletteChoice = ChoiceGroup.InParent(HostIn("paletteChoices", true), Spec.UiPrefix + "paletteChoices", Palettes,
            i => { Palette = i; onChanged(null, "Палитра" + suffix); });

        var topColorsHost = HostIn("topColors", false);
        var bottomColorsHost = HostIn("bottomColors", false);
        foreach (var g in Shapes.Garments)
        {
            var host = g.Bottom ? bottomColorsHost : topColorsHost;
            dyes.AddRow(host, g.dye, g.plainColor ? "Цвет" : "Оттенок",
                g.plainColor ? DyePalette.PlainGarmentPresets : DyePalette.GarmentPresets);
        }
        dyes.AddRow(HostIn("underwearColors", false), Spec.UnderwearDye, "Цвет", Spec.UnderwearPresets);
        dyes.AddRow(HostIn("stockingColors", false), Spec.StockingDye, "Цвет", DyePalette.StockingPresets);

        garmentSliders = new GarmentSliders(
            root.Q<VisualElement>("adjustBlock")!,
            root.Q<VisualElement>("adjustList")!,
            Shapes,
            (name, value) =>
            {
                Shapes.Edit(name, value);
                ShapeRenderer.Apply(name);
                onChanged(Spec.UiPrefix + "garment:" + name, "Посадка" + suffix);
            },
            Spec.UiPrefix);
        garmentSliders.Sync();

        if (HasHairStyles)
        {
            hairChoice = new ChoiceGroup(root, "hairChoices", HairLabels,
                i => { Hairstyle = i; onChanged(null, "Причёска"); });
        }
    }

    internal void SetWardrobeUiVisible(bool visible)
    {
        var disp = visible ? DisplayStyle.Flex : DisplayStyle.None;
        foreach (var host in wardrobeHosts) host.style.display = disp;
        garmentSliders?.SetHostVisible(visible);
    }

    internal string[] Outfit()
    {
        var items = new List<string>(2);
        if (Bottom < BottomItems.Length) items.Add(Garments[BottomItems[Bottom]].name);
        if (Top < TopItems.Length) items.Add(Garments[TopItems[Top]].name);
        return items.ToArray();
    }

    internal string BuildOutfitSummary()
    {
        var parts = new List<string>(2);
        if (Top < TopItems.Length) parts.Add(Shapes.Garments[TopItems[Top]].label);
        if (Bottom < BottomItems.Length) parts.Add(Shapes.Garments[BottomItems[Bottom]].label);
        return parts.Count > 0 ? string.Join(" + ", parts) : "Без одежды";
    }

    internal string ChosenTopId() => Top < TopItems.Length ? Shapes.Garments[TopItems[Top]].id : "";
    internal string ChosenBottomId() => Bottom < BottomItems.Length ? Shapes.Garments[BottomItems[Bottom]].id : "";
    internal string ChosenHairId() => Hairstyle < HairMeshes.Length ? HairMeshes[Hairstyle].name : "";

    internal int TopPosition(string id) => FindGarmentPosition(TopItems, id);
    internal int BottomPosition(string id) => FindGarmentPosition(BottomItems, id);

    int FindGarmentPosition(int[] items, string id)
    {
        if (string.IsNullOrEmpty(id)) return items.Length;
        int found = Array.FindIndex(items, i => Shapes.Garments[i].id == id);
        return found < 0 ? items.Length : found;
    }

    internal void SetHairById(string id)
    {
        if (!HasHairStyles) { Hairstyle = 0; return; }
        int idx = string.IsNullOrEmpty(id) ? -1 : Array.FindIndex(HairMeshes, o => o.name == id);
        Hairstyle = idx < 0 ? HairMeshes.Length : idx;
    }

    internal void ApplyAppearance(DyePalette dyes, Color skinTint, bool isActive)
    {
        var wardrobe = Shapes.Garments;
        for (int i = 0; i < Garments.Length; i++)
        {
            bool active = wardrobe[i].Bottom
                ? Array.IndexOf(BottomItems, i) == Bottom
                : Array.IndexOf(TopItems, i) == Top;
            Garments[i].SetActive(active);
        }

        var tint = Palette switch
        {
            1 => new Color(1.25f, .65f, .46f, 1f),
            2 => new Color(.39f, .43f, .48f, 1f),
            _ => Color.white,
        };

        for (int i = 0; i < Garments.Length; i++)
        {
            var g = wardrobe[i];
            var col = g.plainColor ? dyes.Get(g.dye) : tint * dyes.Get(g.dye);
            foreach (var r in GarmentRenderers[i]) r.color = col;
            if (isActive) dyes.SetRowVisible(g.dye, Garments[i].activeSelf);
        }

        if (HasHairStyles)
        {
            var hairCol = dyes.Get("hairColor");
            for (int i = 0; i < HairMeshes.Length; i++)
            {
                HairMeshes[i].SetActive(i == Hairstyle);
                HairRenderers[i].color = hairCol;
            }
            hairChoice?.Show(Hairstyle);
        }

        Bra.SetActive(BraShown);
        Briefs.SetActive(BriefsShown);
        var uwCol = tint * dyes.Get(Spec.UnderwearDye);
        foreach (var r in braDyeRenderers) r.color = uwCol;
        foreach (var r in briefsDyeRenderers) r.color = uwCol;

        if (Spec.HasBriefsClothFit)
            ApplyBriefsClothFit();
        if (Spec.HasUnderwearSkinPress)
            ApplyUnderwearSkinPress();

        Stockings.Show(Hosiery == 1, dyes.Get(Spec.StockingDye));

        // Hide skin sub-meshes covered by currently worn garments.
        var worn = Outfit();
        Stockings.SetWorn(worn);
        var eyeCol = dyes.Get("eyes");
        var browCol = dyes.Get("brows");
        var nailCol = dyes.Get("nails");
        foreach (var part in BodyParts)
        {
            bool covered = false;
            foreach (string item in part.CoveredBy)
                if (Array.IndexOf(worn, item) >= 0) { covered = true; break; }
            part.Renderer.enabled = !covered;

            part.Renderer.color = part.Role switch
            {
                MaterialRole.Skin => skinTint,
                MaterialRole.Eyes => eyeCol,
                MaterialRole.Brows => browCol,
                MaterialRole.Nails => nailCol,
                _ => Color.white,
            };
        }

        // Sync UI controls for this actor.
        topChoice?.Show(Top);
        bottomChoice?.Show(Bottom);
        underwearChoice?.Show(Underwear);
        stockingChoice?.Show(Hosiery);
        paletteChoice?.Show(Palette);

        if (isActive)
        {
            dyes.SetRowVisible(Spec.UnderwearDye, Underwear < 2);
            dyes.SetRowVisible(Spec.StockingDye, Hosiery == 1);
            garmentSliders?.Show(worn);
        }
    }

    void ApplyBriefsClothFit()
    {
        bool underSkirt = Bottom < BottomItems.Length && Shapes.Garments[BottomItems[Bottom]].showBriefs;
        float underTopW = Top < TopItems.Length || underSkirt ? 1f : 0f;
        float underSkirtW = underSkirt ? 1f : 0f;
        foreach (var target in briefsClothFit)
        {
            if (target.UnderTopIndex >= 0) target.Renderer.SetBlendShapeWeight(target.UnderTopIndex, underTopW);
            if (target.UnderSkirtIndex >= 0) target.Renderer.SetBlendShapeWeight(target.UnderSkirtIndex, underSkirtW);
        }
    }

    void ApplyUnderwearSkinPress()
    {
        bool skirt = Bottom < BottomItems.Length && Shapes.Garments[BottomItems[Bottom]].showBriefs;
        SkinPress.Wear(BraPiece, BraShown);
        SkinPress.Wear(BriefsPiece, BriefsShown, Top < TopItems.Length || skirt ? 0f : 1f, skirt ? 0f : 1f);
    }

    internal void SyncGarmentSliders() => garmentSliders?.Sync();

    internal void ApplyShapesFrom(Dictionary<string, float> saved)
    {
        foreach (string name in Shapes.Adjustments)
        {
            float val = saved.TryGetValue(name, out float s) && float.IsFinite(s)
                ? s
                : CharacterShapes.Default(name);
            Shapes.Edit(name, val);
        }
        ShapeRenderer.ApplyAll();
    }

    internal void ExportShapesTo(Dictionary<string, float> dst)
    {
        dst.Clear();
        foreach (string name in Shapes.Adjustments)
            dst[name] = Shapes.Value(name);
    }

    internal void TickStockingsAndPress(float unscaledDt)
    {
        SkinPress.Tick();
        Stockings.Tick(unscaledDt);
    }

    // Checks every currently visible dyed surface on this actor so companion chroma-key switches to magenta
    // whenever any worn garment, hair, underwear, or stocking is saturated green (fixes Anime transferred garments).
    internal bool HasVibrantGreen(DyePalette dyes)
    {
        static bool IsVibrantGreen(Color c) => c.g - MathF.Max(c.r, c.b) > 0.34f && c.g > 0.45f;

        if (HasHairStyles && Hairstyle < HairMeshes.Length && IsVibrantGreen(dyes.Get("hairColor"))) return true;
        if (Top < TopItems.Length && IsVibrantGreen(dyes.Get(Shapes.Garments[TopItems[Top]].dye))) return true;
        if (Bottom < BottomItems.Length && IsVibrantGreen(dyes.Get(Shapes.Garments[BottomItems[Bottom]].dye))) return true;
        if ((BraShown || BriefsShown) && IsVibrantGreen(dyes.Get(Spec.UnderwearDye))) return true;
        if (Hosiery == 1 && IsVibrantGreen(dyes.Get(Spec.StockingDye))) return true;
        return false;
    }
}
