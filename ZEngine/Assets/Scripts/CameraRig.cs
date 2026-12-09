#nullable enable
using System;
using ZEngine;
using ZEngine.UIElements;

// Owns turntable camera framing, zoom, vertical pan, view presets, and pointer/keyboard stand rotation.
internal sealed class CameraRig
{
    internal static readonly string[] ViewNames = { "Рост", "Лицо", "Одежда", "Ноги" };
    internal const float BaseFov = 30f, CameraPitch = 6f, CompanionCameraPitch = 4f;
    const float ReferenceWidth = 1280f, ReferenceHeight = 720f;

    readonly GameObject cameraObject;
    readonly Camera camera;
    readonly ChoiceGroup viewChoice;
    readonly VisualElement hintBar;

    internal int View;
    internal float Zoom = 1f;
    internal float Pan;
    internal float Angle = -14f;

    bool draggingStand;
    float lastPointerX, lastPointerY;

    internal Camera Camera => camera;
    internal Transform Transform => cameraObject.transform;
    internal bool DraggingStand => draggingStand;

    internal CameraRig(
        GameObject cameraObject,
        VisualElement root,
        VisualElement hintBar,
        Action onViewChanged)
    {
        this.cameraObject = cameraObject;
        camera = cameraObject.GetComponent<Camera>()!;
        this.hintBar = hintBar;

        viewChoice = new ChoiceGroup(root, "viewChoices", ViewNames, i =>
        {
            View = i;
            Zoom = 1f;
            Pan = 0f;
            onViewChanged();
        });
        root.Q<Button>("resetView")!.clicked += () =>
        {
            ResetView();
            onViewChanged();
        };
    }

    internal void ResetView()
    {
        Angle = -14f;
        Zoom = 1f;
        Pan = 0f;
    }

    internal void FocusFace()
    {
        View = 1;
        Zoom = 1f;
        Pan = 0f;
        Angle = -8f;
    }

    internal void ResetZoomAndPan()
    {
        Zoom = 1f;
        Pan = 0f;
    }

    internal void BeginDrag(float pointerX, float pointerY)
    {
        draggingStand = true;
        lastPointerX = pointerX;
        lastPointerY = pointerY;
    }

    internal void StopDrag() => draggingStand = false;

    internal Ray PointerRay() => camera.ScreenPointToRay(Input.mousePosition);

    internal void RotateStand(CharacterActor actor)
    {
        Angle %= 360f;
        // Fitting dais stays stationary so ZEngine's real-time Radiance Cascades probes do not flicker.
        actor.Root.transform.localEulerAngles = new float3(0f, 180f + Angle, 0f);
    }

    float BaseHalfHeight(CharacterActor actor, int motionIndex)
    {
        float grow = Math.Max(1f, actor.Height) * actor.StandardHeight;
        float fullSize = (motionIndex == 3 ? .82f : .64f) * grow;
        float detailSize = View switch { 1 => .16f, 3 => .30f, _ => .38f };
        return View == 0 ? fullSize : detailSize * actor.Size;
    }

    internal void FrameStudio(CharacterActor actor, int motionIndex, float activeInspectorWidth)
    {
        RotateStand(actor);
        float grow = Math.Max(1f, actor.Height) * actor.StandardHeight;
        float fullCenter = (motionIndex == 3 ? .60f : .47f) * grow;
        float detailCenter = View switch
        {
            1 => actor.Spec.FaceDetailCenter,
            3 => .23f,
            _ => actor.Spec.OutfitDetailCenter,
        };
        float baseHalf = BaseHalfHeight(actor, motionIndex);
        float half = baseHalf / Zoom;
        float distance = baseHalf / MathF.Tan(BaseFov * math.TORADIANS * .5f);
        camera.orthographic = false;
        // Zoom narrows FoV instead of dollying in so close-ups never clip the face.
        camera.fieldOfView = 2f * MathF.Atan(half / distance) * math.TODEGREES;
        hintBar.style.display = View == 0 && Zoom <= 1f ? DisplayStyle.Flex : DisplayStyle.None;

        float offset = activeInspectorWidth * half / InterfaceHeight();
        float center = (View == 0 ? fullCenter : detailCenter * actor.Size) + Pan;
        float pitch = CameraPitch * math.TORADIANS;
        cameraObject.transform.position = new float3(
            -offset,
            center + distance * MathF.Sin(pitch),
            -distance * MathF.Cos(pitch));
        viewChoice.Show(View);
    }

    internal void FrameCompanion(CharacterActor actor, bool companionNative, CompanionWindow.KeyMode key)
    {
        RotateStand(actor);
        camera.clearFlags = CameraClearFlags.SolidColor;
        if (companionNative)
        {
            camera.backgroundColor = key == CompanionWindow.KeyMode.Green
                ? new Color(0f, 0.82f, 0f, 1f)
                : new Color(0.82f, 0f, 0.82f, 1f);
        }
        else
        {
            camera.backgroundColor = new Color(0.06f, 0.09f, 0.11f, 1f);
        }

        float grow = Math.Max(1f, actor.Height) * actor.StandardHeight;
        float half = 0.96f * grow;
        float center = 0.66f * grow;
        float distance = half / MathF.Tan(BaseFov * math.TORADIANS * 0.5f);
        float pitch = CompanionCameraPitch * math.TORADIANS;

        camera.orthographic = false;
        camera.fieldOfView = BaseFov;
        cameraObject.transform.position = new float3(
            0f,
            center + distance * MathF.Sin(pitch),
            -distance * MathF.Cos(pitch));
    }

    internal void HandleWheel(float deltaY, float pointerY, CharacterActor actor, int motionIndex, float activeInspectorWidth)
    {
        if (deltaY == 0f) return;
        float factor = deltaY < 0f ? 1.15f : 1f / 1.15f;
        float from = pointerY / InterfaceHeight();
        float before = BaseHalfHeight(actor, motionIndex) / Zoom;
        float next = Math.Clamp(Zoom * factor, 1f, 5f);
        float after = before * Zoom / next;
        Pan = next <= 1f ? 0f : Math.Clamp(Pan + (.5f - from) * 2f * (before - after), -.75f * actor.Size, .75f * actor.Size);
        Zoom = next;
        FrameStudio(actor, motionIndex, activeInspectorWidth);
    }

    internal void TickInput(CharacterActor actor, int motionIndex, float activeInspectorWidth)
    {
        float dir = (Input.GetKey(KeyCode.RightArrow) ? 1f : 0f) - (Input.GetKey(KeyCode.LeftArrow) ? 1f : 0f);
        float rotation = dir * Time.unscaledDeltaTime * 75f;
        if (draggingStand)
        {
            if (Input.GetMouseButton(0))
            {
                float x = Input.mousePosition.x, y = Input.mousePosition.y;
                rotation -= (x - lastPointerX) * 360f / Math.Max(1, Screen.width);
                if (Zoom > 1f && y != lastPointerY)
                {
                    float size = BaseHalfHeight(actor, motionIndex) / Zoom;
                    Pan = Math.Clamp(Pan - (y - lastPointerY) * 2f * size / Math.Max(1, Screen.height),
                        -.75f * actor.Size, .75f * actor.Size);
                    FrameStudio(actor, motionIndex, activeInspectorWidth);
                }
                lastPointerX = x;
                lastPointerY = y;
            }
            else
            {
                draggingStand = false;
            }
        }
        if (rotation != 0f)
        {
            Angle += rotation;
            RotateStand(actor);
        }
    }

    static float InterfaceHeight()
    {
        float width = Math.Max(1, Screen.width), tall = Math.Max(1, Screen.height);
        return tall / MathF.Sqrt(width / ReferenceWidth * (tall / ReferenceHeight));
    }
}
