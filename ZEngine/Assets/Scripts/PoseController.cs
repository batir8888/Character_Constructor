#nullable enable
using System;
using System.Collections.Generic;
using System.Linq;
using ZEngine;
using ZEngine.UIElements;

// Interactive custom pose editor supporting any number of registered CharacterActors.
// Applies deterministic local bone-angle deltas over Idle frame 0 at the start of LateStep.
internal sealed class PoseController
{
    static readonly string[] PoseModes = { "Анимация", "Своя поза" };

    sealed class RigPoseBinding
    {
        internal Transform? Root;
        internal readonly Transform?[] Bones = new Transform?[PoseCatalog.Joints.Length];
        internal readonly quaternion[] BaseRot = new quaternion[PoseCatalog.Joints.Length];
        internal float3 BaseRootPos;
        internal bool Captured;
        internal bool NeedsCapture;
        internal int CaptureDelayFrames;
    }

    sealed class PoseAxisControl
    {
        internal readonly int JointIndex;
        internal readonly int Component;
        internal readonly float Sign;
        internal readonly VisualElement Element = new();
        readonly Label reading = new();
        readonly Slider slider = new();
        readonly Button reset = new() { text = "0" };

        internal PoseAxisControl(int jointIndex, string bone, PoseCatalog.AxisDef axis, Action<int, int, float, bool> onEdit)
        {
            JointIndex = jointIndex;
            Component = axis.Component;
            Sign = axis.Sign;
            Element.AddToClassList("poseAxis");

            var line = new VisualElement();
            line.AddToClassList("adjustLine");

            var caption = new Label(axis.Label);
            caption.AddToClassList("poseAxisName");
            reading.AddToClassList("faceValue");

            reset.name = $"poseReset_{bone}_{axis.Component}";
            reset.AddToClassList("faceReset");
            slider.name = $"pose_{bone}_{axis.Component}";
            slider.AddToClassList("adjustSlider");
            slider.lowValue = axis.Min;
            slider.highValue = axis.Max;
            slider.SetValueWithoutNotify(0f);

            line.Add(caption);
            line.Add(reading);
            line.Add(reset);
            Element.Add(line);
            Element.Add(slider);

            slider.RegisterValueChangedCallback<float>(e =>
            {
                onEdit(jointIndex, Component, e.newValue * Sign, false);
                ShowValue(e.newValue);
            });
            reset.clicked += () =>
            {
                onEdit(jointIndex, Component, 0f, true);
                SyncRaw(0f);
            };
        }

        internal void SyncRaw(float rawDegrees)
        {
            float ui = rawDegrees * Sign;
            slider.SetValueWithoutNotify(ui);
            ShowValue(ui);
        }

        void ShowValue(float uiDegrees)
        {
            bool active = MathF.Abs(uiDegrees) > 0.25f;
            int rounded = (int)MathF.Round(uiDegrees);
            reading.text = rounded > 0 ? $"+{rounded}°" : $"{rounded}°";
            reset.visible = active;
            Element.EnableInClassList("changed", active);
        }
    }

    sealed class PoseJointCard
    {
        internal readonly int JointIndex;
        internal readonly string Group;
        internal readonly VisualElement Element = new();
        internal readonly PoseAxisControl[] Controls;
        readonly Button resetJoint = new() { text = "Сброс" };

        internal PoseJointCard(int jointIndex, PoseCatalog.JointDef def, Action<int, int, float, bool> onEdit, Action<int> onResetJoint)
        {
            JointIndex = jointIndex;
            Group = def.Group;
            Element.AddToClassList("poseCard");

            var head = new VisualElement();
            head.AddToClassList("poseCardHeader");
            var title = new Label(def.Label);
            title.AddToClassList("poseJointTitle");
            resetJoint.name = "poseResetJoint_" + def.Bone;
            resetJoint.AddToClassList("poseJointReset");
            resetJoint.clicked += () => onResetJoint(jointIndex);
            head.Add(title);
            head.Add(resetJoint);
            Element.Add(head);

            Controls = new PoseAxisControl[def.Axes.Length];
            for (int i = 0; i < def.Axes.Length; i++)
            {
                Controls[i] = new PoseAxisControl(jointIndex, def.Bone, def.Axes[i], onEdit);
                Element.Add(Controls[i].Element);
            }
        }

        internal void Sync(float[,] angles)
        {
            bool any = false;
            foreach (var c in Controls)
            {
                float v = angles[JointIndex, c.Component];
                c.SyncRaw(v);
                if (MathF.Abs(v) > 0.25f) any = true;
            }
            resetJoint.visible = any;
            Element.EnableInClassList("changed", any);
        }
    }

    readonly Dictionary<CharacterActor, RigPoseBinding> bindings = new();
    readonly float[,] poseAngles = new float[PoseCatalog.Joints.Length, 3];
    float poseRootY;
    int posePreset;
    int poseGroup;

    readonly ChoiceGroup modeChoice, presetChoice, groupChoice;
    readonly PoseJointCard[] cards;
    readonly VisualElement rootCard;
    readonly Slider rootSlider;
    readonly Label rootValue;
    readonly Button rootReset;

    readonly Func<CharacterActor> getActiveActor;
    readonly Action onEnterPoseBase;
    readonly Action onExitToAnimation;
    readonly Action onRefreshStudio;
    readonly Action<string?, string> onCommitHistory;
    readonly Action<string> onStatus;

    internal bool Enabled { get; private set; }

    internal PoseController(
        IReadOnlyList<CharacterActor> actors,
        VisualElement root,
        Func<CharacterActor> getActiveActor,
        Action onEnterPoseBase,
        Action onExitToAnimation,
        Action onRefreshStudio,
        Action<string?, string> onCommitHistory,
        Action<string> onStatus)
    {
        this.getActiveActor = getActiveActor;
        this.onEnterPoseBase = onEnterPoseBase;
        this.onExitToAnimation = onExitToAnimation;
        this.onRefreshStudio = onRefreshStudio;
        this.onCommitHistory = onCommitHistory;
        this.onStatus = onStatus;

        foreach (var actor in actors)
            bindings[actor] = BindRig(actor.Rig);

        modeChoice = new ChoiceGroup(root, "poseModes", PoseModes, i => SetEnabled(i == 1, recordHistory: true));
        root.Q<Button>("poseResetAll")!.clicked += () => ResetAll(exitCustomMode: true, recordHistory: true);
        root.Q<Button>("poseMirror")!.clicked += Mirror;

        presetChoice = new ChoiceGroup(
            root, "posePresets",
            PoseCatalog.Presets.Select(p => p.Name).ToArray(),
            i => ApplyPreset(i, recordHistory: true));

        groupChoice = new ChoiceGroup(root, "poseGroups", PoseCatalog.Groups, ShowGroup);

        var list = root.Q<VisualElement>("poseSliders")!;

        rootCard = new VisualElement();
        rootCard.AddToClassList("poseCard");
        var rootLine = new VisualElement();
        rootLine.AddToClassList("adjustLine");
        var rootCaption = new Label("Высота таза");
        rootCaption.AddToClassList("poseJointTitle");
        rootValue = new Label("0 см");
        rootValue.AddToClassList("faceValue");
        rootReset = new Button { name = "poseReset_RootY", text = "0" };
        rootReset.AddToClassList("faceReset");
        rootSlider = new Slider
        {
            name = "pose_RootY",
            lowValue = PoseCatalog.RootYMin,
            highValue = PoseCatalog.RootYMax,
        };
        rootSlider.AddToClassList("adjustSlider");
        rootSlider.SetValueWithoutNotify(0f);
        rootSlider.RegisterValueChangedCallback<float>(e => OnRootYChanged(e.newValue, discrete: false));
        rootReset.clicked += () => OnRootYChanged(0f, discrete: true);
        rootLine.Add(rootCaption);
        rootLine.Add(rootValue);
        rootLine.Add(rootReset);
        rootCard.Add(rootLine);
        rootCard.Add(rootSlider);
        list.Add(rootCard);

        cards = new PoseJointCard[PoseCatalog.Joints.Length];
        for (int i = 0; i < PoseCatalog.Joints.Length; i++)
        {
            cards[i] = new PoseJointCard(i, PoseCatalog.Joints[i], OnAxisChanged, OnJointReset);
            list.Add(cards[i].Element);
        }

        ShowGroup(0);
        SyncUi();
    }

    static RigPoseBinding BindRig(GameObject rigRoot)
    {
        var binding = new RigPoseBinding { NeedsCapture = true, CaptureDelayFrames = 1 };
        var byName = new Dictionary<string, Transform>(StringComparer.Ordinal);
        foreach (var tr in rigRoot.GetComponentsInChildren<Transform>(true))
            byName[tr.gameObject.name] = tr;

        byName.TryGetValue("Root", out binding.Root);
        for (int i = 0; i < PoseCatalog.Joints.Length; i++)
            byName.TryGetValue(PoseCatalog.Joints[i].Bone, out binding.Bones[i]);
        return binding;
    }

    void ShowGroup(int groupIndex)
    {
        poseGroup = Math.Clamp(groupIndex, 0, PoseCatalog.Groups.Length - 1);
        groupChoice.Show(poseGroup);
        string wanted = PoseCatalog.Groups[poseGroup];
        rootCard.style.display = poseGroup == 0 || wanted == "Корпус" ? DisplayStyle.Flex : DisplayStyle.None;
        foreach (var card in cards)
            card.Element.style.display = poseGroup == 0 || card.Group == wanted ? DisplayStyle.Flex : DisplayStyle.None;
    }

    internal void SetEnabled(bool enabled, bool recordHistory)
    {
        if (enabled == Enabled)
        {
            SyncUi();
            return;
        }
        Enabled = enabled;
        if (Enabled)
        {
            EnterPoseBase(getActiveActor());
            onStatus("Режим своей позы");
        }
        else
        {
            RestoreRigBase(getActiveActor());
            onExitToAnimation();
            onStatus("Возврат к анимации");
        }
        SyncUi();
        onRefreshStudio();
        if (recordHistory) onCommitHistory(null, Enabled ? "Своя поза" : "Анимация");
    }

    // Disables custom pose mode cleanly when the user picks an animation clip.
    internal bool ExitForMotion(CharacterActor activeActor)
    {
        if (!Enabled) return false;
        Enabled = false;
        RestoreRigBase(activeActor);
        SyncUi();
        return true;
    }

    internal void EnterPoseBase(CharacterActor activeActor)
    {
        onEnterPoseBase();
        if (bindings.TryGetValue(activeActor, out var binding) && !binding.Captured)
        {
            binding.NeedsCapture = true;
            binding.CaptureDelayFrames = 1;
        }
    }

    void OnRootYChanged(float value, bool discrete)
    {
        poseRootY = Math.Clamp(value, PoseCatalog.RootYMin, PoseCatalog.RootYMax);
        posePreset = -1;
        if (!Enabled)
        {
            Enabled = true;
            EnterPoseBase(getActiveActor());
        }
        SyncUi();
        onCommitHistory(discrete ? null : "pose:RootY", discrete ? "Сброс высоты таза" : "Высота таза");
    }

    void OnAxisChanged(int jointIndex, int component, float rawDegrees, bool discrete)
    {
        poseAngles[jointIndex, component] = PoseCatalog.ClampAxis(PoseCatalog.Joints[jointIndex], component, rawDegrees);
        posePreset = -1;
        if (!Enabled)
        {
            Enabled = true;
            EnterPoseBase(getActiveActor());
        }
        SyncUi();
        string bone = PoseCatalog.Joints[jointIndex].Bone;
        onCommitHistory(discrete ? null : $"pose:{bone}.{component}", PoseCatalog.Joints[jointIndex].Label);
    }

    void OnJointReset(int jointIndex)
    {
        poseAngles[jointIndex, 0] = 0f;
        poseAngles[jointIndex, 1] = 0f;
        poseAngles[jointIndex, 2] = 0f;
        posePreset = IsPoseZero() ? 0 : -1;
        SyncUi();
        onCommitHistory(null, "Сброс: " + PoseCatalog.Joints[jointIndex].Label);
    }

    internal void ApplyPreset(int presetIndex, bool recordHistory)
    {
        posePreset = Math.Clamp(presetIndex, 0, PoseCatalog.Presets.Length - 1);
        Array.Clear(poseAngles, 0, poseAngles.Length);
        var preset = PoseCatalog.Presets[posePreset];
        poseRootY = Math.Clamp(preset.RootY, PoseCatalog.RootYMin, PoseCatalog.RootYMax);
        foreach (var (bone, x, y, z) in preset.Angles)
        {
            int idx = PoseCatalog.IndexOf(bone);
            if (idx < 0) continue;
            poseAngles[idx, 0] = x;
            poseAngles[idx, 1] = y;
            poseAngles[idx, 2] = z;
        }
        if (posePreset == 0)
        {
            if (Enabled)
            {
                Enabled = false;
                RestoreRigBase(getActiveActor());
                onExitToAnimation();
            }
            onStatus("Исходная поза восстановлена");
        }
        else
        {
            if (!Enabled)
            {
                Enabled = true;
                EnterPoseBase(getActiveActor());
            }
            onStatus("Поза: " + preset.Name);
        }
        SyncUi();
        onRefreshStudio();
        if (recordHistory) onCommitHistory(null, "Поза: " + preset.Name);
    }

    internal void ResetAll(bool exitCustomMode, bool recordHistory)
    {
        Array.Clear(poseAngles, 0, poseAngles.Length);
        poseRootY = 0f;
        posePreset = 0;
        if (exitCustomMode && Enabled)
        {
            Enabled = false;
            RestoreRigBase(getActiveActor());
            onExitToAnimation();
        }
        SyncUi();
        onRefreshStudio();
        onStatus("Исходная поза восстановлена");
        if (recordHistory) onCommitHistory(null, "Исходная поза");
    }

    void Mirror()
    {
        var mirrored = PoseCatalog.Mirror(poseAngles);
        Array.Copy(mirrored, poseAngles, poseAngles.Length);
        posePreset = IsPoseZero() ? 0 : -1;
        if (!Enabled && !IsPoseZero())
        {
            Enabled = true;
            EnterPoseBase(getActiveActor());
        }
        SyncUi();
        onStatus("Поза отражена Л / П");
        onCommitHistory(null, "Отразить позу");
    }

    bool IsPoseZero()
    {
        if (MathF.Abs(poseRootY) > 0.001f) return false;
        for (int i = 0; i < PoseCatalog.Joints.Length; i++)
            if (MathF.Abs(poseAngles[i, 0]) > 0.25f || MathF.Abs(poseAngles[i, 1]) > 0.25f || MathF.Abs(poseAngles[i, 2]) > 0.25f)
                return false;
        return true;
    }

    internal void SyncUi()
    {
        modeChoice.Show(Enabled ? 1 : 0);
        presetChoice.Show(posePreset);

        rootSlider.SetValueWithoutNotify(poseRootY);
        int cm = (int)MathF.Round(poseRootY * 100f);
        rootValue.text = cm > 0 ? $"+{cm} см" : $"{cm} см";
        bool rootChanged = MathF.Abs(poseRootY) > 0.003f;
        rootReset.visible = rootChanged;
        rootCard.EnableInClassList("changed", rootChanged);

        foreach (var card in cards)
            card.Sync(poseAngles);
    }

    static void CaptureRigBase(RigPoseBinding binding)
    {
        if (binding.Root != null) binding.BaseRootPos = binding.Root.localPosition;
        for (int i = 0; i < binding.Bones.Length; i++)
            if (binding.Bones[i] is { } b)
                binding.BaseRot[i] = b.localRotation;
        binding.Captured = true;
        binding.NeedsCapture = false;
    }

    internal void RestoreRigBase(CharacterActor actor)
    {
        if (!bindings.TryGetValue(actor, out var binding) || !binding.Captured) return;
        if (binding.Root != null) binding.Root.localPosition = binding.BaseRootPos;
        for (int i = 0; i < binding.Bones.Length; i++)
            if (binding.Bones[i] is { } b)
                b.localRotation = binding.BaseRot[i];
    }

    internal void Tick(CharacterActor activeActor, int motionIndex)
    {
        if (!bindings.TryGetValue(activeActor, out var binding)) return;

        if (binding.NeedsCapture && (Enabled || motionIndex == 0))
        {
            if (binding.CaptureDelayFrames > 0)
            {
                binding.CaptureDelayFrames--;
                return;
            }
            CaptureRigBase(binding);
        }

        if (!Enabled || !binding.Captured) return;

        if (binding.Root != null)
            binding.Root.localPosition = binding.BaseRootPos + new float3(0f, poseRootY, 0f);

        for (int i = 0; i < PoseCatalog.Joints.Length; i++)
        {
            var bone = binding.Bones[i];
            if (bone == null) continue;
            float rx = poseAngles[i, 0], ry = poseAngles[i, 1], rz = poseAngles[i, 2];
            if (MathF.Abs(rx) < 0.01f && MathF.Abs(ry) < 0.01f && MathF.Abs(rz) < 0.01f)
            {
                bone.localRotation = binding.BaseRot[i];
                continue;
            }
            var q = math.mul(
                math.mul(
                    quaternion.AxisAngle(new float3(1f, 0f, 0f), rx * math.TORADIANS),
                    quaternion.AxisAngle(new float3(0f, 1f, 0f), ry * math.TORADIANS)),
                quaternion.AxisAngle(new float3(0f, 0f, 1f), rz * math.TORADIANS));
            bone.localRotation = math.mul(binding.BaseRot[i], q);
        }
    }

    internal void ExportTo(StudioSnapshot snap)
    {
        snap.CustomPoseEnabled = Enabled;
        snap.PosePreset = posePreset;
        snap.PoseRootY = poseRootY;
        snap.PoseAngles.Clear();
        for (int i = 0; i < PoseCatalog.Joints.Length; i++)
        {
            float x = poseAngles[i, 0], y = poseAngles[i, 1], z = poseAngles[i, 2];
            if (MathF.Abs(x) > 0.05f || MathF.Abs(y) > 0.05f || MathF.Abs(z) > 0.05f)
                snap.PoseAngles[PoseCatalog.Joints[i].Bone] = new[] { x, y, z };
        }
    }

    internal void ImportFrom(StudioSnapshot snap, CharacterActor activeActor)
    {
        Array.Clear(poseAngles, 0, poseAngles.Length);
        poseRootY = Math.Clamp(snap.PoseRootY, PoseCatalog.RootYMin, PoseCatalog.RootYMax);
        foreach (var kv in snap.PoseAngles)
        {
            int idx = PoseCatalog.IndexOf(kv.Key);
            if (idx < 0 || kv.Value == null || kv.Value.Length < 3) continue;
            var def = PoseCatalog.Joints[idx];
            poseAngles[idx, 0] = PoseCatalog.ClampAxis(def, 0, kv.Value[0]);
            poseAngles[idx, 1] = PoseCatalog.ClampAxis(def, 1, kv.Value[1]);
            poseAngles[idx, 2] = PoseCatalog.ClampAxis(def, 2, kv.Value[2]);
        }
        posePreset = snap.PosePreset >= -1 && snap.PosePreset < PoseCatalog.Presets.Length
            ? snap.PosePreset
            : (IsPoseZero() ? 0 : -1);
        Enabled = snap.CustomPoseEnabled;
        if (!Enabled)
            RestoreRigBase(activeActor);
        SyncUi();
    }
}
