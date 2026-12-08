#nullable enable
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Threading;
using ZEngine;

// Native Windows desktop companion window: hides the player's swapchain window while keeping D3D12 rendering
// active, captures its client surface via PrintWindow(PW_RENDERFULLCONTENT), keys out the solid backdrop with
// soft anti-aliased alpha + despill, and composites the result onto a borderless per-pixel-alpha layered window
// (UpdateLayeredWindow) with a system tray icon, native context menu, and global hotkey.
internal sealed unsafe class CompanionWindow : IDisposable
{
    internal enum KeyMode : byte { Green = 0, Magenta = 1 }

    internal readonly struct MenuEntry
    {
        internal readonly int Id;
        internal readonly string Text;
        internal readonly bool Checked;
        internal readonly bool Enabled;
        internal readonly bool Separator;
        internal readonly MenuEntry[]? Submenu;

        internal MenuEntry(int id, string text, bool @checked = false, bool enabled = true)
        {
            Id = id; Text = text; Checked = @checked; Enabled = enabled; Separator = false; Submenu = null;
        }
        internal MenuEntry(string text, MenuEntry[] submenu)
        {
            Id = 0; Text = text; Checked = false; Enabled = true; Separator = false; Submenu = submenu;
        }
        internal static MenuEntry Divider => new(true);
        MenuEntry(bool sep) { Id = 0; Text = ""; Checked = false; Enabled = false; Separator = sep; Submenu = null; }
    }

    internal static bool IsEditorHost
    {
        get
        {
            if (!Application.isEditor) return false;
            string name = Path.GetFileNameWithoutExtension(Environment.ProcessPath ?? "");
            return name.Contains("editor", StringComparison.OrdinalIgnoreCase);
        }
    }

    internal static bool Supported => OperatingSystem.IsWindows() && !IsEditorHost;

    // Only one companion window exists per process; WndProc is static + [UnmanagedCallersOnly] for NativeAOT.
    static CompanionWindow? s_active;
    static bool s_classRegistered;
    static bool s_menuClassRegistered;
    static readonly object s_menuLock = new();
    static int s_enumPid;
    static IntPtr s_enumBestHwnd;
    static long s_enumBestArea;

    const string WindowClassName = "CharacterConstructorCompanionOverlay";
    const string MenuOwnerClassName = "CharacterConstructorCompanionMenuOwner";
    const int HotKeyId = 0x5A43; // 'ZC'
    const uint TrayCallbackMessage = 0x8000 + 42; // WM_APP + 42
    const uint TrayIconId = 1;

    // Saved host window state to restore when returning to studio mode.
    IntPtr mainHwnd;
    uint mainThreadId;
    RECT savedMainRect;
    int savedMainStyle, savedMainExStyle;
    bool savedMainMaximized;
    bool hostHidden;

    // Overlay window and tray state.
    IntPtr overlayHwnd;
    IntPtr activeMenuOwner;
    IntPtr trayIconHandle;
    bool trayAdded;
    bool hotKeyRegistered;
    bool overlayVisible;
    bool active;
    bool topmost = true;
    bool clickThrough;

    // Capture DIB buffer.
    IntPtr screenDc, captureDc, dibBitmap, oldBitmap;
    IntPtr dibBits;
    int dibWidth, dibHeight;

    // Overlay placement in virtual desktop coordinates.
    int overlayX, overlayY;
    int overlayWidth = 360, overlayHeight = 520;

    // Pointer interaction state tracked inside WndProc.
    bool leftDown, leftDragging;
    bool rightDown, rightTurning;
    POINT downCursor, lastCursor;
    int dragStartX, dragStartY;

    // Pending events polled from the engine's Update loop.
    internal bool PendingExit;
    internal bool PendingHotKey;
    internal bool PendingPause;
    internal bool PendingPositionChanged;
    internal float PendingTurnDelta;
    internal int PendingWheelDelta;
    internal int PendingMotionStep;
    internal bool PendingMenu;
    internal int PendingMenuX, PendingMenuY;
    int pendingMenuCommand;

    internal int TakeMenuCommand() => Interlocked.Exchange(ref pendingMenuCommand, 0);

    internal bool IsActive => active;
    internal int X => overlayX;
    internal int Y => overlayY;
    internal int Width => overlayWidth;
    internal int Height => overlayHeight;
    internal bool Topmost => topmost;
    internal bool ClickThrough => clickThrough;

    internal static (int X, int Y, int Width, int Height) GetWorkArea()
    {
        if (!OperatingSystem.IsWindows()) return (0, 0, 1280, 720);
        if (SystemParametersInfoW(SPI_GETWORKAREA, 0, out RECT rc, 0))
            return (rc.Left, rc.Top, Math.Max(320, rc.Right - rc.Left), Math.Max(240, rc.Bottom - rc.Top));
        return (0, 0, GetSystemMetrics(SM_CXSCREEN), GetSystemMetrics(SM_CYSCREEN));
    }

    internal bool Enter(int width, int height, int x, int y, bool topmost, bool clickThrough, out string? error)
    {
        error = null;
        if (!Supported) { error = "Недоступно на этой платформе"; return false; }

        mainHwnd = FindHostWindow();
        if (mainHwnd == IntPtr.Zero)
        {
            error = "Не найдено окно приложения";
            return false;
        }

        this.topmost = topmost;
        this.clickThrough = clickThrough;
        overlayWidth = Math.Max(180, width);
        overlayHeight = Math.Max(240, height);
        (overlayX, overlayY) = ClampToVirtualScreen(x, y, overlayWidth, overlayHeight);

        SaveHostState();
        if (!EnsureOverlayWindow())
        {
            error = "Не удалось создать окно компаньона";
            RestoreHostState();
            return false;
        }

        s_active = this;
        mainThreadId = GetCurrentThreadId();
        active = true;
        overlayVisible = false;
        ClearPendingEvents();

        // Hide the host window visually via LWA_ALPHA=0 while keeping D3D12 actively presenting.
        HideHostWindow(overlayWidth, overlayHeight);
        ApplyOverlayFlags();
        SetWindowPos(overlayHwnd, topmost ? HWND_TOPMOST : HWND_NOTOPMOST,
            overlayX, overlayY, overlayWidth, overlayHeight,
            SWP_NOACTIVATE | SWP_HIDEWINDOW);

        AddTrayIcon();
        hotKeyRegistered = RegisterHotKey(overlayHwnd, HotKeyId, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, VK_F9);
        return true;
    }

    internal void Exit()
    {
        if (!active) return;
        active = false;
        overlayVisible = false;
        leftDown = leftDragging = rightDown = rightTurning = false;
        DismissContextMenu();

        if (hotKeyRegistered && overlayHwnd != IntPtr.Zero)
        {
            UnregisterHotKey(overlayHwnd, HotKeyId);
            hotKeyRegistered = false;
        }
        RemoveTrayIcon();
        if (overlayHwnd != IntPtr.Zero)
            ShowWindow(overlayHwnd, SW_HIDE);

        RestoreHostState();
        ClearPendingEvents();
    }

    internal void Resize(int newWidth, int newHeight)
    {
        if (!active) return;
        newWidth = Math.Max(180, newWidth);
        newHeight = Math.Max(240, newHeight);
        if (newWidth == overlayWidth && newHeight == overlayHeight) return;

        // Keep the character's feet anchored horizontally and vertically while scaling.
        int anchorX = overlayX + overlayWidth / 2;
        int anchorFeetY = overlayY + (int)MathF.Round(overlayHeight * 0.85f);
        overlayWidth = newWidth;
        overlayHeight = newHeight;
        (overlayX, overlayY) = ClampToVirtualScreen(
            anchorX - overlayWidth / 2,
            anchorFeetY - (int)MathF.Round(overlayHeight * 0.85f),
            overlayWidth, overlayHeight);
        PendingPositionChanged = true;

        Screen.SetResolution(overlayWidth, overlayHeight, false);
    }

    internal void SetTopmost(bool value)
    {
        topmost = value;
        if (!active || overlayHwnd == IntPtr.Zero) return;
        ApplyOverlayFlags();
        SetWindowPos(overlayHwnd, topmost ? HWND_TOPMOST : HWND_NOTOPMOST, 0, 0, 0, 0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE);
    }

    internal void SetClickThrough(bool value)
    {
        clickThrough = value;
        if (!active || overlayHwnd == IntPtr.Zero) return;
        ApplyOverlayFlags();
    }

    internal void SetPosition(int x, int y)
    {
        (overlayX, overlayY) = ClampToVirtualScreen(x, y, overlayWidth, overlayHeight);
        if (!active || overlayHwnd == IntPtr.Zero) return;
        SetWindowPos(overlayHwnd, IntPtr.Zero, overlayX, overlayY, 0, 0,
            SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE);
    }

    internal bool TryGetCursorOffset(float anchorNormX, float anchorNormY, out float dx, out float dy)
    {
        dx = dy = 0;
        if (!active || !GetCursorPos(out POINT pt)) return false;
        float cx = overlayX + overlayWidth * anchorNormX;
        float cy = overlayY + overlayHeight * anchorNormY;
        dx = pt.X - cx;
        dy = pt.Y - cy;
        return true;
    }

    // Captures the D3D12 host frame, applies soft chroma-key + despill, and presents to the layered overlay.
    internal bool Present(KeyMode keyMode)
    {
        if (!active || mainHwnd == IntPtr.Zero || overlayHwnd == IntPtr.Zero) return false;
        if (!GetClientRect(mainHwnd, out RECT rc)) return false;
        int w = rc.Right - rc.Left;
        int h = rc.Bottom - rc.Top;
        if (w <= 0 || h <= 0) return false;

        // Wait until the host swapchain has settled on the requested companion size to avoid stretched frames.
        if (Math.Abs(w - overlayWidth) > 2 || Math.Abs(h - overlayHeight) > 2) return false;

        if (!EnsureCaptureBuffer(w, h)) return false;
        if (!PrintWindow(mainHwnd, captureDc, PW_CLIENTONLY | PW_RENDERFULLCONTENT)) return false;

        KeyOutAndPremultiply((byte*)dibBits, w, h, keyMode);

        POINT dstPt = new() { X = overlayX, Y = overlayY };
        SIZE size = new() { Width = w, Height = h };
        POINT srcPt = default;
        BLENDFUNCTION blend = new()
        {
            BlendOp = AC_SRC_OVER,
            BlendFlags = 0,
            SourceConstantAlpha = 255,
            AlphaFormat = AC_SRC_ALPHA,
        };

        if (!overlayVisible)
        {
            ShowWindow(overlayHwnd, SW_SHOWNOACTIVATE);
            SetWindowPos(overlayHwnd, topmost ? HWND_TOPMOST : HWND_NOTOPMOST,
                overlayX, overlayY, w, h, SWP_NOACTIVATE);
            overlayVisible = true;
        }

        return UpdateLayeredWindow(overlayHwnd, screenDc, ref dstPt, ref size, captureDc, ref srcPt, 0, ref blend, ULW_ALPHA);
    }

    // Opens the Win32 popup menu on a dedicated background UI thread so TrackPopupMenuEx never stalls the
    // engine's main loop or interferes with winit's pump_events message loop.
    internal void ShowContextMenu(int screenX, int screenY, MenuEntry[] items)
    {
        if (!active || overlayHwnd == IntPtr.Zero) return;
        DismissContextMenu();

        uint hostThread = mainThreadId;
        var thread = new Thread(() => RunContextMenuThread(screenX, screenY, items, hostThread))
        {
            IsBackground = true,
            Name = "CompanionContextMenu",
        };
        thread.Start();
    }

    void DismissContextMenu()
    {
        IntPtr prev = Interlocked.Exchange(ref activeMenuOwner, IntPtr.Zero);
        if (prev != IntPtr.Zero)
        {
            PostMessageW(prev, WM_CANCELMODE, IntPtr.Zero, IntPtr.Zero);
            PostMessageW(prev, WM_CLOSE, IntPtr.Zero, IntPtr.Zero);
        }
    }

    void RunContextMenuThread(int screenX, int screenY, MenuEntry[] items, uint hostThread)
    {
        try
        {
            IntPtr owner = CreateMenuOwnerWindow(screenX, screenY);
            if (owner == IntPtr.Zero)
            {
                ZEngine.Debug.LogWarning($"CompanionWindow: CreateMenuOwnerWindow failed (err={Marshal.GetLastWin32Error()})");
                return;
            }
            IntPtr prev = Interlocked.Exchange(ref activeMenuOwner, owner);
            if (prev != IntPtr.Zero)
            {
                PostMessageW(prev, WM_CANCELMODE, IntPtr.Zero, IntPtr.Zero);
                PostMessageW(prev, WM_CLOSE, IntPtr.Zero, IntPtr.Zero);
            }

            IntPtr root = BuildMenu(items);
            uint cmd = 0;
            if (root != IntPtr.Zero)
            {
                // Temporarily attach to the host thread's input queue so SetForegroundWindow succeeds reliably
                // even when opened from the system tray or while click-through is enabled.
                uint myThread = GetCurrentThreadId();
                bool attached = hostThread != 0 && hostThread != myThread && AttachThreadInput(myThread, hostThread, true);
                SetForegroundWindow(owner);
                if (attached) AttachThreadInput(myThread, hostThread, false);

                cmd = TrackPopupMenuEx(root, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY,
                    screenX, screenY, owner, IntPtr.Zero);
                PostMessageW(owner, WM_NULL, IntPtr.Zero, IntPtr.Zero);
                DestroyMenu(root);
            }

            Interlocked.CompareExchange(ref activeMenuOwner, IntPtr.Zero, owner);
            DestroyWindow(owner);

            if (cmd != 0 && active)
                Interlocked.Exchange(ref pendingMenuCommand, (int)cmd);
        }
        catch (Exception e)
        {
            ZEngine.Debug.LogException(e);
        }
    }

    static IntPtr CreateMenuOwnerWindow(int x, int y)
    {
        IntPtr hInstance = GetModuleHandleW(null);
        lock (s_menuLock)
        {
            if (!s_menuClassRegistered)
            {
                fixed (char* className = MenuOwnerClassName)
                {
                    var wc = new WNDCLASSEXW
                    {
                        cbSize = (uint)sizeof(WNDCLASSEXW),
                        lpfnWndProc = &MenuOwnerWndProc,
                        hInstance = hInstance,
                        lpszClassName = className,
                    };
                    if (RegisterClassExW(ref wc) == 0 && Marshal.GetLastWin32Error() != ERROR_CLASS_ALREADY_EXISTS)
                        return IntPtr.Zero;
                }
                s_menuClassRegistered = true;
            }
        }

        // Invisible 1x1 layered popup window on the menu thread; visible to Windows foreground rules without drawing.
        IntPtr hwnd = CreateWindowExW(
            WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_TOPMOST,
            MenuOwnerClassName, "", WS_POPUP, x, y, 1, 1,
            IntPtr.Zero, IntPtr.Zero, hInstance, IntPtr.Zero);
        if (hwnd != IntPtr.Zero)
        {
            SetLayeredWindowAttributes(hwnd, 0, 0, LWA_ALPHA);
            ShowWindow(hwnd, SW_SHOWNOACTIVATE);
        }
        return hwnd;
    }

    [UnmanagedCallersOnly(CallConvs = new[] { typeof(CallConvStdcall) })]
    static IntPtr MenuOwnerWndProc(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam)
        => DefWindowProcW(hWnd, msg, wParam, lParam);

    static IntPtr BuildMenu(MenuEntry[] items)
    {
        IntPtr menu = CreatePopupMenu();
        if (menu == IntPtr.Zero) return IntPtr.Zero;
        foreach (var item in items)
        {
            if (item.Separator)
            {
                AppendMenuW(menu, MF_SEPARATOR, UIntPtr.Zero, null);
                continue;
            }
            if (item.Submenu != null)
            {
                IntPtr sub = BuildMenu(item.Submenu);
                if (sub != IntPtr.Zero)
                    AppendMenuW(menu, MF_POPUP | MF_STRING, (UIntPtr)(ulong)sub.ToInt64(), item.Text);
                continue;
            }
            uint flags = MF_STRING;
            if (item.Checked) flags |= MF_CHECKED;
            if (!item.Enabled) flags |= MF_GRAYED;
            AppendMenuW(menu, flags, (UIntPtr)(uint)item.Id, item.Text);
        }
        return menu;
    }

    static void KeyOutAndPremultiply(byte* pixels, int w, int h, KeyMode mode)
    {
        // Auto-calibrate against the 4 corners (always clean backdrop, accounts for ACES + vignette).
        int sampleCount = 0;
        int sumR = 0, sumG = 0, sumB = 0;
        int minBgExcess = 255;
        ReadOnlySpan<(int x, int y)> corners = stackalloc (int, int)[]
        {
            (2, 2), (w - 3, 2), (2, h - 3), (w - 3, h - 3)
        };
        foreach (var (cx, cy) in corners)
        {
            if (cx < 0 || cy < 0 || cx >= w || cy >= h) continue;
            byte* p = pixels + (cy * w + cx) * 4;
            int b = p[0], g = p[1], r = p[2];
            int ex = mode == KeyMode.Green ? g - Math.Max(r, b) : Math.Min(r, b) - g;
            if (ex > 60)
            {
                sumR += r; sumG += g; sumB += b;
                if (ex < minBgExcess) minBgExcess = ex;
                sampleCount++;
            }
        }

        int bgR = sampleCount > 0 ? sumR / sampleCount : (mode == KeyMode.Green ? 4 : 195);
        int bgG = sampleCount > 0 ? sumG / sampleCount : (mode == KeyMode.Green ? 195 : 4);
        int bgB = sampleCount > 0 ? sumB / sampleCount : (mode == KeyMode.Green ? 4 : 195);
        int high = sampleCount > 0 ? Math.Clamp(minBgExcess - 14, 110, 184) : 160;
        int low = 38;
        float invSpan = 1f / Math.Max(1, high - low);

        int total = w * h;
        if (mode == KeyMode.Green)
        {
            for (int i = 0; i < total; i++)
            {
                byte* p = pixels + i * 4;
                int b = p[0], g = p[1], r = p[2];
                int maxRB = r > b ? r : b;
                int excess = g - maxRB;

                if (excess >= high)
                {
                    *(uint*)p = 0;
                    continue;
                }
                if (excess <= low)
                {
                    p[3] = 255;
                    continue;
                }

                float bgShare = (excess - low) * invSpan;
                float fgShare = 1f - bgShare;
                int a = (int)(fgShare * 255f + 0.5f);
                if (a <= 2)
                {
                    *(uint*)p = 0;
                    continue;
                }

                // Subtract the background contribution (yielding premultiplied RGB) and suppress green spill.
                int pr = r - (int)(bgShare * bgR);
                int pb = b - (int)(bgShare * bgB);
                // Additive bright glows (e.g., red kagune embers) sit on top of full green backdrop; strip full spill.
                int pg = g - (int)(MathF.Min(1f, bgShare * 1.25f) * bgG);
                int spillCap = (pr > pb ? pr : pb) - (int)(bgShare * 48f);
                if (pg > spillCap) pg = spillCap;

                p[0] = (byte)Math.Clamp(pb, 0, a);
                p[1] = (byte)Math.Clamp(pg, 0, a);
                p[2] = (byte)Math.Clamp(pr, 0, a);
                p[3] = (byte)a;
            }
        }
        else
        {
            for (int i = 0; i < total; i++)
            {
                byte* p = pixels + i * 4;
                int b = p[0], g = p[1], r = p[2];
                int minRB = r < b ? r : b;
                int excess = minRB - g;

                if (excess >= high)
                {
                    *(uint*)p = 0;
                    continue;
                }
                if (excess <= low)
                {
                    p[3] = 255;
                    continue;
                }

                float bgShare = (excess - low) * invSpan;
                float fgShare = 1f - bgShare;
                int a = (int)(fgShare * 255f + 0.5f);
                if (a <= 2)
                {
                    *(uint*)p = 0;
                    continue;
                }

                int pr = r - (int)(bgShare * bgR);
                int pg = g - (int)(bgShare * bgG);
                int pb = b - (int)(bgShare * bgB);
                int cap = pg + 4;
                if (pr > cap && pb > cap)
                {
                    int shift = Math.Min(pr, pb) - cap;
                    pr -= shift;
                    pb -= shift;
                }

                p[0] = (byte)Math.Clamp(pb, 0, a);
                p[1] = (byte)Math.Clamp(pg, 0, a);
                p[2] = (byte)Math.Clamp(pr, 0, a);
                p[3] = (byte)a;
            }
        }
    }

    void ClearPendingEvents()
    {
        PendingExit = PendingHotKey = PendingPause = PendingPositionChanged = PendingMenu = false;
        PendingTurnDelta = 0;
        PendingWheelDelta = 0;
        PendingMotionStep = 0;
        Interlocked.Exchange(ref pendingMenuCommand, 0);
    }

    void SaveHostState()
    {
        if (hostHidden || mainHwnd == IntPtr.Zero) return;
        savedMainMaximized = IsZoomed(mainHwnd);
        GetWindowRect(mainHwnd, out savedMainRect);
        savedMainStyle = GetWindowLongW(mainHwnd, GWL_STYLE);
        savedMainExStyle = GetWindowLongW(mainHwnd, GWL_EXSTYLE);
    }

    void HideHostWindow(int w, int h)
    {
        if (mainHwnd == IntPtr.Zero) return;
        if (IsZoomed(mainHwnd)) ShowWindow(mainHwnd, SW_RESTORE);

        int newEx = (savedMainExStyle | WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TRANSPARENT) & ~WS_EX_APPWINDOW;
        SetWindowLongW(mainHwnd, GWL_EXSTYLE, newEx);
        SetLayeredWindowAttributes(mainHwnd, 0, 0, LWA_ALPHA);
        SetWindowPos(mainHwnd, IntPtr.Zero, 0, 0, 0, 0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED);

        Screen.SetResolution(w, h, false);
        hostHidden = true;
    }

    void RestoreHostState()
    {
        if (!hostHidden || mainHwnd == IntPtr.Zero) return;
        hostHidden = false;

        SetLayeredWindowAttributes(mainHwnd, 0, 255, LWA_ALPHA);
        SetWindowLongW(mainHwnd, GWL_STYLE, savedMainStyle);
        SetWindowLongW(mainHwnd, GWL_EXSTYLE, savedMainExStyle);

        int w = Math.Max(320, savedMainRect.Right - savedMainRect.Left);
        int h = Math.Max(240, savedMainRect.Bottom - savedMainRect.Top);
        SetWindowPos(mainHwnd, HWND_NOTOPMOST, savedMainRect.Left, savedMainRect.Top, w, h,
            SWP_SHOWWINDOW | SWP_FRAMECHANGED);
        if (savedMainMaximized)
            ShowWindow(mainHwnd, SW_MAXIMIZE);
        SetForegroundWindow(mainHwnd);
    }

    bool EnsureOverlayWindow()
    {
        if (overlayHwnd != IntPtr.Zero) return true;
        IntPtr hInstance = GetModuleHandleW(null);
        if (!s_classRegistered)
        {
            fixed (char* className = WindowClassName)
            {
                var wc = new WNDCLASSEXW
                {
                    cbSize = (uint)sizeof(WNDCLASSEXW),
                    lpfnWndProc = &OverlayWndProc,
                    hInstance = hInstance,
                    hCursor = LoadCursorW(IntPtr.Zero, (IntPtr)IDC_ARROW),
                    lpszClassName = className,
                };
                if (RegisterClassExW(ref wc) == 0 && Marshal.GetLastWin32Error() != ERROR_CLASS_ALREADY_EXISTS)
                    return false;
            }
            s_classRegistered = true;
        }

        int exStyle = WS_EX_LAYERED | WS_EX_TOOLWINDOW | (topmost ? WS_EX_TOPMOST : 0) | (clickThrough ? WS_EX_TRANSPARENT : 0);
        overlayHwnd = CreateWindowExW(
            exStyle, WindowClassName, "Character Constructor — Компаньон",
            WS_POPUP, overlayX, overlayY, overlayWidth, overlayHeight,
            IntPtr.Zero, IntPtr.Zero, hInstance, IntPtr.Zero);
        return overlayHwnd != IntPtr.Zero;
    }

    void ApplyOverlayFlags()
    {
        if (overlayHwnd == IntPtr.Zero) return;
        int ex = WS_EX_LAYERED | WS_EX_TOOLWINDOW;
        if (topmost) ex |= WS_EX_TOPMOST;
        if (clickThrough) ex |= WS_EX_TRANSPARENT | WS_EX_NOACTIVATE;
        SetWindowLongW(overlayHwnd, GWL_EXSTYLE, ex);
        SetWindowPos(overlayHwnd, topmost ? HWND_TOPMOST : HWND_NOTOPMOST, 0, 0, 0, 0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED);
    }

    bool EnsureCaptureBuffer(int w, int h)
    {
        if (dibBitmap != IntPtr.Zero && dibWidth == w && dibHeight == h) return true;
        ReleaseCaptureBuffer();

        screenDc = GetDC(IntPtr.Zero);
        if (screenDc == IntPtr.Zero) return false;
        captureDc = CreateCompatibleDC(screenDc);
        if (captureDc == IntPtr.Zero) { ReleaseCaptureBuffer(); return false; }

        var bmi = new BITMAPINFO
        {
            bmiHeader = new BITMAPINFOHEADER
            {
                biSize = (uint)sizeof(BITMAPINFOHEADER),
                biWidth = w,
                biHeight = -h, // top-down DIB
                biPlanes = 1,
                biBitCount = 32,
                biCompression = BI_RGB,
            }
        };
        dibBitmap = CreateDIBSection(screenDc, ref bmi, DIB_RGB_COLORS, out dibBits, IntPtr.Zero, 0);
        if (dibBitmap == IntPtr.Zero || dibBits == IntPtr.Zero) { ReleaseCaptureBuffer(); return false; }

        oldBitmap = SelectObject(captureDc, dibBitmap);
        dibWidth = w;
        dibHeight = h;
        return true;
    }

    void ReleaseCaptureBuffer()
    {
        if (captureDc != IntPtr.Zero && oldBitmap != IntPtr.Zero)
        {
            SelectObject(captureDc, oldBitmap);
            oldBitmap = IntPtr.Zero;
        }
        if (dibBitmap != IntPtr.Zero) { DeleteObject(dibBitmap); dibBitmap = IntPtr.Zero; }
        if (captureDc != IntPtr.Zero) { DeleteDC(captureDc); captureDc = IntPtr.Zero; }
        if (screenDc != IntPtr.Zero) { ReleaseDC(IntPtr.Zero, screenDc); screenDc = IntPtr.Zero; }
        dibBits = IntPtr.Zero;
        dibWidth = dibHeight = 0;
    }

    void AddTrayIcon()
    {
        if (trayAdded || overlayHwnd == IntPtr.Zero) return;
        trayIconHandle = LoadAppIcon();
        var data = new NOTIFYICONDATAW
        {
            cbSize = (uint)sizeof(NOTIFYICONDATAW),
            hWnd = overlayHwnd,
            uID = TrayIconId,
            uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP,
            uCallbackMessage = TrayCallbackMessage,
            hIcon = trayIconHandle,
        };
        WriteFixed(data.szTip, 128, "Character Constructor — Компаньон");
        trayAdded = Shell_NotifyIconW(NIM_ADD, ref data);
    }

    void RemoveTrayIcon()
    {
        if (trayAdded && overlayHwnd != IntPtr.Zero)
        {
            var data = new NOTIFYICONDATAW
            {
                cbSize = (uint)sizeof(NOTIFYICONDATAW),
                hWnd = overlayHwnd,
                uID = TrayIconId,
            };
            Shell_NotifyIconW(NIM_DELETE, ref data);
            trayAdded = false;
        }
        if (trayIconHandle != IntPtr.Zero)
        {
            DestroyIcon(trayIconHandle);
            trayIconHandle = IntPtr.Zero;
        }
    }

    static IntPtr LoadAppIcon()
    {
        string? exe = Environment.ProcessPath;
        if (!string.IsNullOrEmpty(exe))
        {
            IntPtr small = IntPtr.Zero, large = IntPtr.Zero;
            if (ExtractIconExW(exe, 0, &large, &small, 1) > 0)
            {
                if (large != IntPtr.Zero) DestroyIcon(large);
                if (small != IntPtr.Zero) return small;
            }
        }
        IntPtr fallback = LoadIconW(IntPtr.Zero, (IntPtr)IDI_APPLICATION);
        return fallback != IntPtr.Zero ? CopyIcon(fallback) : IntPtr.Zero;
    }

    static void WriteFixed(char* dst, int capacity, string text)
    {
        int n = Math.Min(capacity - 1, text.Length);
        for (int i = 0; i < n; i++) dst[i] = text[i];
        dst[n] = '\0';
    }

    static (int x, int y) ClampToVirtualScreen(int x, int y, int w, int h)
    {
        int vx = GetSystemMetrics(SM_XVIRTUALSCREEN);
        int vy = GetSystemMetrics(SM_YVIRTUALSCREEN);
        int vw = Math.Max(320, GetSystemMetrics(SM_CXVIRTUALSCREEN));
        int vh = Math.Max(240, GetSystemMetrics(SM_CYVIRTUALSCREEN));
        // Transparent margins may extend past screen edges while keeping the character's centre reachable.
        int keepX = Math.Min(w / 2, 220);
        int keepY = Math.Min(h / 2, 180);
        int minX = vx - w + keepX;
        int maxX = vx + vw - keepX;
        int minY = vy - h + keepY;
        int maxY = vy + vh - keepY;
        return (Math.Clamp(x, minX, maxX), Math.Clamp(y, minY, maxY));
    }

    static IntPtr FindHostWindow()
    {
        s_enumPid = Process.GetCurrentProcess().Id;
        s_enumBestHwnd = IntPtr.Zero;
        s_enumBestArea = 0;
        EnumWindows(&EnumHostWindowProc, IntPtr.Zero);
        return s_enumBestHwnd;
    }

    [UnmanagedCallersOnly(CallConvs = new[] { typeof(CallConvStdcall) })]
    static int EnumHostWindowProc(IntPtr hWnd, IntPtr lParam)
    {
        GetWindowThreadProcessId(hWnd, out uint pid);
        if ((int)pid != s_enumPid || !IsWindowVisible(hWnd)) return 1;
        if (s_active != null && hWnd == s_active.overlayHwnd) return 1;
        if (!GetClientRect(hWnd, out RECT rc)) return 1;
        long w = rc.Right - rc.Left, h = rc.Bottom - rc.Top;
        long area = w * h;
        // Skip tiny utility/message windows (e.g., 50x50 IME/winit helper windows).
        if (w >= 160 && h >= 160 && area > s_enumBestArea)
        {
            s_enumBestArea = area;
            s_enumBestHwnd = hWnd;
        }
        return 1;
    }

    [UnmanagedCallersOnly(CallConvs = new[] { typeof(CallConvStdcall) })]
    static IntPtr OverlayWndProc(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam)
    {
        var self = s_active;
        if (self == null || hWnd != self.overlayHwnd)
            return DefWindowProcW(hWnd, msg, wParam, lParam);

        switch (msg)
        {
            case WM_LBUTTONDOWN:
                if (GetCursorPos(out self.downCursor))
                {
                    self.lastCursor = self.downCursor;
                    self.dragStartX = self.overlayX;
                    self.dragStartY = self.overlayY;
                    self.leftDown = true;
                    self.leftDragging = false;
                    SetCapture(hWnd);
                }
                return IntPtr.Zero;

            case WM_RBUTTONDOWN:
                if (GetCursorPos(out self.downCursor))
                {
                    self.lastCursor = self.downCursor;
                    self.rightDown = true;
                    self.rightTurning = false;
                    SetCapture(hWnd);
                }
                return IntPtr.Zero;

            case WM_MOUSEMOVE:
                if ((self.leftDown || self.rightDown) && GetCursorPos(out POINT cur))
                {
                    int dxTotal = cur.X - self.downCursor.X;
                    int dyTotal = cur.Y - self.downCursor.Y;
                    if (self.leftDown)
                    {
                        if (!self.leftDragging && (dxTotal * dxTotal + dyTotal * dyTotal >= 36))
                            self.leftDragging = true;
                        if (self.leftDragging)
                        {
                            (self.overlayX, self.overlayY) = ClampToVirtualScreen(
                                self.dragStartX + dxTotal, self.dragStartY + dyTotal,
                                self.overlayWidth, self.overlayHeight);
                            SetWindowPos(hWnd, IntPtr.Zero, self.overlayX, self.overlayY, 0, 0,
                                SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE);
                        }
                    }
                    else if (self.rightDown)
                    {
                        if (!self.rightTurning && (dxTotal * dxTotal + dyTotal * dyTotal >= 36))
                            self.rightTurning = true;
                        if (self.rightTurning)
                            self.PendingTurnDelta -= (cur.X - self.lastCursor.X) * 0.75f;
                    }
                    self.lastCursor = cur;
                }
                return IntPtr.Zero;

            case WM_LBUTTONUP:
                if (self.leftDown)
                {
                    self.leftDown = false;
                    ReleaseCapture();
                    if (self.leftDragging) self.PendingPositionChanged = true;
                    self.leftDragging = false;
                }
                return IntPtr.Zero;

            case WM_RBUTTONUP:
                if (self.rightDown)
                {
                    self.rightDown = false;
                    ReleaseCapture();
                    if (!self.rightTurning && GetCursorPos(out POINT pt))
                    {
                        self.PendingMenu = true;
                        self.PendingMenuX = pt.X;
                        self.PendingMenuY = pt.Y;
                    }
                    self.rightTurning = false;
                }
                return IntPtr.Zero;

            case WM_CONTEXTMENU:
                if (GetCursorPos(out POINT ctxPt))
                {
                    self.PendingMenuX = ctxPt.X;
                    self.PendingMenuY = ctxPt.Y;
                }
                else
                {
                    self.PendingMenuX = self.overlayX + self.overlayWidth / 2;
                    self.PendingMenuY = self.overlayY + self.overlayHeight / 2;
                }
                self.PendingMenu = true;
                return IntPtr.Zero;

            case WM_CAPTURECHANGED:
                self.leftDown = self.leftDragging = self.rightDown = self.rightTurning = false;
                return IntPtr.Zero;

            case WM_MOUSEWHEEL:
                self.PendingWheelDelta += (short)((wParam.ToInt64() >> 16) & 0xFFFF);
                return IntPtr.Zero;

            case WM_KEYDOWN:
                switch ((uint)wParam.ToInt64())
                {
                    case VK_ESCAPE:
                    case VK_F9:
                        self.PendingExit = true;
                        break;
                    case VK_SPACE:
                        self.PendingPause = true;
                        break;
                    case VK_LEFT:
                        self.PendingTurnDelta -= 15f;
                        break;
                    case VK_RIGHT:
                        self.PendingTurnDelta += 15f;
                        break;
                    case VK_UP:
                        self.PendingMotionStep -= 1;
                        break;
                    case VK_DOWN:
                        self.PendingMotionStep += 1;
                        break;
                }
                return IntPtr.Zero;

            case WM_HOTKEY:
                if ((int)wParam.ToInt64() == HotKeyId)
                    self.PendingHotKey = true;
                return IntPtr.Zero;

            case TrayCallbackMessage:
                uint trayMsg = (uint)(lParam.ToInt64() & 0xFFFF);
                if (trayMsg == WM_LBUTTONDBLCLK)
                {
                    self.PendingExit = true;
                }
                else if (trayMsg == WM_RBUTTONUP || trayMsg == WM_CONTEXTMENU || (trayMsg == WM_LBUTTONUP && self.clickThrough))
                {
                    if (GetCursorPos(out POINT pt))
                    {
                        self.PendingMenu = true;
                        self.PendingMenuX = pt.X;
                        self.PendingMenuY = pt.Y;
                    }
                }
                return IntPtr.Zero;

            case WM_CLOSE:
                self.PendingExit = true;
                return IntPtr.Zero;
        }

        return DefWindowProcW(hWnd, msg, wParam, lParam);
    }

    public void Dispose()
    {
        if (active) Exit();
        ReleaseCaptureBuffer();
        if (overlayHwnd != IntPtr.Zero)
        {
            DestroyWindow(overlayHwnd);
            overlayHwnd = IntPtr.Zero;
        }
        if (s_active == this) s_active = null;
    }

    // ---- Win32 constants, structs and P/Invoke declarations ------------------------------------------------
    const int GWL_STYLE = -16, GWL_EXSTYLE = -20;
    const int WS_POPUP = unchecked((int)0x80000000);
    const int WS_EX_TOPMOST = 0x00000008, WS_EX_TRANSPARENT = 0x00000020, WS_EX_TOOLWINDOW = 0x00000080;
    const int WS_EX_APPWINDOW = 0x00040000, WS_EX_LAYERED = 0x00080000, WS_EX_NOACTIVATE = 0x08000000;
    const int SW_HIDE = 0, SW_MAXIMIZE = 3, SW_SHOWNOACTIVATE = 4, SW_RESTORE = 9;
    const uint SWP_NOSIZE = 0x0001, SWP_NOMOVE = 0x0002, SWP_NOZORDER = 0x0004, SWP_NOACTIVATE = 0x0010;
    const uint SWP_FRAMECHANGED = 0x0020, SWP_SHOWWINDOW = 0x0040, SWP_HIDEWINDOW = 0x0080;
    const uint LWA_ALPHA = 0x02, ULW_ALPHA = 0x02;
    const byte AC_SRC_OVER = 0, AC_SRC_ALPHA = 1;
    const uint PW_CLIENTONLY = 1, PW_RENDERFULLCONTENT = 2;
    const uint BI_RGB = 0, DIB_RGB_COLORS = 0;
    const int IDC_ARROW = 32512, IDI_APPLICATION = 32512;
    const int ERROR_CLASS_ALREADY_EXISTS = 1410;
    const uint SPI_GETWORKAREA = 0x0030;
    const int SM_CXSCREEN = 0, SM_CYSCREEN = 1, SM_XVIRTUALSCREEN = 76, SM_YVIRTUALSCREEN = 77;
    const int SM_CXVIRTUALSCREEN = 78, SM_CYVIRTUALSCREEN = 79;
    const uint MOD_CONTROL = 0x0002, MOD_SHIFT = 0x0004, MOD_NOREPEAT = 0x4000;
    const uint VK_ESCAPE = 0x1B, VK_SPACE = 0x20, VK_LEFT = 0x25, VK_UP = 0x26, VK_RIGHT = 0x27, VK_DOWN = 0x28, VK_F9 = 0x78;
    const uint WM_NULL = 0x0000, WM_CLOSE = 0x0010, WM_CANCELMODE = 0x001F, WM_CONTEXTMENU = 0x007B, WM_KEYDOWN = 0x0100;
    const uint WM_MOUSEMOVE = 0x0200, WM_LBUTTONDOWN = 0x0201, WM_LBUTTONUP = 0x0202, WM_LBUTTONDBLCLK = 0x0203;
    const uint WM_RBUTTONDOWN = 0x0204, WM_RBUTTONUP = 0x0205, WM_MOUSEWHEEL = 0x020A, WM_CAPTURECHANGED = 0x0215;
    const uint WM_HOTKEY = 0x0312;
    const uint NIM_ADD = 0x00, NIM_DELETE = 0x02;
    const uint NIF_MESSAGE = 0x01, NIF_ICON = 0x02, NIF_TIP = 0x04;
    const uint MF_STRING = 0x0000, MF_GRAYED = 0x0001, MF_CHECKED = 0x0008, MF_POPUP = 0x0010, MF_SEPARATOR = 0x0800;
    const uint TPM_RIGHTBUTTON = 0x0002, TPM_NONOTIFY = 0x0080, TPM_RETURNCMD = 0x0100;
    static readonly IntPtr HWND_TOPMOST = new(-1), HWND_NOTOPMOST = new(-2);

    [StructLayout(LayoutKind.Sequential)] struct POINT { public int X, Y; }
    [StructLayout(LayoutKind.Sequential)] struct SIZE { public int Width, Height; }
    [StructLayout(LayoutKind.Sequential)] struct RECT { public int Left, Top, Right, Bottom; }
    [StructLayout(LayoutKind.Sequential)] struct BLENDFUNCTION { public byte BlendOp, BlendFlags, SourceConstantAlpha, AlphaFormat; }

    [StructLayout(LayoutKind.Sequential)]
    struct BITMAPINFOHEADER
    {
        public uint biSize;
        public int biWidth, biHeight;
        public ushort biPlanes, biBitCount;
        public uint biCompression, biSizeImage;
        public int biXPelsPerMeter, biYPelsPerMeter;
        public uint biClrUsed, biClrImportant;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct BITMAPINFO { public BITMAPINFOHEADER bmiHeader; }

    [StructLayout(LayoutKind.Sequential)]
    struct WNDCLASSEXW
    {
        public uint cbSize, style;
        public delegate* unmanaged[Stdcall]<IntPtr, uint, IntPtr, IntPtr, IntPtr> lpfnWndProc;
        public int cbClsExtra, cbWndExtra;
        public IntPtr hInstance, hIcon, hCursor, hbrBackground;
        public char* lpszMenuName, lpszClassName;
        public IntPtr hIconSm;
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct NOTIFYICONDATAW
    {
        public uint cbSize;
        public IntPtr hWnd;
        public uint uID, uFlags, uCallbackMessage;
        public IntPtr hIcon;
        public fixed char szTip[128];
        public uint dwState, dwStateMask;
        public fixed char szInfo[256];
        public uint uTimeoutOrVersion;
        public fixed char szInfoTitle[64];
        public uint dwInfoFlags;
        public Guid guidItem;
        public IntPtr hBalloonIcon;
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] static extern IntPtr GetModuleHandleW(string? name);
    [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
    [DllImport("user32.dll")] static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, bool attach);
    [DllImport("user32.dll", SetLastError = true)] static extern ushort RegisterClassExW(ref WNDCLASSEXW wc);
    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern IntPtr CreateWindowExW(int exStyle, string className, string windowName, int style,
        int x, int y, int width, int height, IntPtr parent, IntPtr menu, IntPtr instance, IntPtr param);
    [DllImport("user32.dll")] static extern bool DestroyWindow(IntPtr hWnd);
    [DllImport("user32.dll")] static extern IntPtr DefWindowProcW(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr hWnd, int cmd);
    [DllImport("user32.dll")] static extern bool IsZoomed(IntPtr hWnd);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr hWnd);
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] static extern bool PostMessageW(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr hWnd, out RECT rect);
    [DllImport("user32.dll")] static extern bool GetClientRect(IntPtr hWnd, out RECT rect);
    [DllImport("user32.dll")] static extern int GetWindowLongW(IntPtr hWnd, int index);
    [DllImport("user32.dll")] static extern int SetWindowLongW(IntPtr hWnd, int index, int value);
    [DllImport("user32.dll")] static extern bool SetWindowPos(IntPtr hWnd, IntPtr after, int x, int y, int cx, int cy, uint flags);
    [DllImport("user32.dll")] static extern bool SetLayeredWindowAttributes(IntPtr hWnd, uint key, byte alpha, uint flags);
    [DllImport("user32.dll")] static extern bool UpdateLayeredWindow(IntPtr hWnd, IntPtr dstDc, ref POINT dstPt, ref SIZE size,
        IntPtr srcDc, ref POINT srcPt, uint key, ref BLENDFUNCTION blend, uint flags);
    [DllImport("user32.dll")] static extern bool PrintWindow(IntPtr hWnd, IntPtr hdcBlt, uint flags);
    [DllImport("user32.dll")] static extern IntPtr GetDC(IntPtr hWnd);
    [DllImport("user32.dll")] static extern int ReleaseDC(IntPtr hWnd, IntPtr hdc);
    [DllImport("user32.dll")] static extern bool GetCursorPos(out POINT pt);
    [DllImport("user32.dll")] static extern IntPtr SetCapture(IntPtr hWnd);
    [DllImport("user32.dll")] static extern bool ReleaseCapture();
    [DllImport("user32.dll")] static extern IntPtr LoadCursorW(IntPtr instance, IntPtr name);
    [DllImport("user32.dll")] static extern IntPtr LoadIconW(IntPtr instance, IntPtr name);
    [DllImport("user32.dll")] static extern IntPtr CopyIcon(IntPtr hIcon);
    [DllImport("user32.dll")] static extern bool DestroyIcon(IntPtr hIcon);
    [DllImport("user32.dll")] static extern int GetSystemMetrics(int index);
    [DllImport("user32.dll")] static extern bool SystemParametersInfoW(uint action, uint param, out RECT rect, uint winIni);
    [DllImport("user32.dll")] static extern bool RegisterHotKey(IntPtr hWnd, int id, uint modifiers, uint vk);
    [DllImport("user32.dll")] static extern bool UnregisterHotKey(IntPtr hWnd, int id);
    [DllImport("user32.dll")] static extern bool EnumWindows(delegate* unmanaged[Stdcall]<IntPtr, IntPtr, int> proc, IntPtr lParam);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);
    [DllImport("user32.dll")] static extern IntPtr CreatePopupMenu();
    [DllImport("user32.dll")] static extern bool DestroyMenu(IntPtr hMenu);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern bool AppendMenuW(IntPtr hMenu, uint flags, UIntPtr idNewItem, string? newItem);
    [DllImport("user32.dll")] static extern uint TrackPopupMenuEx(IntPtr hMenu, uint flags, int x, int y, IntPtr hWnd, IntPtr lptpm);
    [DllImport("gdi32.dll")] static extern IntPtr CreateCompatibleDC(IntPtr hdc);
    [DllImport("gdi32.dll")] static extern bool DeleteDC(IntPtr hdc);
    [DllImport("gdi32.dll")] static extern IntPtr SelectObject(IntPtr hdc, IntPtr obj);
    [DllImport("gdi32.dll")] static extern bool DeleteObject(IntPtr obj);
    [DllImport("gdi32.dll")] static extern IntPtr CreateDIBSection(IntPtr hdc, ref BITMAPINFO pbmi, uint usage, out IntPtr bits, IntPtr section, uint offset);
    [DllImport("shell32.dll", CharSet = CharSet.Unicode)] static extern bool Shell_NotifyIconW(uint message, ref NOTIFYICONDATAW data);
    [DllImport("shell32.dll", CharSet = CharSet.Unicode)] static extern uint ExtractIconExW(string file, int index, IntPtr* large, IntPtr* small, uint count);
}
