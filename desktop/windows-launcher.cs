using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Windows.Forms;

internal static class Launcher
{
    [STAThread]
    private static void Main(string[] args)
    {
        string folder = AppDomain.CurrentDomain.BaseDirectory;
        var commandLine = new StringBuilder(Quote(Path.Combine(folder, "app", "main.py")));
        foreach (string argument in args)
        {
            commandLine.Append(' ').Append(Quote(argument));
        }

        try
        {
            Process.Start(new ProcessStartInfo
            {
                FileName = Path.Combine(folder, "runtime", "pythonw.exe"),
                Arguments = commandLine.ToString(),
                WorkingDirectory = folder,
                UseShellExecute = false,
                CreateNoWindow = true,
            });
        }
        catch (Exception error)
        {
            MessageBox.Show("Razširi celoten paket Lap Timer in poskusi znova.\n\n" + error.Message,
                            "Lap Timer", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }

    private static string Quote(string value)
    {
        var quoted = new StringBuilder("\"");
        int slashes = 0;
        foreach (char character in value)
        {
            if (character == '\\')
            {
                slashes++;
                continue;
            }
            quoted.Append('\\', character == '"' ? slashes * 2 + 1 : slashes);
            quoted.Append(character);
            slashes = 0;
        }
        quoted.Append('\\', slashes * 2);
        return quoted.Append('"').ToString();
    }
}
