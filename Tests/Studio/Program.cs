#nullable enable
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;

static class Program
{
    static int passed, failed;

    static void Assert(bool condition, string message)
    {
        if (!condition) throw new Exception("Assertion failed: " + message);
    }

    static void AssertNear(float actual, float expected, float eps, string message)
    {
        if (MathF.Abs(actual - expected) > eps)
            throw new Exception($"Assertion failed ({message}): expected {expected}, got {actual}");
    }

    static void Run(string name, Action body)
    {
        try
        {
            body();
            passed++;
            Console.WriteLine("[PASS] " + name);
        }
        catch (Exception ex)
        {
            failed++;
            Console.WriteLine("[FAIL] " + name + ": " + ex.Message);
        }
    }

    static StudioSnapshot MakeSample(int seed)
    {
        var s = new StudioSnapshot
        {
            Version = 1,
            Summary = $"Модель #{seed + 1}",
            Figure = seed % 2,
            Shading = (seed / 2) % 2,
            Height = 0.90f + (seed % 5) * 0.05f,
            SoftBreast = 0.2f + (seed % 4) * 0.2f,
            SoftGlute = 0.3f + (seed % 3) * 0.2f,
            Tone = seed % 3,
            HairId = seed % 3 == 0 ? "" : "ZHair_Ponytail",
            KaguneChoice = seed % 3,
            KaguneMove = seed % 4,
            TopId = seed % 2 == 0 ? "Tee" : "Shirt",
            BottomId = seed % 2 == 0 ? "Shorts" : "Jeans",
            Underwear = seed % 3,
            Hosiery = seed % 2,
            Palette = seed % 3,
            StockingsTears = seed % 2 == 1 ? "0:12:4:0.02:1.1" : "",
            SecondHeight = 0.95f + (seed % 3) * 0.05f,
            SecondTop = seed % 2,
            SecondBottom = (seed + 1) % 2,
            SecondTopId = (seed % 3) switch { 0 => "Top", 1 => "Tee", _ => "Shirt" },
            SecondBottomId = (seed % 5) switch { 0 => "Shorts", 1 => "CanvasShorts", 2 => "Jeans", 3 => "Skirt", _ => "LeatherPants" },
            SecondUnderwear = seed % 3,
            SecondHosiery = seed % 2,
            SecondPalette = seed % 3,
            SecondStockingsTears = seed % 2 == 0 ? "1:18:3:0.015:0.4" : "",
            FacePreset = seed % 5,
            CustomPoseEnabled = seed % 2 == 1,
            PosePreset = seed % PoseCatalog.Presets.Length,
            PoseRootY = seed % 2 == 1 ? -0.12f : 0f,
            MotionClip = seed % 2 == 0 ? "Idle" : "Jump",
            View = seed % 4,
            Angle = -14f + seed * 3f,
        };
        s.Shapes["Подъём низа над бедром.L"] = 0.25f + (seed % 5) * 0.1f;
        s.Dyes["hairColor"] = 0x102030 + seed * 0x010203;
        s.Dyes["skin"] = 0xFFE6D6;
        s.FaceWeights["mouthSmileLeft"] = Math.Clamp(0.1f + (seed % 8) * 0.1f, 0f, 1f);
        s.FaceWeights["jawOpen"] = Math.Clamp((seed % 5) * 0.15f, 0f, 1f);
        if (s.CustomPoseEnabled)
        {
            s.PoseAngles["Head"] = new[] { 10f + seed, -15f, 5f };
            s.PoseAngles["UpperArm.R"] = new[] { 25f, -20f, -60f - seed };
            s.PoseAngles["Shin.L"] = new[] { 45f, 0f, 0f };
        }
        return s;
    }

    static int Main()
    {
        Run("UndoHistory: sequential undo and redo", () =>
        {
            var h = new UndoHistory<StudioSnapshot>(s => s.Clone(), s => s.Signature());
            var s0 = MakeSample(0);
            var s1 = MakeSample(1);
            var s2 = MakeSample(2);
            var s3 = MakeSample(3);

            h.Reset(s0);
            Assert(!h.CanUndo && !h.CanRedo, "initial flags");
            Assert(h.Commit(s1, 1.0, label: "step1"), "commit s1");
            Assert(h.Commit(s2, 2.0, label: "step2"), "commit s2");
            Assert(h.Commit(s3, 3.0, label: "step3"), "commit s3");
            Assert(h.UndoSteps == 3 && h.RedoSteps == 0, "step counts");

            Assert(h.TryUndo(out var u1, out var l1) && u1.Signature() == s2.Signature() && l1 == "step3", "undo to s2");
            Assert(h.TryUndo(out var u2, out var l2) && u2.Signature() == s1.Signature() && l2 == "step2", "undo to s1");
            Assert(h.TryUndo(out var u3, out var l3) && u3.Signature() == s0.Signature() && l3 == "step1", "undo to s0");
            Assert(!h.CanUndo && h.RedoSteps == 3, "at beginning");

            Assert(h.TryRedo(out var r1, out _) && r1.Signature() == s1.Signature(), "redo to s1");
            Assert(h.TryRedo(out var r2, out _) && r2.Signature() == s2.Signature(), "redo to s2");
            Assert(h.TryRedo(out var r3, out _) && r3.Signature() == s3.Signature(), "redo to s3");
            Assert(!h.CanRedo && h.UndoSteps == 3, "back at tip");
        });

        Run("UndoHistory: branching discards redo tail", () =>
        {
            var h = new UndoHistory<StudioSnapshot>(s => s.Clone(), s => s.Signature());
            var s0 = MakeSample(0);
            var s1 = MakeSample(1);
            var s2 = MakeSample(2);
            var sBranch = MakeSample(9);

            h.Reset(s0);
            h.Commit(s1, 1.0);
            h.Commit(s2, 2.0);
            Assert(h.TryUndo(out _, out _), "undo to s1");
            Assert(h.CanRedo, "can redo before branch");
            Assert(h.Commit(sBranch, 3.0), "commit branch");
            Assert(!h.CanRedo && h.UndoSteps == 2, "redo tail cleared");
            Assert(h.TryUndo(out var back, out _) && back.Signature() == s1.Signature(), "undo goes to s1");
        });

        Run("UndoHistory: continuous slider drag coalesces into one step", () =>
        {
            var h = new UndoHistory<StudioSnapshot>(s => s.Clone(), s => s.Signature(), coalesceSeconds: 0.45);
            var baseSnap = MakeSample(0);
            baseSnap.Height = 1.00f;
            h.Reset(baseSnap);

            for (int i = 1; i <= 15; i++)
            {
                var step = baseSnap.Clone();
                step.Height = 1.00f + i * 0.01f;
                h.Commit(step, 1.0 + i * 0.02, coalesceKey: "slider:height", pointerHeld: true, label: "Рост");
            }
            Assert(h.UndoSteps == 1, $"expected 1 coalesced step, got {h.UndoSteps}");

            // Pointer release seals the gesture; next drag creates a second step.
            h.BreakCoalesce();
            var next = baseSnap.Clone();
            next.Height = 0.90f;
            h.Commit(next, 1.35, coalesceKey: "slider:height", pointerHeld: false, label: "Рост");
            Assert(h.UndoSteps == 2, $"expected 2 steps after BreakCoalesce, got {h.UndoSteps}");

            Assert(h.TryUndo(out var afterFirstUndo, out _), "undo second drag");
            AssertNear(afterFirstUndo.Height, 1.15f, 0.001f, "height after first undo");
            Assert(h.TryUndo(out var afterSecondUndo, out _), "undo first drag");
            AssertNear(afterSecondUndo.Height, 1.00f, 0.001f, "height restored to initial");
        });

        Run("UndoHistory: capacity cap and duplicate suppression", () =>
        {
            var h = new UndoHistory<StudioSnapshot>(s => s.Clone(), s => s.Signature(), maxEntries: 5);
            var s0 = MakeSample(0);
            h.Reset(s0);
            Assert(!h.Commit(s0.Clone(), 1.0), "duplicate ignored");
            for (int i = 1; i <= 10; i++)
                h.Commit(MakeSample(i), i + 1.0);
            Assert(h.Count == 5 && h.UndoSteps == 4, $"capped at 5 entries, got count={h.Count} undo={h.UndoSteps}");
        });

        Run("ModelSlotStore: all 20 slots persist across simulated restart", () =>
        {
            string tempDir = Path.Combine(Path.GetTempPath(), "CharStudioSlotTest_" + Guid.NewGuid().ToString("N"));
            try
            {
                Assert(ModelSlotStore.SlotCount == 20, "must have 20 slots");
                var store1 = new ModelSlotStore(tempDir);
                var expected = new StudioSnapshot[ModelSlotStore.SlotCount];

                for (int i = 0; i < ModelSlotStore.SlotCount; i++)
                {
                    Assert(!store1.HasSlot(i), $"slot {i} initially empty");
                    expected[i] = MakeSample(i);
                    Assert(store1.Save(i, expected[i]), $"save slot {i}");
                    Assert(store1.HasSlot(i), $"slot {i} marked occupied");
                }

                // Simulate app restart with a completely fresh store reading from disk.
                var store2 = new ModelSlotStore(tempDir);
                for (int i = 0; i < ModelSlotStore.SlotCount; i++)
                {
                    Assert(store2.HasSlot(i), $"slot {i} persisted after restart");
                    var loaded = store2.Load(i);
                    Assert(loaded != null, $"slot {i} loaded");
                    Assert(loaded!.Signature() == expected[i].Signature(), $"slot {i} signature matches");
                    Assert(loaded.Summary == expected[i].Summary, $"slot {i} summary matches");
                    Assert(loaded.MotionClip == expected[i].MotionClip, $"slot {i} motion matches");
                    AssertNear(loaded.Angle, expected[i].Angle, 0.001f, $"slot {i} angle matches");
                    Assert(loaded.CustomPoseEnabled == expected[i].CustomPoseEnabled, $"slot {i} pose flag matches");
                    AssertNear(loaded.PoseRootY, expected[i].PoseRootY, 0.001f, $"slot {i} poseRootY matches");
                }

                // Delete slot 7 (index 6) and verify after another restart.
                Assert(store2.Delete(6), "delete slot 7");
                var store3 = new ModelSlotStore(tempDir);
                Assert(!store3.HasSlot(6) && store3.Load(6) == null, "slot 7 deleted after restart");
                Assert(store3.HasSlot(0) && store3.HasSlot(19), "other slots intact");

                // Corrupted JSON resilience.
                File.WriteAllText(store3.SlotPath(6), "{ broken json");
                store3.RefreshIndex();
                Assert(!store3.HasSlot(6) && store3.Load(6) == null, "corrupt json handled cleanly");

                // Out-of-range guards.
                bool threwLow = false, threwHigh = false;
                try { store3.HasSlot(-1); } catch (ArgumentOutOfRangeException) { threwLow = true; }
                try { store3.HasSlot(20); } catch (ArgumentOutOfRangeException) { threwHigh = true; }
                Assert(threwLow && threwHigh, "bounds checked");
            }
            finally
            {
                if (Directory.Exists(tempDir)) Directory.Delete(tempDir, recursive: true);
            }
        });

        Run("StudioSnapshot: framing excluded from Signature, settings preserved in JSON", () =>
        {
            var a = MakeSample(5);
            var b = a.Clone();
            b.Angle = 123f;
            b.View = 3;
            b.Summary = "Different";
            Assert(a.Signature() == b.Signature(), "camera/summary do not alter signature");

            b.PoseAngles["Head"][1] += 12f;
            Assert(a.Signature() != b.Signature(), "pose angle alters signature");

            var rt = StudioSnapshot.FromJson(b.ToJson());
            Assert(rt != null && rt.Signature() == b.Signature(), "JSON round-trip preserves all settings");
        });

        Run("PoseCatalog: presets valid and Mirror is an involution", () =>
        {
            Assert(PoseCatalog.Presets.Length >= 5, "has pose presets");
            Assert(PoseCatalog.Presets[0].Angles.Length == 0 && PoseCatalog.Presets[0].RootY == 0f, "preset 0 is neutral");

            foreach (var preset in PoseCatalog.Presets)
            {
                Assert(preset.RootY >= PoseCatalog.RootYMin && preset.RootY <= PoseCatalog.RootYMax,
                    $"preset {preset.Name} RootY in bounds");
                foreach (var (bone, _, _, _) in preset.Angles)
                    Assert(PoseCatalog.IndexOf(bone) >= 0, $"preset {preset.Name} references valid bone {bone}");
            }

            var angles = new float[PoseCatalog.Joints.Length, 3];
            int armL = PoseCatalog.IndexOf("UpperArm.L");
            int armR = PoseCatalog.IndexOf("UpperArm.R");
            int head = PoseCatalog.IndexOf("Head");
            angles[armL, 0] = 35f;
            angles[armL, 1] = 20f;
            angles[armL, 2] = 60f;
            angles[head, 0] = 10f;
            angles[head, 1] = 25f;
            angles[head, 2] = -12f;

            var m1 = PoseCatalog.Mirror(angles);
            AssertNear(m1[armR, 0], 35f, 0.001f, "mirrored armR X");
            AssertNear(m1[armR, 1], -20f, 0.001f, "mirrored armR Y");
            AssertNear(m1[armR, 2], -60f, 0.001f, "mirrored armR Z");
            AssertNear(m1[head, 0], 10f, 0.001f, "mirrored head pitch kept");
            AssertNear(m1[head, 1], -25f, 0.001f, "mirrored head yaw flipped");
            AssertNear(m1[head, 2], 12f, 0.001f, "mirrored head roll flipped");

            var m2 = PoseCatalog.Mirror(m1);
            for (int i = 0; i < PoseCatalog.Joints.Length; i++)
                for (int c = 0; c < 3; c++)
                    AssertNear(m2[i, c], angles[i, c], 0.001f, $"double mirror [{i},{c}]");
        });

        Run("FaceCatalog: 52 unique ARKit channels, case-insensitive lookup, valid presets", () =>
        {
            Assert(FaceCatalog.All.Length == 52, $"expected 52 ARKit channels, got {FaceCatalog.All.Length}");
            var seen = new HashSet<string>(StringComparer.Ordinal);
            foreach (var entry in FaceCatalog.All)
            {
                Assert(seen.Add(entry.Key), $"duplicate ARKit key {entry.Key}");
                Assert(FaceCatalog.IsArkit(entry.Key), $"IsArkit({entry.Key})");
                Assert(FaceCatalog.IndexOf(entry.Key) >= 0, $"IndexOf({entry.Key})");
                Assert(FaceCatalog.IndexOfIgnoreCase(entry.Key.ToUpperInvariant()) == FaceCatalog.IndexOf(entry.Key),
                    $"case-insensitive lookup for {entry.Key}");
            }
            Assert(FaceCatalog.Presets.Length >= 8, "has composite emotion presets");
            Assert(FaceCatalog.Presets[0].Weights.Length == 0, "preset 0 is neutral");
            foreach (var preset in FaceCatalog.Presets)
            {
                foreach (var (key, value) in preset.Weights)
                {
                    Assert(FaceCatalog.IndexOf(key) >= 0, $"preset {preset.Name} invalid key {key}");
                    Assert(value >= 0f && value <= 1f, $"preset {preset.Name} weight out of range for {key}");
                }
            }
        });

        Run("RgbMocapFaceClip: TSV + CSV parsing, missing-frame hold, interpolation and wrap-around", () =>
        {
            string tempDir = Path.Combine(Path.GetTempPath(), "CharStudioMocapTest_" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(tempDir);
            try
            {
                // 1) RGB MoCap TSV with BOM, time rebase, and a 'missing' frame holding last valid values.
                string tsvPath = Path.Combine(tempDir, "Test_Clip.txt");
                File.WriteAllText(tsvPath,
                    "\uFEFFexport_frame\texport_seconds\tstate\tjawOpen\tmouthSmileLeft\n" +
                    "0\t10.0\ttracked\t0.0\t0.2\n" +
                    "1\t10.5\tmissing\t0.9\t0.9\n" +
                    "2\t11.0\ttracked\t1.0\t0.6\n");
                var tsv = RgbMocapFaceClip.TryLoad(tsvPath);
                Assert(tsv != null, "TSV loaded");
                Assert(tsv!.MatchedChannels == 2, $"expected 2 matched channels, got {tsv.MatchedChannels}");
                Assert(tsv.Frames.Length == 3, "3 frames parsed");
                AssertNear(tsv.Duration, 1.0f, 0.001f, "duration rebased to 1.0s");

                int jaw = FaceCatalog.IndexOf("jawOpen");
                int smile = FaceCatalog.IndexOf("mouthSmileLeft");
                var buf = new float[52];

                // Frame 1 was 'missing' so it holds frame 0's values.
                tsv.Sample(0.5f, buf);
                AssertNear(buf[jaw], 0.0f, 0.001f, "missing frame held jawOpen=0");
                AssertNear(buf[smile], 0.2f, 0.001f, "missing frame held mouthSmileLeft=0.2");

                // Midpoint between frame 1 (t=0.5) and frame 2 (t=1.0).
                tsv.Sample(0.75f, buf);
                AssertNear(buf[jaw], 0.5f, 0.001f, "interpolated jawOpen");
                AssertNear(buf[smile], 0.4f, 0.001f, "interpolated mouthSmileLeft");

                // Wrap-around past Duration.
                tsv.Sample(1.75f, buf);
                AssertNear(buf[jaw], 0.5f, 0.001f, "wrapped jawOpen");

                // 2) Live Link Face CSV with HH:MM:SS:FF timecode and PascalCase headers.
                string csvPath = Path.Combine(tempDir, "LiveLink.csv");
                File.WriteAllText(csvPath,
                    "Timecode,BlendShapeCount,EyeBlinkLeft,JawOpen\n" +
                    "00:00:01:00,2,0.0,0.0\n" +
                    "00:00:01:30,2,1.0,0.5\n");
                var csv = RgbMocapFaceClip.TryLoad(csvPath);
                Assert(csv != null, "CSV loaded");
                Assert(csv!.MatchedChannels == 2, "CSV matched PascalCase channels");
                AssertNear(csv.Duration, 0.5f, 0.001f, "CSV 30 frames at 60fps = 0.5s");
                csv.Sample(0.25f, buf);
                AssertNear(buf[FaceCatalog.IndexOf("eyeBlinkLeft")], 0.5f, 0.001f, "CSV interpolated blink");

                // 3) Invalid/non-ARKit file returns null cleanly.
                string badPath = Path.Combine(tempDir, "Bad.txt");
                File.WriteAllText(badPath, "foo\tbar\n1\t2\n");
                Assert(RgbMocapFaceClip.TryLoad(badPath) == null, "unrelated TSV rejected cleanly");
                Assert(RgbMocapFaceClip.Discover(tempDir).Length == 2, "Discover finds 2 valid clips");
            }
            finally
            {
                if (Directory.Exists(tempDir)) Directory.Delete(tempDir, recursive: true);
            }
        });

        Run("Wardrobe: loads real Main & Anime manifests, enforces ordering and validation", () =>
        {
            string repoRoot = FindRepoRoot();
            var main = Wardrobe.Load(Path.Combine(repoRoot, "ZEngine", "Assets", "Character"));
            var anime = Wardrobe.Load(Path.Combine(repoRoot, "ZEngine", "Assets", "Characters", "Anime"));

            Assert(main.Length >= 6, $"Main wardrobe has {main.Length} items");
            Assert(anime.Length >= 8, $"Anime wardrobe has {anime.Length} items");
            Assert(!main[0].Bottom && main[^1].Bottom, "Main sorted tops before bottoms");
            Assert(!anime[0].Bottom && anime[^1].Bottom, "Anime sorted tops before bottoms");
            Assert(main.Single(g => g.id == "Skirt").showBriefs, "Main Skirt sets showBriefs");
            Assert(anime.Single(g => g.id == "Top").plainColor, "Anime native Top sets plainColor");
            Assert(anime.Single(g => g.id == "Shorts").plainColor, "Anime native Shorts sets plainColor");
            Assert(!anime.Single(g => g.id == "Jeans").plainColor, "Anime transferred Jeans is tinted");

            // Validation rejects invalid slot.
            string tempDir = Path.Combine(Path.GetTempPath(), "CharStudioWardrobeTest_" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(tempDir);
            try
            {
                File.WriteAllText(Path.Combine(tempDir, "Wardrobe.json"),
                    "{\"garments\":[{\"id\":\"Hat\",\"label\":\"Hat\",\"slot\":\"head\",\"order\":0,\"dye\":\"hat\"}]}");
                bool threw = false;
                try { Wardrobe.Load(tempDir); } catch (InvalidDataException) { threw = true; }
                Assert(threw, "invalid garment slot throws InvalidDataException");
            }
            finally
            {
                if (Directory.Exists(tempDir)) Directory.Delete(tempDir, recursive: true);
            }
        });

        Run("MaterialCatalog: loads real Main & Anime configs, handles #N suffixes and extras overrides", () =>
        {
            string repoRoot = FindRepoRoot();
            var main = MaterialCatalog.Load(Path.Combine(repoRoot, "ZEngine", "Assets", "Character"));
            var anime = MaterialCatalog.Load(Path.Combine(repoRoot, "ZEngine", "Assets", "Characters", "Anime"));

            Assert(main.Count > 0 && anime.Count > 0, "catalogs non-empty");
            Assert(main.Resolve("Porcelain skin#63") == new MaterialTag(MaterialRole.Skin, AnimeShaderKind.Skin), "Main skin#63");
            Assert(main.Resolve("Бельё • резинка").Role == MaterialRole.UnderwearBand, "Main elastic band");
            Assert(main.Resolve("Бельё • фурнитура").Role == MaterialRole.Hardware, "Main hardware");
            Assert(main.Resolve("Чулки • капрон").Shader == AnimeShaderKind.Sheer, "Main sheer stockings");
            Assert(main.Resolve("UnknownCloth") == new MaterialTag(MaterialRole.Cloth, AnimeShaderKind.Cloth), "default cloth");

            Assert(anime.Resolve("Кожа#120") == new MaterialTag(MaterialRole.Skin, AnimeShaderKind.Skin), "Anime skin#120");
            Assert(anime.Resolve("Металл фурнитуры").Role == MaterialRole.Hardware, "Anime hardware");
            Assert(anime.Resolve("Кружево • полупрозрачное").Shader == AnimeShaderKind.Sheer, "Anime sheer lace");
            Assert(anime.Resolve("Радужка") == new MaterialTag(MaterialRole.Eyes, AnimeShaderKind.Eye), "Anime iris");

            // glTF extras override catalog entries.
            var overridden = main.Resolve("UnknownCustom", extrasRole: "Hardware", extrasShader: "Flat");
            Assert(overridden == new MaterialTag(MaterialRole.Hardware, AnimeShaderKind.Flat), "extras override");
            Assert(MaterialCatalog.ShaderFileName(AnimeShaderKind.Sheer) == "Assets/Shaders/AnimeSheer.shader", "shader path");
        });

        Console.WriteLine($"Summary: {passed} passed, {failed} failed.");
        return failed == 0 ? 0 : 1;
    }

    static string FindRepoRoot()
    {
        var dir = new DirectoryInfo(AppContext.BaseDirectory);
        while (dir != null)
        {
            if (Directory.Exists(Path.Combine(dir.FullName, "ZEngine", "Assets")))
                return dir.FullName;
            dir = dir.Parent;
        }
        throw new DirectoryNotFoundException("Repository root containing ZEngine/Assets not found.");
    }
}
