#nullable enable
using System;
using ZEngine;
using ZEngine.UIElements;

// The switch of the main character's kagune on the "Образ" tab: supports both the sculpted scaly mesh rinkaku
// (Kagune.cs) and the GPU VFX particle implementation (KaguneParticles.cs). The second character has none:
// both are children of the main character and leave the stand with it.
public partial class CharacterStudio
{
    static readonly string[] kaguneOptions = { "Скрыто", "Ринкаку", "Частицы" };
    Kagune kagune = null!;
    KaguneParticles kaguneParticles = null!;
    ChoiceGroup kaguneButtons = null!;
    // 0: hidden, 1: mesh rinkaku (default), 2: GPU particles.
    int kaguneChoice = 1;

    // Called from Start before the first animation: the rig still stands in its rest pose.
    void SetUpKagune(VisualElement root)
    {
        kagune = new Kagune(model);
        kaguneParticles = new KaguneParticles(rig);
        kaguneButtons = new ChoiceGroup(root, "kaguneChoices", kaguneOptions, i => { kaguneChoice = i; Refresh(); });
    }

    void RefreshKagune()
    {
        kaguneButtons.Show(kaguneChoice);
        kagune.Show(kaguneChoice == 1);
        kaguneParticles.SetState(kaguneChoice == 2, Dye("kaguneColor"), height * standard, paused);
        colorRows[Array.IndexOf(dyeNames, "kaguneColor")].style.display =
            kaguneChoice == 2 ? DisplayStyle.Flex : DisplayStyle.None;
    }

    // The tentacles follow the lower back, so they are moved after the animation of the frame.
    void FollowKagune()
    {
        if (Second) return;
        kagune.Tick(Time.unscaledDeltaTime, Time.deltaTime);
        kaguneParticles.Tick(Time.deltaTime);
    }

    void SaveKagune() => PlayerPrefs.SetInt(Pref + "kagune", kaguneChoice);

    // Looks saved before there was a kagune are without it.
    void LoadKagune() => kaguneChoice = Math.Clamp(PlayerPrefs.GetInt(Pref + "kagune", 0), 0, kaguneOptions.Length - 1);
}
