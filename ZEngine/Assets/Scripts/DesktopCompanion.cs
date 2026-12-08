#nullable enable
using System;
using System.Collections.Generic;
using ZEngine;
using ZEngine.UIElements;

// Desktop companion mode: hides the studio chrome and environment, frames the active character cleanly,
// adds cursor-following head tracking and click reactions, and on standalone Windows presents the character
// on a borderless per-pixel-alpha overlay window with a system tray icon and native context menu.
public partial class CharacterStudio
{
    const int CompanionBaseWidth = 740, CompanionBaseHeight = 680;
    const float CompanionMinScale = 0.55f, CompanionMaxScale = 1.65f;
    const float CompanionCameraPitch = 4f;
    const float CompanionFeetNormY = 0.85f, CompanionHeadNormY = 0.36f;
    const int CompanionWarmupFrames = 2;

    // Context menu command IDs.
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

    CompanionWindow? companionWindow;
    GameObject? studioEnvironment;
    VisualElement inspectorPanel = null!, viewbarPanel = null!, companionBar = null!, turntableElement = null!;
    Label companionMotionLabel = null!, companionNoteLabel = null!;
    Button companionPauseButton = null!, companionLookButton = null!;
    Transform? mainNeck, secondNeck;

    bool companionMode;
    bool companionNative;
    bool companionTopmost = true;
    bool companionLookAtCursor = true;
    bool companionClickThrough;
    bool companionMuted;
    bool companionEcoFps;
    float companionScale = 1f;
    float companionAngle = -12f;
    int companionX = int.MinValue, companionY = int.MinValue;
    int companionSkipFrames;

    // Saved studio state to restore cleanly when leaving companion mode.
    bool savedEnvActive = true;
    CameraClearFlags savedClearFlags = CameraClearFlags.Skybox;
    Color savedBackgroundColor = Color.black;
    int savedView;
    float savedZoom = 1f, savedPan, savedStudioAngle = -14f;
    int savedTargetFrameRate = -1;
    int savedVSyncCount = 1;

    // Head tracking and click-reaction state.
    float lookYaw, lookPitch;
    float waveReturnTimer;
    int waveReturnMotion = -1;

    int CompanionPixelWidth => (int)MathF.Round(CompanionBaseWidth * companionScale);
    int CompanionPixelHeight => (int)MathF.Round(CompanionBaseHeight * companionScale);

    void SetUpCompanion(VisualElement root)
    {
        studioEnvironment = GameObject.Find("Studio Environment");
        mainNeck = Bone(rig.transform, "Neck");
        secondNeck = second == null ? null : Bone(second.transform, "Neck");

        inspectorPanel = root.Q<VisualElement>("inspector")!;
        viewbarPanel = root.Q<VisualElement>("viewbar")!;
        turntableElement = root.Q<VisualElement>("turntableSurface")!;
        companionBar = root.Q<VisualElement>("companionBar")!;
        companionMotionLabel = root.Q<Label>("companionMotion")!;
        companionNoteLabel = root.Q<Label>("companionNote")!;
        companionPauseButton = root.Q<Button>("companionPause")!;
        companionLookButton = root.Q<Button>("companionLook")!;

        root.Q<Button>("companion")!.clicked += () => SetCompanionMode(true);
        root.Q<Button>("companionBack")!.clicked += () => SetCompanionMode(false);
        root.Q<Button>("companionMotionPrev")!.clicked += () => StepMotion(-1);
        root.Q<Button>("companionMotionNext")!.clicked += () => StepMotion(1);
        companionPauseButton.clicked += TogglePause;
        companionLookButton.clicked += () =>
        {
            companionLookAtCursor = !companionLookAtCursor;
            SaveCompanionPrefs();
            RefreshCompanionBar();
        };
        root.Q<Button>("companionWave")!.clicked += ReactCompanionClick;

        companionBar.style.display = DisplayStyle.None;
        LoadCompanionPrefs();

        // Allow launching straight into desktop companion mode via `--companion`
        // (Environment.CommandLine reads GetCommandLineW directly even under hosted CoreCLR).
        string cmdLine = Environment.CommandLine ?? "";
        if (cmdLine.Contains("--companion", StringComparison.OrdinalIgnoreCase)
            || Array.Exists(Environment.GetCommandLineArgs(), a => string.Equals(a, "--companion", StringComparison.OrdinalIgnoreCase)))
        {
            SetCompanionMode(true);
        }
    }

    void DisposeCompanion()
    {
        if (companionMode) SetCompanionMode(false);
        companionWindow?.Dispose();
        companionWindow = null;
    }

    void SetCompanionMode(bool enable)
    {
        if (enable == companionMode) return;
        if (enable) EnterCompanion();
        else ExitCompanion();
    }

    void EnterCompanion()
    {
        var cam = cameraObject.GetComponent<Camera>()!;
        savedEnvActive = studioEnvironment?.activeSelf ?? true;
        savedClearFlags = cam.clearFlags;
        savedBackgroundColor = cam.backgroundColor;
        savedView = view;
        savedZoom = zoom;
        savedPan = pan;
        savedStudioAngle = angle;
        savedTargetFrameRate = Application.targetFrameRate;
        savedVSyncCount = QualitySettings.vSyncCount;

        pulling = false;
        draggingStand = false;
        waveReturnTimer = 0;
        waveReturnMotion = -1;

        companionMode = true;
        companionNative = false;
        angle = companionAngle;
        zoom = 1;
        pan = 0;

        if (studioEnvironment != null) studioEnvironment.SetActive(false);
        inspectorPanel.style.display = DisplayStyle.None;
        viewbarPanel.style.display = DisplayStyle.None;
        hint.style.display = DisplayStyle.None;

        ApplyAudioMute();

        if (CompanionWindow.Supported)
        {
            companionWindow ??= new CompanionWindow();
            if (companionX == int.MinValue || companionY == int.MinValue)
                PlaceInDefaultCorner();

            if (companionWindow.Enter(CompanionPixelWidth, CompanionPixelHeight, companionX, companionY,
                    companionTopmost, companionClickThrough, out string? err))
            {
                companionNative = true;
                companionSkipFrames = CompanionWarmupFrames;
                companionBar.style.display = DisplayStyle.None;
                turntableElement.style.display = DisplayStyle.None;
                ApplyCompanionFrameCap();
            }
            else if (!string.IsNullOrEmpty(err))
            {
                Debug.LogWarning("DesktopCompanion: " + err);
            }
        }

        if (!companionNative)
        {
            companionBar.style.display = DisplayStyle.Flex;
            turntableElement.style.display = DisplayStyle.Flex;
            companionNoteLabel.text = Application.isEditor
                ? "Предпросмотр компаньона · прозрачное окно поверх рабочего стола активно в Windows-приложении"
                : "Режим компаньона · тяните модель для поворота, Esc — вернуться в студию";
            RefreshCompanionBar();
        }

        Frame();
    }

    void ExitCompanion()
    {
        if (!companionMode) return;
        companionAngle = angle;
        waveReturnTimer = 0;
        waveReturnMotion = -1;
        lookYaw = lookPitch = 0;

        if (companionNative && companionWindow != null)
        {
            companionX = companionWindow.X;
            companionY = companionWindow.Y;
            companionWindow.Exit();
        }
        SaveCompanionPrefs();

        companionMode = false;
        companionNative = false;

        Application.targetFrameRate = savedTargetFrameRate;
        QualitySettings.vSyncCount = savedVSyncCount;
        ApplyAudioMute();

        var cam = cameraObject.GetComponent<Camera>()!;
        cam.clearFlags = savedClearFlags;
        cam.backgroundColor = savedBackgroundColor;
        if (studioEnvironment != null) studioEnvironment.SetActive(savedEnvActive);

        inspectorPanel.style.display = DisplayStyle.Flex;
        viewbarPanel.style.display = DisplayStyle.Flex;
        turntableElement.style.display = DisplayStyle.Flex;
        companionBar.style.display = DisplayStyle.None;

        view = savedView;
        zoom = savedZoom;
        pan = savedPan;
        angle = savedStudioAngle;
        Refresh();
    }

    void ApplyCompanionFrameCap()
    {
        if (!companionNative) return;
        QualitySettings.vSyncCount = companionEcoFps ? 0 : 1;
        Application.targetFrameRate = companionEcoFps ? 30 : 60;
    }

    void PlaceInDefaultCorner()
    {
        var (wx, wy, ww, wh) = CompanionWindow.GetWorkArea();
        companionX = wx + ww - (int)MathF.Round(CompanionPixelWidth * 0.72f);
        companionY = wy + wh - (int)MathF.Round(CompanionPixelHeight * CompanionFeetNormY);
    }

    // Picks green chroma key by default, switching to magenta if any active visible colour is saturated green.
    CompanionWindow.KeyMode PickCompanionKey()
    {
        bool IsVibrantGreen(Color c) => c.g - MathF.Max(c.r, c.b) > 0.34f && c.g > 0.45f;

        if (!Second)
        {
            if (hairstyle < hairMeshes.Length && IsVibrantGreen(Dye("hairColor"))) return CompanionWindow.KeyMode.Magenta;
            if (kaguneChoice != 0 && IsVibrantGreen(Dye("kaguneColor"))) return CompanionWindow.KeyMode.Magenta;
            if (top < topItems.Length && IsVibrantGreen(Dye(shapes.Garments[topItems[top]].dye))) return CompanionWindow.KeyMode.Magenta;
            if (bottom < bottomItems.Length && IsVibrantGreen(Dye(shapes.Garments[bottomItems[bottom]].dye))) return CompanionWindow.KeyMode.Magenta;
            if ((BraShown || BriefsShown) && IsVibrantGreen(Dye("underwearColor"))) return CompanionWindow.KeyMode.Magenta;
            if (hosiery == 1 && IsVibrantGreen(Dye("stockingColor"))) return CompanionWindow.KeyMode.Magenta;
        }
        else
        {
            if (secondTop == 0 && IsVibrantGreen(Dye(SecondTop))) return CompanionWindow.KeyMode.Magenta;
            if (secondBottom == 0 && IsVibrantGreen(Dye(SecondShorts))) return CompanionWindow.KeyMode.Magenta;
            if ((SecondBraShown || SecondBriefsShown) && IsVibrantGreen(Dye(SecondUnderwear))) return CompanionWindow.KeyMode.Magenta;
        }
        return CompanionWindow.KeyMode.Green;
    }

    void FrameCompanion()
    {
        RotateStand();
        var cam = cameraObject.GetComponent<Camera>()!;
        cam.clearFlags = CameraClearFlags.SolidColor;
        if (companionNative)
        {
            var key = PickCompanionKey();
            // Linear value stays well below the 1.3 bloom threshold while giving a clean chroma excess after ACES.
            cam.backgroundColor = key == CompanionWindow.KeyMode.Green
                ? new Color(0f, 0.82f, 0f, 1f)
                : new Color(0.82f, 0f, 0.82f, 1f);
        }
        else
        {
            cam.backgroundColor = new Color(0.06f, 0.09f, 0.11f, 1f);
        }

        float grow = Math.Max(1f, Height) * Standard;
        // Wide transparent canvas keeps dances, jumps, raised arms and kagune from clipping without shrinking the figure.
        float half = 0.96f * grow;
        float center = 0.66f * grow;
        float distance = half / MathF.Tan(BaseFov * math.TORADIANS * 0.5f);
        float pitch = CompanionCameraPitch * math.TORADIANS;

        cam.orthographic = false;
        cam.fieldOfView = BaseFov;
        cameraObject.transform.position = new float3(0f, center + distance * MathF.Sin(pitch), -distance * MathF.Cos(pitch));
    }

    void RefreshCompanionBar()
    {
        if (!companionMode || companionNative) return;
        companionMotionLabel.text = motions[motion];
        companionPauseButton.text = paused ? "Продолжить" : "Пауза";
        companionLookButton.EnableInClassList("selected", companionLookAtCursor);
    }

    void StepMotion(int delta)
    {
        waveReturnTimer = 0;
        waveReturnMotion = -1;
        if (customPoseEnabled)
        {
            customPoseEnabled = false;
            RestoreRigBase(ActivePoseRig);
            SyncPoseUi();
        }
        motion = (motion + motions.Length + delta) % motions.Length;
        Play();
        Refresh();
        RefreshCompanionBar();
    }

    void TogglePause()
    {
        paused = !paused;
        animator.speed = (paused || customPoseEnabled) ? 0 : 1;
        UpdateMotionAudioPause();
        Refresh();
        RefreshCompanionBar();
    }

    void ReactCompanionClick()
    {
        if (paused) TogglePause();
        int waveIndex = Array.IndexOf(clips, "Wave");
        if (waveIndex < 0) return;
        if (motion != waveIndex)
        {
            waveReturnMotion = motion;
            motion = waveIndex;
            waveReturnTimer = 2.6f;
            Play();
            Refresh();
            RefreshCompanionBar();
        }
        else
        {
            // A second click while already waving restarts the wave.
            waveReturnTimer = 2.6f;
            Play();
        }
    }

    void TickCompanion()
    {
        if (!companionMode) return;

        // Auto-return to the previous motion after a click-triggered wave.
        if (waveReturnTimer > 0 && !paused)
        {
            waveReturnTimer -= Time.unscaledDeltaTime;
            if (waveReturnTimer <= 0 && waveReturnMotion >= 0 && waveReturnMotion < motions.Length)
            {
                motion = waveReturnMotion;
                waveReturnMotion = -1;
                Play();
                Refresh();
                RefreshCompanionBar();
            }
        }

        if (!companionNative)
        {
            if (Input.GetKeyDown(KeyCode.Escape) || Input.GetKeyDown(KeyCode.F9))
            {
                SetCompanionMode(false);
                return;
            }
            if (Input.GetKeyDown(KeyCode.Space)) TogglePause();
            return;
        }

        var win = companionWindow!;
        if (win.PendingHotKey)
        {
            win.PendingHotKey = false;
            if (companionClickThrough)
            {
                companionClickThrough = false;
                win.SetClickThrough(false);
                SaveCompanionPrefs();
            }
            else
            {
                SetCompanionMode(false);
                return;
            }
        }

        if (win.PendingExit)
        {
            win.PendingExit = false;
            SetCompanionMode(false);
            return;
        }

        if (win.PendingPause)
        {
            win.PendingPause = false;
            TogglePause();
        }

        if (win.PendingMotionStep != 0)
        {
            int step = win.PendingMotionStep;
            win.PendingMotionStep = 0;
            StepMotion(step);
        }

        if (win.PendingTurnDelta != 0)
        {
            angle += win.PendingTurnDelta;
            companionAngle = angle;
            win.PendingTurnDelta = 0;
            RotateStand();
        }

        if (win.PendingWheelDelta != 0)
        {
            int wheel = win.PendingWheelDelta;
            win.PendingWheelDelta = 0;
            float steps = wheel / 120f;
            float nextScale = Math.Clamp(companionScale * MathF.Pow(1.08f, steps), CompanionMinScale, CompanionMaxScale);
            if (MathF.Abs(nextScale - companionScale) > 0.005f)
            {
                companionScale = nextScale;
                companionSkipFrames = CompanionWarmupFrames;
                win.Resize(CompanionPixelWidth, CompanionPixelHeight);
                SaveCompanionPrefs();
            }
        }

        if (win.PendingPositionChanged)
        {
            win.PendingPositionChanged = false;
            companionX = win.X;
            companionY = win.Y;
            SaveCompanionPrefs();
        }

        if (win.PendingMenu)
        {
            win.PendingMenu = false;
            win.ShowContextMenu(win.PendingMenuX, win.PendingMenuY, BuildCompanionMenu());
        }

        int cmd = win.TakeMenuCommand();
        if (cmd != 0)
        {
            HandleCompanionCommand(cmd);
            if (!companionMode) return;
        }

        // Present the freshly rendered D3D12 frame to the layered desktop overlay.
        if (companionSkipFrames > 0)
        {
            companionSkipFrames--;
        }
        else
        {
            win.Present(PickCompanionKey());
        }
    }

    // Runs in LateStep right before CharacterDynamics so hair cloth reacts naturally to head movement.
    void TickCompanionLook()
    {
        if (!companionMode || paused) return;
        var head = Second ? secondHead : mainHead;
        var neck = Second ? secondNeck : mainNeck;
        if (head == null) return;

        float targetYaw = 0f, targetPitch = 0f;
        if (companionLookAtCursor)
        {
            string clip = clips[motion];
            float weight = clip == "HeadTurn" ? 0f : (clip == "Idle" || clip == "Wave" ? 1f : 0.28f);
            if (weight > 0f && TryGetLookOffset(out float dx, out float dy))
            {
                // Left-handed ZEngine: character faces -Z; +X is screen right, +Y is screen down in desktop coords.
                targetYaw = Math.Clamp(-dx / 420f, -1f, 1f) * 28f * weight;
                targetPitch = Math.Clamp(-dy / 360f, -1f, 1f) * 16f * weight;
            }
        }

        float blend = 1f - MathF.Exp(-Math.Max(0.001f, Time.unscaledDeltaTime) * 8f);
        lookYaw += (targetYaw - lookYaw) * blend;
        lookPitch += (targetPitch - lookPitch) * blend;
        if (MathF.Abs(lookYaw) < 0.05f && MathF.Abs(lookPitch) < 0.05f) return;

        var camTr = cameraObject.transform;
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
        if (companionNative && companionWindow != null)
            return companionWindow.TryGetCursorOffset(0.5f, CompanionHeadNormY, out dx, out dy);

        // Editor / non-Windows preview: Input.mousePosition has Y=0 at the bottom.
        float w = Math.Max(1f, Screen.width), h = Math.Max(1f, Screen.height);
        dx = Input.mousePosition.x - w * 0.5f;
        dy = (h * (1f - CompanionHeadNormY)) - Input.mousePosition.y;
        return true;
    }

    CompanionWindow.MenuEntry[] BuildCompanionMenu()
    {
        var motionItems = new CompanionWindow.MenuEntry[motions.Length];
        for (int i = 0; i < motions.Length; i++)
            motionItems[i] = new(CmdMotionBase + i, motions[i], @checked: i == motion);

        var styleItems = new CompanionWindow.MenuEntry[shadings.Length];
        for (int i = 0; i < shadings.Length; i++)
            styleItems[i] = new(CmdShadingBase + i, shadings[i], @checked: i == shading);

        var sizeItems = new CompanionWindow.MenuEntry[]
        {
            new(CmdScaleSmall, "Маленький (75 %)", @checked: companionScale < 0.88f),
            new(CmdScaleMedium, "Средний (100 %)", @checked: companionScale >= 0.88f && companionScale <= 1.18f),
            new(CmdScaleLarge, "Большой (135 %)", @checked: companionScale > 1.18f),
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
            new(CmdPause, paused ? "Продолжить" : "Пауза"),
            new(CmdMute, "Звук танцев", @checked: !companionMuted, enabled: motionAudio != null),
            CompanionWindow.MenuEntry.Divider,
        };

        if (second != null)
        {
            var figItems = new CompanionWindow.MenuEntry[figureNames.Length];
            for (int i = 0; i < figureNames.Length; i++)
                figItems[i] = new(CmdFigureBase + i, figureNames[i], @checked: i == figure);
            items.Add(new("Персонаж", figItems));
        }

        items.Add(new("Стиль", styleItems));

        if (!Second)
        {
            var kaguneItems = new CompanionWindow.MenuEntry[kaguneOptions.Length];
            for (int i = 0; i < kaguneOptions.Length; i++)
                kaguneItems[i] = new(CmdKaguneBase + i, kaguneOptions[i], @checked: i == kaguneChoice);
            items.Add(new("Кагуне", kaguneItems));
        }

        items.Add(CompanionWindow.MenuEntry.Divider);
        items.Add(new(CmdTopmost, "Поверх всех окон", @checked: companionTopmost));
        items.Add(new(CmdLookAtCursor, "Следить за курсором", @checked: companionLookAtCursor));
        items.Add(new(CmdClickThrough, "Сквозь клики (Ctrl+Shift+F9)", @checked: companionClickThrough));
        items.Add(new(CmdEcoFps, "Экономный режим (30 FPS)", @checked: companionEcoFps));
        items.Add(new("Размер и положение", sizeItems));
        items.Add(CompanionWindow.MenuEntry.Divider);
        items.Add(new(CmdQuit, "Выход"));
        return items.ToArray();
    }

    void HandleCompanionCommand(int cmd)
    {
        if (cmd >= CmdMotionBase && cmd < CmdMotionBase + motions.Length)
        {
            waveReturnTimer = 0;
            waveReturnMotion = -1;
            motion = cmd - CmdMotionBase;
            Play();
            Refresh();
            return;
        }
        if (cmd >= CmdFigureBase && cmd < CmdFigureBase + figureNames.Length)
        {
            ChooseFigure(cmd - CmdFigureBase);
            return;
        }
        if (cmd >= CmdShadingBase && cmd < CmdShadingBase + shadings.Length)
        {
            ChooseShading(cmd - CmdShadingBase);
            Refresh();
            CommitHistory(label: "Стиль: " + shadings[shading]);
            return;
        }
        if (cmd >= CmdKaguneBase && cmd < CmdKaguneBase + kaguneOptions.Length)
        {
            kaguneChoice = cmd - CmdKaguneBase;
            Refresh();
            CommitHistory(label: "Кагуне");
            return;
        }

        switch (cmd)
        {
            case CmdReturnStudio:
                SetCompanionMode(false);
                break;
            case CmdWave:
                ReactCompanionClick();
                break;
            case CmdPause:
                TogglePause();
                break;
            case CmdMute:
                companionMuted = !companionMuted;
                ApplyAudioMute();
                SaveCompanionPrefs();
                break;
            case CmdTopmost:
                companionTopmost = !companionTopmost;
                companionWindow?.SetTopmost(companionTopmost);
                SaveCompanionPrefs();
                break;
            case CmdLookAtCursor:
                companionLookAtCursor = !companionLookAtCursor;
                SaveCompanionPrefs();
                break;
            case CmdClickThrough:
                companionClickThrough = !companionClickThrough;
                companionWindow?.SetClickThrough(companionClickThrough);
                SaveCompanionPrefs();
                break;
            case CmdEcoFps:
                companionEcoFps = !companionEcoFps;
                ApplyCompanionFrameCap();
                SaveCompanionPrefs();
                break;
            case CmdScaleSmall:
                SetCompanionScale(0.75f);
                break;
            case CmdScaleMedium:
                SetCompanionScale(1.0f);
                break;
            case CmdScaleLarge:
                SetCompanionScale(1.35f);
                break;
            case CmdResetTurn:
                angle = companionAngle = -12f;
                RotateStand();
                SaveCompanionPrefs();
                break;
            case CmdSnapCorner:
                PlaceInDefaultCorner();
                companionWindow?.SetPosition(companionX, companionY);
                SaveCompanionPrefs();
                break;
            case CmdQuit:
                DisposeCompanion();
                Application.Quit();
                break;
        }
    }

    void SetCompanionScale(float scale)
    {
        companionScale = Math.Clamp(scale, CompanionMinScale, CompanionMaxScale);
        companionSkipFrames = CompanionWarmupFrames;
        companionWindow?.Resize(CompanionPixelWidth, CompanionPixelHeight);
        SaveCompanionPrefs();
    }

    void SaveCompanionPrefs()
    {
        PlayerPrefs.SetInt(Pref + "companion.topmost", companionTopmost ? 1 : 0);
        PlayerPrefs.SetInt(Pref + "companion.look", companionLookAtCursor ? 1 : 0);
        PlayerPrefs.SetInt(Pref + "companion.muted", companionMuted ? 1 : 0);
        PlayerPrefs.SetInt(Pref + "companion.eco", companionEcoFps ? 1 : 0);
        PlayerPrefs.SetFloat(Pref + "companion.scale", companionScale);
        PlayerPrefs.SetFloat(Pref + "companion.angle", companionAngle);
        if (companionX != int.MinValue && companionY != int.MinValue)
        {
            PlayerPrefs.SetInt(Pref + "companion.hasPos", 1);
            PlayerPrefs.SetInt(Pref + "companion.x", companionX);
            PlayerPrefs.SetInt(Pref + "companion.y", companionY);
        }
        PlayerPrefs.Save();
    }

    void LoadCompanionPrefs()
    {
        companionTopmost = PlayerPrefs.GetInt(Pref + "companion.topmost", 1) != 0;
        companionLookAtCursor = PlayerPrefs.GetInt(Pref + "companion.look", 1) != 0;
        companionMuted = PlayerPrefs.GetInt(Pref + "companion.muted", 0) != 0;
        companionEcoFps = PlayerPrefs.GetInt(Pref + "companion.eco", 0) != 0;
        companionScale = Math.Clamp(PlayerPrefs.GetFloat(Pref + "companion.scale", 1f), CompanionMinScale, CompanionMaxScale);
        companionAngle = PlayerPrefs.GetFloat(Pref + "companion.angle", -12f);
        if (PlayerPrefs.GetInt(Pref + "companion.hasPos", 0) != 0)
        {
            companionX = PlayerPrefs.GetInt(Pref + "companion.x", int.MinValue);
            companionY = PlayerPrefs.GetInt(Pref + "companion.y", int.MinValue);
        }
    }
}
