#nullable enable
using System;
using System.IO;

// Persistent 20-slot storage for saved character models.
// Each slot is stored atomically as an independent JSON file so restarts reliably preserve every setting.
internal sealed class ModelSlotStore
{
    internal const int SlotCount = 20;

    internal sealed class SlotInfo
    {
        internal bool Occupied;
        internal string Summary = "";
        internal string SavedUtc = "";
        internal string LocalTime = "";
        internal string Signature = "";
    }

    readonly string directory;
    readonly SlotInfo[] index = new SlotInfo[SlotCount];

    internal string DirectoryPath => directory;

    internal ModelSlotStore(string? directoryOverride = null)
    {
        directory = !string.IsNullOrWhiteSpace(directoryOverride)
            ? directoryOverride
            : DefaultDirectory();
        for (int i = 0; i < SlotCount; i++) index[i] = new SlotInfo();
        RefreshIndex();
    }

    static string DefaultDirectory()
    {
        string? envDir = Environment.GetEnvironmentVariable("CHARSTUDIO_SLOTS_DIR");
        if (!string.IsNullOrWhiteSpace(envDir))
            return envDir;
        string root = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        if (string.IsNullOrWhiteSpace(root))
            root = AppContext.BaseDirectory;
        return Path.Combine(root, "CharacterConstructor", "slots");
    }

    internal string SlotPath(int slot)
    {
        ValidateSlot(slot);
        return Path.Combine(directory, $"slot_{slot + 1:00}.json");
    }

    internal SlotInfo Info(int slot)
    {
        ValidateSlot(slot);
        return index[slot];
    }

    internal bool HasSlot(int slot)
    {
        ValidateSlot(slot);
        return index[slot].Occupied;
    }

    internal void RefreshIndex()
    {
        for (int i = 0; i < SlotCount; i++)
            RefreshSlot(i);
    }

    void RefreshSlot(int slot)
    {
        var info = index[slot];
        string path = SlotPath(slot);
        if (!File.Exists(path))
        {
            ClearInfo(info);
            return;
        }
        try
        {
            var snap = StudioSnapshot.FromJson(File.ReadAllText(path));
            if (snap == null)
            {
                ClearInfo(info);
                return;
            }
            FillInfo(info, snap);
        }
        catch (IOException)
        {
            ClearInfo(info);
        }
        catch (UnauthorizedAccessException)
        {
            ClearInfo(info);
        }
    }

    internal bool Save(int slot, StudioSnapshot snapshot)
    {
        ValidateSlot(slot);
        if (snapshot == null) throw new ArgumentNullException(nameof(snapshot));

        var copy = snapshot.Clone();
        if (string.IsNullOrEmpty(copy.SavedUtc))
            copy.SavedUtc = DateTime.UtcNow.ToString("O");

        try
        {
            Directory.CreateDirectory(directory);
            string path = SlotPath(slot);
            string temp = path + ".tmp";
            File.WriteAllText(temp, copy.ToJson());
            File.Move(temp, path, overwrite: true);
            FillInfo(index[slot], copy);
            return true;
        }
        catch (IOException)
        {
            return false;
        }
        catch (UnauthorizedAccessException)
        {
            return false;
        }
    }

    internal StudioSnapshot? Load(int slot)
    {
        ValidateSlot(slot);
        string path = SlotPath(slot);
        if (!File.Exists(path))
        {
            ClearInfo(index[slot]);
            return null;
        }
        try
        {
            var snap = StudioSnapshot.FromJson(File.ReadAllText(path));
            if (snap == null) ClearInfo(index[slot]);
            else FillInfo(index[slot], snap);
            return snap;
        }
        catch (IOException)
        {
            return null;
        }
        catch (UnauthorizedAccessException)
        {
            return null;
        }
    }

    internal bool Delete(int slot)
    {
        ValidateSlot(slot);
        string path = SlotPath(slot);
        try
        {
            if (File.Exists(path)) File.Delete(path);
            ClearInfo(index[slot]);
            return true;
        }
        catch (IOException)
        {
            return false;
        }
        catch (UnauthorizedAccessException)
        {
            return false;
        }
    }

    static void FillInfo(SlotInfo info, StudioSnapshot snap)
    {
        info.Occupied = true;
        info.Summary = snap.Summary;
        info.SavedUtc = snap.SavedUtc;
        info.LocalTime = snap.FormatLocalTime();
        info.Signature = snap.Signature();
    }

    static void ClearInfo(SlotInfo info)
    {
        info.Occupied = false;
        info.Summary = "";
        info.SavedUtc = "";
        info.LocalTime = "";
        info.Signature = "";
    }

    static void ValidateSlot(int slot)
    {
        if (slot < 0 || slot >= SlotCount)
            throw new ArgumentOutOfRangeException(nameof(slot), $"Slot must be in [0, {SlotCount - 1}].");
    }
}
