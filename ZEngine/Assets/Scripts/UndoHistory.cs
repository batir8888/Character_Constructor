#nullable enable
using System;
using System.Collections.Generic;

// Linear Undo/Redo history with coalescing support for continuous slider/colour drags.
internal sealed class UndoHistory<T>
{
    sealed class Entry
    {
        internal T State;
        internal string Signature;
        internal string Label;
        internal Entry(T state, string signature, string label)
        {
            State = state;
            Signature = signature;
            Label = label;
        }
    }

    readonly List<Entry> entries = new();
    readonly Func<T, T> clone;
    readonly Func<T, string> signatureOf;
    readonly int maxEntries;
    readonly double coalesceSeconds;

    int cursor = -1;
    string? activeCoalesceKey;
    double lastEditTime = double.NegativeInfinity;

    internal UndoHistory(Func<T, T> clone, Func<T, string> signatureOf, int maxEntries = 100, double coalesceSeconds = 0.45)
    {
        this.clone = clone ?? throw new ArgumentNullException(nameof(clone));
        this.signatureOf = signatureOf ?? throw new ArgumentNullException(nameof(signatureOf));
        this.maxEntries = Math.Max(2, maxEntries);
        this.coalesceSeconds = Math.Max(0.0, coalesceSeconds);
    }

    internal int Count => entries.Count;
    internal int Cursor => cursor;
    internal bool CanUndo => cursor > 0;
    internal bool CanRedo => cursor >= 0 && cursor < entries.Count - 1;
    internal int UndoSteps => Math.Max(0, cursor);
    internal int RedoSteps => cursor >= 0 ? entries.Count - 1 - cursor : 0;

    internal void Reset(T initialState, string label = "Начало")
    {
        entries.Clear();
        entries.Add(new Entry(clone(initialState), signatureOf(initialState), label));
        cursor = 0;
        activeCoalesceKey = null;
        lastEditTime = double.NegativeInfinity;
    }

    // Ends the current coalescing gesture (e.g., when the pointer button is released).
    internal void BreakCoalesce()
    {
        activeCoalesceKey = null;
    }

    // Records a state change. Identical signatures are ignored.
    // When coalesceKey is non-null and matches the previous gesture (within coalesceSeconds or while pointerHeld),
    // the current tip entry is updated in place so dragging a slider produces one clean undo step.
    internal bool Commit(T state, double nowSeconds, string? coalesceKey = null, bool pointerHeld = false, string label = "")
    {
        string sig = signatureOf(state);
        if (cursor < 0)
        {
            Reset(state, label);
            return true;
        }

        if (entries[cursor].Signature == sig)
            return false;

        bool canCoalesce = coalesceKey != null
            && coalesceKey == activeCoalesceKey
            && cursor > 0
            && cursor == entries.Count - 1
            && (pointerHeld || (nowSeconds - lastEditTime) <= coalesceSeconds);

        if (canCoalesce)
        {
            // If the user dragged a slider all the way back to the pre-drag state, collapse the no-op step.
            if (entries[cursor - 1].Signature == sig)
            {
                entries.RemoveAt(cursor);
                cursor--;
                activeCoalesceKey = null;
                lastEditTime = nowSeconds;
                return true;
            }
            entries[cursor].State = clone(state);
            entries[cursor].Signature = sig;
            if (label.Length > 0) entries[cursor].Label = label;
            lastEditTime = nowSeconds;
            return true;
        }

        // Discard any redo tail when branching from an earlier state.
        if (cursor < entries.Count - 1)
            entries.RemoveRange(cursor + 1, entries.Count - 1 - cursor);

        entries.Add(new Entry(clone(state), sig, label));
        cursor = entries.Count - 1;

        while (entries.Count > maxEntries)
        {
            entries.RemoveAt(0);
            cursor--;
        }

        activeCoalesceKey = coalesceKey;
        lastEditTime = nowSeconds;
        return true;
    }

    internal bool TryUndo(out T state, out string label)
    {
        activeCoalesceKey = null;
        if (!CanUndo)
        {
            state = default!;
            label = "";
            return false;
        }
        label = entries[cursor].Label;
        cursor--;
        state = clone(entries[cursor].State);
        return true;
    }

    internal bool TryRedo(out T state, out string label)
    {
        activeCoalesceKey = null;
        if (!CanRedo)
        {
            state = default!;
            label = "";
            return false;
        }
        cursor++;
        state = clone(entries[cursor].State);
        label = entries[cursor].Label;
        return true;
    }
}
