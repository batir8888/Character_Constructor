#nullable enable
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using ZEngine;
using ZEngine.UIElements;

// Facial emotion sliders (all 52 ARKit channels), composite emotion presets,
// manual RGB MoCap player, and automatic motion-synced facial tracks for all actors.
internal sealed class FaceController
{
    sealed class FaceSliderRow
    {
        internal readonly string Group;
        internal readonly VisualElement Element = new();
        readonly Label reading = new();
        readonly Slider slider = new();
        readonly Button reset = new() { text = "0" };

        internal FaceSliderRow(int index, FaceCatalog.Entry entry, Action<int, float> onEdit)
        {
            Group = entry.Group;
            Element.AddToClassList("faceRow");

            var line = new VisualElement();
            line.AddToClassList("adjustLine");

            var caption = new Label(entry.Label);
            caption.AddToClassList("faceName");
            var arkitTag = new Label(entry.Key);
            arkitTag.AddToClassList("faceTag");
            reading.AddToClassList("faceValue");

            reset.name = "faceReset_" + entry.Key;
            reset.AddToClassList("faceReset");
            slider.name = "face_" + entry.Key;
            slider.AddToClassList("adjustSlider");
            slider.lowValue = 0f;
            slider.highValue = 1f;

            line.Add(caption);
            line.Add(reading);
            line.Add(reset);
            Element.Add(line);
            Element.Add(arkitTag);
            Element.Add(slider);

            slider.RegisterValueChangedCallback<float>(e =>
            {
                onEdit(index, e.newValue);
                ShowValue(e.newValue);
            });
            reset.clicked += () =>
            {
                onEdit(index, 0f);
                Sync(0f);
            };
        }

        internal void Sync(float value)
        {
            slider.SetValueWithoutNotify(value);
            ShowValue(value);
        }

        void ShowValue(float value)
        {
            bool active = value > 0.005f;
            reading.text = (int)MathF.Round(value * 100f) + " %";
            reset.visible = active;
            Element.EnableInClassList("changed", active);
        }
    }

    static readonly int JawOpenIdx = FaceCatalog.IndexOf("jawOpen");
    static readonly int TongueOutIdx = FaceCatalog.IndexOf("tongueOut");
    static readonly int MouthCloseIdx = FaceCatalog.IndexOf("mouthClose");
    static readonly int MouthPressLIdx = FaceCatalog.IndexOf("mouthPressLeft");
    static readonly int MouthPressRIdx = FaceCatalog.IndexOf("mouthPressRight");
    static readonly int MouthRollLIdx = FaceCatalog.IndexOf("mouthRollLower");
    static readonly int MouthRollUIdx = FaceCatalog.IndexOf("mouthRollUpper");

    readonly float[] faceWeights = new float[FaceCatalog.All.Length];
    readonly float[] manualFaceWeights = new float[FaceCatalog.All.Length];
    readonly List<(SkinnedMeshRenderer Renderer, int BlendIndex)>[] bindings =
        Enumerable.Range(0, FaceCatalog.All.Length).Select(_ => new List<(SkinnedMeshRenderer, int)>()).ToArray();

    readonly FaceSliderRow[] rows;
    readonly ChoiceGroup presetChoice, groupChoice;
    readonly Label mocapNameLabel, mocapStatusLabel;
    readonly Button mocapPlayButton;

    readonly Func<string> getMotionLabel;
    readonly Action onFocusFaceCam;
    readonly Action<string?, string> onCommitHistory;
    readonly Action onSaveStateChanged;
    readonly Action<string> onStatus;

    int facePreset, faceGroup;
    RgbMocapFaceClip[] mocapClips = Array.Empty<RgbMocapFaceClip>();
    readonly Dictionary<string, RgbMocapFaceClip> motionFaceClips = new(StringComparer.OrdinalIgnoreCase);
    RgbMocapFaceClip? motionFaceClip;
    float motionFaceTime;
    bool motionFaceManualOverride;
    int mocapClipIndex;
    bool mocapPlaying;
    float mocapTime;

    internal FaceController(
        IReadOnlyList<CharacterActor> actors,
        VisualElement root,
        Func<string> getMotionLabel,
        Action onFocusFaceCam,
        Action<string?, string> onCommitHistory,
        Action onSaveStateChanged,
        Action<string> onStatus)
    {
        this.getMotionLabel = getMotionLabel;
        this.onFocusFaceCam = onFocusFaceCam;
        this.onCommitHistory = onCommitHistory;
        this.onSaveStateChanged = onSaveStateChanged;
        this.onStatus = onStatus;

        foreach (var actor in actors)
        {
            foreach (var r in actor.AllRenderers)
            {
                int count = r.blendShapeCount;
                for (int i = 0; i < count; i++)
                {
                    int arkit = FaceCatalog.IndexOf(r.GetBlendShapeName(i));
                    if (arkit >= 0) bindings[arkit].Add((r, i));
                }
            }
        }

        root.Q<Button>("faceFocusCam")!.clicked += onFocusFaceCam;
        root.Q<Button>("faceResetAll")!.clicked += () =>
        {
            StopMocap();
            ApplyPreset(0);
            onStatus("Эмоции сброшены");
            onCommitHistory(null, "Сброс эмоций");
        };

        presetChoice = new ChoiceGroup(
            root, "facePresets",
            FaceCatalog.Presets.Select(p => p.Name).ToArray(),
            i =>
            {
                StopMocap();
                ApplyPreset(i);
                onCommitHistory(null, "Эмоция: " + FaceCatalog.Presets[facePreset].Name);
            });
        presetChoice.Show(0);

        mocapClips = RgbMocapFaceClip.Discover(Path.Combine(Application.dataPath, "Mocap"));
        RefreshMotionFaceIndex();
        mocapNameLabel = root.Q<Label>("mocapClip")!;
        mocapStatusLabel = root.Q<Label>("mocapStatus")!;
        mocapPlayButton = root.Q<Button>("mocapPlay")!;
        root.Q<Button>("mocapPrev")!.clicked += () => StepMocapClip(-1);
        root.Q<Button>("mocapNext")!.clicked += () => StepMocapClip(1);
        mocapPlayButton.clicked += ToggleMocap;

        groupChoice = new ChoiceGroup(root, "faceGroups", FaceCatalog.Groups, ShowGroup);
        var list = root.Q<VisualElement>("faceSliders")!;
        rows = new FaceSliderRow[FaceCatalog.All.Length];
        for (int i = 0; i < FaceCatalog.All.Length; i++)
        {
            rows[i] = new FaceSliderRow(i, FaceCatalog.All[i], OnSliderChanged);
            list.Add(rows[i].Element);
        }

        ShowGroup(0);
        SyncSliders();
        ApplyAll();
        RefreshMocapUi();
    }

    void RefreshMotionFaceIndex()
    {
        motionFaceClips.Clear();
        foreach (var clip in mocapClips)
        {
            string stem = Path.GetFileNameWithoutExtension(clip.FilePath);
            if (!string.IsNullOrEmpty(stem))
                motionFaceClips[stem] = clip;
        }
    }

    internal bool TryGetMotionClipDuration(string clipName, out float duration)
    {
        if (motionFaceClips.TryGetValue(clipName, out var clip) && clip.Duration > 1e-4f)
        {
            duration = clip.Duration;
            return true;
        }
        duration = 0f;
        return false;
    }

    internal void SyncMotionFace(string clipName, float at = 0f)
    {
        if (motionFaceClips.TryGetValue(clipName, out var clip))
        {
            motionFaceClip = clip;
            motionFaceTime = MathF.Max(0f, at);
            motionFaceManualOverride = false;
            if (!mocapPlaying)
            {
                int idx = Array.IndexOf(mocapClips, clip);
                if (idx >= 0) mocapClipIndex = idx;
                motionFaceClip.Sample(motionFaceTime, faceWeights);
                ApplyAll();
                SyncSliders();
                RefreshMocapUi();
            }
        }
        else if (motionFaceClip != null)
        {
            motionFaceClip = null;
            motionFaceTime = 0f;
            motionFaceManualOverride = false;
            if (!mocapPlaying)
            {
                Array.Copy(manualFaceWeights, faceWeights, faceWeights.Length);
                ApplyAll();
                SyncSliders();
                RefreshMocapUi();
            }
        }
    }

    void ShowGroup(int groupIndex)
    {
        faceGroup = Math.Clamp(groupIndex, 0, FaceCatalog.Groups.Length - 1);
        groupChoice.Show(faceGroup);
        string wanted = FaceCatalog.Groups[faceGroup];
        foreach (var row in rows)
            row.Element.style.display = faceGroup == 0 || row.Group == wanted ? DisplayStyle.Flex : DisplayStyle.None;
    }

    void OnSliderChanged(int index, float value)
    {
        StopMocap();
        float clamped = Math.Clamp(value, 0f, 1f);
        if (motionFaceClip != null && !motionFaceManualOverride)
        {
            Array.Copy(faceWeights, manualFaceWeights, faceWeights.Length);
            motionFaceManualOverride = true;
            RefreshMocapUi();
        }
        faceWeights[index] = clamped;
        manualFaceWeights[index] = clamped;
        facePreset = -1;
        presetChoice.Show(-1);
        ApplyChannel(index);
        onSaveStateChanged();
        onCommitHistory("face:" + FaceCatalog.All[index].Key, FaceCatalog.All[index].Label);
    }

    internal void ApplyPreset(int presetIndex)
    {
        facePreset = Math.Clamp(presetIndex, 0, FaceCatalog.Presets.Length - 1);
        Array.Clear(manualFaceWeights, 0, manualFaceWeights.Length);
        foreach (var (key, val) in FaceCatalog.Presets[facePreset].Weights)
        {
            int idx = FaceCatalog.IndexOf(key);
            if (idx >= 0) manualFaceWeights[idx] = Math.Clamp(val, 0f, 1f);
        }
        Array.Copy(manualFaceWeights, faceWeights, faceWeights.Length);
        if (motionFaceClip != null)
            motionFaceManualOverride = true;
        presetChoice.Show(facePreset);
        SyncSliders();
        ApplyAll();
        RefreshMocapUi();
        onSaveStateChanged();
    }

    internal void SetManualWeight(int index, float weight)
    {
        if (index < 0 || index >= faceWeights.Length) return;
        float clamped = Math.Clamp(weight, 0f, 1f);
        faceWeights[index] = clamped;
        manualFaceWeights[index] = clamped;
        motionFaceManualOverride = true;
        facePreset = -1;
    }

    internal void StartMocapAt(float timeSeconds)
    {
        if (mocapClips.Length == 0) return;
        mocapTime = timeSeconds;
        mocapPlaying = true;
        facePreset = -1;
        presetChoice.Show(-1);
        SampleMocap(0f);
        RefreshMocapUi();
    }

    float EffectiveWeight(int index)
    {
        float w = faceWeights[index];
        float tongue = TongueOutIdx >= 0 ? faceWeights[TongueOutIdx] : 0f;
        if (tongue <= 0.001f) return w;
        if (index == JawOpenIdx) return MathF.Max(w, 0.72f * MathF.Pow(tongue, 0.50f));
        if (index == MouthCloseIdx) return w * (1f - tongue);
        if (index == MouthPressLIdx || index == MouthPressRIdx
            || index == MouthRollLIdx || index == MouthRollUIdx)
            return w * (1f - 0.80f * tongue);
        return w;
    }

    void ApplySingle(int index)
    {
        float w = EffectiveWeight(index);
        foreach (var (renderer, blendIndex) in bindings[index])
            renderer.SetBlendShapeWeight(blendIndex, w);
    }

    void ApplyChannel(int index)
    {
        ApplySingle(index);
        if (index == TongueOutIdx)
        {
            if (JawOpenIdx >= 0) ApplySingle(JawOpenIdx);
            if (MouthCloseIdx >= 0) ApplySingle(MouthCloseIdx);
            if (MouthPressLIdx >= 0) ApplySingle(MouthPressLIdx);
            if (MouthPressRIdx >= 0) ApplySingle(MouthPressRIdx);
            if (MouthRollLIdx >= 0) ApplySingle(MouthRollLIdx);
            if (MouthRollUIdx >= 0) ApplySingle(MouthRollUIdx);
        }
    }

    internal void ApplyAll()
    {
        for (int i = 0; i < faceWeights.Length; i++)
            ApplySingle(i);
    }

    internal void SyncSliders()
    {
        for (int i = 0; i < rows.Length; i++)
            rows[i].Sync(faceWeights[i]);
    }

    void StepMocapClip(int delta)
    {
        if (mocapClips.Length == 0) return;
        mocapClipIndex = (mocapClipIndex + mocapClips.Length + delta) % mocapClips.Length;
        mocapTime = 0f;
        if (mocapPlaying) SampleMocap(0f);
        RefreshMocapUi();
    }

    void ToggleMocap()
    {
        if (mocapClips.Length == 0)
        {
            mocapClips = RgbMocapFaceClip.Discover(Path.Combine(Application.dataPath, "Mocap"));
            RefreshMotionFaceIndex();
            if (mocapClips.Length == 0)
            {
                onStatus("Положите .txt/.csv из RGB Mocap в Assets/Mocap");
                RefreshMocapUi();
                return;
            }
        }
        mocapPlaying = !mocapPlaying;
        if (mocapPlaying)
        {
            facePreset = -1;
            presetChoice.Show(-1);
            SampleMocap(0f);
        }
        else if (motionFaceClip != null && !motionFaceManualOverride)
        {
            motionFaceClip.Sample(motionFaceTime, faceWeights);
            ApplyAll();
            SyncSliders();
        }
        RefreshMocapUi();
    }

    internal void StopMocap()
    {
        if (!mocapPlaying) return;
        mocapPlaying = false;
        RefreshMocapUi();
    }

    void SampleMocap(float dt)
    {
        if (mocapClips.Length == 0) return;
        var clip = mocapClips[mocapClipIndex];
        mocapTime += dt;
        clip.Sample(mocapTime, faceWeights);
        ApplyAll();
        SyncSliders();
    }

    internal void Tick(float dt, bool paused)
    {
        if (mocapPlaying && mocapClips.Length > 0)
        {
            if (!paused) SampleMocap(dt);
            var clip = mocapClips[mocapClipIndex];
            float t = clip.Duration > 1e-4f ? mocapTime % clip.Duration : 0f;
            mocapStatusLabel.text = $"RGB Mocap · {t:0.0} / {clip.Duration:0.0} с · {clip.MatchedChannels}/52 ARKit";
            return;
        }
        if (motionFaceClip != null && !motionFaceManualOverride)
        {
            if (!paused)
            {
                motionFaceTime += dt;
                motionFaceClip.Sample(motionFaceTime, faceWeights);
                ApplyAll();
                SyncSliders();
            }
            float t = motionFaceClip.Duration > 1e-4f ? motionFaceTime % motionFaceClip.Duration : 0f;
            mocapStatusLabel.text = $"Синхр. с «{getMotionLabel()}» · {t:0.0} / {motionFaceClip.Duration:0.0} с · {motionFaceClip.MatchedChannels}/52 ARKit";
        }
    }

    void RefreshMocapUi()
    {
        if (mocapClips.Length == 0)
        {
            mocapNameLabel.text = "Нет файлов";
            mocapPlayButton.text = "Обновить";
            mocapPlayButton.EnableInClassList("selected", false);
            mocapStatusLabel.text = "Формат: RGB MoCap .txt или Live Link Face .csv (Assets/Mocap)";
            return;
        }
        var clip = mocapClips[mocapClipIndex];
        mocapNameLabel.text = clip.Name;
        mocapPlayButton.text = mocapPlaying ? "Стоп" : "Играть";
        mocapPlayButton.EnableInClassList("selected", mocapPlaying);
        if (mocapPlaying)
        {
            mocapStatusLabel.text = $"RGB Mocap · {mocapTime % MathF.Max(0.01f, clip.Duration):0.0} / {clip.Duration:0.0} с · {clip.MatchedChannels}/52 ARKit";
        }
        else if (motionFaceClip != null && !motionFaceManualOverride)
        {
            float t = motionFaceClip.Duration > 1e-4f ? motionFaceTime % motionFaceClip.Duration : 0f;
            mocapStatusLabel.text = $"Синхр. с «{getMotionLabel()}» · {t:0.0} / {motionFaceClip.Duration:0.0} с · {motionFaceClip.MatchedChannels}/52 ARKit";
        }
        else
        {
            mocapStatusLabel.text = $"Готов · {clip.Frames.Length} кадров · {clip.MatchedChannels}/52 ARKit";
        }
    }

    internal void ExportTo(StudioSnapshot snap)
    {
        snap.FacePreset = facePreset;
        snap.FaceWeights.Clear();
        for (int i = 0; i < manualFaceWeights.Length; i++)
            if (manualFaceWeights[i] > 0.001f)
                snap.FaceWeights[FaceCatalog.All[i].Key] = manualFaceWeights[i];
    }

    internal void ImportFrom(StudioSnapshot snap)
    {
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
        presetChoice.Show(facePreset);
        SyncSliders();
        ApplyAll();
        RefreshMocapUi();
    }
}
