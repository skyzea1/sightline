// Sightline.exe: starts Sightline from the folder it is in. Build it with launcher\build.cmd
// Windows names a running program after the file it runs from. So that Task Manager says Sightline and not Python, this makes a copy of
// pythonw.exe with the name and the icon of Sightline, as .venv\Scripts\Sightline.exe, and starts that one.
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Windows.Forms;

[assembly: AssemblyTitle("Sightline")]
[assembly: AssemblyProduct("Sightline")]
[assembly: AssemblyDescription("Control this PC by voice")]
[assembly: AssemblyVersion("1.0.0.0")]

static class Program
{
    [STAThread]
    static int Main()
    {
        string home = AppDomain.CurrentDomain.BaseDirectory;
        string python = Path.Combine(home, @".venv\Scripts\pythonw.exe");
        if (!File.Exists(python) || !Directory.Exists(Path.Combine(home, "sightline")))
        {
            MessageBox.Show("Sightline.exe has to stay in its own folder, next to the \"sightline\" and \".venv\" folders.\n\n" +
                            "To start it from the desktop, make a shortcut instead: right-click Sightline.exe, Show more options, Send to, Desktop.",
                            "Sightline", MessageBoxButtons.OK, MessageBoxIcon.Information);
            return 1;
        }
        try
        {
            try { python = Named(home); }
            catch (Exception) { }            // then it runs as Python, which works just as well
            var start = new ProcessStartInfo(python, "-m sightline") { WorkingDirectory = home, UseShellExecute = false };
            Process.Start(start);
            return 0;
        }
        catch (Exception e)
        {
            MessageBox.Show("Sightline could not start:\n\n" + e.Message, "Sightline", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }

    // The copy of pythonw.exe that carries our name. It is made on the first start, and again when Python or this file has changed.
    static string Named(string home)
    {
        string scripts = Path.Combine(home, @".venv\Scripts"), named = Path.Combine(scripts, "Sightline.exe"), note = named + ".from";
        string installed = null;
        foreach (string line in File.ReadAllLines(Path.Combine(home, @".venv\pyvenv.cfg")))
        {
            int at = line.IndexOf('=');
            if (at > 0 && line.Substring(0, at).Trim() == "home") installed = line.Substring(at + 1).Trim();
        }
        string source = Path.Combine(installed, "pythonw.exe"), self = Assembly.GetExecutingAssembly().Location;
        string stamp = Stamp(source) + Stamp(self);
        var parts = new List<string>();      // the libraries that pythonw.exe wants next to it
        foreach (string pattern in new[] { "python3*.dll", "vcruntime*.dll" }) parts.AddRange(Directory.GetFiles(installed, pattern));
        foreach (string part in parts) stamp += Stamp(part);
        if (File.Exists(named) && File.Exists(note) && File.ReadAllText(note) == stamp) return named;

        string fresh = Path.Combine(scripts, "Sightline.new.exe");
        File.Copy(source, fresh, true);
        Rename(fresh, self);
        foreach (string part in parts) File.Copy(part, Path.Combine(scripts, Path.GetFileName(part)), true);
        File.Delete(named);
        File.Move(fresh, named);
        File.WriteAllText(note, stamp);      // last, so that half a copy is never used
        return named;
    }

    static string Stamp(string file)
    {
        var info = new FileInfo(file);
        return file + "|" + info.Length + "|" + info.LastWriteTimeUtc.Ticks + "\n";
    }

    // --- name and icon ---
    static readonly IntPtr[] Kinds = { (IntPtr)3, (IntPtr)14, (IntPtr)16 };       // pictures, icons, version with the name

    static void Rename(string target, string self)
    {
        var old = Resources(target);
        var ours = Resources(self);
        if (ours.Count == 0) throw new InvalidDataException("no name");
        IntPtr update = BeginUpdateResource(target, false);
        if (update == IntPtr.Zero) throw new Win32Exception();
        bool ok = true;
        foreach (var r in old) ok &= UpdateResource(update, r.Kind, r.Name, r.Language, null, 0);
        foreach (var r in ours) ok &= UpdateResource(update, r.Kind, r.Name, r.Language, r.Data, (uint)r.Data.Length);
        if (!EndUpdateResource(update, !ok) || !ok) throw new Win32Exception();
    }

    class Resource { public IntPtr Kind, Name; public ushort Language; public byte[] Data; }

    static List<Resource> Resources(string file)
    {
        var found = new List<Resource>();
        IntPtr module = LoadLibraryEx(file, IntPtr.Zero, 2);         // as data only
        if (module == IntPtr.Zero) throw new Win32Exception();
        try
        {
            foreach (IntPtr kind in Kinds)
                EnumResourceNames(module, kind, (m, k, name, x) =>
                {
                    if ((long)name >> 16 != 0) return true;          // a name in words: neither Python nor we have one
                    EnumResourceLanguages(m, kind, name, (m2, k2, n2, language, x2) =>
                    {
                        IntPtr at = FindResourceEx(m, kind, name, language);
                        var data = new byte[SizeofResource(m, at)];
                        Marshal.Copy(LockResource(LoadResource(m, at)), data, 0, data.Length);
                        found.Add(new Resource { Kind = kind, Name = name, Language = language, Data = data });
                        return true;
                    }, IntPtr.Zero);
                    return true;
                }, IntPtr.Zero);
        }
        finally { FreeLibrary(module); }
        return found;
    }

    delegate bool NameSeen(IntPtr module, IntPtr kind, IntPtr name, IntPtr x);
    delegate bool LanguageSeen(IntPtr module, IntPtr kind, IntPtr name, ushort language, IntPtr x);
    [DllImport("kernel32", SetLastError = true, CharSet = CharSet.Unicode)] static extern IntPtr LoadLibraryEx(string file, IntPtr none, uint flags);
    [DllImport("kernel32")] static extern bool FreeLibrary(IntPtr module);
    [DllImport("kernel32", CharSet = CharSet.Unicode)] static extern bool EnumResourceNames(IntPtr module, IntPtr kind, NameSeen seen, IntPtr x);
    [DllImport("kernel32", CharSet = CharSet.Unicode)] static extern bool EnumResourceLanguages(IntPtr module, IntPtr kind, IntPtr name, LanguageSeen seen, IntPtr x);
    [DllImport("kernel32", CharSet = CharSet.Unicode)] static extern IntPtr FindResourceEx(IntPtr module, IntPtr kind, IntPtr name, ushort language);
    [DllImport("kernel32")] static extern IntPtr LoadResource(IntPtr module, IntPtr at);
    [DllImport("kernel32")] static extern IntPtr LockResource(IntPtr data);
    [DllImport("kernel32")] static extern uint SizeofResource(IntPtr module, IntPtr at);
    [DllImport("kernel32", SetLastError = true, CharSet = CharSet.Unicode)] static extern IntPtr BeginUpdateResource(string file, bool clear);
    [DllImport("kernel32", SetLastError = true, CharSet = CharSet.Unicode)] static extern bool UpdateResource(IntPtr update, IntPtr kind, IntPtr name, ushort language, byte[] data, uint size);
    [DllImport("kernel32", SetLastError = true, CharSet = CharSet.Unicode)] static extern bool EndUpdateResource(IntPtr update, bool discard);
}
