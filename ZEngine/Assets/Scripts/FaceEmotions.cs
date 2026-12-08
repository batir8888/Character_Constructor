#nullable enable
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;
using ZEngine;
using ZEngine.UIElements;

// Facial emotion sliders (all 52 ARKit channels), composite emotion presets, and RGB MoCap playback
// for both the main and anime characters.
public partial class CharacterStudio
{
    sealed class FaceSliderRow
    {
        internal readonly int Index;
        internal readonly string Group;
        internal readonly VisualElement Element = new();
        readonly Label reading = new();
        readonly Slider slider = new();
        readonly Button reset = new() { text = "0" };

        internal FaceSliderRow(int index, FaceCatalog.Entry entry, Action<int, float> onEdit)
        {
            Index = index;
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

    readonly float[] faceWeights = new float[FaceCatalog.All.Length];
    readonly float[] manualFaceWeights = new float[FaceCatalog.All.Length];
    readonly List<(SkinnedMeshRenderer renderer, int blendIndex)>[] faceBindings =
        Enumerable.Range(0, FaceCatalog.All.Length).Select(_ => new List<(SkinnedMeshRenderer, int)>()).ToArray();
    FaceSliderRow[] faceRows = Array.Empty<FaceSliderRow>();
    ChoiceGroup facePresetChoice = null!, faceGroupChoice = null!;
    int facePreset, faceGroup;

    // RGB MoCap playback state (manual player + automatic motion-synced facial tracks)
    RgbMocapFaceClip[] mocapClips = Array.Empty<RgbMocapFaceClip>();
    readonly Dictionary<string, RgbMocapFaceClip> motionFaceClips = new(StringComparer.OrdinalIgnoreCase);
    RgbMocapFaceClip? motionFaceClip;
    float motionFaceTime;
    bool motionFaceManualOverride;
    bool faceReady;
    int mocapClipIndex;
    bool mocapPlaying;
    float mocapTime;
    Label mocapNameLabel = null!, mocapStatusLabel = null!;
    Button mocapPlayButton = null!;

    void SetUpFace(VisualElement root)
    {
        // Bind all 52 ARKit blendshapes on both Main and Anime characters.
        void Collect(GameObject? target)
        {
            if (target == null) return;
            foreach (var r in target.GetComponentsInChildren<SkinnedMeshRenderer>(true))
            {
                int count = r.blendShapeCount;
                for (int i = 0; i < count; i++)
                {
                    int arkit = FaceCatalog.IndexOf(r.GetBlendShapeName(i));
                    if (arkit >= 0) faceBindings[arkit].Add((r, i));
                }
            }
        }
        Collect(model);
        Collect(second);

        // Quick camera framing button & reset button
        root.Q<Button>("faceFocusCam")!.clicked += () =>
        {
            view = 1; // "Лицо"
            zoom = 1f;
            pan = 0f;
            angle = -8f;
            Refresh();
        };
        root.Q<Button>("faceResetAll")!.clicked += () =>
        {
            StopMocap();
            ApplyFacePreset(0);
            values["status"].text = "Эмоции сброшены";
            CommitHistory(label: "Сброс эмоций");
        };

        // Composite emotion presets
        facePresetChoice = new ChoiceGroup(
            root, "facePresets",
            FaceCatalog.Presets.Select(p => p.Name).ToArray(),
            i =>
            {
                StopMocap();
                ApplyFacePreset(i);
                CommitHistory(label: "Эмоция: " + FaceCatalog.Presets[facePreset].Name);
            });
        facePresetChoice.Show(0);

        // RGB MoCap controls
        mocapClips = RgbMocapFaceClip.Discover(Path.Combine(Application.dataPath, "Mocap"));
        RefreshMotionFaceIndex();
        mocapNameLabel = root.Q<Label>("mocapClip")!;
        mocapStatusLabel = root.Q<Label>("mocapStatus")!;
        mocapPlayButton = root.Q<Button>("mocapPlay")!;
        root.Q<Button>("mocapPrev")!.clicked += () => StepMocapClip(-1);
        root.Q<Button>("mocapNext")!.clicked += () => StepMocapClip(1);
        mocapPlayButton.clicked += ToggleMocap;

        // Category filter + all 52 ARKit sliders
        faceGroupChoice = new ChoiceGroup(root, "faceGroups", FaceCatalog.Groups, ShowFaceGroup);
        var list = root.Q<VisualElement>("faceSliders")!;
        faceRows = new FaceSliderRow[FaceCatalog.All.Length];
        for (int i = 0; i < FaceCatalog.All.Length; i++)
        {
            var row = new FaceSliderRow(i, FaceCatalog.All[i], OnFaceSliderChanged);
            faceRows[i] = row;
            list.Add(row.Element);
        }
        ShowFaceGroup(0);
        SyncFaceSliders();
        ApplyAllFace();
        faceReady = true;
        SyncMotionFace(0f);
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

    void SyncMotionFace(float at = 0f)
    {
        if (!faceReady) return;
        string clipName = clips[motion];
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
                ApplyAllFace();
                SyncFaceSliders();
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
                ApplyAllFace();
                SyncFaceSliders();
                RefreshMocapUi();
            }
        }
    }

    void ShowFaceGroup(int groupIndex)
    {
        faceGroup = Math.Clamp(groupIndex, 0, FaceCatalog.Groups.Length - 1);
        faceGroupChoice.Show(faceGroup);
        string wanted = FaceCatalog.Groups[faceGroup];
        foreach (var row in faceRows)
        {
            bool show = faceGroup == 0 || row.Group == wanted;
            row.Element.style.display = show ? DisplayStyle.Flex : DisplayStyle.None;
        }
    }

    void OnFaceSliderChanged(int index, float value)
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
        facePresetChoice.Show(-1);
        ApplyFaceChannel(index);
        ShowSaveState();
        CommitHistory("face:" + FaceCatalog.All[index].Key, FaceCatalog.All[index].Label);
    }

    void ApplyFacePreset(int presetIndex)
    {
        facePreset = Math.Clamp(presetIndex, 0, FaceCatalog.Presets.Length - 1);
        Array.Clear(manualFaceWeights, 0, manualFaceWeights.Length);
        foreach (var (key, val) in FaceCatalog.Presets[facePreset].Weights)
        {
            int idx = FaceCatalog.IndexOf(key);
            if (idx >= 0) manualFaceWeights[idx] = Math.Clamp(val, 0f, 1f);
        }
        Array.Copy(manualFaceWeights, faceWeights, faceWeights.Length);
        if (faceReady && motionFaceClip != null)
            motionFaceManualOverride = true;
        facePresetChoice.Show(facePreset);
        SyncFaceSliders();
        ApplyAllFace();
        RefreshMocapUi();
        ShowSaveState();
    }

    void ApplyFaceChannel(int index)
    {
        float w = faceWeights[index];
        foreach (var (renderer, blendIndex) in faceBindings[index])
            renderer.SetBlendShapeWeight(blendIndex, w);
    }

    void ApplyAllFace()
    {
        for (int i = 0; i < faceWeights.Length; i++)
            ApplyFaceChannel(i);
    }

    void SyncFaceSliders()
    {
        for (int i = 0; i < faceRows.Length; i++)
            faceRows[i].Sync(faceWeights[i]);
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
                values["status"].text = "Положите .txt/.csv из RGB Mocap в Assets/Mocap";
                RefreshMocapUi();
                return;
            }
        }
        mocapPlaying = !mocapPlaying;
        if (mocapPlaying)
        {
            facePreset = -1;
            facePresetChoice.Show(-1);
            SampleMocap(0f);
        }
        else if (motionFaceClip != null && !motionFaceManualOverride)
        {
            motionFaceClip.Sample(motionFaceTime, faceWeights);
            ApplyAllFace();
            SyncFaceSliders();
        }
        RefreshMocapUi();
    }

    void StopMocap()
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
        ApplyAllFace();
        SyncFaceSliders();
    }

    void TickFace()
    {
        if (mocapPlaying && mocapClips.Length > 0)
        {
            if (!paused) SampleMocap(Time.deltaTime);
            var clip = mocapClips[mocapClipIndex];
            float t = clip.Duration > 1e-4f ? mocapTime % clip.Duration : 0f;
            mocapStatusLabel.text = $"RGB Mocap · {t:0.0} / {clip.Duration:0.0} с · {clip.MatchedChannels}/52 ARKit";
            return;
        }
        if (motionFaceClip != null && !motionFaceManualOverride)
        {
            if (!paused)
            {
                motionFaceTime += Time.deltaTime;
                motionFaceClip.Sample(motionFaceTime, faceWeights);
                ApplyAllFace();
                SyncFaceSliders();
            }
            float t = motionFaceClip.Duration > 1e-4f ? motionFaceTime % motionFaceClip.Duration : 0f;
            mocapStatusLabel.text = $"Синхр. с «{motions[motion]}» · {t:0.0} / {motionFaceClip.Duration:0.0} с · {motionFaceClip.MatchedChannels}/52 ARKit";
        }
    }

    void RefreshMocapUi()
    {
        if (mocapNameLabel == null) return;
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
            mocapStatusLabel.text = $"Синхр. с «{motions[motion]}» · {t:0.0} / {motionFaceClip.Duration:0.0} с · {motionFaceClip.MatchedChannels}/52 ARKit";
        }
        else
        {
            mocapStatusLabel.text = $"Готов · {clip.Frames.Length} кадров · {clip.MatchedChannels}/52 ARKit";
        }
    }

    // Optional automated QA override via CHARSTUDIO_FACE_QA environment variable for headless screenshot verification.
    // Format: semicolon-separated tokens, e.g. "view=1;tab=2;figure=0;motion=CryForMe;at=2.4;pause=1;angle=-8"
    void ApplyQaOverrideIfRequested()
    {
        string? spec = Environment.GetEnvironmentVariable("CHARSTUDIO_FACE_QA");
        if (string.IsNullOrWhiteSpace(spec)) return;
        int qaMotion = -1;
        float qaAt = 0f;
        bool qaPause = false;
        foreach (string token in spec.Split(';', StringSplitOptions.RemoveEmptyEntries))
        {
            int eq = token.IndexOf('=');
            if (eq <= 0) continue;
            string k = token.Substring(0, eq).Trim();
            string v = token.Substring(eq + 1).Trim();
            if (k == "view" && int.TryParse(v, out int vi)) { view = Math.Clamp(vi, 0, views.Length - 1); zoom = 1f; pan = 0f; }
            else if (k == "tab" && int.TryParse(v, out int ti)) ShowTab(Math.Clamp(ti, 0, pages.Length - 1));
            else if (k == "figure" && int.TryParse(v, out int fi)) ShowFigure(Math.Clamp(fi, 0, figureNames.Length - 1));
            else if (k == "shading" && int.TryParse(v, out int si)) ChooseShading(Math.Clamp(si, 0, shadings.Length - 1));
            else if (k == "angle" && float.TryParse(v, NumberStyles.Float, CultureInfo.InvariantCulture, out float a)) angle = a;
            else if (k == "motion")
            {
                int mi = Array.FindIndex(clips, c => c.Equals(v, StringComparison.OrdinalIgnoreCase));
                if (mi >= 0) qaMotion = mi;
            }
            else if (k == "at" && float.TryParse(v, NumberStyles.Float, CultureInfo.InvariantCulture, out float atSec)) qaAt = MathF.Max(0f, atSec);
            else if (k == "pause") qaPause = v == "1" || v.Equals("true", StringComparison.OrdinalIgnoreCase);
            else if (k == "preset" && int.TryParse(v, out int pi)) ApplyFacePreset(pi);
            else if (k == "posePreset" && int.TryParse(v, out int ppi)) ApplyPosePreset(ppi, recordHistory: true);
            else if (k == "poseReset" && v == "1") ResetCustomPose(exitCustomMode: true, recordHistory: true);
            else if (k == "saveSlot" && int.TryParse(v, out int ssi)) { SelectSlot(ssi - 1); SaveActiveSlot(); }
            else if (k == "loadSlot" && int.TryParse(v, out int lsi)) { SelectSlot(lsi - 1); LoadActiveSlot(); }
            else if (k == "undo" && v == "1") Undo();
            else if (k == "redo" && v == "1") Redo();
            else if (k == "mocap" && float.TryParse(v, NumberStyles.Float, CultureInfo.InvariantCulture, out float mt) && mocapClips.Length > 0)
            {
                mocapTime = mt;
                mocapPlaying = true;
                facePreset = -1;
                facePresetChoice.Show(-1);
                SampleMocap(0f);
                RefreshMocapUi();
            }
            else
            {
                int idx = FaceCatalog.IndexOfIgnoreCase(k);
                if (idx >= 0 && float.TryParse(v, NumberStyles.Float, CultureInfo.InvariantCulture, out float w))
                {
                    faceWeights[idx] = Math.Clamp(w, 0f, 1f);
                    manualFaceWeights[idx] = faceWeights[idx];
                    motionFaceManualOverride = true;
                    facePreset = -1;
                }
            }
        }
        if (qaMotion >= 0)
        {
            motion = qaMotion;
            paused = qaPause;
            float normAt = 0f;
            if (qaAt > 0f && motionFaceClips.TryGetValue(clips[motion], out var mc) && mc.Duration > 1e-4f)
                normAt = (qaAt % mc.Duration) / mc.Duration;
            dynamics.Reset();
            animator.Play(clips[motion], normAt);
            animator.speed = paused ? 0 : 1;
            SyncMotionAudio();
            SyncMotionFace(qaAt);
        }
        else if (qaPause)
        {
            paused = true;
            animator.speed = 0;
        }
        SyncFaceSliders();
        ApplyAllFace();
        Refresh();
    }
}
