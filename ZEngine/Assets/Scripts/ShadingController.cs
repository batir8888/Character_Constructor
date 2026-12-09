#nullable enable
using System;
using System.Collections.Generic;
using ZEngine;
using ZEngine.UIElements;

// Controls realistic vs Zenless Zone Zero-inspired cel shading across all registered CharacterActors,
// using MaterialCatalog shader tags instead of hardcoded localized material names.
internal sealed class ShadingController
{
    internal static readonly string[] StyleNames = { "Реалистичный", "Аниме" };

    readonly (SkinnedMeshRenderer Renderer, string PlainMaterial, string AnimeMaterial)[] targets;
    readonly ChoiceGroup choice;

    internal int Shading { get; private set; }
    internal bool IsCelShaded => Shading == 1;

    internal ShadingController(
        IReadOnlyList<CharacterActor> actors,
        VisualElement root,
        Action<int> onUserPick)
    {
        var list = new List<(SkinnedMeshRenderer, string, string)>();
        foreach (var actor in actors)
        {
            foreach (var r in actor.AllRenderers)
            {
                string plain = r.material;
                var kind = actor.ShaderKindFor(r);
                string anime = $"{plain}?shader={MaterialCatalog.ShaderFileName(kind)}";
                list.Add((r, plain, anime));
            }
        }
        targets = list.ToArray();
        choice = new ChoiceGroup(root, "shadingChoices", StyleNames, onUserPick);
    }

    internal void SetShading(int value, KaguneController? kagune)
    {
        value = Math.Clamp(value, 0, StyleNames.Length - 1);
        if (value == Shading) return;
        Shading = value;
        bool cel = Shading == 1;
        foreach (var (renderer, plain, anime) in targets)
            renderer.material = cel ? anime : plain;
        kagune?.ApplyShading(cel);
    }

    internal void SyncUi() => choice.Show(Shading);

    // Updates global anime shader uniforms for the active character every frame.
    internal void Tick(CharacterActor activeActor, DyePalette dyes)
    {
        if (Shading != 1) return;
        var (top, side) = activeActor.Hosiery == 1 ? activeActor.Stockings.Room : default;
        Shader.SetGlobalVector("_AnimeKnit", new float4(top, side + (top > 0f ? .02f : 0f), 0f, 0f));
        Shader.SetGlobalColor("_AnimeKnitColour", dyes.Get(activeActor.Spec.StockingDye));

        var head = activeActor.HeadBone;
        if (head == null) return;
        var centre = (float3)head.position + new float3(0f, .052f * activeActor.Size, 0f);
        Shader.SetGlobalVector("_AnimeHead", new float4(centre.x, centre.y, centre.z, .078f * activeActor.Size));
        Shader.SetGlobalVector("_AnimeView", new float4(Screen.width, Screen.height, 0f, 0f));
    }
}
