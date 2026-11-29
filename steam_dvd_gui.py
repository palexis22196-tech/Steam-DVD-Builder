import ctypes
from ctypes import wintypes
import os
import re
import shutil
import struct
import sys
import tempfile
import threading
import winreg
import subprocess
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

GIB = 1024 ** 3
MIB = 1024 ** 2

LOAD_LIBRARY_AS_DATAFILE = 0x00000002
RT_ICON = 3
RT_GROUP_ICON = 14

IGNORED_EXE_KEYWORDS = (
    "unins", "vcredist", "vc_redist", "dxsetup", "prereq", "crash",
    "updater", "redist", "physx", "dotnet", "directx", "anticheat",
    "battleye", "setup", "install", "webhelper", "cef", "ffmpeg",
    "report", "helper", "7z", "7za", "openal", "xnafx", "gfwlivesetup",
)

INSTALLER_CS_TEMPLATE = r'''
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

namespace SteamDvdInstaller
{
    static class Program
    {
        [DllImport("shcore.dll")]
        private static extern int SetProcessDpiAwareness(int awareness);

        [DllImport("user32.dll")]
        private static extern bool SetProcessDPIAware();

        private static void EnableDpiAwareness()
        {
            try
            {
                SetProcessDpiAwareness(1);
            }
            catch
            {
                try { SetProcessDPIAware(); }
                catch { }
            }
        }

        [STAThread]
        static void Main()
        {
            EnableDpiAwareness();
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new InstallerForm());
        }
    }

    public class InstallerForm : Form
    {
        private const string AppId = "__APP_ID__";
        private const string GameName = "__GAME_NAME__";
        private const string InstallDir = "__INSTALL_DIR__";
        private const long PackedBytes = __PACKED_BYTES__L;
        private const string PackedStr = "__PACKED_STR__";
        private const string TotalStr = "__TOTAL_STR__";
        private const string SavedPctStr = "__PCT_STR__";

        private float _scale = 1.0f;

        private ComboBox cmbLibraries;
        private Button btnBrowse;
        private Label lblDestPreview;
        private CheckBox chkLaunchSteam;
        private Label lblStatus;
        private Label lblPercent;
        private ProgressBar progressBar;
        private Label lblCurrentFile;
        private Button btnInstall;
        private Button btnCancel;

        private string _sourceDataDir;
        private bool _isInstalling = false;
        private volatile bool _cancelRequested = false;

        public InstallerForm()
        {
            using (Graphics g = this.CreateGraphics())
            {
                _scale = Math.Max(1.0f, g.DpiX / 96.0f);
            }

            _sourceDataDir = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "Data");
            InitializeUi();
            LoadSteamLibraries();
            UpdateDestinationPreview();
        }

        private int S(int px)
        {
            return (int)Math.Round(px * _scale);
        }

        private void InitializeUi()
        {
            this.SuspendLayout();
            this.AutoScaleMode = AutoScaleMode.None;
            this.Text = "Instalador de Steam DVD - " + GameName;
            this.ClientSize = new Size(S(560), S(454));
            this.FormBorderStyle = FormBorderStyle.FixedDialog;
            this.MaximizeBox = false;
            this.StartPosition = FormStartPosition.CenterScreen;
            this.BackColor = Color.FromArgb(27, 40, 56);
            this.ForeColor = Color.FromArgb(199, 213, 224);
            this.Font = new Font("Segoe UI", 9.5f);

            try
            {
                Icon exeIcon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
                if (exeIcon != null)
                {
                    this.Icon = exeIcon;
                }
            }
            catch { }

            // --- Encabezado estilo Steam ---
            Panel headerPanel = new Panel();
            headerPanel.Location = new Point(0, 0);
            headerPanel.Size = new Size(S(560), S(128));
            headerPanel.BackColor = Color.FromArgb(23, 26, 33);
            this.Controls.Add(headerPanel);

            Image banner = LoadEmbeddedBanner();
            int textX = 20;
            int textW = 520;

            if (banner != null)
            {
                PictureBox picBanner = new PictureBox();
                picBanner.Location = new Point(S(16), S(14));
                picBanner.Size = new Size(S(214), S(100));
                picBanner.SizeMode = PictureBoxSizeMode.Zoom;
                picBanner.BackColor = Color.FromArgb(16, 18, 23);
                picBanner.Image = banner;
                headerPanel.Controls.Add(picBanner);

                textX = 244;
                textW = 300;
            }

            Label lblTitle = new Label();
            lblTitle.Location = new Point(S(textX), S(14));
            lblTitle.Size = new Size(S(textW), S(48));
            lblTitle.Font = new Font("Segoe UI", 13f, FontStyle.Bold);
            lblTitle.ForeColor = Color.White;
            lblTitle.Text = GameName;
            lblTitle.AutoEllipsis = true;
            headerPanel.Controls.Add(lblTitle);

            Label lblAppId = new Label();
            lblAppId.Location = new Point(S(textX), S(66));
            lblAppId.Size = new Size(S(textW), S(22));
            lblAppId.Font = new Font("Segoe UI", 9f, FontStyle.Bold);
            lblAppId.ForeColor = Color.FromArgb(102, 192, 244);
            lblAppId.Text = "Backup fisico de Steam  |  AppID: " + AppId;
            headerPanel.Controls.Add(lblAppId);

            Label lblInfo = new Label();
            lblInfo.Location = new Point(S(textX), S(90));
            lblInfo.Size = new Size(S(textW), S(28));
            lblInfo.Font = new Font("Segoe UI", 8.5f);
            lblInfo.ForeColor = Color.FromArgb(143, 152, 160);
            lblInfo.Text = string.Format("En DVD: {0} de {1} ({2} ahorrado)", PackedStr, TotalStr, SavedPctStr);
            headerPanel.Controls.Add(lblInfo);

            Panel dividerTop = new Panel();
            dividerTop.Location = new Point(0, S(128));
            dividerTop.Size = new Size(S(560), Math.Max(1, S(2)));
            dividerTop.BackColor = Color.FromArgb(42, 71, 94);
            this.Controls.Add(dividerTop);

            // --- Selector de biblioteca ---
            Label lblLibPrompt = new Label();
            lblLibPrompt.Location = new Point(S(20), S(146));
            lblLibPrompt.Size = new Size(S(520), S(22));
            lblLibPrompt.Text = "Biblioteca de Steam donde copiar los archivos:";
            this.Controls.Add(lblLibPrompt);

            cmbLibraries = new ComboBox();
            cmbLibraries.Location = new Point(S(20), S(172));
            cmbLibraries.Size = new Size(S(416), S(28));
            cmbLibraries.DropDownStyle = ComboBoxStyle.DropDown;
            cmbLibraries.BackColor = Color.FromArgb(42, 71, 94);
            cmbLibraries.ForeColor = Color.White;
            cmbLibraries.FlatStyle = FlatStyle.Flat;
            cmbLibraries.TextChanged += delegate { UpdateDestinationPreview(); };
            this.Controls.Add(cmbLibraries);

            btnBrowse = new Button();
            btnBrowse.Location = new Point(S(444), S(172));
            btnBrowse.Size = new Size(S(96), cmbLibraries.Height);
            btnBrowse.Text = "Examinar...";
            btnBrowse.FlatStyle = FlatStyle.Flat;
            btnBrowse.FlatAppearance.BorderColor = Color.FromArgb(102, 192, 244);
            btnBrowse.BackColor = Color.FromArgb(42, 71, 94);
            btnBrowse.ForeColor = Color.White;
            btnBrowse.Cursor = Cursors.Hand;
            btnBrowse.Click += delegate { BrowseLibrary(); };
            this.Controls.Add(btnBrowse);

            lblDestPreview = new Label();
            lblDestPreview.Location = new Point(S(20), S(206));
            lblDestPreview.Size = new Size(S(520), S(40));
            lblDestPreview.Font = new Font("Segoe UI", 8.5f);
            lblDestPreview.ForeColor = Color.FromArgb(143, 152, 160);
            lblDestPreview.AutoEllipsis = true;
            this.Controls.Add(lblDestPreview);

            chkLaunchSteam = new CheckBox();
            chkLaunchSteam.Location = new Point(S(20), S(252));
            chkLaunchSteam.Size = new Size(S(520), S(26));
            chkLaunchSteam.Checked = true;
            chkLaunchSteam.Text = "Abrir Steam al terminar para validar los archivos y bajar el resto";
            this.Controls.Add(chkLaunchSteam);

            // --- Progreso ---
            lblStatus = new Label();
            lblStatus.Location = new Point(S(20), S(292));
            lblStatus.Size = new Size(S(435), S(22));
            lblStatus.Text = "Listo para instalar desde el DVD.";
            this.Controls.Add(lblStatus);

            lblPercent = new Label();
            lblPercent.Location = new Point(S(460), S(292));
            lblPercent.Size = new Size(S(80), S(22));
            lblPercent.TextAlign = ContentAlignment.MiddleRight;
            lblPercent.Font = new Font("Segoe UI", 9.5f, FontStyle.Bold);
            lblPercent.ForeColor = Color.FromArgb(102, 192, 244);
            lblPercent.Text = "0%";
            this.Controls.Add(lblPercent);

            progressBar = new ProgressBar();
            progressBar.Location = new Point(S(20), S(320));
            progressBar.Size = new Size(S(520), S(24));
            progressBar.Minimum = 0;
            progressBar.Maximum = 1000;
            this.Controls.Add(progressBar);

            lblCurrentFile = new Label();
            lblCurrentFile.Location = new Point(S(20), S(350));
            lblCurrentFile.Size = new Size(S(520), S(22));
            lblCurrentFile.Font = new Font("Segoe UI", 8.5f);
            lblCurrentFile.ForeColor = Color.FromArgb(143, 152, 160);
            lblCurrentFile.AutoEllipsis = true;
            this.Controls.Add(lblCurrentFile);

            // --- Barra inferior ---
            Panel dividerBottom = new Panel();
            dividerBottom.Location = new Point(0, S(388));
            dividerBottom.Size = new Size(S(560), 1);
            dividerBottom.BackColor = Color.FromArgb(42, 71, 94);
            this.Controls.Add(dividerBottom);

            btnInstall = new Button();
            btnInstall.Location = new Point(S(294), S(402));
            btnInstall.Size = new Size(S(142), S(36));
            btnInstall.Text = "Instalar";
            btnInstall.Font = new Font("Segoe UI", 10f, FontStyle.Bold);
            btnInstall.FlatStyle = FlatStyle.Flat;
            btnInstall.FlatAppearance.BorderSize = 0;
            btnInstall.BackColor = Color.FromArgb(92, 126, 16);
            btnInstall.ForeColor = Color.White;
            btnInstall.Cursor = Cursors.Hand;
            btnInstall.Click += delegate { StartInstall(); };
            this.Controls.Add(btnInstall);

            btnCancel = new Button();
            btnCancel.Location = new Point(S(446), S(402));
            btnCancel.Size = new Size(S(94), S(36));
            btnCancel.Text = "Salir";
            btnCancel.FlatStyle = FlatStyle.Flat;
            btnCancel.FlatAppearance.BorderColor = Color.FromArgb(70, 95, 118);
            btnCancel.BackColor = Color.FromArgb(42, 71, 94);
            btnCancel.ForeColor = Color.FromArgb(199, 213, 224);
            btnCancel.Cursor = Cursors.Hand;
            btnCancel.Click += delegate { HandleCancelOrClose(); };
            this.Controls.Add(btnCancel);

            this.FormClosing += delegate(object sender, FormClosingEventArgs e)
            {
                if (_isInstalling)
                {
                    DialogResult res = MessageBox.Show(
                        "La copia todavia esta en progreso. Deseas cancelar la instalacion?",
                        "Cancelar instalacion",
                        MessageBoxButtons.YesNo,
                        MessageBoxIcon.Warning);
                    if (res == DialogResult.Yes)
                    {
                        _cancelRequested = true;
                    }
                    else
                    {
                        e.Cancel = true;
                    }
                }
            };

            this.ResumeLayout(false);
        }

        private Image LoadEmbeddedBanner()
        {
            try
            {
                Stream s = Assembly.GetExecutingAssembly().GetManifestResourceStream("banner.jpg");
                if (s != null)
                {
                    using (s)
                    using (Image temp = Image.FromStream(s))
                    {
                        return new Bitmap(temp);
                    }
                }
            }
            catch { }
            return null;
        }

        private void LoadSteamLibraries()
        {
            List<string> libs = new List<string>();
            string steamPath = @"C:\Program Files (x86)\Steam";

            try
            {
                using (RegistryKey key = Registry.CurrentUser.OpenSubKey(@"Software\Valve\Steam"))
                {
                    if (key != null)
                    {
                        object val = key.GetValue("SteamPath");
                        if (val != null)
                        {
                            steamPath = val.ToString().Replace('/', '\\');
                        }
                    }
                }
            }
            catch { }

            if (Directory.Exists(steamPath))
            {
                libs.Add(steamPath);
            }

            string vdfPath = Path.Combine(steamPath, @"steamapps\libraryfolders.vdf");
            if (File.Exists(vdfPath))
            {
                try
                {
                    string content = File.ReadAllText(vdfPath);
                    Regex rx = new Regex("\"path\"\\s+\"([^\"]+)\"", RegexOptions.IgnoreCase);
                    foreach (Match m in rx.Matches(content))
                    {
                        string lib = m.Groups[1].Value.Replace("\\\\", "\\");
                        if (Directory.Exists(lib) && !ContainsPath(libs, lib))
                        {
                            libs.Add(lib);
                        }
                    }
                }
                catch { }
            }

            if (libs.Count == 0)
            {
                libs.Add(steamPath);
            }

            foreach (string lib in libs)
            {
                cmbLibraries.Items.Add(lib);
            }
            cmbLibraries.SelectedIndex = 0;
        }

        private bool ContainsPath(List<string> list, string candidate)
        {
            foreach (string item in list)
            {
                if (string.Equals(item.TrimEnd('\\'), candidate.TrimEnd('\\'), StringComparison.OrdinalIgnoreCase))
                    return true;
            }
            return false;
        }

        private string GetTargetGameDir()
        {
            string raw = (cmbLibraries.Text ?? "").Trim().Trim('"').TrimEnd('\\');
            if (string.IsNullOrEmpty(raw)) return "";

            if (raw.EndsWith(@"\steamapps\common", StringComparison.OrdinalIgnoreCase))
                raw = raw.Substring(0, raw.Length - @"\steamapps\common".Length);
            else if (raw.EndsWith(@"\steamapps", StringComparison.OrdinalIgnoreCase))
                raw = raw.Substring(0, raw.Length - @"\steamapps".Length);

            return Path.Combine(raw, Path.Combine("steamapps", Path.Combine("common", InstallDir)));
        }

        private void UpdateDestinationPreview()
        {
            string dest = GetTargetGameDir();
            if (string.IsNullOrEmpty(dest))
            {
                lblDestPreview.Text = "Selecciona una carpeta de Steam valida.";
                return;
            }

            string freeStr = "";
            try
            {
                string root = Path.GetPathRoot(Path.GetFullPath(dest));
                if (!string.IsNullOrEmpty(root))
                {
                    DriveInfo di = new DriveInfo(root);
                    freeStr = "  |  Espacio libre en " + root + " " + FormatBytes(di.AvailableFreeSpace);
                }
            }
            catch { }

            lblDestPreview.Text = "Destino: " + dest + Environment.NewLine + "Requerido para este DVD: " + PackedStr + freeStr;
        }

        private void BrowseLibrary()
        {
            using (FolderBrowserDialog dlg = new FolderBrowserDialog())
            {
                dlg.Description = "Selecciona tu carpeta de Steam o SteamLibrary (ej. D:\\SteamLibrary)";
                if (Directory.Exists(cmbLibraries.Text))
                    dlg.SelectedPath = cmbLibraries.Text;

                if (dlg.ShowDialog(this) == DialogResult.OK)
                {
                    cmbLibraries.Text = dlg.SelectedPath;
                }
            }
        }

        private void HandleCancelOrClose()
        {
            if (_isInstalling)
            {
                _cancelRequested = true;
                btnCancel.Enabled = false;
                lblStatus.Text = "Cancelando copia...";
            }
            else
            {
                this.Close();
            }
        }

        private void StartInstall()
        {
            if (!Directory.Exists(_sourceDataDir))
            {
                MessageBox.Show(
                    "No se encontro la carpeta 'Data' junto a Instalar.exe.\nAsegurate de ejecutar el instalador directamente desde el DVD.",
                    "Archivos no encontrados",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error);
                return;
            }

            string destDir = GetTargetGameDir();
            if (string.IsNullOrEmpty(destDir))
            {
                MessageBox.Show("Elige una ruta de biblioteca de Steam valida.", "Ruta invalida",
                    MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return;
            }

            try
            {
                string root = Path.GetPathRoot(Path.GetFullPath(destDir));
                DriveInfo di = new DriveInfo(root);
                if (di.AvailableFreeSpace < PackedBytes + (50L * 1024 * 1024))
                {
                    MessageBox.Show(
                        "No hay suficiente espacio libre en la unidad " + root +
                        "\nDisponible: " + FormatBytes(di.AvailableFreeSpace) +
                        "\nNecesario: " + PackedStr,
                        "Espacio insuficiente",
                        MessageBoxButtons.OK,
                        MessageBoxIcon.Warning);
                    return;
                }
            }
            catch { }

            _isInstalling = true;
            _cancelRequested = false;
            cmbLibraries.Enabled = false;
            btnBrowse.Enabled = false;
            btnInstall.Enabled = false;
            btnCancel.Text = "Cancelar";
            progressBar.Value = 0;
            lblPercent.Text = "0%";
            lblStatus.Text = "Preparando archivos del DVD...";

            Thread worker = new Thread(delegate() { CopyWorker(destDir); });
            worker.IsBackground = true;
            worker.Start();
        }

        private void CopyWorker(string destDir)
        {
            try
            {
                string fullSourceBase = Path.GetFullPath(_sourceDataDir).TrimEnd('\\') + "\\";
                string[] files = Directory.GetFiles(fullSourceBase, "*", SearchOption.AllDirectories);

                long totalBytes = 0;
                for (int i = 0; i < files.Length; i++)
                {
                    totalBytes += new FileInfo(files[i]).Length;
                }
                if (totalBytes <= 0) totalBytes = 1;

                Directory.CreateDirectory(destDir);

                long copiedBytes = 0;
                byte[] buffer = new byte[1024 * 1024]; // 1 MiB
                Stopwatch sw = Stopwatch.StartNew();

                for (int i = 0; i < files.Length; i++)
                {
                    if (_cancelRequested) break;

                    string srcFile = files[i];
                    string relPath = srcFile.Substring(fullSourceBase.Length);
                    string dstFile = Path.Combine(destDir, relPath);
                    string dstParent = Path.GetDirectoryName(dstFile);

                    if (!string.IsNullOrEmpty(dstParent) && !Directory.Exists(dstParent))
                        Directory.CreateDirectory(dstParent);

                    if (File.Exists(dstFile))
                    {
                        try { File.SetAttributes(dstFile, FileAttributes.Normal); }
                        catch { }
                    }

                    int fileIndex = i + 1;
                    bool abortedMidFile = false;

                    using (FileStream src = new FileStream(srcFile, FileMode.Open, FileAccess.Read, FileShare.Read, buffer.Length))
                    using (FileStream dst = new FileStream(dstFile, FileMode.Create, FileAccess.Write, FileShare.None, buffer.Length))
                    {
                        int read;
                        while ((read = src.Read(buffer, 0, buffer.Length)) > 0)
                        {
                            if (_cancelRequested)
                            {
                                abortedMidFile = true;
                                break;
                            }
                            dst.Write(buffer, 0, read);
                            copiedBytes += read;

                            if (sw.ElapsedMilliseconds >= 80)
                            {
                                sw.Restart();
                                long snapCopied = copiedBytes;
                                string snapName = Path.GetFileName(relPath);
                                SafeUi(delegate
                                {
                                    double ratio = (double)snapCopied / totalBytes;
                                    int barVal = Math.Min(1000, Math.Max(0, (int)(ratio * 1000)));
                                    progressBar.Value = barVal;
                                    lblPercent.Text = string.Format("{0:0.0}%", ratio * 100.0);
                                    lblStatus.Text = string.Format("Copiando archivo {0} de {1} ({2} / {3})",
                                        fileIndex, files.Length, FormatBytes(snapCopied), FormatBytes(totalBytes));
                                    lblCurrentFile.Text = snapName;
                                });
                            }
                        }
                    }

                    if (abortedMidFile)
                    {
                        try { File.Delete(dstFile); }
                        catch { }
                        break;
                    }
                }

                if (_cancelRequested)
                {
                    SafeUi(delegate
                    {
                        ResetControls();
                        lblStatus.Text = "Instalacion cancelada por el usuario.";
                        lblCurrentFile.Text = "";
                    });
                    return;
                }

                SafeUi(delegate
                {
                    progressBar.Value = 1000;
                    lblPercent.Text = "100%";
                    lblStatus.Text = "Copia completada (" + FormatBytes(copiedBytes) + ").";
                    lblCurrentFile.Text = "Listo para validar en Steam.";
                    ResetControls();

                    if (chkLaunchSteam.Checked)
                    {
                        try
                        {
                            Process.Start(new ProcessStartInfo("steam://install/" + AppId) { UseShellExecute = true });
                        }
                        catch { }
                    }

                    MessageBox.Show(
                        "Se copiaron " + FormatBytes(copiedBytes) + " desde el DVD correctamente.\n\n" +
                        "En la ventana de Steam, asegurate de seleccionar la misma biblioteca:\n" +
                        cmbLibraries.Text + "\n\n" +
                        "Steam descubrira estos archivos automaticamente y descargara solo la diferencia.",
                        "Instalacion completada",
                        MessageBoxButtons.OK,
                        MessageBoxIcon.Information);
                });
            }
            catch (Exception ex)
            {
                SafeUi(delegate
                {
                    ResetControls();
                    lblStatus.Text = "Error al copiar archivos desde el DVD.";
                    MessageBox.Show(
                        "Ocurrio un error durante la copia:\n" + ex.Message +
                        "\n\nVerifica que el disco este limpio y que tengas permisos en la carpeta destino.",
                        "Error de instalacion",
                        MessageBoxButtons.OK,
                        MessageBoxIcon.Error);
                });
            }
        }

        private void ResetControls()
        {
            _isInstalling = false;
            cmbLibraries.Enabled = true;
            btnBrowse.Enabled = true;
            btnInstall.Enabled = true;
            btnCancel.Enabled = true;
            btnCancel.Text = "Salir";
        }

        private void SafeUi(Action action)
        {
            if (this.IsDisposed || !this.IsHandleCreated) return;
            try
            {
                if (this.InvokeRequired) this.BeginInvoke(action);
                else action();
            }
            catch { }
        }

        private static string FormatBytes(long bytes)
        {
            double gib = 1024.0 * 1024.0 * 1024.0;
            double mib = 1024.0 * 1024.0;
            if (bytes >= gib) return string.Format("{0:0.00} GiB", bytes / gib);
            if (bytes >= mib) return string.Format("{0:0.0} MiB", bytes / mib);
            return string.Format("{0:0.0} KiB", bytes / 1024.0);
        }
    }
}
'''


def enable_dpi_awareness():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def format_size(num_bytes: int) -> str:
    if num_bytes >= GIB:
        return f"{num_bytes / GIB:.2f} GiB"
    if num_bytes >= MIB:
        return f"{num_bytes / MIB:.1f} MiB"
    return f"{num_bytes / 1024:.1f} KiB"


def sanitize_filename(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*]', "", name).strip()


def escape_cs_string(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r", "")
        .replace("\n", " ")
    )


def get_steam_path() -> Path:
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam")
        path, _ = winreg.QueryValueEx(key, "SteamPath")
        return Path(path.replace("/", "\\"))
    except Exception:
        return Path(r"C:\Program Files (x86)\Steam")


def get_steam_libraries(steam_path: Path) -> list[Path]:
    libraries = []
    if steam_path.exists():
        libraries.append(steam_path)

    vdf_path = steam_path / "steamapps" / "libraryfolders.vdf"
    if vdf_path.exists():
        content = vdf_path.read_text(encoding="utf-8", errors="ignore")
        paths = re.findall(r'"path"\s+"([^"]+)"', content)
        for p in paths:
            lib = Path(p.replace("\\\\", "\\"))
            if lib.exists() and lib not in libraries:
                libraries.append(lib)
    return libraries


def find_steam_banner(steam_path: Path, appid: str) -> Path | None:
    cache_dir = steam_path / "appcache" / "librarycache"
    if not cache_dir.exists():
        return None

    direct_candidates = [
        cache_dir / f"{appid}_header.jpg",
        cache_dir / appid / "header.jpg",
        cache_dir / appid / "library_hero.jpg",
        cache_dir / f"{appid}_library_hero.jpg",
    ]
    for candidate in direct_candidates:
        if candidate.exists():
            return candidate

    app_cache = cache_dir / appid
    if app_cache.exists():
        for img in app_cache.rglob("*header*.jpg"):
            return img
    return None


def find_steam_shortcut_icon(appid: str) -> Path | None:
    """Busca accesos directos .url de Steam en Escritorio o Menu Inicio para obtener el .ico oficial."""
    search_roots = [
        Path.home() / "Desktop",
        Path(os.environ.get("PUBLIC", r"C:\Users\Public")) / "Desktop",
        Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs",
        Path(os.environ.get("PROGRAMDATA", "")) / r"Microsoft\Windows\Start Menu\Programs",
    ]
    target_url = f"steam://rungameid/{appid}".lower()

    for root in search_roots:
        if not root.exists():
            continue
        try:
            for url_file in root.rglob("*.url"):
                try:
                    text = url_file.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                if target_url in text.lower():
                    m = re.search(r"(?im)^IconFile\s*=\s*(.+)$", text)
                    if m:
                        ico = Path(m.group(1).strip().strip('"'))
                        if ico.exists() and ico.suffix.lower() == ".ico":
                            return ico
        except OSError:
            continue
    return None


def extract_icon_from_exe(exe_path: Path, out_ico_path: Path) -> bool:
    """Extrae el grupo de iconos multi-resolucion completo desde un .exe usando Win32 API."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    ENUMRESNAMEPROC = ctypes.WINFUNCTYPE(
        wintypes.BOOL,
        wintypes.HMODULE,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
    )

    kernel32.LoadLibraryExW.argtypes = [wintypes.LPCWSTR, wintypes.HANDLE, wintypes.DWORD]
    kernel32.LoadLibraryExW.restype = wintypes.HMODULE
    kernel32.FreeLibrary.argtypes = [wintypes.HMODULE]
    kernel32.FreeLibrary.restype = wintypes.BOOL
    kernel32.FindResourceW.argtypes = [wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p]
    kernel32.FindResourceW.restype = ctypes.c_void_p
    kernel32.SizeofResource.argtypes = [wintypes.HMODULE, ctypes.c_void_p]
    kernel32.SizeofResource.restype = wintypes.DWORD
    kernel32.LoadResource.argtypes = [wintypes.HMODULE, ctypes.c_void_p]
    kernel32.LoadResource.restype = ctypes.c_void_p
    kernel32.LockResource.argtypes = [ctypes.c_void_p]
    kernel32.LockResource.restype = ctypes.c_void_p
    kernel32.EnumResourceNamesW.argtypes = [
        wintypes.HMODULE,
        ctypes.c_void_p,
        ENUMRESNAMEPROC,
        ctypes.c_void_p,
    ]
    kernel32.EnumResourceNamesW.restype = wintypes.BOOL

    h_mod = kernel32.LoadLibraryExW(str(exe_path), None, LOAD_LIBRARY_AS_DATAFILE)
    if not h_mod:
        return False

    extracted_entries = []

    def read_res_bytes(res_name_ptr, res_type_id):
        h_res = kernel32.FindResourceW(h_mod, res_name_ptr, ctypes.c_void_p(res_type_id))
        if not h_res:
            return None
        size = kernel32.SizeofResource(h_mod, h_res)
        if not size:
            return None
        h_data = kernel32.LoadResource(h_mod, h_res)
        if not h_data:
            return None
        ptr = kernel32.LockResource(h_data)
        if not ptr:
            return None
        return ctypes.string_at(ptr, size)

    def enum_cb(_module, _res_type, lp_name, _lparam):
        group_data = read_res_bytes(ctypes.c_void_p(lp_name), RT_GROUP_ICON)
        if not group_data or len(group_data) < 6:
            return True

        _reserved, res_type, count = struct.unpack_from("<HHH", group_data, 0)
        if res_type != 1 or count == 0 or len(group_data) < 6 + count * 14:
            return True

        items = []
        for i in range(count):
            w, h, cc, res, planes, bpp, _declared_size, res_id = struct.unpack_from(
                "<BBBBHHIH", group_data, 6 + i * 14
            )
            icon_bytes = read_res_bytes(ctypes.c_void_p(res_id), RT_ICON)
            if icon_bytes:
                items.append((w, h, cc, res, planes, bpp, icon_bytes))

        if items:
            extracted_entries.extend(items)
            return False  # Ya obtuvimos el icono principal del .exe
        return True

    try:
        cb = ENUMRESNAMEPROC(enum_cb)
        kernel32.EnumResourceNamesW(h_mod, ctypes.c_void_p(RT_GROUP_ICON), cb, None)
    finally:
        kernel32.FreeLibrary(h_mod)

    if not extracted_entries:
        return False

    header = struct.pack("<HHH", 0, 1, len(extracted_entries))
    offset = 6 + 16 * len(extracted_entries)
    dir_chunks = []
    payload_chunks = []

    for w, h, cc, res, planes, bpp, icon_bytes in extracted_entries:
        dir_chunks.append(
            struct.pack("<BBBBHHII", w, h, cc, res, planes, bpp, len(icon_bytes), offset)
        )
        payload_chunks.append(icon_bytes)
        offset += len(icon_bytes)

    out_ico_path.write_bytes(header + b"".join(dir_chunks) + b"".join(payload_chunks))
    return True


def prepare_game_icon(game: dict, dest_ico: Path) -> bool:
    """Obtiene el .ico del juego desde Steam, su carpeta o extrayendolo de su .exe principal."""
    # 1. Buscar .ico oficial en accesos directos de Steam
    shortcut_ico = find_steam_shortcut_icon(game["appid"])
    if shortcut_ico:
        try:
            shutil.copy2(shortcut_ico, dest_ico)
            return True
        except OSError:
            pass

    game_path: Path = game["path"]

    # 2. Buscar un archivo .ico en la carpeta del juego (raiz o 1 subnivel)
    ico_candidates = []
    for root, dirs, files in os.walk(game_path):
        rel_depth = len(Path(root).relative_to(game_path).parts)
        if rel_depth > 2:
            dirs[:] = []
            continue
        for fname in files:
            low = fname.lower()
            if low.endswith(".ico") and not any(k in low for k in IGNORED_EXE_KEYWORDS):
                fpath = Path(root) / fname
                try:
                    ico_candidates.append((fpath.stat().st_size, fpath))
                except OSError:
                    continue
    if ico_candidates:
        ico_candidates.sort(key=lambda x: x[0], reverse=True)
        try:
            shutil.copy2(ico_candidates[0][1], dest_ico)
            return True
        except OSError:
            pass

    # 3. Extraer el icono multi-resolucion del .exe principal del juego
    tokens = [
        t for t in re.findall(r"[a-z0-9]+", f"{game['name']} {game['installdir']}".lower())
        if len(t) >= 3
    ]
    exe_candidates = []

    for root, dirs, files in os.walk(game_path):
        rel_parts = Path(root).relative_to(game_path).parts
        if len(rel_parts) > 4:
            dirs[:] = []
            continue
        for fname in files:
            low = fname.lower()
            if not low.endswith(".exe"):
                continue
            if any(k in low for k in IGNORED_EXE_KEYWORDS):
                continue
            fpath = Path(root) / fname
            try:
                size = fpath.stat().st_size
            except OSError:
                continue

            stem = fpath.stem.lower()
            name_hits = sum(1 for t in tokens if t in stem)
            depth_penalty = len(rel_parts) * 5
            size_score = min(size / MIB, 100.0)
            score = (name_hits * 40) + size_score - depth_penalty
            exe_candidates.append((score, fpath))

    exe_candidates.sort(key=lambda x: x[0], reverse=True)
    for _, exe_file in exe_candidates[:10]:
        try:
            if extract_icon_from_exe(exe_file, dest_ico):
                return True
        except Exception:
            continue

    return False


def find_csc_compiler() -> Path | None:
    windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    candidates = [
        windir / r"Microsoft.NET\Framework64\v4.0.30319\csc.exe",
        windir / r"Microsoft.NET\Framework\v4.0.30319\csc.exe",
    ]
    for csc in candidates:
        if csc.exists():
            return csc
    return None


def scan_steam_games() -> list[dict]:
    steam_path = get_steam_path()
    libraries = get_steam_libraries(steam_path)
    games = []
    seen_appids = set()

    for lib in libraries:
        steamapps = lib / "steamapps"
        if not steamapps.exists():
            continue
        for acf in steamapps.glob("appmanifest_*.acf"):
            try:
                content = acf.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            appid_m = re.search(r'"appid"\s+"(\d+)"', content)
            name_m = re.search(r'"name"\s+"([^"]+)"', content)
            dir_m = re.search(r'"installdir"\s+"([^"]+)"', content)

            if appid_m and name_m and dir_m:
                appid = appid_m.group(1)
                if appid in seen_appids:
                    continue
                game_path = steamapps / "common" / dir_m.group(1)
                if game_path.exists():
                    seen_appids.add(appid)
                    games.append({
                        "appid": appid,
                        "name": name_m.group(1),
                        "installdir": dir_m.group(1),
                        "path": game_path,
                    })

    return sorted(games, key=lambda g: g["name"].lower())


def smart_select_files(game_path: Path, max_bytes: int) -> dict:
    candidates = []
    total_game_bytes = 0
    total_file_count = 0
    oversized_count = 0
    oversized_bytes = 0

    for root, _, files in os.walk(game_path):
        for fname in files:
            fpath = Path(root) / fname
            try:
                size = fpath.stat().st_size
            except OSError:
                continue

            total_game_bytes += size
            total_file_count += 1

            if size <= max_bytes:
                candidates.append((fpath, size))
            else:
                oversized_count += 1
                oversized_bytes += size

    candidates.sort(key=lambda item: item[1], reverse=True)

    selected = []
    packed_bytes = 0
    for fpath, size in candidates:
        if packed_bytes + size <= max_bytes:
            selected.append((fpath, size))
            packed_bytes += size

    return {
        "selected": selected,
        "packed_bytes": packed_bytes,
        "total_bytes": total_game_bytes,
        "total_files": total_file_count,
        "oversized_count": oversized_count,
        "oversized_bytes": oversized_bytes,
    }


def generate_dvd_installer(output_dir: Path, game: dict, analysis: dict) -> str:
    """Compila Instalar.exe (WinForms nativo HiDPI) con portada e icono del juego."""
    steam_path = get_steam_path()
    csc_path = find_csc_compiler()
    if not csc_path:
        raise RuntimeError(
            "No se encontro el compilador .NET de Windows (csc.exe) en C:\\Windows\\Microsoft.NET."
        )

    packed = analysis["packed_bytes"]
    total = analysis["total_bytes"]
    pct = (packed / total * 100.0) if total > 0 else 0.0

    cs_code = (
        INSTALLER_CS_TEMPLATE
        .replace("__APP_ID__", escape_cs_string(game["appid"]))
        .replace("__GAME_NAME__", escape_cs_string(game["name"]))
        .replace("__INSTALL_DIR__", escape_cs_string(game["installdir"]))
        .replace("__PACKED_BYTES__", str(packed))
        .replace("__PACKED_STR__", escape_cs_string(format_size(packed)))
        .replace("__TOTAL_STR__", escape_cs_string(format_size(total)))
        .replace("__PCT_STR__", f"{pct:.1f}%")
    )

    exe_path = output_dir / "Instalar.exe"
    banner_src = find_steam_banner(steam_path, game["appid"])
    has_icon = False

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        cs_file = tmp_dir / "installer.cs"
        cs_file.write_text(cs_code, encoding="utf-8-sig")

        base_cmd = [
            str(csc_path),
            "/nologo",
            "/target:winexe",
            "/optimize+",
            "/codepage:65001",
            f"/out:{exe_path}",
            "/r:System.dll",
            "/r:System.Core.dll",
            "/r:System.Drawing.dll",
            "/r:System.Windows.Forms.dll",
        ]

        if banner_src and banner_src.exists():
            shutil.copy2(banner_src, tmp_dir / "banner.jpg")
            base_cmd.append("/resource:banner.jpg,banner.jpg")

        ico_file = tmp_dir / "game.ico"
        has_icon = prepare_game_icon(game, ico_file)

        cmd = list(base_cmd)
        if has_icon and ico_file.exists():
            cmd.append("/win32icon:game.ico")
        cmd.append("installer.cs")

        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        result = subprocess.run(
            cmd,
            cwd=str(tmp_dir),
            capture_output=True,
            text=True,
            creationflags=creation_flags,
        )

        # Si el .ico del juego estaba corrupto, reintenta sin icono para no fallar el backup
        if (result.returncode != 0 or not exe_path.exists()) and has_icon:
            has_icon = False
            fallback_cmd = list(base_cmd) + ["installer.cs"]
            result = subprocess.run(
                fallback_cmd,
                cwd=str(tmp_dir),
                capture_output=True,
                text=True,
                creationflags=creation_flags,
            )

        if result.returncode != 0 or not exe_path.exists():
            raise RuntimeError(
                f"Fallo al compilar Instalar.exe:\n{result.stdout}\n{result.stderr}"
            )

    autorun_content = (
        "[Autorun]\n"
        "open=Instalar.exe\n"
        "icon=Instalar.exe,0\n"
        f"label={sanitize_filename(game['name'])[:30]}\n"
    )
    (output_dir / "autorun.inf").write_text(autorun_content, encoding="utf-8")

    readme_content = (
        "BACKUP FISICO DE STEAM (DVD)\n"
        "============================\n"
        f"Juego: {game['name']}\n"
        f"AppID: {game['appid']}\n"
        f"Carpeta de instalacion: {game['installdir']}\n"
        f"Fecha de creacion: {datetime.now().strftime('%Y-%m-%d %H:%M')}\n\n"
        f"Datos incluidos en este DVD: {format_size(packed)} ({len(analysis['selected'])} archivos)\n"
        f"Tamano total del juego:      {format_size(total)} ({analysis['total_files']} archivos)\n\n"
        "INSTRUCCIONES DE QUEMADO:\n"
        "Quema el CONTENIDO INTERIOR de esta carpeta (Data, Instalar.exe, autorun.inf y LEEME.txt)\n"
        "en la raiz del DVD usando formato UDF o ISO9660+Joliet.\n\n"
        "INSTRUCCIONES DE INSTALACION:\n"
        "1. Inserta el DVD y abre Instalar.exe.\n"
        "2. Selecciona tu biblioteca de Steam y presiona Instalar.\n"
        "3. Al finalizar, Steam se abrira automaticamente para validar los archivos y descargar solo el resto.\n"
    )
    (output_dir / "LEEME.txt").write_text(readme_content, encoding="utf-8")

    parts = []
    parts.append("con portada" if banner_src else "sin portada")
    parts.append("con icono del juego" if has_icon else "sin icono")
    return ", ".join(parts)


class SteamDVDBuilderApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.dpi = self.winfo_fpixels("1i")
        self.scale = max(1.0, self.dpi / 96.0)

        self.title("Steam DVD Backup Builder (Max 4 GB)")
        self._apply_window_icon()

        self.games: list[dict] = []
        self.selected_game: dict | None = None
        self.current_analysis: dict | None = None
        self.last_output_dir: Path | None = None
        self.cancel_event = threading.Event()
        self.is_building = False

        self.output_dir_var = tk.StringVar(value=str(Path.home() / "Desktop" / "Steam_DVD_Backups"))
        self.limit_gib_var = tk.DoubleVar(value=4.0)
        self.search_var = tk.StringVar()
        self.status_var = tk.StringVar(value="Listo. Selecciona un juego para analizarlo.")

        self._build_ui()
        self._fit_window()
        self.refresh_games()

    def _apply_window_icon(self):
        """Aplica el icono del propio .exe compilado (o icono.ico en modo script) a la ventana."""
        try:
            if getattr(sys, "frozen", False):
                self.iconbitmap(default=sys.executable)
            else:
                local_ico = Path(__file__).with_name("icono.ico")
                if local_ico.exists():
                    self.iconbitmap(default=str(local_ico))
        except Exception:
            pass

    def _fit_window(self):
        """Ajusta y centra la ventana para que todos los controles quepan sin estirarla."""
        self.update_idletasks()
        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()

        req_w = self.winfo_reqwidth() + self.s(24)
        req_h = self.winfo_reqheight() + self.s(24)

        win_w = min(max(self.s(880), req_w), int(screen_w * 0.90))
        win_h = min(max(self.s(700), req_h), int(screen_h * 0.85))

        pos_x = max(0, (screen_w - win_w) // 2)
        pos_y = max(0, (screen_h - win_h) // 2)

        self.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")
        self.minsize(
            min(self.s(720), int(screen_w * 0.80)),
            min(self.s(540), int(screen_h * 0.75)),
        )

    def s(self, px: int) -> int:
        return int(round(px * self.scale))

    def _build_ui(self):
        style = ttk.Style(self)
        if "vista" in style.theme_names():
            style.theme_use("vista")

        style.configure("Treeview", rowheight=self.s(26))

        main = ttk.Frame(self, padding=self.s(14))
        main.pack(fill=tk.BOTH, expand=True)

        # --- Seccion 1 (arriba): Carpeta de backups y limite ---
        cfg_frame = ttk.LabelFrame(main, text="Configuracion del Backup", padding=self.s(10))
        cfg_frame.pack(side=tk.TOP, fill=tk.X, pady=(0, self.s(10)))

        row1 = ttk.Frame(cfg_frame)
        row1.pack(fill=tk.X, pady=(0, self.s(8)))
        ttk.Label(row1, text="Carpeta de backups:").pack(side=tk.LEFT)
        ttk.Entry(row1, textvariable=self.output_dir_var).pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=self.s(8)
        )
        ttk.Button(row1, text="Elegir carpeta...", command=self.choose_output_dir).pack(side=tk.LEFT)

        row2 = ttk.Frame(cfg_frame)
        row2.pack(fill=tk.X)
        ttk.Label(row2, text="Limite seguro de datos (GiB):").pack(side=tk.LEFT)
        limit_spin = ttk.Spinbox(
            row2,
            from_=0.5,
            to=4.2,
            increment=0.1,
            width=6,
            textvariable=self.limit_gib_var,
            command=self.on_limit_changed,
        )
        limit_spin.pack(side=tk.LEFT, padx=(self.s(8), self.s(12)))
        limit_spin.bind("<Return>", lambda _: self.on_limit_changed())

        ttk.Label(
            row2,
            text="(Un DVD de 4.7 GB tiene 4.38 GiB reales; 4.0 GiB deja margen seguro para quemar)",
            foreground="#555555",
        ).pack(side=tk.LEFT)

        # --- Seccion 4 (anclada abajo primero): Progreso y botones ---
        bottom = ttk.Frame(main)
        bottom.pack(side=tk.BOTTOM, fill=tk.X)

        self.progress = ttk.Progressbar(bottom, mode="determinate", maximum=100)
        self.progress.pack(fill=tk.X, pady=(0, self.s(6)))

        ttk.Label(bottom, textvariable=self.status_var).pack(anchor=tk.W, pady=(0, self.s(10)))

        btn_row = ttk.Frame(bottom)
        btn_row.pack(fill=tk.X)

        self.btn_build = ttk.Button(
            btn_row, text="Crear Backup DVD", command=self.start_build, state=tk.DISABLED
        )
        self.btn_build.pack(side=tk.LEFT)

        self.btn_cancel = ttk.Button(
            btn_row, text="Cancelar", command=self.cancel_build, state=tk.DISABLED
        )
        self.btn_cancel.pack(side=tk.LEFT, padx=self.s(8))

        self.btn_open = ttk.Button(
            btn_row, text="Abrir carpeta creada", command=self.open_output_dir, state=tk.DISABLED
        )
        self.btn_open.pack(side=tk.RIGHT)

        # --- Seccion 3 (anclada sobre los botones): Resumen del escaneo ---
        info_frame = ttk.LabelFrame(main, text="Analisis inteligente de empaquetado", padding=self.s(10))
        info_frame.pack(side=tk.BOTTOM, fill=tk.X, pady=(0, self.s(10)))

        self.analysis_label = ttk.Label(
            info_frame,
            text="Selecciona un juego de la lista para calcular cuantos archivos caben en el DVD.",
            justify=tk.LEFT,
        )
        self.analysis_label.pack(anchor=tk.W)

        # --- Seccion 2 (rellena el espacio central restante): Lista de juegos ---
        games_frame = ttk.LabelFrame(main, text="Juegos de Steam instalados", padding=self.s(10))
        games_frame.pack(side=tk.TOP, fill=tk.BOTH, expand=True, pady=(0, self.s(10)))

        top_bar = ttk.Frame(games_frame)
        top_bar.pack(fill=tk.X, pady=(0, self.s(8)))
        ttk.Label(top_bar, text="Filtrar:").pack(side=tk.LEFT)
        search_entry = ttk.Entry(top_bar, textvariable=self.search_var)
        search_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=self.s(8))
        self.search_var.trace_add("write", lambda *_: self._populate_tree())
        ttk.Button(top_bar, text="Actualizar lista", command=self.refresh_games).pack(side=tk.LEFT)

        tree_container = ttk.Frame(games_frame)
        tree_container.pack(fill=tk.BOTH, expand=True)

        columns = ("name", "appid", "path")
        self.tree = ttk.Treeview(
            tree_container,
            columns=columns,
            show="headings",
            selectmode="browse",
            height=7,
        )
        self.tree.heading("name", text="Juego")
        self.tree.heading("appid", text="AppID")
        self.tree.heading("path", text="Ubicacion")

        self.tree.column("name", width=self.s(290), anchor=tk.W)
        self.tree.column("appid", width=self.s(90), anchor=tk.CENTER)
        self.tree.column("path", width=self.s(380), anchor=tk.W)

        scrollbar = ttk.Scrollbar(tree_container, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)

        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.bind("<<TreeviewSelect>>", self.on_game_selected)

    def choose_output_dir(self):
        folder = filedialog.askdirectory(title="Seleccionar carpeta donde guardar los backups DVD")
        if folder:
            self.output_dir_var.set(folder)

    def refresh_games(self):
        if self.is_building:
            return
        self.games = scan_steam_games()
        self.selected_game = None
        self.current_analysis = None
        self.btn_build.config(state=tk.DISABLED)
        self._populate_tree()
        self.status_var.set(f"Se encontraron {len(self.games)} juegos de Steam instalados.")

    def _populate_tree(self):
        for item in self.tree.get_children():
            self.tree.delete(item)

        query = self.search_var.get().strip().lower()
        for idx, game in enumerate(self.games):
            if query and query not in game["name"].lower() and query not in game["appid"]:
                continue
            self.tree.insert(
                "",
                tk.END,
                iid=str(idx),
                values=(game["name"], game["appid"], str(game["path"])),
            )

    def get_max_bytes(self) -> int:
        try:
            val = float(self.limit_gib_var.get())
        except (ValueError, tk.TclError):
            val = 4.0
        val = max(0.5, min(4.2, val))
        return int(val * GIB)

    def on_limit_changed(self):
        if self.selected_game and not self.is_building:
            self._run_analysis(self.selected_game)

    def on_game_selected(self, _event=None):
        if self.is_building:
            return
        sel = self.tree.selection()
        if not sel:
            return
        game = self.games[int(sel[0])]
        self.selected_game = game
        self._run_analysis(game)

    def _run_analysis(self, game: dict):
        self.current_analysis = None
        self.btn_build.config(state=tk.DISABLED)
        self.analysis_label.config(text=f"Escaneando archivos de '{game['name']}'...")
        max_bytes = self.get_max_bytes()

        def worker():
            analysis = smart_select_files(game["path"], max_bytes)
            self.after(0, lambda: self._show_analysis(game, analysis, max_bytes))

        threading.Thread(target=worker, daemon=True).start()

    def _show_analysis(self, game: dict, analysis: dict, max_bytes: int):
        if self.selected_game is not game:
            return
        self.current_analysis = analysis

        packed = analysis["packed_bytes"]
        total = analysis["total_bytes"]
        pct = (packed / total * 100) if total > 0 else 0
        count_sel = len(analysis["selected"])
        oversized = analysis["oversized_count"]

        lines = [
            f"Juego: {game['name']} (AppID: {game['appid']})",
            f"Tamano total instalado: {format_size(total)} ({analysis['total_files']} archivos)",
            f"Empaquetado inteligente: {format_size(packed)} ({count_sel} archivos) -> ahorra {pct:.1f}% de descarga",
        ]

        if total <= max_bytes:
            lines.append("Estado: El juego cabe COMPLETO en un solo DVD.")
        elif oversized > 0:
            lines.append(
                f"Aviso: Se omitieron {oversized} archivo(s) individuales mayores a {format_size(max_bytes)} "
                f"(Steam los descargara al validar)."
            )

        self.analysis_label.config(text="\n".join(lines))

        if count_sel > 0:
            self.btn_build.config(state=tk.NORMAL)
            self.status_var.set("Analisis listo. Presiona 'Crear Backup DVD' para empezar.")
        else:
            self.btn_build.config(state=tk.DISABLED)
            self.status_var.set("Este juego no tiene archivos menores al limite configurado.")

    def start_build(self):
        if not self.selected_game or not self.current_analysis:
            return

        out_base = Path(self.output_dir_var.get().strip())
        if not str(out_base):
            messagebox.showwarning("Carpeta invalida", "Elige una carpeta de destino para el backup.")
            return

        game = self.selected_game
        analysis = self.current_analysis
        safe_name = sanitize_filename(game["name"])
        output_dir = out_base / f"DVD_{safe_name}_{game['appid']}"

        if output_dir.exists():
            overwrite = messagebox.askyesno(
                "La carpeta ya existe",
                f"Ya existe la carpeta:\n{output_dir}\n\nDeseas reemplazar su contenido?",
            )
            if not overwrite:
                return
            shutil.rmtree(output_dir, ignore_errors=True)

        self.is_building = True
        self.cancel_event.clear()
        self.btn_build.config(state=tk.DISABLED)
        self.btn_cancel.config(state=tk.NORMAL)
        self.btn_open.config(state=tk.DISABLED)
        self.progress["value"] = 0

        threading.Thread(
            target=self._build_worker,
            args=(game, analysis, output_dir),
            daemon=True,
        ).start()

    def cancel_build(self):
        if self.is_building:
            self.cancel_event.set()
            self.status_var.set("Cancelando copia...")

    def _build_worker(self, game: dict, analysis: dict, output_dir: Path):
        data_dir = output_dir / "Data"
        selected = analysis["selected"]
        total_bytes = max(analysis["packed_bytes"], 1)
        copied_bytes = 0
        total_files = len(selected)

        try:
            data_dir.mkdir(parents=True, exist_ok=True)

            for idx, (src_path, size) in enumerate(selected, 1):
                if self.cancel_event.is_set():
                    shutil.rmtree(output_dir, ignore_errors=True)
                    self.after(0, self._on_build_cancelled)
                    return

                rel_path = src_path.relative_to(game["path"])
                dest_path = data_dir / rel_path
                dest_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_path, dest_path)

                copied_bytes += size
                pct = (copied_bytes / total_bytes) * 100

                if idx % 5 == 0 or idx == total_files or size > 20 * MIB:
                    msg = f"Copiando ({idx}/{total_files}): {rel_path.name} [{format_size(copied_bytes)}]"
                    self.after(0, lambda p=pct, m=msg: self._update_progress(p, m))

            self.after(0, lambda: self._update_progress(99, "Compilando Instalar.exe con icono del juego..."))
            extras_status = generate_dvd_installer(output_dir, game, analysis)
            self.last_output_dir = output_dir
            self.after(0, lambda: self._on_build_finished(output_dir, copied_bytes, extras_status))

        except Exception as exc:
            self.after(0, lambda e=exc: self._on_build_error(str(e)))

    def _update_progress(self, pct: float, message: str):
        self.progress["value"] = pct
        self.status_var.set(message)

    def _on_build_cancelled(self):
        self.is_building = False
        self.btn_build.config(state=tk.NORMAL)
        self.btn_cancel.config(state=tk.DISABLED)
        self.progress["value"] = 0
        self.status_var.set("Backup cancelado y carpeta temporal limpiada.")

    def _on_build_finished(self, output_dir: Path, copied_bytes: int, extras_status: str):
        self.is_building = False
        self.btn_build.config(state=tk.NORMAL)
        self.btn_cancel.config(state=tk.DISABLED)
        self.btn_open.config(state=tk.NORMAL)
        self.progress["value"] = 100
        self.status_var.set(f"Completado: {format_size(copied_bytes)} + Instalar.exe ({extras_status})")
        messagebox.showinfo(
            "Backup DVD creado",
            f"Listo para quemar.\n\n"
            f"Datos empaquetados: {format_size(copied_bytes)}\n"
            f"Instalador grafico: Instalar.exe ({extras_status})\n"
            f"Carpeta: {output_dir}\n\n"
            f"Quema el contenido interior (Data, Instalar.exe, autorun.inf y LEEME.txt) en la raiz del DVD.",
        )

    def _on_build_error(self, error_msg: str):
        self.is_building = False
        self.btn_build.config(state=tk.NORMAL)
        self.btn_cancel.config(state=tk.DISABLED)
        self.status_var.set("Error durante la creacion del backup.")
        messagebox.showerror("Error", f"No se pudo completar el backup:\n{error_msg}")

    def open_output_dir(self):
        if self.last_output_dir and self.last_output_dir.exists():
            subprocess.Popen(["explorer", str(self.last_output_dir)])


if __name__ == "__main__":
    enable_dpi_awareness()
    app = SteamDVDBuilderApp()
    app.mainloop()