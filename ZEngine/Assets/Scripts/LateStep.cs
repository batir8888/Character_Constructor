#nullable enable
using System;
using ZEngine;

// Runs the ordered post-animation frame pipeline (pose -> folds -> companion look -> dynamics ->
// stockings/skin press -> anime shader globals -> kagune -> facial mocap) after Animator evaluates.
public sealed class LateStep : MonoBehaviour
{
    internal Action? Step;
    void LateUpdate() => Step?.Invoke();
}
