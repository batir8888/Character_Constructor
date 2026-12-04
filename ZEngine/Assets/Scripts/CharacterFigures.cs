#nullable enable
using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using ZEngine;
using ZEngine.UIElements;

// The second character of the workshop. It brings its own rig, clips, underwear and two garments and has soft
// tissue springs of its own, without hair, stockings or garment cloth simulation: while it is on the stand the
// controls of those are hidden and the main character is inactive. Skin and eye colour, softness, camera and
// motion are shared; each character has its own height.
public partial class CharacterStudio
{
    static readonly string[] figureNames = { "Основной", "Аниме" };
    static readonly string[] secondTops = { "Топ", "Без верха" }, secondBottoms = { "Шорты", "Без низа" };
    // The textures of its clothes are plain white, so these dyes are the colours themselves.
    static readonly int[] secondPresets = { 0xEFE9E2, 0x9A3B3F, 0x3D6B57, 0x6A4C86 };
    static readonly int[] secondUnderwearPresets = { 0x242428, 0x9A3B3F, 0x34466E, 0x7C9A86 };
    const string SecondRoot = "Anime", SecondTop = "animeTopColor", SecondShorts = "animeShortsColor",
        SecondUnderwear = "animeUnderwearColor";

    GameObject? second;
    Animator secondAnimator = null!;
    GameObject secondTopMesh = null!, secondShortsMesh = null!, secondBraMesh = null!, secondBriefsMesh = null!;
    (SkinnedMeshRenderer renderer, string material)[] secondSkin = Array.Empty<(SkinnedMeshRenderer, string)>();
    // Names of the materials of its model, by index.
    string[] secondMaterials = Array.Empty<string>();
    ChoiceGroup figureChoice = null!, secondTopChoice = null!, secondBottomChoice = null!, secondUnderwearChoice = null!;
    int figure, secondTop, secondBottom, secondUnderwear;
    bool SecondBraShown => secondUnderwear == 0 && secondTop == 1;
    bool SecondBriefsShown => secondUnderwear < 2 && secondBottom == 1;
    // Its standard height in metres (the scale of its root in the scene) and the slider's share of it.
    float secondStandard = 1, secondHeight = 1;

    bool Second => figure == 1 && second != null;
    GameObject Figure => Second ? second! : model;
    Animator animator => Second ? secondAnimator : mainAnimator;
    float Height => Second ? secondHeight : height;
    float Standard => Second ? secondStandard : standard;

    void ChangeHeight(float value)
    {
        if (Second) secondHeight = value;
        else height = value;
    }

    // Called from Start once the rows of the interface exist; the main character is still active.
    void SetUpFigures(VisualElement root)
    {
        // The rows exist for every dye, shown or not.
        AddColorRow(root, "animeTopColors", Array.IndexOf(dyeNames, SecondTop), "Цвет", secondPresets);
        AddColorRow(root, "animeShortsColors", Array.IndexOf(dyeNames, SecondShorts), "Цвет", secondPresets);
        AddColorRow(root, "animeUnderwearColors", Array.IndexOf(dyeNames, SecondUnderwear), "Цвет", secondUnderwearPresets);
        second = GameObject.Find(SecondRoot);
        if (second == null)
        {
            root.Q<VisualElement>("figureBlock")!.style.display = DisplayStyle.None;
            return;
        }
        var bones = second.transform.Find("Rig")!;
        secondAnimator = second.GetComponent<Animator>()!;
        secondStandard = second.transform.localScale.y;
        secondTopMesh = bones.Find("Top")!.gameObject;
        secondShortsMesh = bones.Find("Shorts")!.gameObject;
        secondBraMesh = bones.Find("Bra")!.gameObject;
        secondBriefsMesh = bones.Find("Briefs")!.gameObject;
        using (var document = JsonDocument.Parse(File.ReadAllText(
                   Path.Combine(Application.dataPath, "Characters", SecondRoot, SecondRoot + ".gltf"))))
        {
            secondMaterials = document.RootElement.GetProperty("materials").EnumerateArray()
                .Select(m => m.GetProperty("name").GetString()!).ToArray();
            secondSkin = bones.Find("Body")!.gameObject.GetComponentsInChildren<SkinnedMeshRenderer>(true)
                .Select(r => (r, secondMaterials[MaterialIndex(r.material)])).ToArray();
        }
        // Tip lengths along local +Y of Jiggle_Breast.* and Jiggle_Glute.* in the unit-height Anime rig.
        dynamics.AddSoftTissue(bones.gameObject, new float3(0, .0610f, 0), new float3(0, .0794f, 0));
        second.SetActive(false);
        figureChoice = new ChoiceGroup(root, "figureChoices", figureNames, ChooseFigure);
        secondTopChoice = new ChoiceGroup(root, "animeTopChoices", secondTops, i => { secondTop = i; Refresh(); });
        secondBottomChoice = new ChoiceGroup(root, "animeBottomChoices", secondBottoms,
            i => { secondBottom = i; Refresh(); });
        secondUnderwearChoice = new ChoiceGroup(root, "animeUnderwearChoices", underwearOptions, i =>
        {
            secondUnderwear = i;
            values["status"].text = i < 2 && !SecondBraShown && !SecondBriefsShown ? "Бельё видно без верха и низа" : "";
            Refresh();
        });
    }

    void ChooseFigure(int choice)
    {
        if (choice == figure) return;
        ShowFigure(choice);
        Play();
        Refresh();
        values["status"].text = "";
    }

    // Puts a character on the stand.
    void ShowFigure(int choice)
    {
        if (second == null) choice = 0;
        figure = choice;
        pulling = false;
        zoom = 1;
        pan = 0;
        model.SetActive(!Second);
        second?.SetActive(Second);
    }

    // The part of Refresh that depends on which character is on the stand.
    void RefreshFigure(Color skinTint)
    {
        if (second == null) return;
        figureChoice.Show(figure);
        secondTopChoice.Show(secondTop);
        secondBottomChoice.Show(secondBottom);
        secondUnderwearChoice.Show(secondUnderwear);
        void Display(string name, bool shown) =>
            interfaceRoot.Q<VisualElement>(name)!.style.display = shown ? DisplayStyle.Flex : DisplayStyle.None;
        foreach (string block in new[] { "hairBlock", "kaguneBlock", "mainWardrobe" })
            Display(block, !Second);
        Display("animeWardrobe", Second);
        foreach (string dye in new[] { "brows", "nails" })
            colorRows[Array.IndexOf(dyeNames, dye)].style.display = Second ? DisplayStyle.None : DisplayStyle.Flex;
        secondTopMesh.SetActive(secondTop == 0);
        secondShortsMesh.SetActive(secondBottom == 0);
        secondBraMesh.SetActive(SecondBraShown);
        secondBriefsMesh.SetActive(SecondBriefsShown);
        foreach (var (mesh, dye) in new[] { (secondTopMesh, SecondTop), (secondShortsMesh, SecondShorts) })
        {
            foreach (var r in mesh.GetComponentsInChildren<SkinnedMeshRenderer>(true)) r.color = Dye(dye);
            colorRows[Array.IndexOf(dyeNames, dye)].style.display = mesh.activeSelf ? DisplayStyle.Flex : DisplayStyle.None;
        }
        foreach (var piece in new[] { secondBraMesh, secondBriefsMesh })
            foreach (var r in piece.GetComponentsInChildren<SkinnedMeshRenderer>(true))
                if (secondMaterials[MaterialIndex(r.material)] != "Металл фурнитуры")
                    r.color = Dye(SecondUnderwear);
        colorRows[Array.IndexOf(dyeNames, SecondUnderwear)].style.display =
            secondUnderwear < 2 ? DisplayStyle.Flex : DisplayStyle.None;
        foreach (var (r, material) in secondSkin)
            r.color = material switch { "Кожа" or "Ногти" => skinTint, "Радужка" => Dye("eyes"), _ => Color.white };
        if (Second) hintText.text = "Тяните модель — поворот  ·  колесо — масштаб  ·  при увеличении тяните вверх и вниз";
    }

    void SaveFigure()
    {
        PlayerPrefs.SetInt(Pref + "figure", figure);
        PlayerPrefs.SetInt(Pref + "animeTop", secondTop);
        PlayerPrefs.SetInt(Pref + "animeBottom", secondBottom);
        PlayerPrefs.SetInt(Pref + "animeUnderwear", secondUnderwear);
        PlayerPrefs.SetFloat(Pref + "animeHeight", secondHeight);
    }

    // Looks saved before there was a second character show the main one, dressed.
    void LoadFigure()
    {
        secondHeight = Math.Clamp(PlayerPrefs.GetFloat(Pref + "animeHeight", 1), .85f, 1.15f);
        secondTop = Math.Clamp(PlayerPrefs.GetInt(Pref + "animeTop", 0), 0, secondTops.Length - 1);
        secondBottom = Math.Clamp(PlayerPrefs.GetInt(Pref + "animeBottom", 0), 0, secondBottoms.Length - 1);
        secondUnderwear = Math.Clamp(PlayerPrefs.GetInt(Pref + "animeUnderwear", 0), 0, underwearOptions.Length - 1);
        ShowFigure(Math.Clamp(PlayerPrefs.GetInt(Pref + "figure", 0), 0, figureNames.Length - 1));
    }
}
