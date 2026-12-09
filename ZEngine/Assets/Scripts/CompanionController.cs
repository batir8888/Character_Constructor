#nullable enable
using System;
using System.Collections.Generic;
using ZEngine;
using ZEngine.UIElements;

// Narrow host contract between CompanionController and CharacterStudio.
internal interface ICompanionHost
{
    CharacterActor ActiveActor { get; }
    IReadOnlyList<CharacterActor> Actors { get; }
    int ActiveActorIndex { get; }
    CameraRig Camera { get; }
    DyePalette Dyes { get; }
    ShadingController Shading { get; }
    KaguneController? Kagune { get; }
    string[] MotionNames { get; }
    string[] ClipNames { get; }
    int MotionIndex { get; }
    bool Paused { get; }
    bool HasAudio { get; }
    bool PanelCollapsed { get; }

    void StopStockingPull();
    void ApplyAudioMute();
    void ChooseFigure(int index);
    void ChooseShading(int index);
    void ChooseKagune(int index);
    void SelectMotion(int index);
    void StepMotion(int delta);
    void TogglePause();
    void Frame();
    void Refresh();
}

// Desktop companion mode controller: manages the studio <-> companion transition,
// cursor-following head tracking, click reactions, native Windows layered overlay,
// system tray context menu, and persistent companion preferences.
internal sealed class CompanionController : IDisposable
{
    const int BaseWidth = 740, BaseHeight = 680;
    const float MinScale = 0.55f, MaxScale = 1.65f;
    const float FeetNormY = 0.85f, HeadNormY = 0.36f;
    const int WarmupFrames = 2;

    const int CmdReturnStudio = 100;
    const int CmdPause = 101;
    const int CmdMute = 102;
    const int CmdTopmost = 103;
    const int CmdLookAtCursor = 104;
    const int CmdClickThrough = 105;
    const int CmdEcoFps = 106;
    const int CmdResetTurn = 107;
    const int CmdSnapCorner = 108;
    const int CmdWave = 109;
    const int CmdQuit = 110;
    const int CmdScaleSmall = 120, CmdScaleMedium = 121, CmdScaleLarge = 122;
    const int CmdMotionBase = 200;
    const int CmdFigureBase = 300;
    const int CmdShadingBase = 320;
    const int CmdKaguneBase = 340;

    readonly ICompanionHost host;
    readonly string prefPrefix;
    readonly GameObject? studioEnvironment;
    readonly VisualElement inspectorPanel, topbarPanel, viewbarPanel, hintBar, companionBar, turntableElement;
    readonly Label motionLabel, noteLabel;
    readonly Button pauseButton, lookButton;

    CompanionWindow? window;
    bool topmost = true;
    bool lookAtCursor = true;
    bool clickThrough;
    bool muted;
    bool ecoFps;
    float scale = 1f;
    float companionAngle = -12f;
    int posX = int.MinValue, posY = int.MinValue;
    int skipFrames;

    // Saved studio state to restore cleanly when returning to studio mode.
    bool savedEnvActive = true;
    CameraClearFlags savedClearFlags = CameraClearFlags.Skybox;
    Color savedBackgroundColor = Color.black;
    int savedView;
    float savedZoom = 1f, savedPan, savedStudioAngle = -14f;
    int savedTargetFrameRate = -1;
    int savedVSyncCount = 1;

    float lookYaw, lookPitch;
    float waveReturnTimer;
    int waveReturnMotion = -1;

    internal bool Active { get; private set; }
    internal bool NativeActive { get; private set; }
    internal bool Muted => muted;

    int PixelWidth => (int)MathF.Round(BaseWidth * scale);
    int PixelHeight => (int)MathF.Round(BaseHeight * scale);

    internal CompanionController(ICompanionHost host, VisualElement root, string prefPrefix)
    {
        this.host = host;
        this.prefPrefix = prefPrefix;
        studioEnvironment = GameObject.Find("Studio Environment");

        inspectorPanel = root.Q<VisualElement>("inspector")!;
        topbarPanel = root.Q<VisualElement>("topbar")!;
        viewbarPanel = root.Q<VisualElement>("viewbar")!;
        hintBar = root.Q<VisualElement>("hintbar")!;
        turntableElement = root.Q<VisualElement>("turntableSurface")!;
        companionBar = root.Q<VisualElement>("companionBar")!;
        motionLabel = root.Q<Label>("companionMotion")!;
        noteLabel = root.Q<Label>("companionNote")!;
        pauseButton = root.Q<Button>("companionPause")!;
        lookButton = root.Q<Button>("companionLook")!;

        root.Q<Button>("companion")!.clicked += () => SetActive(true);
        root.Q<Button>("companionBack")!.clicked += () => SetActive(false);
        root.Q<Button>("companionMotionPrev")!.clicked += () => { ClearWaveReturn(); host.StepMotion(-1); RefreshBar(); };
        root.Q<Button>("companionMotionNext")!.clicked += () => { ClearWaveReturn(); host.StepMotion(1); RefreshBar(); };
        pauseButton.clicked += () => { host.TogglePause(); RefreshBar(); };
        lookButton.clicked += () =>
        {
            lookAtCursor = !lookAtCursor;
            SavePrefs();
            RefreshBar();
        };
        root.Q<Button>("companionWave")!.clicked += ReactClick;

        companionBar.style.display = DisplayStyle.None;
        LoadPrefs();

        string cmdLine = Environment.CommandLine ?? "";
        if (cmdLine.Contains("--companion", StringComparison.OrdinalIgnoreCase)
            || Array.Exists(Environment.GetCommandLineArgs(), a => string.Equals(a, "--companion", StringComparison.OrdinalIgnoreCase)))
        {
            SetActive(true);
        }
    }

    internal void SetActive(bool enable)
    {
        if (enable == Active) return;
        if (enable) Enter();
        else Exit();
    }

    void ClearWaveReturn()
    {
        waveReturnTimer = 0f;
        waveReturnMotion = -1;
    }

    void Enter()
    {
        var cam = host.Camera.Camera;
        savedEnvActive = studioEnvironment?.activeSelf ?? true;
        savedClearFlags = cam.clearFlags;
        savedBackgroundColor = cam.backgroundColor;
        savedView = host.Camera.View;
        savedZoom = host.Camera.Zoom;
        savedPan = host.Camera.Pan;
        savedStudioAngle = host.Camera.Angle;
        savedTargetFrameRate = Application.targetFrameRate;
        savedVSyncCount = QualitySettings.vSyncCount;

        host.StopStockingPull();
        host.Camera.StopDrag();
        ClearWaveReturn();

        Active = true;
        NativeActive = false;
        host.Camera.Angle = companionAngle;
        host.Camera.ResetZoomAndPan();

        if (studioEnvironment != null) studioEnvironment.SetActive(false);
        inspectorPanel.style.display = DisplayStyle.None;
        topbarPanel.style.display = DisplayStyle.None;
        viewbarPanel.style.display = DisplayStyle.None;
        hintBar.style.display = DisplayStyle.None;

        host.ApplyAudioMute();

        if (CompanionWindow.Supported)
        {
            window ??= new CompanionWindow();
            if (posX == int.MinValue || posY == int.MinValue)
                PlaceInDefaultCorner();

            if (window.Enter(PixelWidth, PixelHeight, posX, posY, topmost, clickThrough, out string? err))
            {
                NativeActive = true;
                skipFrames = WarmupFrames;
                companionBar.style.display = DisplayStyle.None;
                turntableElement.style.display = DisplayStyle.None;
                ApplyFrameCap();
            }
            else if (!string.IsNullOrEmpty(err))
            {
                Debug.LogWarning("DesktopCompanion: " + err);
            }
        }

        if (!NativeActive)
        {
            companionBar.style.display = DisplayStyle.Flex;
            turntableElement.style.display = DisplayStyle.Flex;
            noteLabel.text = Application.isEditor
                ? "Предпросмотр компаньона · прозрачное окно поверх рабочего стола активно в Windows-приложении"
                : "Режим компаньона · тяните модель для поворота, Esc — вернуться в студию";
            RefreshBar();
        }

        host.Frame();
    }

    void Exit()
    {
        if (!Active) return;
        companionAngle = host.Camera.Angle;
        ClearWaveReturn();
        lookYaw = lookPitch = 0f;

        if (NativeActive && window != null)
        {
            posX = window.X;
            posY = window.Y;
            window.Exit();
        }
        SavePrefs();

        Active = false;
        NativeActive = false;

        Application.targetFrameRate = savedTargetFrameRate;
        QualitySettings.vSyncCount = savedVSyncCount;
        host.ApplyAudioMute();

        var cam = host.Camera.Camera;
        cam.clearFlags = savedClearFlags;
        cam.backgroundColor = savedBackgroundColor;
        if (studioEnvironment != null) studioEnvironment.SetActive(savedEnvActive);

        inspectorPanel.style.display = host.PanelCollapsed ? DisplayStyle.None : DisplayStyle.Flex;
        topbarPanel.style.display = DisplayStyle.Flex;
        viewbarPanel.style.display = DisplayStyle.Flex;
        turntableElement.style.display = DisplayStyle.Flex;
        companionBar.style.display = DisplayStyle.None;

        host.Camera.View = savedView;
        host.Camera.Zoom = savedZoom;
        host.Camera.Pan = savedPan;
        host.Camera.Angle = savedStudioAngle;
        host.Refresh();
    }

    void ApplyFrameCap()
    {
        if (!NativeActive) return;
        QualitySettings.vSyncCount = ecoFps ? 0 : 1;
        Application.targetFrameRate = ecoFps ? 30 : 60;
    }

    void PlaceInDefaultCorner()
    {
        var (wx, wy, ww, wh) = CompanionWindow.GetWorkArea();
        posX = wx + ww - (int)MathF.Round(PixelWidth * 0.72f);
        posY = wy + wh - (int)MathF.Round(PixelHeight * FeetNormY);
    }

    internal CompanionWindow.KeyMode PickChromaKey()
    {
        var actor = host.ActiveActor;
        if (actor.HasVibrantGreen(host.Dyes))
            return CompanionWindow.KeyMode.Magenta;
        if (host.Kagune != null && host.Kagune.HasVibrantGreen(actor, host.Dyes))
            return CompanionWindow.KeyMode.Magenta;
        return CompanionWindow.KeyMode.Green;
    }

    internal void Frame() => host.Camera.FrameCompanion(host.ActiveActor, NativeActive, PickChromaKey());

    internal void RefreshBar()
    {
        if (!Active || NativeActive) return;
        motionLabel.text = host.MotionNames[host.MotionIndex];
        pauseButton.text = host.Paused ? "Продолжить" : "Пауза";
        lookButton.EnableInClassList("selected", lookAtCursor);
    }

    void ReactClick()
    {
        if (host.Paused) host.TogglePause();
        int waveIndex = Array.IndexOf(host.ClipNames, "Wave");
        if (waveIndex < 0) return;
        if (host.MotionIndex != waveIndex)
        {
            waveReturnMotion = host.MotionIndex;
            waveReturnTimer = 2.6f;
            host.SelectMotion(waveIndex);
            RefreshBar();
        }
        else
        {
            waveReturnTimer = 2.6f;
            host.SelectMotion(waveIndex);
        }
    }

    internal void Tick()
    {
        if (!Active) return;

        if (waveReturnTimer > 0 && !host.Paused)
        {
            waveReturnTimer -= Time.unscaledDeltaTime;
            if (waveReturnTimer <= 0 && waveReturnMotion >= 0 && waveReturnMotion < host.MotionNames.Length)
            {
                int prev = waveReturnMotion;
                waveReturnMotion = -1;
                host.SelectMotion(prev);
                RefreshBar();
            }
        }

        if (!NativeActive)
        {
            if (Input.GetKeyDown(KeyCode.Escape) || Input.GetKeyDown(KeyCode.F9))
            {
                SetActive(false);
                return;
            }
            if (Input.GetKeyDown(KeyCode.Space)) { host.TogglePause(); RefreshBar(); }
            return;
        }

        var win = window!;
        if (win.PendingHotKey)
        {
            win.PendingHotKey = false;
            if (clickThrough)
            {
                clickThrough = false;
                win.SetClickThrough(false);
                SavePrefs();
            }
            else
            {
                SetActive(false);
                return;
            }
        }

        if (win.PendingExit)
        {
            win.PendingExit = false;
            SetActive(false);
            return;
        }

        if (win.PendingPause)
        {
            win.PendingPause = false;
            host.TogglePause();
        }

        if (win.PendingMotionStep != 0)
        {
            int step = win.PendingMotionStep;
            win.PendingMotionStep = 0;
            ClearWaveReturn();
            host.StepMotion(step);
        }

        if (win.PendingTurnDelta != 0)
        {
            host.Camera.Angle += win.PendingTurnDelta;
            companionAngle = host.Camera.Angle;
            win.PendingTurnDelta = 0;
            host.Camera.RotateStand(host.ActiveActor);
        }

        if (win.PendingWheelDelta != 0)
        {
            int wheel = win.PendingWheelDelta;
            win.PendingWheelDelta = 0;
            float steps = wheel / 120f;
            float nextScale = Math.Clamp(scale * MathF.Pow(1.08f, steps), MinScale, MaxScale);
            if (MathF.Abs(nextScale - scale) > 0.005f)
            {
                scale = nextScale;
                skipFrames = WarmupFrames;
                win.Resize(PixelWidth, PixelHeight);
                SavePrefs();
            }
        }

        if (win.PendingPositionChanged)
        {
            win.PendingPositionChanged = false;
            posX = win.X;
            posY = win.Y;
            SavePrefs();
        }

        if (win.PendingMenu)
        {
            win.PendingMenu = false;
            win.ShowContextMenu(win.PendingMenuX, win.PendingMenuY, BuildMenu());
        }

        int cmd = win.TakeMenuCommand();
        if (cmd != 0)
        {
            HandleCommand(cmd);
            if (!Active) return;
        }

        if (skipFrames > 0) skipFrames--;
        else win.Present(PickChromaKey());
    }

    internal void TickLook()
    {
        if (!Active || host.Paused) return;
        var head = host.ActiveActor.HeadBone;
        var neck = host.ActiveActor.NeckBone;
        if (head == null) return;

        float targetYaw = 0f, targetPitch = 0f;
        if (lookAtCursor)
        {
            string clip = host.ClipNames[host.MotionIndex];
            float weight = clip == "HeadTurn" ? 0f : (clip == "Idle" || clip == "Wave" ? 1f : 0.28f);
            if (weight > 0f && TryGetLookOffset(out float dx, out float dy))
            {
                targetYaw = Math.Clamp(-dx / 420f, -1f, 1f) * 28f * weight;
                targetPitch = Math.Clamp(-dy / 360f, -1f, 1f) * 16f * weight;
            }
        }

        float blend = 1f - MathF.Exp(-Math.Max(0.001f, Time.unscaledDeltaTime) * 8f);
        lookYaw += (targetYaw - lookYaw) * blend;
        lookPitch += (targetPitch - lookPitch) * blend;
        if (MathF.Abs(lookYaw) < 0.05f && MathF.Abs(lookPitch) < 0.05f) return;

        var camTr = host.Camera.Transform;
        float3 upAxis = math.mul(camTr.rotation, new float3(0f, 1f, 0f));
        float3 rightAxis = math.mul(camTr.rotation, new float3(1f, 0f, 0f));

        if (neck != null)
        {
            quaternion qNeck = math.mul(
                quaternion.AxisAngle(upAxis, lookYaw * 0.35f * math.TORADIANS),
                quaternion.AxisAngle(rightAxis, lookPitch * 0.35f * math.TORADIANS));
            neck.rotation = math.mul(qNeck, neck.rotation);
        }
        quaternion qHead = math.mul(
            quaternion.AxisAngle(upAxis, lookYaw * 0.65f * math.TORADIANS),
            quaternion.AxisAngle(rightAxis, lookPitch * 0.65f * math.TORADIANS));
        head.rotation = math.mul(qHead, head.rotation);
    }

    bool TryGetLookOffset(out float dx, out float dy)
    {
        if (NativeActive && window != null)
            return window.TryGetCursorOffset(0.5f, HeadNormY, out dx, out dy);

        float w = Math.Max(1f, Screen.width), h = Math.Max(1f, Screen.height);
        dx = Input.mousePosition.x - w * 0.5f;
        dy = (h * (1f - HeadNormY)) - Input.mousePosition.y;
        return true;
    }

    CompanionWindow.MenuEntry[] BuildMenu()
    {
        var motionItems = new CompanionWindow.MenuEntry[host.MotionNames.Length];
        for (int i = 0; i < host.MotionNames.Length; i++)
            motionItems[i] = new(CmdMotionBase + i, host.MotionNames[i], @checked: i == host.MotionIndex);

        var styleItems = new CompanionWindow.MenuEntry[ShadingController.StyleNames.Length];
        for (int i = 0; i < ShadingController.StyleNames.Length; i++)
            styleItems[i] = new(CmdShadingBase + i, ShadingController.StyleNames[i], @checked: i == host.Shading.Shading);

        var sizeItems = new CompanionWindow.MenuEntry[]
        {
            new(CmdScaleSmall, "Маленький (75 %)", @checked: scale < 0.88f),
            new(CmdScaleMedium, "Средний (100 %)", @checked: scale >= 0.88f && scale <= 1.18f),
            new(CmdScaleLarge, "Большой (135 %)", @checked: scale > 1.18f),
            CompanionWindow.MenuEntry.Divider,
            new(CmdResetTurn, "Сбросить поворот"),
            new(CmdSnapCorner, "В правый нижний угол"),
        };

        var items = new List<CompanionWindow.MenuEntry>
        {
            new(CmdReturnStudio, "Вернуться в студию (Esc / F9)"),
            CompanionWindow.MenuEntry.Divider,
            new(CmdWave, "Помахать рукой"),
            new("Движение", motionItems),
            new(CmdPause, host.Paused ? "Продолжить" : "Пауза"),
            new(CmdMute, "Звук танцев", @checked: !muted, enabled: host.HasAudio),
            CompanionWindow.MenuEntry.Divider,
        };

        if (host.Actors.Count > 1)
        {
            var figItems = new CompanionWindow.MenuEntry[host.Actors.Count];
            for (int i = 0; i < host.Actors.Count; i++)
                figItems[i] = new(CmdFigureBase + i, host.Actors[i].Spec.Label, @checked: i == host.ActiveActorIndex);
            items.Add(new("Персонаж", figItems));
        }

        items.Add(new("Стиль", styleItems));

        if (host.Kagune != null && host.ActiveActor.Spec.HasKagune)
        {
            var kaguneItems = new CompanionWindow.MenuEntry[KaguneController.Options.Length];
            for (int i = 0; i < KaguneController.Options.Length; i++)
                kaguneItems[i] = new(CmdKaguneBase + i, KaguneController.Options[i], @checked: i == host.Kagune.Choice);
            items.Add(new("Кагуне", kaguneItems));
        }

        items.Add(CompanionWindow.MenuEntry.Divider);
        items.Add(new(CmdTopmost, "Поверх всех окон", @checked: topmost));
        items.Add(new(CmdLookAtCursor, "Следить за курсором", @checked: lookAtCursor));
        items.Add(new(CmdClickThrough, "Сквозь клики (Ctrl+Shift+F9)", @checked: clickThrough));
        items.Add(new(CmdEcoFps, "Экономный режим (30 FPS)", @checked: ecoFps));
        items.Add(new("Размер и положение", sizeItems));
        items.Add(CompanionWindow.MenuEntry.Divider);
        items.Add(new(CmdQuit, "Выход"));
        return items.ToArray();
    }

    void HandleCommand(int cmd)
    {
        if (cmd >= CmdMotionBase && cmd < CmdMotionBase + host.MotionNames.Length)
        {
            ClearWaveReturn();
            host.SelectMotion(cmd - CmdMotionBase);
            return;
        }
        if (cmd >= CmdFigureBase && cmd < CmdFigureBase + host.Actors.Count)
        {
            host.ChooseFigure(cmd - CmdFigureBase);
            return;
        }
        if (cmd >= CmdShadingBase && cmd < CmdShadingBase + ShadingController.StyleNames.Length)
        {
            host.ChooseShading(cmd - CmdShadingBase);
            return;
        }
        if (cmd >= CmdKaguneBase && cmd < CmdKaguneBase + KaguneController.Options.Length)
        {
            host.ChooseKagune(cmd - CmdKaguneBase);
            return;
        }

        switch (cmd)
        {
            case CmdReturnStudio: SetActive(false); break;
            case CmdWave: ReactClick(); break;
            case CmdPause: host.TogglePause(); break;
            case CmdMute: muted = !muted; host.ApplyAudioMute(); SavePrefs(); break;
            case CmdTopmost: topmost = !topmost; window?.SetTopmost(topmost); SavePrefs(); break;
            case CmdLookAtCursor: lookAtCursor = !lookAtCursor; SavePrefs(); break;
            case CmdClickThrough: clickThrough = !clickThrough; window?.SetClickThrough(clickThrough); SavePrefs(); break;
            case CmdEcoFps: ecoFps = !ecoFps; ApplyFrameCap(); SavePrefs(); break;
            case CmdScaleSmall: SetScale(0.75f); break;
            case CmdScaleMedium: SetScale(1.0f); break;
            case CmdScaleLarge: SetScale(1.35f); break;
            case CmdResetTurn:
                host.Camera.Angle = companionAngle = -12f;
                host.Camera.RotateStand(host.ActiveActor);
                SavePrefs();
                break;
            case CmdSnapCorner:
                PlaceInDefaultCorner();
                window?.SetPosition(posX, posY);
                SavePrefs();
                break;
            case CmdQuit:
                Dispose();
                Application.Quit();
                break;
        }
    }

    void SetScale(float value)
    {
        scale = Math.Clamp(value, MinScale, MaxScale);
        skipFrames = WarmupFrames;
        window?.Resize(PixelWidth, PixelHeight);
        SavePrefs();
    }

    void SavePrefs()
    {
        PlayerPrefs.SetInt(prefPrefix + "companion.topmost", topmost ? 1 : 0);
        PlayerPrefs.SetInt(prefPrefix + "companion.look", lookAtCursor ? 1 : 0);
        PlayerPrefs.SetInt(prefPrefix + "companion.muted", muted ? 1 : 0);
        PlayerPrefs.SetInt(prefPrefix + "companion.eco", ecoFps ? 1 : 0);
        PlayerPrefs.SetFloat(prefPrefix + "companion.scale", scale);
        PlayerPrefs.SetFloat(prefPrefix + "companion.angle", companionAngle);
        if (posX != int.MinValue && posY != int.MinValue)
        {
            PlayerPrefs.SetInt(prefPrefix + "companion.hasPos", 1);
            PlayerPrefs.SetInt(prefPrefix + "companion.x", posX);
            PlayerPrefs.SetInt(prefPrefix + "companion.y", posY);
        }
        PlayerPrefs.Save();
    }

    void LoadPrefs()
    {
        topmost = PlayerPrefs.GetInt(prefPrefix + "companion.topmost", 1) != 0;
        lookAtCursor = PlayerPrefs.GetInt(prefPrefix + "companion.look", 1) != 0;
        muted = PlayerPrefs.GetInt(prefPrefix + "companion.muted", 0) != 0;
        ecoFps = PlayerPrefs.GetInt(prefPrefix + "companion.eco", 0) != 0;
        scale = Math.Clamp(PlayerPrefs.GetFloat(prefPrefix + "companion.scale", 1f), MinScale, MaxScale);
        companionAngle = PlayerPrefs.GetFloat(prefPrefix + "companion.angle", -12f);
        if (PlayerPrefs.GetInt(prefPrefix + "companion.hasPos", 0) != 0)
        {
            posX = PlayerPrefs.GetInt(prefPrefix + "companion.x", int.MinValue);
            posY = PlayerPrefs.GetInt(prefPrefix + "companion.y", int.MinValue);
        }
    }

    public void Dispose()
    {
        if (Active) SetActive(false);
        window?.Dispose();
        window = null;
    }
}
