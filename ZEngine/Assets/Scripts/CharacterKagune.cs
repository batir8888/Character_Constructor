#nullable enable
using System;
using ZEngine;
using ZEngine.UIElements;

// The switches of the main character's kagune on the "Образ" tab: the sculpted scaly mesh rinkaku (Kagune.cs) with
// its poses, or the GPU VFX particle implementation (KaguneParticles.cs). The second character has none:
// both are children of the main character and leave the stand with it.
public partial class CharacterStudio
{
    static readonly string[] kaguneOptions = { "Скрыто", "Ринкаку", "Частицы" };
    // In the order of the poses of Kagune.cs.
    static readonly string[] kaguneMoves = { "Покой", "Угроза", "Атака", "Щит" };
    Kagune kagune = null!;
    ChoiceGroup kaguneMoveButtons = null!;
    VisualElement kaguneMoveBlock = null!;
    int kaguneMove;
    KaguneParticles kaguneParticles = null!;
    ChoiceGroup kaguneButtons = null!;
    // 0: hidden, 1: mesh rinkaku (default), 2: GPU particles.
    int kaguneChoice = 1;

    // Called from Start before the first animation: the rig still stands in its rest pose.
    void SetUpKagune(VisualElement root)
    {
        kagune = new Kagune(model);
        kaguneParticles = new KaguneParticles(rig);
        kagune.Struck += kaguneParticles.Burst;
        kaguneButtons = new ChoiceGroup(root, "kaguneChoices", kaguneOptions, i => { kaguneChoice = i; Refresh(); CommitHistory(label: "Кагуне"); });
        kaguneMoveBlock = root.Q<VisualElement>("kaguneMoveBlock")!;
        kaguneMoveButtons = new ChoiceGroup(root, "kaguneMoves", kaguneMoves, i => { kaguneMove = i; Refresh(); CommitHistory(label: "Поза кагуне"); });
    }

    void RefreshKagune()
    {
        kaguneButtons.Show(kaguneChoice);
        kagune.Show(kaguneChoice == 1);
        kagune.SetPose(kaguneMove);
        kaguneMoveButtons.Show(kaguneMove);
        kaguneMoveBlock.style.display = kaguneChoice == 1 ? DisplayStyle.Flex : DisplayStyle.None;
        kaguneParticles.SetState(kaguneChoice == 2, Dye("kaguneColor"), height * standard, paused);
        colorRows[Array.IndexOf(dyeNames, "kaguneColor")].style.display =
            kaguneChoice != 0 ? DisplayStyle.Flex : DisplayStyle.None;
    }

    // The tentacles follow the lower back, so they are moved after the animation of the frame.
    void FollowKagune()
    {
        if (Second) return;
        kagune.Tick(Time.unscaledDeltaTime, Time.deltaTime, Dye("kaguneColor"));
        kaguneParticles.Escort(kagune);
        kaguneParticles.Tick(Time.deltaTime);
    }
}
