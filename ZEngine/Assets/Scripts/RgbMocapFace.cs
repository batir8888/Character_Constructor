#nullable enable
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;

// Parses and plays facial motion capture tracks exported by RGB MoCap (toyxyz_RGBMocap):
//   - Default RGB MoCap Face .txt (UTF-8 tab-separated: export_frame, export_seconds, state, + 52 ARKit columns)
//   - Unreal Live Link Face .csv (comma-separated: Timecode, BlendShapeCount, + 52 ARKit columns)
// Matching is case-insensitive so both camelCase (eyeBlinkLeft) and PascalCase (EyeBlinkLeft) load seamlessly.
internal sealed class RgbMocapFaceClip
{
    internal readonly string Name;
    internal readonly string FilePath;
    internal readonly float[] Times;
    internal readonly float[][] Frames; // [frameIndex][52]
    internal readonly int MatchedChannels;
    internal float Duration => Times.Length > 0 ? Times[^1] : 0f;

    RgbMocapFaceClip(string name, string filePath, float[] times, float[][] frames, int matchedChannels)
    {
        Name = name;
        FilePath = filePath;
        Times = times;
        Frames = frames;
        MatchedChannels = matchedChannels;
    }

    internal static RgbMocapFaceClip[] Discover(string folder)
    {
        if (!Directory.Exists(folder)) return Array.Empty<RgbMocapFaceClip>();
        var files = Directory.GetFiles(folder, "*.txt")
            .Concat(Directory.GetFiles(folder, "*.csv"))
            .OrderBy(p => Path.GetFileName(p), StringComparer.OrdinalIgnoreCase);
        var clips = new List<RgbMocapFaceClip>();
        foreach (string path in files)
        {
            if (TryLoad(path) is { } clip)
                clips.Add(clip);
        }
        return clips.ToArray();
    }

    internal static RgbMocapFaceClip? TryLoad(string path)
    {
        string[] lines;
        try { lines = File.ReadAllLines(path); }
        catch (IOException) { return null; }
        if (lines.Length < 2) return null;

        string headerLine = lines[0].TrimStart('\uFEFF');
        char sep = headerLine.Contains('\t') ? '\t' : ',';
        string[] headers = headerLine.Split(sep);

        int timeCol = -1, stateCol = -1, timecodeCol = -1;
        var colToArkit = new List<(int col, int arkit)>();

        for (int i = 0; i < headers.Length; i++)
        {
            string h = headers[i].Trim();
            string low = h.ToLowerInvariant();
            if (low is "export_seconds" or "source_seconds" or "seconds" or "time")
            {
                if (timeCol < 0 || low == "export_seconds") timeCol = i;
            }
            else if (low == "state")
            {
                stateCol = i;
            }
            else if (low == "timecode")
            {
                timecodeCol = i;
            }
            else
            {
                int arkit = FaceCatalog.IndexOfIgnoreCase(h);
                if (arkit >= 0) colToArkit.Add((i, arkit));
            }
        }

        if (colToArkit.Count == 0) return null;

        var times = new List<float>(lines.Length - 1);
        var frames = new List<float[]>(lines.Length - 1);
        float[] lastValid = new float[FaceCatalog.All.Length];
        float firstTime = float.NaN;
        const float DefaultFps = 30f;

        for (int row = 1; row < lines.Length; row++)
        {
            string line = lines[row];
            if (string.IsNullOrWhiteSpace(line)) continue;
            string[] cells = line.Split(sep);
            if (cells.Length < 2) continue;

            float t = (row - 1) / DefaultFps;
            if (timeCol >= 0 && timeCol < cells.Length &&
                float.TryParse(cells[timeCol].Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out float parsedT) &&
                float.IsFinite(parsedT))
            {
                t = parsedT;
            }
            else if (timecodeCol >= 0 && timecodeCol < cells.Length && TryParseTimecode(cells[timecodeCol].Trim(), out float tcT))
            {
                t = tcT;
            }
            if (float.IsNaN(firstTime)) firstTime = t;
            t = MathF.Max(0f, t - firstTime);

            bool missing = stateCol >= 0 && stateCol < cells.Length &&
                           cells[stateCol].Trim().Equals("missing", StringComparison.OrdinalIgnoreCase);

            var weights = new float[FaceCatalog.All.Length];
            if (missing)
            {
                Array.Copy(lastValid, weights, weights.Length);
            }
            else
            {
                foreach (var (col, arkit) in colToArkit)
                {
                    if (col < cells.Length &&
                        float.TryParse(cells[col].Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out float w) &&
                        float.IsFinite(w))
                    {
                        weights[arkit] = Math.Clamp(w, 0f, 1f);
                    }
                }
                Array.Copy(weights, lastValid, weights.Length);
            }

            times.Add(t);
            frames.Add(weights);
        }

        if (frames.Count == 0) return null;
        string display = Path.GetFileNameWithoutExtension(path).Replace('_', ' ');
        return new RgbMocapFaceClip(display, path, times.ToArray(), frames.ToArray(), colToArkit.Count);
    }

    static bool TryParseTimecode(string tc, out float seconds)
    {
        seconds = 0f;
        // Live Link Face timecode: HH:MM:SS:FF.sub or HH:MM:SS:FF
        string[] parts = tc.Split(':');
        if (parts.Length < 4) return false;
        if (!int.TryParse(parts[0], out int hh) ||
            !int.TryParse(parts[1], out int mm) ||
            !int.TryParse(parts[2], out int ss) ||
            !float.TryParse(parts[3], NumberStyles.Float, CultureInfo.InvariantCulture, out float ff))
            return false;
        seconds = hh * 3600f + mm * 60f + ss + ff / 60f;
        return true;
    }

    // Linearly interpolates the 52 ARKit weights at `time` (wrapped into [0, Duration]).
    internal void Sample(float time, float[] dst)
    {
        if (Frames.Length == 0) return;
        if (Frames.Length == 1 || Duration <= 1e-4f)
        {
            Array.Copy(Frames[0], dst, dst.Length);
            return;
        }
        float t = time % Duration;
        if (t < 0f) t += Duration;

        int lo = 0, hi = Times.Length - 1;
        while (lo + 1 < hi)
        {
            int mid = (lo + hi) >> 1;
            if (Times[mid] <= t) lo = mid;
            else hi = mid;
        }
        float dt = Times[hi] - Times[lo];
        float alpha = dt > 1e-5f ? Math.Clamp((t - Times[lo]) / dt, 0f, 1f) : 0f;
        float[] a = Frames[lo], b = Frames[hi];
        for (int i = 0; i < dst.Length; i++)
            dst[i] = a[i] + (b[i] - a[i]) * alpha;
    }
}
