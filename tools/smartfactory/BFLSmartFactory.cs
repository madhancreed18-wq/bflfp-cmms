// BFL Smart Factory - server manager (b612)
//
// ONE program, two jobs:
//   BFLSmartFactory.exe              the control panel (window + tray icon)
//   BFLSmartFactory.exe --service    the Windows service "BFLSmartFactory" that runs the CMMS
//                                    (python run.py) in the background, restarts it if it stops,
//                                    and writes its output to data\logs\server-console.log
// Helpers the panel runs as Administrator when it needs to:
//   --install   --uninstall   --svc start|stop|restart
//
// Built on the PC itself with the C# compiler that ships inside Windows (.NET Framework 4):
// tools\smartfactory\build.bat. C# 5 only (that compiler): no $"...", no ?. , no => members.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Management;
using System.Net;
using System.Net.NetworkInformation;
using System.Security.Principal;
using System.ServiceProcess;
using System.Text;
using System.Threading;
using System.Windows.Forms;

namespace BFLSmartFactory
{
    static class Cmms
    {
        public const string ServiceName = "BFLSmartFactory";
        public const string DisplayName = "BFL Smart Factory (CMMS)";
        public static string Exe = Process.GetCurrentProcess().MainModule.FileName;
        public static string Root = FindRoot();
        public static string Py = Path.Combine(Root, @".venv\Scripts\python.exe");
        public static string LogDir = Path.Combine(Root, @"data\logs");
        public static string ConLog = Path.Combine(LogDir, "server-console.log");
        public static string PanLog = Path.Combine(LogDir, "control-panel.log");
        public static int Port = ReadPort();
        static readonly object logLock = new object();

        static string FindRoot()
        {
            string d = Path.GetDirectoryName(Process.GetCurrentProcess().MainModule.FileName);
            for (int i = 0; i < 4 && d != null; i++)
            {
                if (File.Exists(Path.Combine(d, "run.py"))) return d;
                d = Path.GetDirectoryName(d);
            }
            return Path.GetDirectoryName(Process.GetCurrentProcess().MainModule.FileName);
        }

        static int ReadPort()
        {
            string p = Environment.GetEnvironmentVariable("PORT");
            int n;
            if (!string.IsNullOrEmpty(p) && int.TryParse(p, out n)) return n;
            return 8000;
        }

        public static string PublicUrl()
        {
            string u = Environment.GetEnvironmentVariable("CF_WORKER_URL");
            string f = Path.Combine(Root, @"deploy\secrets.env");
            if (string.IsNullOrEmpty(u) && File.Exists(f))
            {
                try
                {
                    foreach (string line in File.ReadAllLines(f))
                    {
                        string l = line.Trim();
                        if (l.StartsWith("CF_WORKER_URL") && l.Contains("="))
                        {
                            u = l.Split(new char[] { '=' }, 2)[1].Trim().Trim('"').Trim('\'');
                            break;
                        }
                    }
                }
                catch { }
            }
            return string.IsNullOrEmpty(u) ? "https://cmms.bflgroup.workers.dev" : u;
        }

        public static bool PortUp()
        {
            try
            {
                return IPGlobalProperties.GetIPGlobalProperties().GetActiveTcpListeners().Any(ep => ep.Port == Port);
            }
            catch { return false; }
        }

        public static void Log(string file, string line)
        {
            lock (logLock)
            {
                try
                {
                    Directory.CreateDirectory(LogDir);
                    File.AppendAllText(file, line + "\r\n", new UTF8Encoding(false));
                }
                catch { }
            }
        }

        public static void PanelLog(string msg)
        {
            Log(PanLog, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + "  " + msg);
        }

        public static void RotateConsoleLog()
        {
            try
            {
                if (File.Exists(ConLog) && new FileInfo(ConLog).Length > 20L * 1024 * 1024)
                {
                    string old = ConLog + ".old";
                    if (File.Exists(old)) File.Delete(old);
                    File.Move(ConLog, old);
                }
            }
            catch { }
        }

        public class Proc
        {
            public int Pid; public int Parent; public string Name; public string Cmd; public DateTime Created; public long Mem; public bool UnderService;
        }

        // b610: the service runs as SYSTEM, and Windows does not show another account's command lines /
        // paths to a normal user - so the CMMS's processes are ALSO found as the children of the service.
        public static int ServicePid()
        {
            try
            {
                using (var s = new ManagementObjectSearcher("SELECT ProcessId FROM Win32_Service WHERE Name='" + ServiceName + "'"))
                    foreach (ManagementObject o in s.Get()) return Convert.ToInt32(o["ProcessId"]);
            }
            catch { }
            return 0;
        }

        // every process started from the CMMS folder: run.py, the reload worker, the tunnel
        public static List<Proc> FindProcs()
        {
            var list = new List<Proc>();
            int me = Process.GetCurrentProcess().Id;
            try
            {
                int svc = ServicePid();
                var all = new List<Proc>();
                var mineSet = new HashSet<int>();
                using (var s = new ManagementObjectSearcher(
                    "SELECT ProcessId, ParentProcessId, Name, ExecutablePath, CommandLine, CreationDate, WorkingSetSize FROM Win32_Process"))
                {
                    foreach (ManagementObject o in s.Get())
                    {
                        int pid = Convert.ToInt32(o["ProcessId"]);
                        int parent = 0;
                        try { parent = Convert.ToInt32(o["ParentProcessId"]); } catch { }
                        string name = (o["Name"] ?? "").ToString();
                        string path = (o["ExecutablePath"] ?? "").ToString();
                        string cmd = (o["CommandLine"] ?? "").ToString();
                        if (pid == me) continue;
                        string ln = name.ToLowerInvariant();
                        if (ln == "cmd.exe" || ln == "conhost.exe" || ln == "powershell.exe" || ln == "bflsmartfactory.exe") continue;
                        bool mine = path.StartsWith(Root, StringComparison.OrdinalIgnoreCase)
                                    || cmd.IndexOf(Root, StringComparison.OrdinalIgnoreCase) >= 0;
                        DateTime created = DateTime.MinValue;
                        try { created = ManagementDateTimeConverter.ToDateTime((o["CreationDate"] ?? "").ToString()); } catch { }
                        long mem = 0;
                        try { mem = Convert.ToInt64(o["WorkingSetSize"]); } catch { }
                        all.Add(new Proc { Pid = pid, Parent = parent, Name = name, Cmd = cmd, Created = created, Mem = mem });
                        if (mine) mineSet.Add(pid);
                    }
                }
                // everything below the service process (python run.py, its reload worker, the tunnel)
                var under = new HashSet<int>();
                if (svc > 0)
                {
                    var q = new Queue<int>(); q.Enqueue(svc);
                    while (q.Count > 0)
                    {
                        int cur = q.Dequeue();
                        foreach (var c in all) if (c.Parent == cur && c.Pid != svc && under.Add(c.Pid)) q.Enqueue(c.Pid);
                    }
                }
                foreach (var p in all)
                {
                    if (p.Pid == me || p.Pid == svc) continue;
                    if (!(mineSet.Contains(p.Pid) || under.Contains(p.Pid))) continue;
                    p.UnderService = under.Contains(p.Pid);
                    list.Add(p);
                }
            }
            catch { }
            return list;
        }

        public static void KillTree(int pid)
        {
            try
            {
                var psi = new ProcessStartInfo("taskkill.exe", "/F /T /PID " + pid);
                psi.CreateNoWindow = true; psi.UseShellExecute = false;
                using (var p = Process.Start(psi)) { p.WaitForExit(10000); }
            }
            catch { }
        }

        public static int KillAll()
        {
            var ps = FindProcs();
            foreach (var p in ps) KillTree(p.Pid);
            return ps.Count;
        }

        public static bool ServiceInstalled()
        {
            try { return ServiceController.GetServices().Any(s => s.ServiceName == ServiceName); }
            catch { return false; }
        }

        public static ServiceControllerStatus? ServiceStatus()
        {
            try
            {
                using (var sc = new ServiceController(ServiceName)) { return sc.Status; }
            }
            catch { return null; }
        }

        public static bool IsAdmin()
        {
            try { return new WindowsPrincipal(WindowsIdentity.GetCurrent()).IsInRole(WindowsBuiltInRole.Administrator); }
            catch { return false; }
        }

        public static string Run(string exe, string args)
        {
            try
            {
                var psi = new ProcessStartInfo(exe, args);
                psi.CreateNoWindow = true; psi.UseShellExecute = false;
                psi.RedirectStandardOutput = true; psi.RedirectStandardError = true;
                using (var p = Process.Start(psi))
                {
                    string o = p.StandardOutput.ReadToEnd() + p.StandardError.ReadToEnd();
                    p.WaitForExit(30000);
                    return o;
                }
            }
            catch (Exception e) { return e.Message; }
        }

        // the CMMS started WITHOUT the service: hidden, output to the console log
        public static void StartBackground()
        {
            RotateConsoleLog();
            Log(ConLog, "\r\n===== started " + DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + " from the Control Panel (no service) =====");
            var psi = new ProcessStartInfo("cmd.exe", "/c \"\"" + Py + "\" run.py >> \"" + ConLog + "\" 2>&1\"");
            psi.WorkingDirectory = Root; psi.CreateNoWindow = true; psi.UseShellExecute = false;
            psi.EnvironmentVariables["PYTHONUNBUFFERED"] = "1";
            psi.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
            Process.Start(psi);
        }
    }

    // ── the Windows service ───────────────────────────────────────────────────────
    class CmmsService : ServiceBase
    {
        Thread worker;
        volatile bool stopping;
        Process proc;
        StreamWriter outw;
        readonly object wlock = new object();

        public CmmsService()
        {
            ServiceName = Cmms.ServiceName;
            CanStop = true; CanShutdown = true; AutoLog = true;
        }

        void Write(string line)
        {
            lock (wlock)
            {
                try { if (outw != null) outw.WriteLine(line); } catch { }
            }
        }

        protected override void OnStart(string[] args)
        {
            stopping = false;
            worker = new Thread(Loop);
            worker.IsBackground = true;
            worker.Start();
        }

        void Loop()
        {
            int delay = 5;
            while (!stopping)
            {
                DateTime t0 = DateTime.Now;
                try
                {
                    Cmms.RotateConsoleLog();
                    Directory.CreateDirectory(Cmms.LogDir);
                    lock (wlock)
                    {
                        outw = new StreamWriter(new FileStream(Cmms.ConLog, FileMode.Append, FileAccess.Write, FileShare.ReadWrite),
                                                new UTF8Encoding(false));
                        outw.AutoFlush = true;
                    }
                    Write("");
                    Write("===== started " + DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + " by the Windows service =====");
                    if (Cmms.PortUp())
                        Write("Port " + Cmms.Port + " is already in use - another copy of the CMMS is running (VS Code or a .bat?). Waiting for it to stop.");
                    var psi = new ProcessStartInfo(Cmms.Py, "run.py");
                    psi.WorkingDirectory = Cmms.Root;
                    psi.UseShellExecute = false; psi.CreateNoWindow = true;
                    psi.RedirectStandardOutput = true; psi.RedirectStandardError = true;
                    psi.StandardOutputEncoding = Encoding.UTF8; psi.StandardErrorEncoding = Encoding.UTF8;
                    psi.EnvironmentVariables["PYTHONUNBUFFERED"] = "1";
                    psi.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
                    proc = new Process();
                    proc.StartInfo = psi;
                    proc.OutputDataReceived += (s, e) => { if (e.Data != null) Write(e.Data); };
                    proc.ErrorDataReceived += (s, e) => { if (e.Data != null) Write(e.Data); };
                    proc.Start();
                    proc.BeginOutputReadLine(); proc.BeginErrorReadLine();
                    proc.WaitForExit();
                    if (stopping) break;
                    Write("===== the CMMS stopped by itself (exit code " + proc.ExitCode + ") - restarting in " + delay + " s =====");
                }
                catch (Exception e)
                {
                    Write("===== ERROR starting the CMMS: " + e.Message + " - retrying in " + delay + " s =====");
                }
                finally
                {
                    lock (wlock) { try { if (outw != null) outw.Dispose(); } catch { } outw = null; }
                }
                for (int i = 0; i < delay * 10 && !stopping; i++) Thread.Sleep(100);
                // ran for a while = a fresh failure, short wait; failing straight away = wait longer
                delay = (DateTime.Now - t0).TotalMinutes > 5 ? 5 : Math.Min(delay * 2, 60);
            }
        }

        protected override void OnStop()
        {
            stopping = true;
            RequestAdditionalTime(20000);
            try { if (proc != null && !proc.HasExited) Cmms.KillTree(proc.Id); } catch { }
            Cmms.KillAll();
            Cmms.Log(Cmms.ConLog, "===== stopped " + DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + " (Windows service) =====");
            if (worker != null) worker.Join(15000);
        }

        protected override void OnShutdown() { OnStop(); }
    }

    // ── install / uninstall / control, run as Administrator ──────────────────────────
    static class Admin
    {
        public static int Do(string[] args)
        {
            string a = args[0];
            try
            {
                if (a == "--install")
                {
                    Cmms.KillAll();                         // a copy started another way would hold the port
                    Cmms.Run("sc.exe", "create " + Cmms.ServiceName + " binPath= \"\\\"" + Cmms.Exe + "\\\" --service\" start= delayed-auto DisplayName= \"" + Cmms.DisplayName + "\"");
                    Cmms.Run("sc.exe", "description " + Cmms.ServiceName + " \"Runs the BFL Smart Factory (CMMS) server from " + Cmms.Root + " and restarts it if it stops.\"");
                    Cmms.Run("sc.exe", "failure " + Cmms.ServiceName + " reset= 86400 actions= restart/5000/restart/15000/restart/60000");
                    // let every signed-in user start / stop / query it, so the panel works without "Run as administrator"
                    string sd = Cmms.Run("sc.exe", "sdshow " + Cmms.ServiceName).Trim();
                    int d = sd.IndexOf("D:");
                    if (d >= 0 && sd.IndexOf("(A;;RPWPLOCRRC;;;AU)") < 0)
                    {
                        int sPart = sd.IndexOf("S:", d);
                        string ace = "(A;;RPWPLOCRRC;;;AU)";
                        sd = sPart > 0 ? sd.Substring(0, sPart) + ace + sd.Substring(sPart) : sd + ace;
                        Cmms.Run("sc.exe", "sdset " + Cmms.ServiceName + " " + sd);
                    }
                    Cmms.Run("sc.exe", "start " + Cmms.ServiceName);
                    Cmms.PanelLog("Windows service installed and started.");
                }
                else if (a == "--uninstall")
                {
                    Cmms.Run("sc.exe", "stop " + Cmms.ServiceName);
                    Thread.Sleep(3000);
                    Cmms.Run("sc.exe", "delete " + Cmms.ServiceName);
                    Cmms.KillAll();
                    Cmms.PanelLog("Windows service removed.");
                }
                else if (a == "--svc" && args.Length > 1)
                {
                    using (var sc = new ServiceController(Cmms.ServiceName))
                    {
                        if (args[1] == "stop" || args[1] == "restart")
                        {
                            if (sc.Status != ServiceControllerStatus.Stopped) { sc.Stop(); sc.WaitForStatus(ServiceControllerStatus.Stopped, TimeSpan.FromSeconds(40)); }
                        }
                        if (args[1] == "start" || args[1] == "restart")
                        {
                            sc.Refresh();
                            if (sc.Status != ServiceControllerStatus.Running) { sc.Start(); sc.WaitForStatus(ServiceControllerStatus.Running, TimeSpan.FromSeconds(40)); }
                        }
                    }
                }
                return 0;
            }
            catch (Exception e)
            {
                MessageBox.Show(e.Message, "BFL Smart Factory", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 1;
            }
        }

        // run this same exe as Administrator for one job, and wait for it
        public static bool Elevated(string args)
        {
            try
            {
                var psi = new ProcessStartInfo(Cmms.Exe, args);
                psi.Verb = "runas"; psi.UseShellExecute = true; psi.WindowStyle = ProcessWindowStyle.Hidden;
                using (var p = Process.Start(psi)) { p.WaitForExit(120000); return p.ExitCode == 0; }
            }
            catch { return false; }                   // "No" on the Windows prompt
        }
    }

    // ── the control panel ─────────────────────────────────────────────────────────
    class Panel : Form
    {
        // status, filled by a background thread so the window never freezes
        class St { public bool Up; public bool? PubOk; public string Ver = ""; public List<Cmms.Proc> Procs = new List<Cmms.Proc>(); public bool Svc; public ServiceControllerStatus? SvcSt; }

        readonly Color navy = Color.FromArgb(15, 61, 110), bg = Color.FromArgb(243, 246, 250);
        readonly Color green = Color.FromArgb(22, 163, 74), red = Color.FromArgb(220, 38, 38), blue = Color.FromArgb(37, 99, 235), amber = Color.FromArgb(245, 158, 11);
        System.Windows.Forms.Panel dot;
        Label lblState, lblInfo, lblMode;
        Button bStart, bStop, bRestart, bOpen, bPublic, bInstall;
        CheckBox cErr, cTray, cWin, cWatch;
        RichTextBox log;
        ToolStripStatusLabel bar;
        NotifyIcon tray;
        System.Windows.Forms.Timer timer;
        EventWaitHandle showEvt;
        bool startHidden, reallyExit, userStopped = true, busy;
        St last;
        bool? wasUp;
        long logPos;
        bool inTb;
        string publicUrl = Cmms.PublicUrl();
        Icon appIcon;

        public Panel(bool hidden, EventWaitHandle evt)
        {
            startHidden = hidden; showEvt = evt;
            Text = "BFL Smart Factory - Server";
            Size = new Size(1000, 700); MinimumSize = new Size(860, 580);
            StartPosition = FormStartPosition.CenterScreen; BackColor = bg;
            Font = new Font("Segoe UI", 9.5f);
            try { appIcon = Icon.ExtractAssociatedIcon(Cmms.Exe); } catch { appIcon = SystemIcons.Application; }
            Icon = appIcon;
            Build();
            Load += (s, e) => OnLoaded();
        }

        Button Btn(string t, int x, int y, int w, Color back, Color fore)
        {
            var b = new Button();
            b.Text = t; b.Location = new Point(x, y); b.Size = new Size(w, 38);
            b.FlatStyle = FlatStyle.Flat; b.FlatAppearance.BorderColor = Color.FromArgb(203, 213, 225);
            b.BackColor = back; b.ForeColor = fore; b.Cursor = Cursors.Hand;
            b.Font = new Font("Segoe UI Semibold", 9.5f);
            Controls.Add(b);
            return b;
        }

        CheckBox Chk(string t, int x, int y, int w, bool on)
        {
            var c = new CheckBox(); c.Text = t; c.Location = new Point(x, y); c.Size = new Size(w, 24); c.Checked = on;
            Controls.Add(c);
            return c;
        }

        void Build()
        {
            var hdr = new System.Windows.Forms.Panel { Dock = DockStyle.Top, Height = 66, BackColor = navy };
            var t1 = new Label { Text = "BFL Smart Factory", ForeColor = Color.White, Font = new Font("Segoe UI Semibold", 14f), AutoSize = true, Location = new Point(20, 9) };
            var t2 = new Label { Text = Cmms.Root + "     |     http://localhost:" + Cmms.Port + "     |     " + publicUrl,
                                 ForeColor = Color.FromArgb(157, 187, 217), AutoSize = true, Location = new Point(22, 40) };
            hdr.Controls.Add(t1); hdr.Controls.Add(t2);

            var card = new System.Windows.Forms.Panel { Location = new Point(16, 82), Size = new Size(952, 112), BackColor = Color.White, Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right };
            dot = new System.Windows.Forms.Panel { Size = new Size(18, 18), Location = new Point(18, 22), BackColor = Color.Gray };
            var gp = new System.Drawing.Drawing2D.GraphicsPath(); gp.AddEllipse(0, 0, 18, 18); dot.Region = new Region(gp);
            lblState = new Label { Font = new Font("Segoe UI Semibold", 16f), AutoSize = true, Location = new Point(44, 13), Text = "Checking..." };
            lblInfo = new Label { Location = new Point(20, 52), Size = new Size(920, 26), ForeColor = Color.FromArgb(71, 85, 105), Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right };
            lblMode = new Label { Location = new Point(20, 80), Size = new Size(700, 24), ForeColor = Color.FromArgb(30, 64, 175) };
            bInstall = new Button { Location = new Point(724, 74), Size = new Size(210, 30), FlatStyle = FlatStyle.Flat, Anchor = AnchorStyles.Top | AnchorStyles.Right, Cursor = Cursors.Hand };
            bInstall.Click += (s, e) =>
            {
                if (!Cmms.ServiceInstalled()) { InstallToggle(); return; }
                // installed: a small menu, so the service is not removed by a stray click
                var mm = new ContextMenuStrip();
                mm.Items.Add("Open Windows Services", null, (a, b) => Open("services.msc"));
                mm.Items.Add(new ToolStripSeparator());
                mm.Items.Add("Remove the Windows service...", null, (a, b) => InstallToggle());
                mm.Show(bInstall, new Point(0, bInstall.Height));
            };
            card.Controls.Add(dot); card.Controls.Add(lblState); card.Controls.Add(lblInfo); card.Controls.Add(lblMode); card.Controls.Add(bInstall);
            Controls.Add(card);

            bStart = Btn("Start", 16, 208, 110, green, Color.White);
            bStop = Btn("Stop", 132, 208, 110, red, Color.White);
            bRestart = Btn("Restart", 248, 208, 110, blue, Color.White);
            bOpen = Btn("Open CMMS", 380, 208, 120, Color.White, Color.FromArgb(30, 41, 59));
            bPublic = Btn("Public link", 506, 208, 112, Color.White, Color.FromArgb(30, 41, 59));
            var bFolder = Btn("CMMS folder", 624, 208, 112, Color.White, Color.FromArgb(30, 41, 59));
            var bLogs = Btn("Logs folder", 742, 208, 112, Color.White, Color.FromArgb(30, 41, 59));
            bStart.Click += (s, e) => DoStart();
            bStop.Click += (s, e) =>
            {
                if (MessageBox.Show("Stop the CMMS? Everyone using it is disconnected until it is started again.", "BFL Smart Factory",
                                    MessageBoxButtons.YesNo, MessageBoxIcon.Warning) == DialogResult.Yes) DoStop(false);
            };
            bRestart.Click += (s, e) => DoStop(true);
            bOpen.Click += (s, e) => Open("http://localhost:" + Cmms.Port);
            bPublic.Click += (s, e) => Open(publicUrl);
            bFolder.Click += (s, e) => Open(Cmms.Root);
            bLogs.Click += (s, e) => { Directory.CreateDirectory(Cmms.LogDir); Open(Cmms.LogDir); };

            var set = Settings.Load();
            cWatch = Chk("Restart it if it stops by itself (no-service mode)", 18, 254, 330, set.Watch);
            cWin = Chk("Open this panel at Windows log-on (in the tray)", 356, 254, 320, Settings.RunAtLogon());
            cTray = Chk("Close = keep in tray", 684, 254, 170, set.Tray);
            cWatch.CheckedChanged += (s, e) => SaveSet();
            cTray.CheckedChanged += (s, e) => SaveSet();
            cWin.CheckedChanged += (s, e) => Settings.SetRunAtLogon(cWin.Checked);

            var lblLog = new Label { Text = "Server log   (data\\logs\\server-console.log)", AutoSize = true, Location = new Point(16, 290), ForeColor = Color.FromArgb(71, 85, 105) };
            cErr = Chk("Errors only", 330, 287, 110, true);
            var bClear = new Button { Text = "Clear", Location = new Point(446, 286), Size = new Size(64, 24), FlatStyle = FlatStyle.Flat };
            bClear.Click += (s, e) => log.Clear();
            cErr.CheckedChanged += (s, e) => ResetLog();
            log = new RichTextBox
            {
                Location = new Point(16, 314), Size = new Size(952, 300), ReadOnly = true, WordWrap = false, BorderStyle = BorderStyle.None,
                Font = new Font("Consolas", 9f), BackColor = Color.FromArgb(15, 23, 42), ForeColor = Color.FromArgb(203, 213, 225),
                Anchor = AnchorStyles.Top | AnchorStyles.Bottom | AnchorStyles.Left | AnchorStyles.Right
            };
            var strip = new StatusStrip(); bar = new ToolStripStatusLabel("Ready"); strip.Items.Add(bar);
            Controls.Add(lblLog); Controls.Add(bClear); Controls.Add(log); Controls.Add(strip); Controls.Add(hdr);

            // tray
            tray = new NotifyIcon { Icon = appIcon, Text = "BFL Smart Factory", Visible = true };
            var m = new ContextMenuStrip();
            m.Items.Add("Open panel", null, (s, e) => ShowPanel());
            m.Items.Add("Open CMMS", null, (s, e) => Open("http://localhost:" + Cmms.Port));
            m.Items.Add(new ToolStripSeparator());
            m.Items.Add("Start", null, (s, e) => DoStart());
            m.Items.Add("Stop", null, (s, e) => DoStop(false));
            m.Items.Add("Restart", null, (s, e) => DoStop(true));
            m.Items.Add(new ToolStripSeparator());
            m.Items.Add("Exit panel (the server keeps running)", null, (s, e) => { reallyExit = true; Close(); });
            tray.ContextMenuStrip = m;
            tray.DoubleClick += (s, e) => ShowPanel();

            FormClosing += (s, e) =>
            {
                if (!reallyExit && cTray.Checked && e.CloseReason == CloseReason.UserClosing)
                {
                    e.Cancel = true; Hide();
                    tray.ShowBalloonTip(2500, "BFL Smart Factory", "Still here in the tray. The server keeps running.", ToolTipIcon.Info);
                }
            };
            FormClosed += (s, e) => { tray.Visible = false; tray.Dispose(); };
        }

        void SaveSet() { Settings.Save(new Settings { Watch = cWatch.Checked, Tray = cTray.Checked }); }

        void Open(string what) { try { Process.Start(what); } catch (Exception e) { Bar(e.Message); } }

        void Bar(string msg) { bar.Text = msg; Cmms.PanelLog(msg); }

        void ShowPanel() { Show(); WindowState = FormWindowState.Normal; Activate(); }

        void OnLoaded()
        {
            MakeShortcut();
            if (File.Exists(Cmms.ConLog)) logPos = Math.Max(0, new FileInfo(Cmms.ConLog).Length - 200000);
            ReadLog();
            if (Cmms.PortUp()) userStopped = false;
            timer = new System.Windows.Forms.Timer { Interval = 1000 };
            timer.Tick += (s, e) => { if (showEvt.WaitOne(0)) ShowPanel(); ReadLog(); };
            timer.Start();
            var poll = new Thread(PollLoop) { IsBackground = true };
            poll.Start();
            if (startHidden) BeginInvoke(new Action(Hide));
            Cmms.PanelLog("Panel opened.");
        }

        // ── status ──
        void PollLoop()
        {
            int n = 0;
            while (true)
            {
                var s = new St();
                try
                {
                    s.Up = Cmms.PortUp();
                    s.Svc = Cmms.ServiceInstalled();
                    s.SvcSt = s.Svc ? Cmms.ServiceStatus() : null;
                    if (s.Up || n % 3 == 0 || last == null) s.Procs = Cmms.FindProcs(); else s.Procs = last.Procs;
                    if (s.Up)
                    {
                        try
                        {
                            var rq = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + Cmms.Port + "/api/health");
                            rq.Timeout = 1500; rq.ReadWriteTimeout = 1500;
                            using (var rs = rq.GetResponse())
                            using (var rd = new StreamReader(rs.GetResponseStream()))
                            {
                                string j = rd.ReadToEnd();
                                int i = j.IndexOf("\"version\"");
                                if (i >= 0) { int a = j.IndexOf('"', j.IndexOf(':', i) + 1); int b = j.IndexOf('"', a + 1); if (a > 0 && b > a) s.Ver = "v" + j.Substring(a + 1, b - a - 1); }
                            }
                        }
                        catch { }
                    }
                }
                catch { }
                // the public link, checked from outside the PC's own processes: does it really answer?
                if (s.Up && (n % 8 == 0 || last == null || !last.PubOk.HasValue)) s.PubOk = PublicOk();
                else if (last != null) s.PubOk = s.Up ? last.PubOk : null;
                n++;
                try { BeginInvoke(new Action(() => ShowStatus(s))); } catch { return; }
                Thread.Sleep(2000);
            }
        }

        string pubWhy = "";
        bool PublicOk()
        {
            pubWhy = "";
            try
            {
                var rq = (HttpWebRequest)WebRequest.Create(publicUrl.TrimEnd('/') + "/api/health");
                rq.Timeout = 6000; rq.ReadWriteTimeout = 6000;
                using (var rs = (HttpWebResponse)rq.GetResponse()) { return (int)rs.StatusCode < 500; }
            }
            catch (WebException we)
            {
                var r = we.Response as HttpWebResponse;
                if (r != null && (int)r.StatusCode < 500) return true;  // 401 etc. = the server answered
                pubWhy = r != null ? ("HTTP " + (int)r.StatusCode) : we.Message;
                return false;
            }
            catch (Exception ex) { pubWhy = ex.Message; return false; }
        }

        void ShowStatus(St s)
        {
            last = s;
            bool svcRunning = s.SvcSt.HasValue && s.SvcSt.Value == ServiceControllerStatus.Running;
            bool tunnelProc = s.Procs.Any(p => p.Cmd.IndexOf("start_tunnel", StringComparison.OrdinalIgnoreCase) >= 0
                                           || p.Name.IndexOf("cloudflared", StringComparison.OrdinalIgnoreCase) >= 0);
            long mem = s.Procs.Where(p => p.Name.StartsWith("python", StringComparison.OrdinalIgnoreCase)).Sum(p => p.Mem);
            var main = s.Procs.Where(p => p.Cmd.IndexOf("run.py", StringComparison.OrdinalIgnoreCase) >= 0
                                          || (p.UnderService && p.Name.StartsWith("python", StringComparison.OrdinalIgnoreCase)))
                              .OrderBy(p => p.Created).FirstOrDefault();
            if (s.Up)
            {
                dot.BackColor = green; lblState.Text = "Running"; lblState.ForeColor = Color.FromArgb(21, 128, 61);
                string up = "";
                if (main != null && main.Created > DateTime.MinValue) { var d = DateTime.Now - main.Created; up = d.Days + "d " + d.Hours + "h " + d.Minutes + "m"; }
                lblInfo.Text = "Version " + s.Ver + "      Port " + Cmms.Port + "      Up " + up + "      Memory " + (mem / 1048576) + " MB      "
                               + "Public link: " + (s.PubOk == true ? "reachable" : s.PubOk == false
                                   ? ("NOT reachable" + (pubWhy.Length > 0 ? " - " + pubWhy : "") + (tunnelProc ? " (tunnel is running; rechecked every 16 s)" : ""))
                                   : "checking...");
                tray.Text = "BFL Smart Factory - running";
            }
            else
            {
                bool starting = (s.Procs.Count > 0 && !userStopped) || (s.SvcSt.HasValue && (s.SvcSt.Value == ServiceControllerStatus.StartPending || svcRunning));
                dot.BackColor = starting ? amber : red;
                lblState.Text = starting ? "Starting..." : "Stopped";
                lblState.ForeColor = starting ? Color.FromArgb(180, 83, 9) : Color.FromArgb(185, 28, 28);
                lblInfo.Text = starting ? "Starting the CMMS - this takes 10-30 seconds." : "Nobody can use the CMMS while it is stopped. Press Start.";
                tray.Text = "BFL Smart Factory - " + (starting ? "starting" : "stopped");
            }
            if (s.Svc)
            {
                lblMode.Text = "Runs as the Windows service \"" + Cmms.DisplayName + "\" - starts with the PC, restarts itself if it stops."
                               + (s.Up && !svcRunning ? "   (now running OUTSIDE the service - VS Code or a .bat?)" : "");
                bInstall.Text = "Service options  \u25BE"; bInstall.BackColor = Color.White; bInstall.ForeColor = Color.FromArgb(71, 85, 105);
            }
            else
            {
                lblMode.Text = "Runs as a background program (not a service yet) - it stops when the PC restarts.";
                bInstall.Text = "Install as Windows service"; bInstall.BackColor = blue; bInstall.ForeColor = Color.White;
            }
            bStart.Enabled = !busy && !s.Up; bStop.Enabled = !busy && (s.Up || s.Procs.Count > 0 || svcRunning); bRestart.Enabled = !busy;
            bOpen.Enabled = s.Up; bPublic.Enabled = s.Up; bInstall.Enabled = !busy;
            cWatch.Enabled = !s.Svc;
            // stopped by itself (no-service mode; the service restarts on its own)
            bool svcBusy = s.SvcSt.HasValue && (svcRunning || s.SvcSt.Value == ServiceControllerStatus.StartPending);
            if (wasUp == true && !s.Up && !userStopped && !busy && !svcBusy)
            {
                Bar("The CMMS stopped by itself.");
                tray.ShowBalloonTip(4000, "BFL Smart Factory", "The CMMS stopped by itself." + (!s.Svc && cWatch.Checked ? " Restarting..." : ""), ToolTipIcon.Warning);
                if (!s.Svc && cWatch.Checked) Cmms.StartBackground();
            }
            wasUp = s.Up;
        }

        // ── actions (on a worker thread; the window stays responsive) ──
        void Work(string msg, Action a)
        {
            if (busy) return;
            busy = true; Bar(msg);
            bStart.Enabled = bStop.Enabled = bRestart.Enabled = bInstall.Enabled = false;
            var t = new Thread(() =>
            {
                string err = null;
                try { a(); } catch (Exception e) { err = e.Message; }
                try { BeginInvoke(new Action(() => { busy = false; Bar(err == null ? msg.Replace("...", " - done.") : "Error: " + err); })); } catch { }
            });
            t.IsBackground = true; t.Start();
        }

        void SvcControl(string what)
        {
            try
            {
                using (var sc = new ServiceController(Cmms.ServiceName))
                {
                    if (what != "start" && sc.Status != ServiceControllerStatus.Stopped) { sc.Stop(); sc.WaitForStatus(ServiceControllerStatus.Stopped, TimeSpan.FromSeconds(40)); }
                    sc.Refresh();
                    if (what != "stop" && sc.Status != ServiceControllerStatus.Running) { sc.Start(); sc.WaitForStatus(ServiceControllerStatus.Running, TimeSpan.FromSeconds(40)); }
                }
            }
            catch (InvalidOperationException)
            {
                if (!Admin.Elevated("--svc " + what)) throw new Exception("Windows did not allow it (answer Yes on the administrator prompt).");
            }
        }

        void DoStart()
        {
            userStopped = false;
            if (Cmms.ServiceInstalled()) Work("Starting the service...", () => SvcControl("start"));
            else Work("Starting the CMMS...", () => Cmms.StartBackground());
        }

        void DoStop(bool restart)
        {
            userStopped = !restart;
            if (Cmms.ServiceInstalled())
                Work(restart ? "Restarting the service..." : "Stopping the service...", () =>
                {
                    if (Cmms.PortUp() && Cmms.ServiceStatus() != ServiceControllerStatus.Running) Cmms.KillAll();   // a copy outside the service
                    SvcControl(restart ? "restart" : "stop");
                });
            else
                Work(restart ? "Restarting the CMMS..." : "Stopping the CMMS...", () =>
                {
                    Cmms.KillAll();
                    Cmms.Log(Cmms.ConLog, "===== stopped " + DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + " from the Control Panel =====");
                    if (restart) { Thread.Sleep(1500); Cmms.StartBackground(); }
                });
        }

        void InstallToggle()
        {
            if (Cmms.ServiceInstalled())
            {
                if (MessageBox.Show("Remove the Windows service? The CMMS stops now and no longer starts with the PC.", "BFL Smart Factory",
                                    MessageBoxButtons.YesNo, MessageBoxIcon.Warning) != DialogResult.Yes) return;
                userStopped = true;
                Work("Removing the service...", () => { if (!Admin.Elevated("--uninstall")) throw new Exception("not removed (administrator prompt declined)"); });
            }
            else
            {
                if (MessageBox.Show("Install the CMMS as a Windows service?\n\n- it starts when the PC starts, even before anyone logs in\n- Windows restarts it if it stops\n- a copy running now (VS Code / .bat) is stopped first\n\nWindows will ask for administrator permission once.",
                                    "BFL Smart Factory", MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes) return;
                userStopped = false;
                Work("Installing the service...", () => { if (!Admin.Elevated("--install")) throw new Exception("not installed (administrator prompt declined)"); });
            }
        }

        // ── log ──
        void ResetLog()
        {
            log.Clear(); inTb = false;
            logPos = File.Exists(Cmms.ConLog) ? Math.Max(0, new FileInfo(Cmms.ConLog).Length - 200000) : 0;
            ReadLog();
        }

        void ReadLog()
        {
            if (!File.Exists(Cmms.ConLog)) return;
            string txt;
            try
            {
                using (var fs = new FileStream(Cmms.ConLog, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
                {
                    long len = fs.Length;
                    if (len < logPos) logPos = 0;
                    if (len == logPos) return;
                    fs.Position = logPos;
                    var buf = new byte[len - logPos];
                    int got = 0;
                    while (got < buf.Length) { int r = fs.Read(buf, got, buf.Length - got); if (r <= 0) break; got += r; }
                    txt = Encoding.UTF8.GetString(buf, 0, got);
                    logPos += got;
                }
            }
            catch { return; }
            bool any = false;
            foreach (string raw in txt.Split('\n'))
            {
                string line = raw.TrimEnd('\r');
                if (line.Length == 0) continue;
                bool err = System.Text.RegularExpressions.Regex.IsMatch(line, "ERROR|Traceback|Exception|Error:|failed|NOT running|CRITICAL");
                // b610: the tunnel's "request ended abruptly / context canceled" is a phone closing a page
                // or a long wait being cut - normal traffic, not a fault
                if (System.Text.RegularExpressions.Regex.IsMatch(line, "context canceled|ended abruptly|Error shutting down control stream|Connection terminated"))
                    err = false;
                if (line.StartsWith("Traceback")) inTb = true;
                else if (inTb && !(line.StartsWith(" ") || line.StartsWith("\t"))) { inTb = false; err = true; }
                bool mark = line.Contains("=====");
                if (cErr.Checked && !(err || inTb || mark)) continue;
                Color c = Color.FromArgb(203, 213, 225);
                if (err || inTb) c = Color.FromArgb(248, 113, 113);
                else if (line.Contains("WARNING")) c = Color.FromArgb(251, 191, 36);
                else if (mark || line.Contains("startup complete")) c = Color.FromArgb(74, 222, 128);
                log.SelectionStart = log.TextLength; log.SelectionLength = 0; log.SelectionColor = c;
                log.AppendText(line + "\n");
                any = true;
            }
            if (any)
            {
                if (log.Lines.Length > 1500) { log.Select(0, log.GetFirstCharIndexFromLine(log.Lines.Length - 1200)); log.SelectedText = ""; }
                log.SelectionStart = log.TextLength; log.ScrollToCaret();
            }
        }

        // a "BFL Smart Factory" icon on the desktop that opens this program
        void MakeShortcut()
        {
            try
            {
                string lnk = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), "BFL Smart Factory.lnk");
                Type t = Type.GetTypeFromProgID("WScript.Shell");
                dynamic sh = Activator.CreateInstance(t);
                if (File.Exists(lnk))
                {
                    dynamic old = sh.CreateShortcut(lnk);
                    if (string.Equals((string)old.TargetPath, Cmms.Exe, StringComparison.OrdinalIgnoreCase)) return;
                }
                dynamic sc = sh.CreateShortcut(lnk);
                sc.TargetPath = Cmms.Exe; sc.WorkingDirectory = Cmms.Root; sc.IconLocation = Cmms.Exe + ",0";
                sc.Description = "BFL Smart Factory - server";
                sc.Save();
            }
            catch { }
        }
    }

    class Settings
    {
        public bool Watch = true, Tray = true;
        static string F { get { return Path.Combine(Cmms.Root, @"data\smartfactory-panel.ini"); } }

        public static Settings Load()
        {
            var s = new Settings();
            try
            {
                foreach (string l in File.ReadAllLines(F))
                {
                    if (l.StartsWith("watch=")) s.Watch = l.EndsWith("1");
                    if (l.StartsWith("tray=")) s.Tray = l.EndsWith("1");
                }
            }
            catch { }
            return s;
        }

        public static void Save(Settings s)
        {
            try { File.WriteAllText(F, "watch=" + (s.Watch ? 1 : 0) + "\r\ntray=" + (s.Tray ? 1 : 0) + "\r\n"); } catch { }
        }

        const string RunKey = @"Software\Microsoft\Windows\CurrentVersion\Run";
        public static bool RunAtLogon()
        {
            try { using (var k = Microsoft.Win32.Registry.CurrentUser.OpenSubKey(RunKey)) { return k != null && k.GetValue("BFLSmartFactory") != null; } }
            catch { return false; }
        }
        public static void SetRunAtLogon(bool on)
        {
            try
            {
                using (var k = Microsoft.Win32.Registry.CurrentUser.CreateSubKey(RunKey))
                {
                    if (on) k.SetValue("BFLSmartFactory", "\"" + Cmms.Exe + "\" --tray");
                    else k.DeleteValue("BFLSmartFactory", false);
                }
            }
            catch { }
        }
    }

    static class Program
    {
        [STAThread]
        static int Main(string[] args)
        {
            if (args.Length > 0 && args[0] == "--service")
            {
                ServiceBase.Run(new CmmsService());
                return 0;
            }
            if (args.Length > 0 && (args[0] == "--install" || args[0] == "--uninstall" || args[0] == "--svc"))
                return Admin.Do(args);

            // b611: Cloudflare (the public link) only talks TLS 1.2+; .NET Framework 4 starts with TLS 1.0
            try { ServicePointManager.SecurityProtocol = (SecurityProtocolType)3072 | (SecurityProtocolType)768; } catch { }
            bool created;
            var mutex = new Mutex(true, "Local\\BFLSmartFactoryPanel", out created);
            var evt = new EventWaitHandle(false, EventResetMode.AutoReset, "Local\\BFLSmartFactoryPanel_Show");
            if (!created) { evt.Set(); return 0; }          // already open: bring it to the front
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new Panel(args.Length > 0 && args[0] == "--tray", evt));
            GC.KeepAlive(mutex);
            return 0;
        }
    }
}
