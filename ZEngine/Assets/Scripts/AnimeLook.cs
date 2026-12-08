#nullable enable
using System;
using System.Collections.Generic;
using System.Linq;
using ZEngine;
using ZEngine.UIElements;

// The shading of both characters: the materials of the models, or cel shading in the manner of Zenless Zone
// Zero (Assets/Shaders/Anime*.shader). The engine draws "<material>?shader=<shader>" with that shader and hands
// the material's maps and values over to it, so colours chosen on the "Образ" and "Одежда" tabs, body shapes,
// cloth and the stockings work the same in both.
public partial class CharacterStudio
{
    static readonly string[] shadings = { "Реалистичный", "Аниме" };
    ChoiceGroup shadingChoice = null!;
    // 1: cel shaded.
    int shading;
    (SkinnedMeshRenderer renderer, string plain, string kind)[] shaded =
        Array.Empty<(SkinnedMeshRenderer, string, string)>();
    Transform? mainHead, secondHead;
    (float Top, float Side) knitRoom;

    // Which of the shaders draws a material (by its name in the model).
    static string ShaderKind(string material) => material switch
    {
        "Mauve eyes" or "Sclera" or "Радужка" or "Белки глаз" or "Зрачок" => "Eye",
        "Brow and lash color" or "Ресницы и брови" or "Зубы" or "Язык" => "Flat",
        "Rose glaze - nail beds" or "Кожа" or "Ногти" => "Skin",
        "Чулки • капрон" or "Кружево • полупрозрачное" => "Sheer",
        _ => "Cloth",
    };

    // Called from Start while every renderer still has the material of its model.
    void SetUpShading(VisualElement root)
    {
        var list = new List<(SkinnedMeshRenderer, string, string)>();
        foreach (var r in model.GetComponentsInChildren<SkinnedMeshRenderer>(true))
        {
            int index = MaterialIndex(r.material);
            // The first material of a hairstyle is the hair; its elastics are objects of their own.
            string kind = hairMeshes.Any(h => h.name == r.gameObject.name) ? "Hair"
                : shapes.IsSkinMaterial[index] ? "Skin" : ShaderKind(shapes.Materials[index]);
            list.Add((r, r.material, kind));
        }
        if (second != null)
            foreach (var r in second.GetComponentsInChildren<SkinnedMeshRenderer>(true))
                list.Add((r, r.material, ShaderKind(secondMaterials[MaterialIndex(r.material)])));
        shaded = list.ToArray();
        knitRoom = stockings.Room;
        mainHead = Bone(rig.transform, "Head");
        secondHead = second == null ? null : Bone(second.transform, "Head");
        shadingChoice = new ChoiceGroup(root, "shadingChoices", shadings, i => { ChooseShading(i); Refresh(); CommitHistory(label: "Стиль: " + shadings[shading]); });
    }

    static Transform? Bone(Transform from, string name)
    {
        if (from.name == name) return from;
        for (int i = 0; i < from.childCount; i++)
            if (Bone(from.GetChild(i), name) is { } found)
                return found;
        return null;
    }

    void ChooseShading(int choice)
    {
        if (choice == shading) return;
        shading = choice;
        foreach (var (r, plain, kind) in shaded)
            r.material = shading == 1 ? $"{plain}?shader=Assets/Shaders/Anime{kind}.shader" : plain;
        kagune?.Shade(shading == 1);
        FollowFigure();
    }

    // The shaders shade the face and the hair around the head, draw lines of a width on the screen, and give the
    // legs in stockings a line of the stockings' colour.
    void FollowFigure()
    {
        if (shading != 1) return;
        var (top, side) = hosiery == 1 && !Second ? knitRoom : default;
        // A little wider than the neutral legs, for the fuller ones.
        Shader.SetGlobalVector("_AnimeKnit", new float4(top, side + (top > 0 ? .02f : 0), 0, 0));
        Shader.SetGlobalColor("_AnimeKnitColour", Dye("stockingColor"));
        var head = Second ? secondHead : mainHead;
        if (head == null) return;
        // From the bone at the nape to the middle of the head, in shares of the height.
        var centre = (float3)head.position + new float3(0, .052f * Size, 0);
        Shader.SetGlobalVector("_AnimeHead", new float4(centre.x, centre.y, centre.z, .078f * Size));
        Shader.SetGlobalVector("_AnimeView", new float4(Screen.width, Screen.height, 0, 0));
    }
}
