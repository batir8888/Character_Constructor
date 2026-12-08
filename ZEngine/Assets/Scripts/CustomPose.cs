#nullable enable
using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using ZEngine;
using ZEngine.UIElements;

// Interactive custom pose editor for both Main and Anime characters.
// Applies deterministic bone-angle offsets over Idle frame 0 in LateStep (before PoseFolds,
// CharacterDynamics, Stockings and Kagune so cloth, folds, hair and attachments follow the custom pose).
public partial class CharacterStudio
{
    static readonly string[] poseModes = { "Анимация", "Своя поза" };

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
                float raw = e.newValue * Sign;
                onEdit(jointIndex, Component, raw, false);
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

    readonly float[,] poseAngles = new float[PoseCatalog.Joints.Length, 3];
    float poseRootY;
    bool customPoseEnabled;
    int posePreset;
    int poseGroup;

    RigPoseBinding mainPoseRig = null!;
    RigPoseBinding? secondPoseRig;
    ChoiceGroup poseModeChoice = null!, posePresetChoice = null!, poseGroupChoice = null!;
    PoseJointCard[] poseCards = Array.Empty<PoseJointCard>();
    VisualElement poseRootCard = null!;
    Slider poseRootSlider = null!;
    Label poseRootValue = null!;
    Button poseRootReset = null!;
    bool poseReady;

    RigPoseBinding ActivePoseRig => Second && secondPoseRig != null ? secondPoseRig : mainPoseRig;

    static RigPoseBinding BindPoseRig(GameObject rigRoot)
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

    void SetUpPose(VisualElement root)
    {
        mainPoseRig = BindPoseRig(rig);
        if (second != null)
            secondPoseRig = BindPoseRig(second.transform.Find("Rig")!.gameObject);

        poseModeChoice = new ChoiceGroup(root, "poseModes", poseModes, i => SetCustomPoseEnabled(i == 1, recordHistory: true));
        root.Q<Button>("poseResetAll")!.clicked += () => ResetCustomPose(exitCustomMode: true, recordHistory: true);
        root.Q<Button>("poseMirror")!.clicked += MirrorCustomPose;

        posePresetChoice = new ChoiceGroup(
            root, "posePresets",
            PoseCatalog.Presets.Select(p => p.Name).ToArray(),
            i => ApplyPosePreset(i, recordHistory: true));

        poseGroupChoice = new ChoiceGroup(root, "poseGroups", PoseCatalog.Groups, ShowPoseGroup);

        var list = root.Q<VisualElement>("poseSliders")!;

        // Pelvis vertical height offset control (lets crouch / jump poses sit naturally on the dais).
        poseRootCard = new VisualElement();
        poseRootCard.AddToClassList("poseCard");
        var rootLine = new VisualElement();
        rootLine.AddToClassList("adjustLine");
        var rootCaption = new Label("Высота таза");
        rootCaption.AddToClassList("poseJointTitle");
        poseRootValue = new Label("0 см");
        poseRootValue.AddToClassList("faceValue");
        poseRootReset = new Button { name = "poseReset_RootY", text = "0" };
        poseRootReset.AddToClassList("faceReset");
        poseRootSlider = new Slider
        {
            name = "pose_RootY",
            lowValue = PoseCatalog.RootYMin,
            highValue = PoseCatalog.RootYMax,
        };
        poseRootSlider.AddToClassList("adjustSlider");
        poseRootSlider.SetValueWithoutNotify(0f);
        poseRootSlider.RegisterValueChangedCallback<float>(e =>
        {
            OnPoseRootYChanged(e.newValue, discrete: false);
        });
        poseRootReset.clicked += () => OnPoseRootYChanged(0f, discrete: true);
        rootLine.Add(rootCaption);
        rootLine.Add(poseRootValue);
        rootLine.Add(poseRootReset);
        poseRootCard.Add(rootLine);
        poseRootCard.Add(poseRootSlider);
        list.Add(poseRootCard);

        poseCards = new PoseJointCard[PoseCatalog.Joints.Length];
        for (int i = 0; i < PoseCatalog.Joints.Length; i++)
        {
            poseCards[i] = new PoseJointCard(i, PoseCatalog.Joints[i], OnPoseAxisChanged, OnPoseJointReset);
            list.Add(poseCards[i].Element);
        }

        poseReady = true;
        ShowPoseGroup(0);
        SyncPoseUi();
    }

    void ShowPoseGroup(int groupIndex)
    {
        poseGroup = Math.Clamp(groupIndex, 0, PoseCatalog.Groups.Length - 1);
        poseGroupChoice.Show(poseGroup);
        string wanted = PoseCatalog.Groups[poseGroup];
        poseRootCard.style.display = poseGroup == 0 || wanted == "Корпус" ? DisplayStyle.Flex : DisplayStyle.None;
        foreach (var card in poseCards)
            card.Element.style.display = poseGroup == 0 || card.Group == wanted ? DisplayStyle.Flex : DisplayStyle.None;
    }

    void SetCustomPoseEnabled(bool enabled, bool recordHistory)
    {
        if (enabled == customPoseEnabled)
        {
            SyncPoseUi();
            return;
        }
        customPoseEnabled = enabled;
        if (customPoseEnabled)
        {
            EnterPoseBase();
            values["status"].text = "Режим своей позы";
        }
        else
        {
            RestoreRigBase(ActivePoseRig);
            Play();
            values["status"].text = "Возврат к анимации";
        }
        SyncPoseUi();
        Refresh();
        if (recordHistory) CommitHistory(label: customPoseEnabled ? "Своя поза" : "Анимация");
    }

    // Parks the active animator cleanly on Idle frame 0 so custom joint angles are deterministic across restarts.
    void EnterPoseBase()
    {
        motionAudio?.Stop();
        dynamics.Reset();
        animator.Play("Idle", 0f);
        animator.speed = 0f;
        var binding = ActivePoseRig;
        if (!binding.Captured)
        {
            binding.NeedsCapture = true;
            binding.CaptureDelayFrames = 1;
        }
    }

    void OnPoseRootYChanged(float value, bool discrete)
    {
        poseRootY = Math.Clamp(value, PoseCatalog.RootYMin, PoseCatalog.RootYMax);
        posePreset = -1;
        if (!customPoseEnabled)
        {
            customPoseEnabled = true;
            EnterPoseBase();
        }
        SyncPoseUi();
        ShowSaveState();
        CommitHistory(discrete ? null : "pose:RootY", discrete ? "Сброс высоты таза" : "Высота таза");
    }

    void OnPoseAxisChanged(int jointIndex, int component, float rawDegrees, bool discrete)
    {
        poseAngles[jointIndex, component] = PoseCatalog.ClampAxis(PoseCatalog.Joints[jointIndex], component, rawDegrees);
        posePreset = -1;
        if (!customPoseEnabled)
        {
            customPoseEnabled = true;
            EnterPoseBase();
        }
        SyncPoseUi();
        ShowSaveState();
        string bone = PoseCatalog.Joints[jointIndex].Bone;
        CommitHistory(discrete ? null : $"pose:{bone}.{component}", PoseCatalog.Joints[jointIndex].Label);
    }

    void OnPoseJointReset(int jointIndex)
    {
        poseAngles[jointIndex, 0] = 0f;
        poseAngles[jointIndex, 1] = 0f;
        poseAngles[jointIndex, 2] = 0f;
        posePreset = IsPoseZero() ? 0 : -1;
        SyncPoseUi();
        ShowSaveState();
        CommitHistory(label: "Сброс: " + PoseCatalog.Joints[jointIndex].Label);
    }

    void ApplyPosePreset(int presetIndex, bool recordHistory)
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
            // "Исходная" returns smoothly to the original pose.
            if (customPoseEnabled)
            {
                customPoseEnabled = false;
                RestoreRigBase(ActivePoseRig);
                Play();
            }
            values["status"].text = "Исходная поза восстановлена";
        }
        else
        {
            if (!customPoseEnabled)
            {
                customPoseEnabled = true;
                EnterPoseBase();
            }
            values["status"].text = "Поза: " + preset.Name;
        }
        SyncPoseUi();
        Refresh();
        if (recordHistory) CommitHistory(label: "Поза: " + preset.Name);
    }

    void ResetCustomPose(bool exitCustomMode, bool recordHistory)
    {
        Array.Clear(poseAngles, 0, poseAngles.Length);
        poseRootY = 0f;
        posePreset = 0;
        if (exitCustomMode && customPoseEnabled)
        {
            customPoseEnabled = false;
            RestoreRigBase(ActivePoseRig);
            Play();
        }
        SyncPoseUi();
        Refresh();
        values["status"].text = "Исходная поза восстановлена";
        if (recordHistory) CommitHistory(label: "Исходная поза");
    }

    void MirrorCustomPose()
    {
        var mirrored = PoseCatalog.Mirror(poseAngles);
        Array.Copy(mirrored, poseAngles, poseAngles.Length);
        posePreset = IsPoseZero() ? 0 : -1;
        if (!customPoseEnabled && !IsPoseZero())
        {
            customPoseEnabled = true;
            EnterPoseBase();
        }
        SyncPoseUi();
        ShowSaveState();
        values["status"].text = "Поза отражена Л / П";
        CommitHistory(label: "Отразить позу");
    }

    bool IsPoseZero()
    {
        if (MathF.Abs(poseRootY) > 0.001f) return false;
        for (int i = 0; i < PoseCatalog.Joints.Length; i++)
            if (MathF.Abs(poseAngles[i, 0]) > 0.25f || MathF.Abs(poseAngles[i, 1]) > 0.25f || MathF.Abs(poseAngles[i, 2]) > 0.25f)
                return false;
        return true;
    }

    void SyncPoseUi()
    {
        if (!poseReady) return;
        poseModeChoice.Show(customPoseEnabled ? 1 : 0);
        posePresetChoice.Show(posePreset);

        poseRootSlider.SetValueWithoutNotify(poseRootY);
        int cm = (int)MathF.Round(poseRootY * 100f);
        poseRootValue.text = cm > 0 ? $"+{cm} см" : $"{cm} см";
        bool rootChanged = MathF.Abs(poseRootY) > 0.003f;
        poseRootReset.visible = rootChanged;
        poseRootCard.EnableInClassList("changed", rootChanged);

        foreach (var card in poseCards)
            card.Sync(poseAngles);
    }

    static void CaptureRigBase(RigPoseBinding binding)
    {
        if (binding.Root != null)
            binding.BaseRootPos = binding.Root.localPosition;
        for (int i = 0; i < binding.Bones.Length; i++)
            if (binding.Bones[i] is { } b)
                binding.BaseRot[i] = b.localRotation;
        binding.Captured = true;
        binding.NeedsCapture = false;
    }

    static void RestoreRigBase(RigPoseBinding binding)
    {
        if (!binding.Captured) return;
        if (binding.Root != null)
            binding.Root.localPosition = binding.BaseRootPos;
        for (int i = 0; i < binding.Bones.Length; i++)
            if (binding.Bones[i] is { } b)
                b.localRotation = binding.BaseRot[i];
    }

    // Runs at the beginning of LateStep, right after Animator evaluates and before PoseFolds / Dynamics / Stockings / Kagune.
    void ApplyCustomPose()
    {
        if (!poseReady) return;
        var binding = ActivePoseRig;

        // Capture Idle frame-0 base pose once Animator has evaluated Idle for this rig.
        if (binding.NeedsCapture && (customPoseEnabled || motion == 0))
        {
            if (binding.CaptureDelayFrames > 0)
            {
                binding.CaptureDelayFrames--;
                return;
            }
            CaptureRigBase(binding);
        }

        if (!customPoseEnabled || !binding.Captured) return;

        if (binding.Root != null)
            binding.Root.localPosition = binding.BaseRootPos + new float3(0f, poseRootY, 0f);

        for (int i = 0; i < PoseCatalog.Joints.Length; i++)
        {
            var bone = binding.Bones[i];
            if (bone == null) continue;
            float rx = poseAngles[i, 0];
            float ry = poseAngles[i, 1];
            float rz = poseAngles[i, 2];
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

    void ExportPoseToSnapshot(StudioSnapshot snap)
    {
        snap.CustomPoseEnabled = customPoseEnabled;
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

    void RestorePoseFromSnapshot(StudioSnapshot snap)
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
        customPoseEnabled = snap.CustomPoseEnabled;
        if (!customPoseEnabled && mainPoseRig != null)
        {
            RestoreRigBase(ActivePoseRig);
        }
        SyncPoseUi();
    }
}
