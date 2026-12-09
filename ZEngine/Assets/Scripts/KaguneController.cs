#nullable enable
using System;
using ZEngine;
using ZEngine.UIElements;

// Owns the mesh rinkaku kagune (Kagune.cs), GPU VFX particle kagune (KaguneParticles.cs),
// and their UI controls on the "Образ" tab.
internal sealed class KaguneController
{
    internal static readonly string[] Options = { "Скрыто", "Ринкаку", "Частицы" };
    internal static readonly string[] Moves = { "Покой", "Угроза", "Атака", "Щит" };

    readonly CharacterActor owner;
    readonly Kagune mesh;
    readonly KaguneParticles particles;
    readonly ChoiceGroup choiceGroup;
    readonly ChoiceGroup moveGroup;
    readonly VisualElement block;
    readonly VisualElement moveBlock;

    internal int Choice { get; set; }
    internal int Move { get; set; }

    internal KaguneController(CharacterActor owner, VisualElement root, Action<string> onChanged)
    {
        this.owner = owner;
        mesh = new Kagune(owner.Root);
        particles = new KaguneParticles(owner.Rig);
        mesh.Struck += particles.Burst;

        block = root.Q<VisualElement>("kaguneBlock")!;
        moveBlock = root.Q<VisualElement>("kaguneMoveBlock")!;
        choiceGroup = new ChoiceGroup(root, "kaguneChoices", Options, i =>
        {
            Choice = i;
            onChanged("Кагуне");
        });
        moveGroup = new ChoiceGroup(root, "kaguneMoves", Moves, i =>
        {
            Move = i;
            onChanged("Поза кагуне");
        });
    }

    internal void ApplyShading(bool celShaded) => mesh.Shade(celShaded);

    internal void UpdateScaleAndPause(DyePalette dyes, bool paused) =>
        particles.SetState(Choice == 2, dyes.Get("kaguneColor"), owner.Size, paused);

    internal void Refresh(CharacterActor activeActor, DyePalette dyes, bool paused)
    {
        bool available = activeActor == owner && activeActor.Spec.HasKagune;
        block.style.display = available ? DisplayStyle.Flex : DisplayStyle.None;

        choiceGroup.Show(Choice);
        mesh.Show(Choice == 1);
        mesh.SetPose(Move);
        moveGroup.Show(Move);
        moveBlock.style.display = Choice == 1 ? DisplayStyle.Flex : DisplayStyle.None;
        particles.SetState(Choice == 2, dyes.Get("kaguneColor"), owner.Size, paused);
        dyes.SetRowVisible("kaguneColor", available && Choice != 0);
    }

    internal void Tick(CharacterActor activeActor, DyePalette dyes)
    {
        if (activeActor != owner) return;
        mesh.Tick(Time.unscaledDeltaTime, Time.deltaTime, dyes.Get("kaguneColor"));
        particles.Escort(mesh);
        particles.Tick(Time.deltaTime);
    }

    internal bool HasVibrantGreen(CharacterActor activeActor, DyePalette dyes)
    {
        if (activeActor != owner || Choice == 0) return false;
        var c = dyes.Get("kaguneColor");
        return c.g - MathF.Max(c.r, c.b) > 0.34f && c.g > 0.45f;
    }
}
