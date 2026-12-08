#nullable enable
using System;
using System.Collections.Generic;
using System.Linq;
using ZEngine;
using ZEngine.UIElements;

// Wires the 20-slot persistent model storage and coalescing Undo/Redo stack into CharacterStudio.
public partial class CharacterStudio
{
    ModelSlotStore slotStore = null!;
    readonly UndoHistory<StudioSnapshot> history = new(s => s.Clone(), s => s.Signature(), maxEntries: 100, coalesceSeconds: 0.45);

    Button undoButton = null!, redoButton = null!, deleteSlotButton = null!;
    Label slotInfoLabel = null!;
    Button[] slotButtons = Array.Empty<Button>();
    ConfirmButton confirmDeleteSlot = null!;

    int activeSlot;
    bool studioInitialized;
    bool applyingSnapshot;
    double studioClock;

    void SetUpHistoryAndSlots(VisualElement root)
    {
        slotStore = new ModelSlotStore();
        activeSlot = Math.Clamp(PlayerPrefs.GetInt(Pref + "activeSlot", 0), 0, ModelSlotStore.SlotCount - 1);

        undoButton = root.Q<Button>("undoBtn")!;
        redoButton = root.Q<Button>("redoBtn")!;
        undoButton.clicked += Undo;
        redoButton.clicked += Redo;

        slotInfoLabel = root.Q<Label>("slotInfo")!;
        deleteSlotButton = root.Q<Button>("deleteSlot")!;
        confirmDeleteSlot = new ConfirmButton(deleteSlotButton, "Удалить?", () => slotStore.HasSlot(activeSlot), DeleteActiveSlot);

        var grid = root.Q<VisualElement>("slotGrid")!;
        slotButtons = new Button[ModelSlotStore.SlotCount];
        for (int row = 0; row < 2; row++)
        {
            var line = new VisualElement();
            line.AddToClassList("slotRow");
            for (int col = 0; col < 10; col++)
            {
                int slotIndex = row * 10 + col;
                var btn = new Button
                {
                    name = $"slot_{slotIndex + 1}",
                    text = (slotIndex + 1).ToString(),
                };
                btn.AddToClassList("slotBtn");
                btn.clicked += () => SelectSlot(slotIndex);
                line.Add(btn);
                slotButtons[slotIndex] = btn;
            }
            grid.Add(line);
        }

        var initial = CaptureSnapshot();
        savedLook = initial.Signature();
        history.Reset(initial, "Начало");
        studioInitialized = true;
        RefreshSlotUi();
        RefreshHistoryUi();
        ShowSaveState();
    }

    string BuildLookSummary()
    {
        string who = Second ? "Аниме" : "Основной";
        string outfit;
        if (Second)
        {
            var parts = new List<string>(2);
            if (secondTop == 0) parts.Add("Топ");
            if (secondBottom == 0) parts.Add("Шорты");
            outfit = parts.Count > 0 ? string.Join(" + ", parts) : "Без одежды";
        }
        else
        {
            var parts = new List<string>(2);
            if (top < topItems.Length) parts.Add(shapes.Garments[topItems[top]].label);
            if (bottom < bottomItems.Length) parts.Add(shapes.Garments[bottomItems[bottom]].label);
            outfit = parts.Count > 0 ? string.Join(" + ", parts) : "Без одежды";
        }
        return customPoseEnabled ? $"{who} · {outfit} · поза" : $"{who} · {outfit}";
    }

    StudioSnapshot CaptureSnapshot()
    {
        var snap = new StudioSnapshot
        {
            Version = 1,
            Summary = BuildLookSummary(),
            Figure = figure,
            Shading = shading,
            Height = height,
            SoftBreast = softBreast,
            SoftGlute = softGlute,
            Tone = tone,
            HairId = hairstyle < hairMeshes.Length ? hairMeshes[hairstyle].name : "",
            KaguneChoice = kaguneChoice,
            KaguneMove = kaguneMove,
            TopId = Chosen(topItems, top),
            BottomId = Chosen(bottomItems, bottom),
            Underwear = underwear,
            Hosiery = hosiery,
            Palette = palette,
            StockingsTears = stockings.Save(),
            SecondHeight = secondHeight,
            SecondTop = secondTop,
            SecondBottom = secondBottom,
            SecondUnderwear = secondUnderwear,
            FacePreset = facePreset,
            MotionClip = clips[motion],
            View = view,
            Angle = angle,
        };

        foreach (string name in shapes.Adjustments)
            snap.Shapes[name] = shapes.Value(name);

        for (int i = 0; i < dyeNames.Length; i++)
            snap.Dyes[dyeNames[i]] = Rgb(dyes[i]);

        for (int i = 0; i < manualFaceWeights.Length; i++)
            if (manualFaceWeights[i] > 0.001f)
                snap.FaceWeights[FaceCatalog.All[i].Key] = manualFaceWeights[i];

        ExportPoseToSnapshot(snap);
        return snap;
    }

    void ApplySnapshot(StudioSnapshot snap, bool restoreFraming)
    {
        applyingSnapshot = true;
        try
        {
            int previousFigure = figure;

            // Main wardrobe & garment shapes
            top = Position(topItems, snap.TopId);
            bottom = Position(bottomItems, snap.BottomId);
            palette = Math.Clamp(snap.Palette, 0, palettes.Length - 1);
            tone = Math.Clamp(snap.Tone, 0, skinTones.Length - 1);
            height = Math.Clamp(float.IsFinite(snap.Height) ? snap.Height : 1f, 0.85f, 1.15f);
            softBreast = Math.Clamp(float.IsFinite(snap.SoftBreast) ? snap.SoftBreast : DefaultBreast, 0f, 1f);
            softGlute = Math.Clamp(float.IsFinite(snap.SoftGlute) ? snap.SoftGlute : DefaultGlute, 0f, 1f);

            int hairIndex = string.IsNullOrEmpty(snap.HairId)
                ? -1
                : Array.FindIndex(hairMeshes, o => o.name == snap.HairId);
            hairstyle = hairIndex < 0 ? hairMeshes.Length : hairIndex;

            underwear = Math.Clamp(snap.Underwear, 0, underwearOptions.Length - 1);
            pulling = false;
            hosiery = Math.Clamp(snap.Hosiery, 0, stockingOptions.Length - 1);
            stockings.Restore(snap.StockingsTears);

            foreach (string name in shapes.Adjustments)
            {
                float val = snap.Shapes.TryGetValue(name, out float savedVal) && float.IsFinite(savedVal)
                    ? savedVal
                    : CharacterShapes.Default(name);
                shapes.Edit(name, val);
            }
            shapeRenderer.ApplyAll();

            // Dyes
            for (int i = 0; i < dyeNames.Length; i++)
            {
                int rgb = snap.Dyes.TryGetValue(dyeNames[i], out int savedRgb)
                    ? savedRgb
                    : DefaultRgb(dyeNames[i]);
                dyes[i] = FromRgb(rgb);
                swatches[i].SetValueWithoutNotify(dyes[i]);
            }

            // Second character
            secondHeight = Math.Clamp(float.IsFinite(snap.SecondHeight) ? snap.SecondHeight : 1f, 0.85f, 1.15f);
            secondTop = Math.Clamp(snap.SecondTop, 0, secondTops.Length - 1);
            secondBottom = Math.Clamp(snap.SecondBottom, 0, secondBottoms.Length - 1);
            secondUnderwear = Math.Clamp(snap.SecondUnderwear, 0, underwearOptions.Length - 1);

            int targetFigure = Math.Clamp(snap.Figure, 0, figureNames.Length - 1);
            if (targetFigure != previousFigure)
                ShowFigure(targetFigure);

            // Kagune & shading
            kaguneChoice = Math.Clamp(snap.KaguneChoice, 0, kaguneOptions.Length - 1);
            kaguneMove = Math.Clamp(snap.KaguneMove, 0, kaguneMoves.Length - 1);
            ChooseShading(Math.Clamp(snap.Shading, 0, shadings.Length - 1));

            // Face emotions
            StopMocap();
            Array.Clear(manualFaceWeights, 0, manualFaceWeights.Length);
            foreach (var kv in snap.FaceWeights)
            {
                int idx = FaceCatalog.IndexOf(kv.Key);
                if (idx >= 0 && float.IsFinite(kv.Value))
                    manualFaceWeights[idx] = Math.Clamp(kv.Value, 0f, 1f);
            }
            Array.Copy(manualFaceWeights, faceWeights, faceWeights.Length);
            motionFaceManualOverride = manualFaceWeights.Any(w => w > 0.001f);
            facePreset = snap.FacePreset >= -1 && snap.FacePreset < FaceCatalog.Presets.Length
                ? snap.FacePreset
                : (manualFaceWeights.All(w => w <= 0.001f) ? 0 : -1);
            facePresetChoice.Show(facePreset);
            SyncFaceSliders();
            ApplyAllFace();
            RefreshMocapUi();

            // Framing / motion when loading a slot
            if (restoreFraming)
            {
                int clipIndex = Array.FindIndex(clips, c => c.Equals(snap.MotionClip, StringComparison.OrdinalIgnoreCase));
                if (clipIndex >= 0) motion = clipIndex;
                view = Math.Clamp(snap.View, 0, views.Length - 1);
                angle = float.IsFinite(snap.Angle) ? snap.Angle : -14f;
                zoom = 1f;
                pan = 0f;
            }

            // Custom pose
            bool wasCustomPose = customPoseEnabled;
            RestorePoseFromSnapshot(snap);
            if (customPoseEnabled)
                EnterPoseBase();
            else if (restoreFraming || wasCustomPose || targetFigure != previousFigure)
                Play();

            Refresh();
            garmentSliders.Sync();
            SyncPoseUi();
        }
        finally
        {
            applyingSnapshot = false;
        }
    }

    void CommitHistory(string? coalesceKey = null, string label = "")
    {
        if (applyingSnapshot || !studioInitialized) return;
        history.Commit(CaptureSnapshot(), studioClock, coalesceKey, Input.GetMouseButton(0), label);
        RefreshHistoryUi();
        ShowSaveState();
    }

    void Undo()
    {
        if (!studioInitialized) return;
        if (!history.TryUndo(out var snap, out string label)) return;
        ApplySnapshot(snap, restoreFraming: false);
        values["status"].text = string.IsNullOrEmpty(label) ? "Действие отменено" : $"Отменено: {label}";
        RefreshHistoryUi();
        ShowSaveState();
    }

    void Redo()
    {
        if (!studioInitialized) return;
        if (!history.TryRedo(out var snap, out string label)) return;
        ApplySnapshot(snap, restoreFraming: false);
        values["status"].text = string.IsNullOrEmpty(label) ? "Действие возвращено" : $"Возвращено: {label}";
        RefreshHistoryUi();
        ShowSaveState();
    }

    void RefreshHistoryUi()
    {
        if (undoButton == null || redoButton == null) return;
        undoButton.SetEnabled(history.CanUndo);
        redoButton.SetEnabled(history.CanRedo);
        undoButton.text = history.UndoSteps > 0 ? $"Отменить ({history.UndoSteps})" : "Отменить";
        redoButton.text = history.RedoSteps > 0 ? $"Вернуть ({history.RedoSteps})" : "Вернуть";
    }

    void SelectSlot(int slot)
    {
        activeSlot = Math.Clamp(slot, 0, ModelSlotStore.SlotCount - 1);
        PlayerPrefs.SetInt(Pref + "activeSlot", activeSlot);
        PlayerPrefs.Save();
        confirmLoad.Disarm();
        confirmDeleteSlot.Disarm();
        RefreshSlotUi();
        ShowSaveState();
    }

    void SaveActiveSlot()
    {
        var snap = CaptureSnapshot();
        snap.SavedUtc = DateTime.UtcNow.ToString("O");
        if (!slotStore.Save(activeSlot, snap))
        {
            values["status"].text = $"Не удалось сохранить в слот {activeSlot + 1}";
            return;
        }
        savedLook = snap.Signature();
        values["status"].text = $"Сохранено в слот {activeSlot + 1}";
        RefreshSlotUi();
        ShowSaveState();
    }

    void LoadActiveSlot()
    {
        var snap = slotStore.Load(activeSlot);
        if (snap == null)
        {
            values["status"].text = $"Слот {activeSlot + 1} пустой";
            RefreshSlotUi();
            ShowSaveState();
            return;
        }
        ApplySnapshot(snap, restoreFraming: true);
        savedLook = CaptureSnapshot().Signature();
        CommitHistory(label: $"Слот {activeSlot + 1}");
        values["status"].text = $"Загружен слот {activeSlot + 1}";
        RefreshSlotUi();
        ShowSaveState();
    }

    void DeleteActiveSlot()
    {
        if (!slotStore.HasSlot(activeSlot)) return;
        if (!slotStore.Delete(activeSlot))
        {
            values["status"].text = $"Не удалось очистить слот {activeSlot + 1}";
            return;
        }
        values["status"].text = $"Слот {activeSlot + 1} очищен";
        RefreshSlotUi();
        ShowSaveState();
    }

    void RefreshSlotUi()
    {
        if (slotStore == null || slotButtons.Length == 0) return;
        for (int i = 0; i < slotButtons.Length; i++)
        {
            bool filled = slotStore.HasSlot(i);
            slotButtons[i].EnableInClassList("filled", filled);
            slotButtons[i].EnableInClassList("selected", i == activeSlot);
        }
        var info = slotStore.Info(activeSlot);
        if (info.Occupied)
        {
            string when = string.IsNullOrEmpty(info.LocalTime) ? "" : $" · {info.LocalTime}";
            string summary = string.IsNullOrEmpty(info.Summary) ? "Сохранённая модель" : info.Summary;
            slotInfoLabel.text = $"Слот {activeSlot + 1}/20 · {summary}{when}";
        }
        else
        {
            slotInfoLabel.text = $"Слот {activeSlot + 1}/20 · пустой";
        }
        loadButton.SetEnabled(info.Occupied);
        deleteSlotButton.SetEnabled(info.Occupied);
    }

    void TickHistoryAndSlots()
    {
        studioClock += Time.unscaledDeltaTime;
        confirmDeleteSlot?.Tick(Time.unscaledDeltaTime);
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
    }
}
