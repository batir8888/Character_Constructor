#nullable enable
using System;
using ZEngine;
using ZEngine.UIElements;

// Owns the 20-slot persistent model library, coalescing Undo/Redo history stack,
// dirty-state tracking, confirmation buttons, and Ctrl+Z/Y/S hotkeys.
internal sealed class SlotHistoryController
{
    readonly string prefPrefix;
    readonly ModelSlotStore slotStore;
    readonly UndoHistory<StudioSnapshot> history = new(s => s.Clone(), s => s.Signature(), maxEntries: 100, coalesceSeconds: 0.45);

    readonly Button undoButton, redoButton, loadButton, deleteSlotButton;
    readonly Button quickSlotButton, quickSaveButton;
    readonly Label slotInfoLabel, slotCounterLabel, dirtyLabel;
    readonly Button[] slotButtons;
    readonly ConfirmButton confirmLoad, confirmDeleteSlot;

    readonly Func<StudioSnapshot> captureSnapshot;
    readonly Action<StudioSnapshot, bool> applySnapshot;
    readonly Action<string> onStatus;

    int activeSlot;
    string savedLook = "";
    bool initialized;
    bool applyingSnapshot;
    double studioClock;

    internal bool ApplyingSnapshot => applyingSnapshot;

    internal SlotHistoryController(
        VisualElement root,
        string prefPrefix,
        Func<StudioSnapshot> captureSnapshot,
        Action<StudioSnapshot, bool> applySnapshot,
        Action onShowSlotsTab,
        Action<string> onStatus)
    {
        this.prefPrefix = prefPrefix;
        this.captureSnapshot = captureSnapshot;
        this.applySnapshot = applySnapshot;
        this.onStatus = onStatus;

        slotStore = new ModelSlotStore();
        activeSlot = Math.Clamp(PlayerPrefs.GetInt(prefPrefix + "activeSlot", 0), 0, ModelSlotStore.SlotCount - 1);

        dirtyLabel = root.Q<Label>("dirty")!;
        loadButton = root.Q<Button>("load")!;
        root.Q<Button>("save")!.clicked += SaveActiveSlot;
        confirmLoad = new ConfirmButton(loadButton, "Заменить образ?", () => initialized && CurrentSignature() != savedLook, LoadActiveSlot);

        undoButton = root.Q<Button>("undoBtn")!;
        redoButton = root.Q<Button>("redoBtn")!;
        undoButton.clicked += Undo;
        redoButton.clicked += Redo;

        quickSlotButton = root.Q<Button>("quickSlotBtn")!;
        quickSaveButton = root.Q<Button>("quickSaveBtn")!;
        quickSlotButton.clicked += onShowSlotsTab;
        quickSaveButton.clicked += SaveActiveSlot;
        slotCounterLabel = root.Q<Label>("slotCounter")!;

        slotInfoLabel = root.Q<Label>("slotInfo")!;
        deleteSlotButton = root.Q<Button>("deleteSlot")!;
        confirmDeleteSlot = new ConfirmButton(deleteSlotButton, "Удалить?", () => slotStore.HasSlot(activeSlot), DeleteActiveSlot);

        var list = root.Q<VisualElement>("slotGrid")!;
        slotButtons = new Button[ModelSlotStore.SlotCount];
        for (int i = 0; i < ModelSlotStore.SlotCount; i++)
        {
            int slotIndex = i;
            var btn = new Button { name = $"slot_{slotIndex + 1}" };
            btn.AddToClassList("slotCardBtn");
            btn.clicked += () => SelectSlot(slotIndex);
            list.Add(btn);
            slotButtons[slotIndex] = btn;
        }
    }

    internal void Initialize()
    {
        var initial = captureSnapshot();
        savedLook = initial.Signature();
        history.Reset(initial, "Начало");
        initialized = true;
        RefreshSlotUi();
        RefreshHistoryUi();
        ShowSaveState();
    }

    string CurrentSignature() => initialized ? captureSnapshot().Signature() : "";

    internal void ShowSaveState()
    {
        if (!initialized) return;
        bool dirty = CurrentSignature() != savedLook;
        dirtyLabel.text = dirty ? "Изменено" : "";
        loadButton.SetEnabled(slotStore.HasSlot(activeSlot));
        deleteSlotButton.SetEnabled(slotStore.HasSlot(activeSlot));
        confirmLoad.Disarm();
        RefreshQuickSlotButton(dirty);
    }

    internal void Commit(string? coalesceKey = null, string label = "")
    {
        if (applyingSnapshot || !initialized) return;
        history.Commit(captureSnapshot(), studioClock, coalesceKey, Input.GetMouseButton(0), label);
        RefreshHistoryUi();
        ShowSaveState();
    }

    void RunApply(StudioSnapshot snap, bool restoreFraming)
    {
        applyingSnapshot = true;
        try { applySnapshot(snap, restoreFraming); }
        finally { applyingSnapshot = false; }
    }

    internal void Undo()
    {
        if (!initialized) return;
        if (!history.TryUndo(out var snap, out string label)) return;
        RunApply(snap, restoreFraming: false);
        onStatus(string.IsNullOrEmpty(label) ? "Действие отменено" : $"Отменено: {label}");
        RefreshHistoryUi();
        ShowSaveState();
    }

    internal void Redo()
    {
        if (!initialized) return;
        if (!history.TryRedo(out var snap, out string label)) return;
        RunApply(snap, restoreFraming: false);
        onStatus(string.IsNullOrEmpty(label) ? "Действие возвращено" : $"Возвращено: {label}");
        RefreshHistoryUi();
        ShowSaveState();
    }

    internal void SelectSlot(int slot)
    {
        activeSlot = Math.Clamp(slot, 0, ModelSlotStore.SlotCount - 1);
        PlayerPrefs.SetInt(prefPrefix + "activeSlot", activeSlot);
        PlayerPrefs.Save();
        confirmLoad.Disarm();
        confirmDeleteSlot.Disarm();
        RefreshSlotUi();
        ShowSaveState();
    }

    internal void SaveActiveSlot()
    {
        var snap = captureSnapshot();
        snap.SavedUtc = DateTime.UtcNow.ToString("O");
        if (!slotStore.Save(activeSlot, snap))
        {
            onStatus($"Не удалось сохранить в слот {activeSlot + 1}");
            return;
        }
        savedLook = snap.Signature();
        onStatus($"Сохранено в слот {activeSlot + 1}");
        RefreshSlotUi();
        ShowSaveState();
    }

    internal void LoadActiveSlot()
    {
        var snap = slotStore.Load(activeSlot);
        if (snap == null)
        {
            onStatus($"Слот {activeSlot + 1} пустой");
            RefreshSlotUi();
            ShowSaveState();
            return;
        }
        RunApply(snap, restoreFraming: true);
        savedLook = captureSnapshot().Signature();
        Commit(label: $"Слот {activeSlot + 1}");
        onStatus($"Загружен слот {activeSlot + 1}");
        RefreshSlotUi();
        ShowSaveState();
    }

    void DeleteActiveSlot()
    {
        if (!slotStore.HasSlot(activeSlot)) return;
        if (!slotStore.Delete(activeSlot))
        {
            onStatus($"Не удалось очистить слот {activeSlot + 1}");
            return;
        }
        onStatus($"Слот {activeSlot + 1} очищен");
        RefreshSlotUi();
        ShowSaveState();
    }

    void RefreshHistoryUi()
    {
        undoButton.SetEnabled(history.CanUndo);
        redoButton.SetEnabled(history.CanRedo);
        undoButton.text = history.UndoSteps > 0 ? $"Отменить ({history.UndoSteps})" : "Отменить";
        redoButton.text = history.RedoSteps > 0 ? $"Вернуть ({history.RedoSteps})" : "Вернуть";
    }

    void RefreshSlotUi()
    {
        int filledCount = 0;
        for (int i = 0; i < slotButtons.Length; i++)
        {
            var item = slotStore.Info(i);
            if (item.Occupied) filledCount++;
            slotButtons[i].EnableInClassList("filled", item.Occupied);
            slotButtons[i].EnableInClassList("selected", i == activeSlot);
            if (item.Occupied)
            {
                string summary = string.IsNullOrEmpty(item.Summary) ? "Сохранённая модель" : item.Summary;
                string when = string.IsNullOrEmpty(item.LocalTime) ? "" : $"  ·  {item.LocalTime}";
                slotButtons[i].text = $"{i + 1:00}  ·  {summary}{when}";
            }
            else
            {
                slotButtons[i].text = $"{i + 1:00}  ·  Пустой слот";
            }
        }
        slotCounterLabel.text = $"{filledCount}/20";
        var info = slotStore.Info(activeSlot);
        if (info.Occupied)
        {
            string when = string.IsNullOrEmpty(info.LocalTime) ? "" : $" ({info.LocalTime})";
            string summary = string.IsNullOrEmpty(info.Summary) ? "Сохранённая модель" : info.Summary;
            slotInfoLabel.text = $"Слот {activeSlot + 1}/20 · {summary}{when}";
        }
        else
        {
            slotInfoLabel.text = $"Слот {activeSlot + 1}/20 · пустой";
        }
        loadButton.SetEnabled(info.Occupied);
        deleteSlotButton.SetEnabled(info.Occupied);
        RefreshQuickSlotButton(initialized && CurrentSignature() != savedLook);
    }

    void RefreshQuickSlotButton(bool dirty)
    {
        quickSlotButton.text = dirty ? $"Слот {activeSlot + 1} *" : $"Слот {activeSlot + 1}";
    }

    internal void Tick(float unscaledDt, bool companionMode)
    {
        studioClock += unscaledDt;
        confirmLoad.Tick(unscaledDt);
        confirmDeleteSlot.Tick(unscaledDt);
        if (!Input.GetMouseButton(0))
            history.BreakCoalesce();

        if (companionMode) return;
        bool ctrl = Input.GetKey(KeyCode.LeftControl) || Input.GetKey(KeyCode.RightControl);
        if (!ctrl) return;
        bool shift = Input.GetKey(KeyCode.LeftShift) || Input.GetKey(KeyCode.RightShift);
        if (Input.GetKeyDown(KeyCode.Z))
        {
            if (shift) Redo();
            else Undo();
        }
        else if (Input.GetKeyDown(KeyCode.Y))
        {
            Redo();
        }
        else if (Input.GetKeyDown(KeyCode.S))
        {
            SaveActiveSlot();
        }
    }
}
