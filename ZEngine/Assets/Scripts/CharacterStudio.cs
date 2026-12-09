#nullable enable
using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using ZEngine;
using ZEngine.UIElements;

// Slim composition root for the Character Constructor studio.
// Wires CharacterActor instances and focused controllers (CameraRig, DyePalette, ShadingController,
// KaguneController, PoseController, FaceController, SlotHistoryController, CompanionController).
public sealed class CharacterStudio : MonoBehaviour, ICompanionHost
{
    const float InspectorWidth = 448f;
    const float DefaultBreast = .64f, DefaultGlute = .57f;
    const string Pref = "character-studio.v1.";

    static readonly string[] ClipNamesList = { "Idle", "Walk", "Squat", "Jump", "Sprint", "Wave", "Grip", "HeadTurn", "Bidiba", "Booging", "CryForMe", "Entranced", "HipsDontLie" };
    static readonly string[] MotionNamesList = { "Стойка", "Шаг", "Присед", "Прыжок", "Спринт", "Взмах рукой", "Поворот", "Повороты головы", "Bidiba", "Booging", "Cry For Me", "Entranced", "Hips Don't Lie" };
    static readonly string[] SkinTones = { "Исходный", "Тёплый", "Тёмный" };
    static readonly string[] TabNames = { "Образ", "Одежда", "Поза", "Эмоции", "Слоты" };

    static readonly Dictionary<string, string> MotionAudioClips = new()
    {
        ["Bidiba"] = "5483016a226495cbda1a3fd12e1d7561",
        ["Booging"] = "7f4f69bb5b9d8ebc31bed85fd3a988a8",
        ["CryForMe"] = "78017ed3036b96918d5574e39c279d14",
        ["Entranced"] = "13d4652a0a0d3208f53bc4cdeea901e5",
        ["HipsDontLie"] = "d278d83817acbed29c051e351af579e6",
    };

    // Core actors & simulation systems.
    readonly List<CharacterActor> actors = new();
    int activeActorIndex;
    CharacterDynamics dynamics = null!;
    PoseFolds folds = null!;
    AudioSource? motionAudio;

    // Dedicated controllers.
    DyePalette dyes = null!;
    CameraRig cameraRig = null!;
    ShadingController shading = null!;
    KaguneController? kagune;
    PoseController pose = null!;
    FaceController face = null!;
    SlotHistoryController slots = null!;
    CompanionController companion = null!;

    // Studio shell UI elements.
    VisualElement inspectorPanel = null!, topbarPanel = null!, viewbarPanel = null!, hintBar = null!;
    VisualElement hairBlock = null!, stockingTools = null!;
    Button expandPanelButton = null!, pauseButton = null!, mendButton = null!;
    Label pageTitleLabel = null!, motionLabel = null!, heightLabel = null!, statusLabel = null!, hintText = null!;
    Label softBreastLabel = null!, softGluteLabel = null!;
    Slider heightSlider = null!, breastSlider = null!, gluteSlider = null!;
    VisualElement[] pages = Array.Empty<VisualElement>();
    ChoiceGroup tabs = null!, toneChoice = null!;
    ChoiceGroup? figureChoice;

    // Lightweight studio-level state.
    int tone, motion;
    float softBreast = DefaultBreast, softGlute = DefaultGlute;
    bool paused, panelCollapsed;
    bool pulling, pullTorn;

    CharacterActor ActiveActor => actors[activeActorIndex];
    CharacterActor MainActor => actors[0];
    CharacterActor? SecondActor => actors.Count > 1 ? actors[1] : null;
    float ActiveInspectorWidth => panelCollapsed ? 0f : InspectorWidth;
    bool MotionHasAudio => MotionAudioClips.ContainsKey(ClipNamesList[motion]);

    // Explicit ICompanionHost implementation.
    CharacterActor ICompanionHost.ActiveActor => ActiveActor;
    IReadOnlyList<CharacterActor> ICompanionHost.Actors => actors;
    int ICompanionHost.ActiveActorIndex => activeActorIndex;
    CameraRig ICompanionHost.Camera => cameraRig;
    DyePalette ICompanionHost.Dyes => dyes;
    ShadingController ICompanionHost.Shading => shading;
    KaguneController? ICompanionHost.Kagune => kagune;
    string[] ICompanionHost.MotionNames => MotionNamesList;
    string[] ICompanionHost.ClipNames => ClipNamesList;
    int ICompanionHost.MotionIndex => motion;
    bool ICompanionHost.Paused => paused;
    bool ICompanionHost.HasAudio => motionAudio != null;
    bool ICompanionHost.PanelCollapsed => panelCollapsed;

    void Start()
    {
        motionAudio = GetComponent<AudioSource>();
        var root = GetComponent<UIDocument>()!.rootVisualElement!;

        // 1. Discover and construct all available CharacterActors (Main, Anime, and any future specs).
        foreach (var spec in CharacterActor.DefaultSpecs)
        {
            if (CharacterActor.TryCreate(spec) is { } actor)
                actors.Add(actor);
        }
        if (actors.Count == 0)
            throw new InvalidOperationException("В сцене не найден ни один персонаж CharacterStudio.");

        // 2. Register physics & pose-driven garment folds for every actor.
        dynamics = new CharacterDynamics();
        folds = new PoseFolds(MainActor.Rig, MainActor.Garments, MainActor.Shapes);
        for (int i = 0; i < actors.Count; i++)
        {
            dynamics.RegisterActor(i, actors[i]);
            if (i > 0) folds.AddCharacter(actors[i].Rig, actors[i].Garments, actors[i].Shapes);
            actors[i].Root.SetActive(i == 0);
        }

        // 3. Cache studio shell UI elements.
        inspectorPanel = root.Q<VisualElement>("inspector")!;
        topbarPanel = root.Q<VisualElement>("topbar")!;
        viewbarPanel = root.Q<VisualElement>("viewbar")!;
        hintBar = root.Q<VisualElement>("hintbar")!;
        hairBlock = root.Q<VisualElement>("hairBlock")!;
        stockingTools = root.Q<VisualElement>("stockingTools")!;
        expandPanelButton = root.Q<Button>("expandPanel")!;
        pauseButton = root.Q<Button>("pause")!;
        mendButton = root.Q<Button>("mend")!;
        pageTitleLabel = root.Q<Label>("pageTitle")!;
        motionLabel = root.Q<Label>("motion")!;
        heightLabel = root.Q<Label>("height")!;
        statusLabel = root.Q<Label>("status")!;
        hintText = root.Q<Label>("hint")!;
        softBreastLabel = root.Q<Label>("softBreastValue")!;
        softGluteLabel = root.Q<Label>("softGluteValue")!;
        heightSlider = root.Q<Slider>("heightSlider")!;
        breastSlider = root.Q<Slider>("softBreast")!;
        gluteSlider = root.Q<Slider>("softGlute")!;
        pages = new[] { "pageLook", "pageWardrobe", "pagePose", "pageEmotions", "pageSlots" }
            .Select(n => root.Q<VisualElement>(n)!).ToArray();

        // 4. Initialize central DyePalette and bind per-actor wardrobe UI + shared look colours.
        dyes = new DyePalette((coalesceKey, label) =>
        {
            Refresh();
            slots?.Commit(coalesceKey, label);
        });
        foreach (string key in new[] { "skin", "eyes", "brows", "nails", "hairColor", "kaguneColor" })
            dyes.Register(key);
        foreach (var actor in actors)
            actor.RegisterDyes(dyes);

        dyes.AddRow(root.Q<VisualElement>("skinColors")!, "skin", "Оттенок", DyePalette.SkinPresets);
        dyes.AddRow(root.Q<VisualElement>("hairColors")!, "hairColor", "Цвет", DyePalette.HairPresets);
        dyes.AddRow(root.Q<VisualElement>("kaguneColors")!, "kaguneColor", "Цвет", DyePalette.KagunePresets);
        dyes.AddRow(root.Q<VisualElement>("detailColors")!, "eyes", "Глаза", DyePalette.EyePresets);
        dyes.AddRow(root.Q<VisualElement>("detailColors")!, "brows", "Брови", Array.Empty<int>());
        dyes.AddRow(root.Q<VisualElement>("detailColors")!, "nails", "Ногти", DyePalette.NailPresets);

        foreach (var actor in actors)
        {
            actor.BindWardrobeUi(
                root, dyes,
                onChanged: (coalesce, label) =>
                {
                    Refresh();
                    slots?.Commit(coalesce, label);
                },
                onStatus: SetStatus,
                onStopPulling: () => pulling = false);
        }

        // 5. Wire shell controls (tabs, figure switch, tone, height, softness, mend, motion picker, accordions).
        tabs = new ChoiceGroup(root, "tabs", TabNames, ShowTab);
        root.Q<Button>("collapsePanel")!.clicked += () => SetPanelCollapsed(true);
        expandPanelButton.clicked += () => SetPanelCollapsed(false);
        HookAccordion(root, "togglePosePresets", "posePresetsBody", "Готовые позы", startOpen: true);
        HookAccordion(root, "toggleFacePresets", "facePresetsBody", "Пресеты эмоций", startOpen: true);
        HookAccordion(root, "toggleMocap", "mocapBody", "RGB Mocap (ARKit 52)", startOpen: false);

        var figureBlock = root.Q<VisualElement>("figureBlock")!;
        if (actors.Count > 1)
            figureChoice = new ChoiceGroup(root, "figureChoices", actors.Select(a => a.Spec.Label).ToArray(), ChooseFigure);
        else
            figureBlock.style.display = DisplayStyle.None;

        toneChoice = new ChoiceGroup(root, "toneChoices", SkinTones, i =>
        {
            tone = i;
            Refresh();
            slots?.Commit(label: "Тон кожи");
        });

        mendButton.clicked += () =>
        {
            pulling = false;
            ActiveActor.Stockings.Mend();
            Refresh();
            SetStatus("Чулки целые");
            string suffix = activeActorIndex == 0 ? "" : $" ({ActiveActor.Spec.Label})";
            slots?.Commit(label: "Зашить чулки" + suffix);
        };

        root.Q<Button>("motionPrev")!.clicked += () => StepMotion(-1, recordPoseExit: true);
        root.Q<Button>("motionNext")!.clicked += () => StepMotion(1, recordPoseExit: true);
        pauseButton.clicked += TogglePause;

        heightSlider.lowValue = .85f;
        heightSlider.highValue = 1.15f;
        heightSlider.RegisterValueChangedCallback<float>(e =>
        {
            ActiveActor.Height = e.newValue;
            SetHeight();
            Frame();
            slots?.ShowSaveState();
            slots?.Commit("slider:height", "Рост");
        });
        breastSlider.RegisterValueChangedCallback<float>(e =>
        {
            softBreast = e.newValue;
            SetSoftness();
            slots?.ShowSaveState();
            slots?.Commit("slider:softBreast", "Колыхание груди");
        });
        gluteSlider.RegisterValueChangedCallback<float>(e =>
        {
            softGlute = e.newValue;
            SetSoftness();
            slots?.ShowSaveState();
            slots?.Commit("slider:softGlute", "Колыхание ягодиц");
        });

        // 6. Initialize focused controllers.
        cameraRig = new CameraRig(GameObject.Find("Main Camera")!, root, hintBar, () => Frame());
        shading = new ShadingController(actors, root, ChooseShading);
        if (MainActor.Spec.HasKagune)
        {
            kagune = new KaguneController(MainActor, root, label =>
            {
                Refresh();
                slots?.Commit(label: label);
            });
        }

        // Turntable pointer surface & click-through overlays.
        foreach (string bar in new[] { "topbar", "viewbar", "hintbar", "companionBar" })
            root.Q<VisualElement>(bar)!.pickingMode = PickingMode.Ignore;
        hintBar.Q<Label>()!.pickingMode = PickingMode.Ignore;
        root.Q<VisualElement>("companionBar")!.Q<Label>()!.pickingMode = PickingMode.Ignore;

        var surface = root.Q<VisualElement>("turntableSurface")!;
        surface.RegisterCallback<PointerDownEvent>(e =>
        {
            if (e.button != 0) return;
            if (ActiveActor.Hosiery == 1 && !companion.Active)
            {
                var ray = cameraRig.PointerRay();
                if (ActiveActor.Stockings.Grab(ray.origin, ray.direction))
                {
                    pulling = true;
                    pullTorn = false;
                    return;
                }
            }
            cameraRig.BeginDrag(Input.mousePosition.x, Input.mousePosition.y);
        });
        surface.RegisterCallback<WheelEvent>(e =>
        {
            if (!companion.Active)
                cameraRig.HandleWheel(e.delta.y, e.position.y, ActiveActor, motion, ActiveInspectorWidth);
        });

        pose = new PoseController(
            actors, root,
            getActiveActor: () => ActiveActor,
            onEnterPoseBase: EnterPoseBase,
            onExitToAnimation: () => Play(),
            onRefreshStudio: Refresh,
            onCommitHistory: (coalesce, label) => { slots?.ShowSaveState(); slots?.Commit(coalesce, label); },
            onStatus: SetStatus);

        face = new FaceController(
            actors, root,
            getMotionLabel: () => MotionNamesList[motion],
            onFocusFaceCam: () => { cameraRig.FocusFace(); Refresh(); },
            onCommitHistory: (coalesce, label) => slots?.Commit(coalesce, label),
            onSaveStateChanged: () => slots?.ShowSaveState(),
            onStatus: SetStatus);

        slots = new SlotHistoryController(
            root, Pref,
            captureSnapshot: CaptureSnapshot,
            applySnapshot: ApplySnapshot,
            onShowSlotsTab: () => ShowTab(pages.Length - 1),
            onStatus: SetStatus);

        companion = new CompanionController(this, root, Pref);

        // 7. Wire the deterministic post-animation frame pipeline via LateStep.
        gameObject.AddComponent<LateStep>().Step = () =>
        {
            pose.Tick(ActiveActor, motion);
            folds.Tick();
            companion.TickLook();
            dynamics.Tick();
            FollowStockings();
            shading.Tick(ActiveActor, dyes);
            kagune?.Tick(ActiveActor, dyes);
            face.Tick(Time.deltaTime, paused);
        };

        Play();
        Refresh();
        ShowTab(0);
        SetPanelCollapsed(false);
        slots.Initialize();
        ApplyQaOverrideIfRequested();
    }

    void OnDestroy()
    {
        companion?.Dispose();
        motionAudio?.Stop();
        dynamics?.Dispose();
    }

    void Update()
    {
        if (cameraRig == null || slots == null) return;

        if (companion.Active)
        {
            companion.Tick();
            if (companion.NativeActive) return;
        }
        else if (Input.GetKeyDown(KeyCode.F9))
        {
            companion.SetActive(true);
            return;
        }

        slots.Tick(Time.unscaledDeltaTime, companion.Active);
        if (!companion.Active && Input.GetKeyDown(KeyCode.Tab))
            SetPanelCollapsed(!panelCollapsed);

        cameraRig.TickInput(ActiveActor, motion, ActiveInspectorWidth);
    }

    void SetStatus(string text) => statusLabel.text = text;

    void ShowTab(int index)
    {
        index = Math.Clamp(index, 0, pages.Length - 1);
        for (int i = 0; i < pages.Length; i++)
            pages[i].style.display = i == index ? DisplayStyle.Flex : DisplayStyle.None;
        tabs.Show(index);
        pageTitleLabel.text = TabNames[index];
        if (panelCollapsed) SetPanelCollapsed(false);
    }

    void SetPanelCollapsed(bool collapsed)
    {
        panelCollapsed = collapsed;
        inspectorPanel.style.display = (!companion.Active && !collapsed) ? DisplayStyle.Flex : DisplayStyle.None;
        expandPanelButton.style.display = collapsed ? DisplayStyle.Flex : DisplayStyle.None;
        float left = collapsed ? 12f : InspectorWidth;
        topbarPanel.style.left = left;
        viewbarPanel.style.left = left;
        hintBar.style.left = left;
        Frame();
    }

    static void HookAccordion(VisualElement root, string buttonId, string bodyId, string title, bool startOpen)
    {
        var btn = root.Q<Button>(buttonId);
        var body = root.Q<VisualElement>(bodyId);
        if (btn == null || body == null) return;
        bool open = startOpen;
        void Sync()
        {
            body.style.display = open ? DisplayStyle.Flex : DisplayStyle.None;
            btn.text = (open ? "- " : "+ ") + title;
        }
        btn.clicked += () => { open = !open; Sync(); };
        Sync();
    }

    public void StopStockingPull() => pulling = false;

    public void ChooseFigure(int index)
    {
        index = Math.Clamp(index, 0, actors.Count - 1);
        if (index == activeActorIndex) return;
        ShowFigure(index);
        Play();
        Refresh();
        SetStatus("");
        slots?.Commit(label: "Персонаж: " + ActiveActor.Spec.Label);
    }

    void ShowFigure(int index)
    {
        activeActorIndex = Math.Clamp(index, 0, actors.Count - 1);
        pulling = false;
        cameraRig.ResetZoomAndPan();
        for (int i = 0; i < actors.Count; i++)
            actors[i].Root.SetActive(i == activeActorIndex);
    }

    public void ChooseShading(int index)
    {
        shading.SetShading(index, kagune);
        shading.Tick(ActiveActor, dyes);
        Refresh();
        slots?.Commit(label: "Стиль: " + ShadingController.StyleNames[shading.Shading]);
    }

    public void ChooseKagune(int index)
    {
        if (kagune == null) return;
        kagune.Choice = Math.Clamp(index, 0, KaguneController.Options.Length - 1);
        Refresh();
        slots?.Commit(label: "Кагуне");
    }

    public void SelectMotion(int index)
    {
        motion = Math.Clamp(index, 0, ClipNamesList.Length - 1);
        pose.ExitForMotion(ActiveActor);
        Play();
        Refresh();
    }

    public void StepMotion(int delta) => StepMotion(delta, recordPoseExit: false);

    void StepMotion(int delta, bool recordPoseExit)
    {
        motion = (motion + ClipNamesList.Length + delta) % ClipNamesList.Length;
        bool exitedPose = pose.ExitForMotion(ActiveActor);
        if (exitedPose && recordPoseExit)
            slots?.Commit(label: "Анимация");
        Play();
        Refresh();
        companion?.RefreshBar();
    }

    public void TogglePause()
    {
        paused = !paused;
        ActiveActor.Animator.speed = (paused || pose.Enabled) ? 0f : 1f;
        UpdateMotionAudioPause();
        Refresh();
        companion?.RefreshBar();
    }

    public void ApplyAudioMute()
    {
        if (motionAudio != null)
            motionAudio.mute = paused || (companion != null && companion.Active && companion.Muted);
    }

    void SyncMotionAudio()
    {
        if (motionAudio == null) return;
        motionAudio.Stop();
        motionAudio.pitch = 1f;
        ApplyAudioMute();
        if (!paused && MotionAudioClips.TryGetValue(ClipNamesList[motion], out string? clipGuid) && clipGuid != null)
        {
            if (motionAudio.clip != clipGuid) motionAudio.clip = clipGuid;
            motionAudio.Play();
        }
    }

    void UpdateMotionAudioPause()
    {
        if (motionAudio == null) return;
        if (!MotionHasAudio) { motionAudio.Stop(); return; }
        if (paused)
        {
            if (motionAudio.isPlaying)
            {
                motionAudio.pitch = 0f;
                motionAudio.mute = true;
            }
        }
        else
        {
            motionAudio.pitch = 1f;
            ApplyAudioMute();
            if (!motionAudio.isPlaying) SyncMotionAudio();
        }
    }

    void EnterPoseBase()
    {
        motionAudio?.Stop();
        dynamics.Reset();
        ActiveActor.Animator.Play("Idle", 0f);
        ActiveActor.Animator.speed = 0f;
    }

    void Play(float at = 0f)
    {
        if (pose.Enabled)
        {
            pose.EnterPoseBase(ActiveActor);
            return;
        }
        dynamics.Reset();
        ActiveActor.Animator.Play(ClipNamesList[motion], at);
        ActiveActor.Animator.speed = paused ? 0f : 1f;
        SyncMotionAudio();
        face.SyncMotionFace(ClipNamesList[motion], at);
    }

    void SetHeight()
    {
        dynamics.SetPlayback(paused, actors);
        float s = ActiveActor.Size;
        ActiveActor.Root.transform.localScale = new float3(s, s, s);
        heightLabel.text = ((int)MathF.Round(s * 100f)) + " см";
        kagune?.UpdateScaleAndPause(dyes, paused);
    }

    void SetSoftness()
    {
        dynamics.SetSoftness(softBreast, softGlute);
        softBreastLabel.text = (int)MathF.Round(softBreast * 100f) + " %";
        softGluteLabel.text = (int)MathF.Round(softGlute * 100f) + " %";
        breastSlider.SetValueWithoutNotify(softBreast);
        gluteSlider.SetValueWithoutNotify(softGlute);
    }

    public void Frame()
    {
        if (companion != null && companion.Active)
            companion.Frame();
        else
            cameraRig.FrameStudio(ActiveActor, motion, ActiveInspectorWidth);
    }

    public void Refresh()
    {
        SetSoftness();

        var skinTint = dyes.Get("skin") * (tone switch
        {
            1 => new Color(.83f, .61f, .48f, 1f),
            2 => new Color(.43f, .25f, .19f, 1f),
            _ => Color.white,
        });

        for (int i = 0; i < actors.Count; i++)
        {
            bool isActive = i == activeActorIndex;
            actors[i].SetWardrobeUiVisible(isActive);
            actors[i].ApplyAppearance(dyes, skinTint, isActive);
        }

        dynamics.Dress();

        // Update Look-tab visibility based on active actor capabilities.
        figureChoice?.Show(activeActorIndex);
        toneChoice.Show(tone);
        shading.SyncUi();
        hairBlock.style.display = ActiveActor.HasHairStyles ? DisplayStyle.Flex : DisplayStyle.None;
        dyes.SetRowVisible("brows", ActiveActor.Spec.HasBrowsDye);
        dyes.SetRowVisible("nails", ActiveActor.Spec.HasNailsDye);

        // Shared stocking tools & stage hint follow the active actor.
        bool wearingStockings = ActiveActor.Hosiery == 1;
        stockingTools.style.display = wearingStockings ? DisplayStyle.Flex : DisplayStyle.None;
        mendButton.SetEnabled(ActiveActor.Stockings.Tears > 0);
        hintText.text = (wearingStockings ? "Тяните чулок — порвать  ·  мимо — поворот" : "Тяните модель — поворот")
            + "  ·  колесо — масштаб  ·  при увеличении тяните вверх и вниз";

        dyes.SyncSelectionHighlight();
        kagune?.Refresh(ActiveActor, dyes, paused);

        motionLabel.text = MotionNamesList[motion];
        heightSlider.SetValueWithoutNotify(ActiveActor.Height);
        SetHeight();
        pauseButton.text = paused ? "Продолжить" : "Пауза";
        Frame();
        slots?.ShowSaveState();
    }

    void FollowStockings()
    {
        if (pulling)
        {
            if (Input.GetMouseButton(0))
            {
                var ray = cameraRig.PointerRay();
                ActiveActor.Stockings.Drag(ray.origin, ray.direction);
            }
            else
            {
                EndPull();
            }
        }

        float dt = Time.unscaledDeltaTime;
        foreach (var actor in actors)
            actor.TickStockingsAndPress(dt);

        if (!pulling) return;
        var st = ActiveActor.Stockings;
        if (st.Torn && !pullTorn)
        {
            pullTorn = true;
            mendButton.SetEnabled(true);
        }
        SetStatus(st.Torn ? "Чулок порван — тяните дальше" : $"Чулок тянется · {(int)MathF.Round(st.Strain * 100f)} %");
    }

    void EndPull()
    {
        pulling = false;
        ActiveActor.Stockings.Release();
        SetStatus(pullTorn ? "Чулок порван" : "");
        slots?.ShowSaveState();
        if (pullTorn)
        {
            string suffix = activeActorIndex == 0 ? "" : $" ({ActiveActor.Spec.Label})";
            slots?.Commit(label: "Порван чулок" + suffix);
        }
    }

    string BuildLookSummary()
    {
        string summary = $"{ActiveActor.Spec.Label} · {ActiveActor.BuildOutfitSummary()}";
        return pose.Enabled ? summary + " · поза" : summary;
    }

    StudioSnapshot CaptureSnapshot()
    {
        var main = MainActor;
        var sec = SecondActor;
        var snap = new StudioSnapshot
        {
            Version = 1,
            Summary = BuildLookSummary(),
            Figure = activeActorIndex,
            Shading = shading.Shading,
            Height = main.Height,
            SoftBreast = softBreast,
            SoftGlute = softGlute,
            Tone = tone,
            HairId = main.ChosenHairId(),
            KaguneChoice = kagune?.Choice ?? 0,
            KaguneMove = kagune?.Move ?? 0,
            TopId = main.ChosenTopId(),
            BottomId = main.ChosenBottomId(),
            Underwear = main.Underwear,
            Hosiery = main.Hosiery,
            Palette = main.Palette,
            StockingsTears = main.Stockings.Save(),
            SecondHeight = sec?.Height ?? 1f,
            SecondTop = sec?.Top ?? 0,
            SecondBottom = sec?.Bottom ?? 0,
            SecondTopId = sec?.ChosenTopId() ?? "",
            SecondBottomId = sec?.ChosenBottomId() ?? "",
            SecondUnderwear = sec?.Underwear ?? 0,
            SecondHosiery = sec?.Hosiery ?? 0,
            SecondPalette = sec?.Palette ?? 0,
            SecondStockingsTears = sec?.Stockings.Save() ?? "",
            MotionClip = ClipNamesList[motion],
            View = cameraRig.View,
            Angle = cameraRig.Angle,
        };

        main.ExportShapesTo(snap.Shapes);
        sec?.ExportShapesTo(snap.SecondShapes);
        dyes.ExportTo(snap.Dyes);
        face.ExportTo(snap);
        pose.ExportTo(snap);
        return snap;
    }

    void ApplySnapshot(StudioSnapshot snap, bool restoreFraming)
    {
        int previousFigure = activeActorIndex;

        var main = MainActor;
        main.Top = main.TopPosition(snap.TopId);
        main.Bottom = main.BottomPosition(snap.BottomId);
        main.Palette = Math.Clamp(snap.Palette, 0, CharacterActor.Palettes.Length - 1);
        tone = Math.Clamp(snap.Tone, 0, SkinTones.Length - 1);
        main.Height = Math.Clamp(float.IsFinite(snap.Height) ? snap.Height : 1f, 0.85f, 1.15f);
        softBreast = Math.Clamp(float.IsFinite(snap.SoftBreast) ? snap.SoftBreast : DefaultBreast, 0f, 1f);
        softGlute = Math.Clamp(float.IsFinite(snap.SoftGlute) ? snap.SoftGlute : DefaultGlute, 0f, 1f);
        main.SetHairById(snap.HairId);
        main.Underwear = Math.Clamp(snap.Underwear, 0, CharacterActor.UnderwearOptions.Length - 1);
        pulling = false;
        main.Hosiery = Math.Clamp(snap.Hosiery, 0, CharacterActor.StockingOptions.Length - 1);
        main.Stockings.Restore(snap.StockingsTears);
        main.ApplyShapesFrom(snap.Shapes);

        dyes.ImportFrom(snap.Dyes);

        if (SecondActor is { } sec)
        {
            sec.Height = Math.Clamp(float.IsFinite(snap.SecondHeight) ? snap.SecondHeight : 1f, 0.85f, 1.15f);
            sec.Top = !string.IsNullOrEmpty(snap.SecondTopId)
                ? sec.TopPosition(snap.SecondTopId)
                : (snap.SecondTop == 0 && sec.TopItems.Length > 0 ? 0 : sec.TopItems.Length);
            sec.Bottom = !string.IsNullOrEmpty(snap.SecondBottomId)
                ? sec.BottomPosition(snap.SecondBottomId)
                : (snap.SecondBottom == 0 && sec.BottomItems.Length > 0 ? 0 : sec.BottomItems.Length);
            sec.Underwear = Math.Clamp(snap.SecondUnderwear, 0, CharacterActor.UnderwearOptions.Length - 1);
            sec.Hosiery = Math.Clamp(snap.SecondHosiery, 0, CharacterActor.StockingOptions.Length - 1);
            sec.Palette = Math.Clamp(snap.SecondPalette, 0, CharacterActor.Palettes.Length - 1);
            sec.Stockings.Restore(snap.SecondStockingsTears);
            sec.ApplyShapesFrom(snap.SecondShapes);
        }

        int targetFigure = Math.Clamp(snap.Figure, 0, actors.Count - 1);
        if (targetFigure != previousFigure)
            ShowFigure(targetFigure);

        if (kagune != null)
        {
            kagune.Choice = Math.Clamp(snap.KaguneChoice, 0, KaguneController.Options.Length - 1);
            kagune.Move = Math.Clamp(snap.KaguneMove, 0, KaguneController.Moves.Length - 1);
        }
        shading.SetShading(Math.Clamp(snap.Shading, 0, ShadingController.StyleNames.Length - 1), kagune);
        shading.Tick(ActiveActor, dyes);

        face.ImportFrom(snap);

        if (restoreFraming)
        {
            int clipIndex = Array.FindIndex(ClipNamesList, c => c.Equals(snap.MotionClip, StringComparison.OrdinalIgnoreCase));
            if (clipIndex >= 0) motion = clipIndex;
            cameraRig.View = Math.Clamp(snap.View, 0, CameraRig.ViewNames.Length - 1);
            cameraRig.Angle = float.IsFinite(snap.Angle) ? snap.Angle : -14f;
            cameraRig.ResetZoomAndPan();
        }

        bool wasCustomPose = pose.Enabled;
        pose.ImportFrom(snap, ActiveActor);
        if (pose.Enabled)
            pose.EnterPoseBase(ActiveActor);
        else if (restoreFraming || wasCustomPose || targetFigure != previousFigure)
            Play();

        Refresh();
        foreach (var actor in actors) actor.SyncGarmentSliders();
        pose.SyncUi();
    }

    // Automated headless QA hook via CHARSTUDIO_FACE_QA environment variable.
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
            if (k == "view" && int.TryParse(v, out int vi)) { cameraRig.View = Math.Clamp(vi, 0, CameraRig.ViewNames.Length - 1); cameraRig.ResetZoomAndPan(); }
            else if (k == "tab" && int.TryParse(v, out int ti)) ShowTab(Math.Clamp(ti, 0, pages.Length - 1));
            else if (k == "panel") SetPanelCollapsed(v == "0" || v.Equals("false", StringComparison.OrdinalIgnoreCase));
            else if (k == "figure" && int.TryParse(v, out int fi)) ShowFigure(Math.Clamp(fi, 0, actors.Count - 1));
            else if (k == "top") ActiveActor.Top = v.Equals("none", StringComparison.OrdinalIgnoreCase) ? ActiveActor.TopItems.Length : ActiveActor.TopPosition(v);
            else if (k == "bottom") ActiveActor.Bottom = v.Equals("none", StringComparison.OrdinalIgnoreCase) ? ActiveActor.BottomItems.Length : ActiveActor.BottomPosition(v);
            else if (k == "hosiery" && int.TryParse(v, out int hi)) ActiveActor.Hosiery = Math.Clamp(hi, 0, CharacterActor.StockingOptions.Length - 1);
            else if (k == "underwear" && int.TryParse(v, out int ui)) ActiveActor.Underwear = Math.Clamp(ui, 0, CharacterActor.UnderwearOptions.Length - 1);
            else if (k == "shading" && int.TryParse(v, out int si)) shading.SetShading(Math.Clamp(si, 0, ShadingController.StyleNames.Length - 1), kagune);
            else if (k == "angle" && float.TryParse(v, NumberStyles.Float, CultureInfo.InvariantCulture, out float a)) cameraRig.Angle = a;
            else if (k == "motion")
            {
                int mi = Array.FindIndex(ClipNamesList, c => c.Equals(v, StringComparison.OrdinalIgnoreCase));
                if (mi >= 0) qaMotion = mi;
            }
            else if (k == "at" && float.TryParse(v, NumberStyles.Float, CultureInfo.InvariantCulture, out float atSec)) qaAt = MathF.Max(0f, atSec);
            else if (k == "pause") qaPause = v == "1" || v.Equals("true", StringComparison.OrdinalIgnoreCase);
            else if (k == "preset" && int.TryParse(v, out int pi)) face.ApplyPreset(pi);
            else if (k == "posePreset" && int.TryParse(v, out int ppi)) pose.ApplyPreset(ppi, recordHistory: true);
            else if (k == "poseReset" && v == "1") pose.ResetAll(exitCustomMode: true, recordHistory: true);
            else if (k == "saveSlot" && int.TryParse(v, out int ssi)) { slots.SelectSlot(ssi - 1); slots.SaveActiveSlot(); }
            else if (k == "loadSlot" && int.TryParse(v, out int lsi)) { slots.SelectSlot(lsi - 1); slots.LoadActiveSlot(); }
            else if (k == "undo" && v == "1") slots.Undo();
            else if (k == "redo" && v == "1") slots.Redo();
            else if (k == "mocap" && float.TryParse(v, NumberStyles.Float, CultureInfo.InvariantCulture, out float mt)) face.StartMocapAt(mt);
            else
            {
                int idx = FaceCatalog.IndexOfIgnoreCase(k);
                if (idx >= 0 && float.TryParse(v, NumberStyles.Float, CultureInfo.InvariantCulture, out float w))
                    face.SetManualWeight(idx, w);
            }
        }
        if (qaMotion >= 0)
        {
            motion = qaMotion;
            paused = qaPause;
            float normAt = 0f;
            if (qaAt > 0f)
            {
                normAt = face.TryGetMotionClipDuration(ClipNamesList[motion], out float dur)
                    ? (qaAt % dur) / dur
                    : Math.Clamp(qaAt, 0f, 1f);
            }
            dynamics.Reset();
            ActiveActor.Animator.Play(ClipNamesList[motion], normAt);
            ActiveActor.Animator.speed = paused ? 0f : 1f;
            SyncMotionAudio();
            face.SyncMotionFace(ClipNamesList[motion], qaAt);
        }
        else if (qaPause)
        {
            paused = true;
            ActiveActor.Animator.speed = 0f;
        }
        face.SyncSliders();
        face.ApplyAll();
        Refresh();
    }
}
