using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

internal static class Launcher
{
    [STAThread]
    private static int Main(string[] args)
    {
        string directory = AppDomain.CurrentDomain.BaseDirectory;
        string runtime = Path.Combine(directory, "runtime");
        string script = Path.Combine(directory, "app", "app.py");
        try
        {
            bool smoke = args.Length == 1 && args[0] == "--smoke";
            var start = new ProcessStartInfo
            {
                FileName = Path.Combine(runtime, smoke ? "python.exe" : "pythonw.exe"),
                WorkingDirectory = directory,
                Arguments = "-E -s -B \"" + script + "\"" + (smoke ? " --smoke" : ""),
                UseShellExecute = false,
                CreateNoWindow = true
            };
            start.EnvironmentVariables.Remove("PYTHONHOME");
            start.EnvironmentVariables.Remove("PYTHONPATH");
            // Resolve Tcl scripts from the working directory so junctions and
            // redirected Windows Documents paths are handled by Windows.
            start.EnvironmentVariables["TCL_LIBRARY"] = "runtime/tcl/tcl8.6";
            start.EnvironmentVariables["TK_LIBRARY"] = "runtime/tcl/tk8.6";
            using (Process process = Process.Start(start))
            {
                if (!smoke) return 0;
                process.WaitForExit();
                return process.ExitCode;
            }
        }
        catch (Exception error)
        {
            MessageBox.Show("Extract the full ZIP, then run Forever Gold Assistant.exe.\n\n" +
                error.Message, "Forever Gold Assistant", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
