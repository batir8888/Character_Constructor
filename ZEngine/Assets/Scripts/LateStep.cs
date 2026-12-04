#nullable enable
using System;
using ZEngine;

// Runs a step after the animation of every frame. A component of its own: CharacterStudio's LateUpdate is
// left to the test stand of the wardrobe checks (Tests/Wardrobe/QaHarness.cs).
public sealed class LateStep : MonoBehaviour
{
    internal Action? Step;
    void LateUpdate() => Step?.Invoke();
}
