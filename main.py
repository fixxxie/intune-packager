"""
Intune Packager — GUI tool for packaging and uploading Win32 apps to Intune.

Tabs:
  📦 Package  — fill app info, select source, generate .intunewin
  ☁️  Upload   — fill Intune metadata, authenticate, upload via Graph API
  ⚙️  Settings — Azure app registration + IntuneWinAppUtil.exe path
"""

import json
import os
import threading
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

from graph_client import GraphClient
from packager import build_filename, rename_to_convention, run_packaging

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

CONFIG_DIR  = Path.home() / ".intune_packager"
CONFIG_FILE = CONFIG_DIR / "config.json"
ID_FILE     = CONFIG_DIR / "last_id.json"


# ---------------------------------------------------------------------------
# Persistence helpers
# ---------------------------------------------------------------------------

def load_config() -> dict:
    if CONFIG_FILE.exists():
        with open(CONFIG_FILE) as f:
            return json.load(f)
    return {}


def save_config(data: dict):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with open(CONFIG_FILE, 'w') as f:
        json.dump(data, f, indent=2)


def get_next_id() -> int:
    if ID_FILE.exists():
        with open(ID_FILE) as f:
            return json.load(f).get('last_id', 0) + 1
    return 1


def save_id(pkg_id: int):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with open(ID_FILE, 'w') as f:
        json.dump({'last_id': pkg_id}, f)


# ---------------------------------------------------------------------------
# Main application window
# ---------------------------------------------------------------------------

class App(ctk.CTk):

    def __init__(self):
        super().__init__()
        self.title("Intune Packager")
        self.geometry("940x760")
        self.minsize(820, 680)

        self.config_data = load_config()
        self.graph: GraphClient | None = None
        self._build_ui()

    # -----------------------------------------------------------------------
    # Layout helpers
    # -----------------------------------------------------------------------

    def _section(self, parent, title: str) -> ctk.CTkFrame:
        """Labeled card section. Returns the inner content frame."""
        card = ctk.CTkFrame(parent, corner_radius=8)
        card.pack(fill='x', padx=2, pady=(0, 10))
        ctk.CTkLabel(
            card, text=title,
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=("gray50", "gray60"),
        ).pack(anchor='w', padx=14, pady=(10, 4))
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill='x', padx=10, pady=(0, 10))
        return inner

    def _row(self, parent) -> ctk.CTkFrame:
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill='x', pady=3)
        return row

    def _field(self, parent, label: str, placeholder='', width=200) -> ctk.CTkEntry:
        """Vertically-stacked label + entry, packed left."""
        wrap = ctk.CTkFrame(parent, fg_color="transparent")
        wrap.pack(side='left', padx=(0, 12))
        ctk.CTkLabel(wrap, text=label, font=ctk.CTkFont(size=11), anchor='w').pack(anchor='w')
        entry = ctk.CTkEntry(wrap, placeholder_text=placeholder, width=width)
        entry.pack()
        return entry

    def _combo(self, parent, label: str, values: list, default: str, width=140) -> ctk.CTkComboBox:
        wrap = ctk.CTkFrame(parent, fg_color="transparent")
        wrap.pack(side='left', padx=(0, 12))
        ctk.CTkLabel(wrap, text=label, font=ctk.CTkFont(size=11), anchor='w').pack(anchor='w')
        box = ctk.CTkComboBox(wrap, values=values, width=width)
        box.set(default)
        box.pack()
        return box

    def _browse_field(self, parent, label: str, mode='dir', width=400) -> ctk.CTkEntry:
        """Full-width entry with Browse button."""
        wrap = ctk.CTkFrame(parent, fg_color="transparent")
        wrap.pack(fill='x', pady=3)
        ctk.CTkLabel(wrap, text=label, font=ctk.CTkFont(size=11), anchor='w').pack(anchor='w')
        row = ctk.CTkFrame(wrap, fg_color="transparent")
        row.pack(fill='x')
        entry = ctk.CTkEntry(row, width=width)
        entry.pack(side='left', fill='x', expand=True)

        def browse():
            if mode == 'dir':
                path = filedialog.askdirectory()
            elif mode == 'exe':
                path = filedialog.askopenfilename(
                    filetypes=[("Executable", "*.exe"), ("All files", "*.*")]
                )
            else:
                path = filedialog.askopenfilename()
            if path:
                entry.delete(0, 'end')
                entry.insert(0, path)

        ctk.CTkButton(row, text="Browse", width=80, command=browse).pack(side='left', padx=(8, 0))
        return entry

    # -----------------------------------------------------------------------
    # Build UI
    # -----------------------------------------------------------------------

    def _build_ui(self):
        header = ctk.CTkFrame(self, height=52, corner_radius=0,
                               fg_color=("gray85", "gray17"))
        header.pack(fill='x')
        ctk.CTkLabel(
            header, text="  📦  Intune Packager",
            font=ctk.CTkFont(size=17, weight="bold"),
        ).pack(side='left', padx=18, pady=14)

        self.tabs = ctk.CTkTabview(self, corner_radius=8)
        self.tabs.pack(fill='both', expand=True, padx=14, pady=(8, 14))
        for t in ("📦  Package", "☁️  Upload", "⚙️  Settings"):
            self.tabs.add(t)

        self._build_package_tab()
        self._build_upload_tab()
        self._build_settings_tab()

    # -----------------------------------------------------------------------
    # Package tab
    # -----------------------------------------------------------------------

    def _build_package_tab(self):
        tab = self.tabs.tab("📦  Package")
        scroll = ctk.CTkScrollableFrame(tab, fg_color="transparent")
        scroll.pack(fill='both', expand=True)

        # --- App info ---
        info = self._section(scroll, "APP INFO")

        r1 = self._row(info)
        self.p_id        = self._field(r1, "Package ID *",  "000001",   width=90)
        self.p_publisher = self._field(r1, "Publisher *",   "Microsoft", width=190)
        self.p_name      = self._field(r1, "App Name *",    "Teams",     width=210)

        r2 = self._row(info)
        self.p_version = self._field(r2, "Version *", "1.0.0", width=130)
        self.p_arch    = self._combo(r2, "Architecture *",
                                     ["x64", "x86", "arm64", "Any"], "x64", width=110)

        # Filename preview
        preview = ctk.CTkFrame(info, fg_color=("gray88", "gray22"), corner_radius=6)
        preview.pack(fill='x', pady=(8, 2))
        ctk.CTkLabel(preview, text="  Generated filename:",
                     font=ctk.CTkFont(size=11), text_color=("gray50", "gray60")).pack(side='left', pady=8)
        self.p_fname_label = ctk.CTkLabel(
            preview, text="—",
            font=ctk.CTkFont(size=11, weight="bold"),
        )
        self.p_fname_label.pack(side='left', pady=8)

        # --- Source ---
        src = self._section(scroll, "SOURCE")
        self.p_source_dir  = self._browse_field(src, "Source folder *  (contains all installer files)")
        self.p_setup_file  = self._browse_field(src, "Setup file *  (e.g. setup.exe)", mode='file')

        # --- Output ---
        out = self._section(scroll, "OUTPUT")
        self.p_output_dir = self._browse_field(out, "Output folder *")

        # Bind auto-update
        for w in (self.p_id, self.p_publisher, self.p_name, self.p_version):
            w.bind('<KeyRelease>', lambda _e: self._refresh_filename())
        self.p_arch.configure(command=lambda _v: self._refresh_filename())

        self.p_id.insert(0, f"{get_next_id():06d}")
        self._refresh_filename()

        # --- Action bar ---
        bar = ctk.CTkFrame(tab, height=58, corner_radius=0, fg_color=("gray83", "gray15"))
        bar.pack(fill='x', side='bottom')

        self.p_status = ctk.CTkLabel(bar, text="", font=ctk.CTkFont(size=11),
                                      text_color=("gray45", "gray55"))
        self.p_status.pack(side='left', padx=14)

        self.p_progress = ctk.CTkProgressBar(bar, width=220, mode='indeterminate')

        self.p_btn = ctk.CTkButton(
            bar, text="📦  Package Now", width=170, height=38,
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._do_package,
        )
        self.p_btn.pack(side='right', padx=14, pady=10)

    def _refresh_filename(self, _event=None):
        try:
            name = build_filename(
                int(self.p_id.get() or 0),
                self.p_publisher.get(),
                self.p_name.get(),
                self.p_version.get(),
                self.p_arch.get(),
            )
            self.p_fname_label.configure(text=f"  {name}")
        except Exception:
            self.p_fname_label.configure(text="  —")

    def _do_package(self):
        required = {
            'Package ID':    self.p_id.get(),
            'Publisher':     self.p_publisher.get(),
            'App Name':      self.p_name.get(),
            'Version':       self.p_version.get(),
            'Source folder': self.p_source_dir.get(),
            'Setup file':    self.p_setup_file.get(),
            'Output folder': self.p_output_dir.get(),
        }
        missing = [k for k, v in required.items() if not v.strip()]
        if missing:
            messagebox.showerror("Missing fields", "Required: " + ", ".join(missing))
            return

        tool = self.config_data.get('tool_path', '')
        if not tool:
            messagebox.showerror("Tool not set",
                                  "Set the IntuneWinAppUtil.exe path in Settings.")
            self.tabs.set("⚙️  Settings")
            return

        self.p_btn.configure(state='disabled')
        self.p_progress.pack(side='left', padx=8)
        self.p_progress.start()
        self.p_status.configure(text="Running IntuneWinAppUtil…")

        def run():
            try:
                pkg_id   = int(self.p_id.get())
                filename = build_filename(
                    pkg_id, self.p_publisher.get(),
                    self.p_name.get(), self.p_version.get(), self.p_arch.get(),
                )
                raw = run_packaging(
                    tool,
                    self.p_source_dir.get(),
                    self.p_setup_file.get(),
                    self.p_output_dir.get(),
                )
                final = rename_to_convention(raw, filename)
                save_id(pkg_id)
                self.after(0, lambda: self._pkg_done(final))
            except Exception as e:
                self.after(0, lambda err=e: self._pkg_error(str(err)))

        threading.Thread(target=run, daemon=True).start()

    def _pkg_done(self, path: str):
        self.p_progress.stop()
        self.p_progress.pack_forget()
        self.p_btn.configure(state='normal')
        self.p_status.configure(text=f"✓  {Path(path).name}", text_color="#22c55e")
        if messagebox.askyesno("Done", f"Created:\n{path}\n\nUpload to Intune now?"):
            self._prefill_upload(path)

    def _pkg_error(self, msg: str):
        self.p_progress.stop()
        self.p_progress.pack_forget()
        self.p_btn.configure(state='normal')
        self.p_status.configure(text="✗  Error", text_color="#ef4444")
        messagebox.showerror("Packaging failed", msg)

    def _prefill_upload(self, path: str):
        self.tabs.set("☁️  Upload")
        self.u_file.delete(0, 'end')
        self.u_file.insert(0, path)
        self.u_displayname.delete(0, 'end')
        self.u_displayname.insert(0, f"{self.p_name.get()} {self.p_version.get()}")
        self.u_publisher.delete(0, 'end')
        self.u_publisher.insert(0, self.p_publisher.get())
        self.u_version.delete(0, 'end')
        self.u_version.insert(0, self.p_version.get())

    # -----------------------------------------------------------------------
    # Upload tab
    # -----------------------------------------------------------------------

    def _build_upload_tab(self):
        tab = self.tabs.tab("☁️  Upload")
        scroll = ctk.CTkScrollableFrame(tab, fg_color="transparent")
        scroll.pack(fill='both', expand=True)

        # File
        file_sec = self._section(scroll, ".INTUNEWIN FILE")
        self.u_file = self._browse_field(file_sec, "File path *", mode='file')

        # App details
        det = self._section(scroll, "APP DETAILS")
        r1 = self._row(det)
        self.u_displayname = self._field(r1, "Display Name *", "Microsoft Teams", width=250)
        self.u_publisher   = self._field(r1, "Publisher *",    "Microsoft",       width=180)
        self.u_version     = self._field(r1, "Version",        "1.0.0",           width=120)

        desc_wrap = ctk.CTkFrame(det, fg_color="transparent")
        desc_wrap.pack(fill='x', pady=3)
        ctk.CTkLabel(desc_wrap, text="Description", font=ctk.CTkFont(size=11), anchor='w').pack(anchor='w')
        self.u_description = ctk.CTkTextbox(desc_wrap, height=56)
        self.u_description.pack(fill='x')

        # Install
        inst = self._section(scroll, "INSTALL / UNINSTALL")
        r2 = self._row(inst)
        self.u_install_cmd   = self._field(r2, "Install command *",
                                            "setup.exe /silent /norestart", width=290)
        self.u_uninstall_cmd = self._field(r2, "Uninstall command *",
                                            'msiexec /x "{code}" /quiet',  width=290)

        r3 = self._row(inst)
        self.u_runas    = self._combo(r3, "Run as",
                                       ["system", "user"], "system", width=120)
        self.u_restart  = self._combo(r3, "Restart behavior",
                                       ["basedOnReturnCode", "allow", "suppress", "force"],
                                       "basedOnReturnCode", width=200)
        self.u_minos    = self._combo(r3, "Min Windows",
                                       ["1903", "2004", "21H1", "21H2", "22H2", "23H2", "24H2"],
                                       "21H2", width=110)
        self.u_arch     = self._combo(r3, "Architecture",
                                       ["x64", "x86", "arm", "arm64", "neutral"],
                                       "x64", width=110)

        # Detection rule
        detect = self._section(scroll, "DETECTION RULE")
        self.detect_type = ctk.CTkSegmentedButton(
            detect, values=["File / Folder", "Registry", "MSI Product Code"],
            command=self._switch_detect,
        )
        self.detect_type.set("File / Folder")
        self.detect_type.pack(anchor='w', pady=(0, 10))

        self._detect_frames: dict[str, ctk.CTkFrame] = {
            "File / Folder":     self._detect_file_frame(detect),
            "Registry":          self._detect_reg_frame(detect),
            "MSI Product Code":  self._detect_msi_frame(detect),
        }
        self._switch_detect("File / Folder")

        # Auth
        auth = self._section(scroll, "AUTHENTICATION")
        self.auth_status_label = ctk.CTkLabel(
            auth, text="Not authenticated",
            font=ctk.CTkFont(size=11), text_color=("gray50", "gray60"),
        )
        self.auth_status_label.pack(anchor='w', padx=4, pady=(0, 6))

        auth_row = self._row(auth)
        self.auth_code_label = ctk.CTkLabel(auth_row, text="",
                                             font=ctk.CTkFont(size=13, weight="bold"),
                                             text_color="#3b82f6")
        self.auth_code_label.pack(side='left', padx=(0, 14))
        self.auth_btn = ctk.CTkButton(auth_row, text="🔑  Authenticate",
                                       width=160, command=self._do_auth)
        self.auth_btn.pack(side='left')

        # Action bar
        bar = ctk.CTkFrame(tab, height=58, corner_radius=0, fg_color=("gray83", "gray15"))
        bar.pack(fill='x', side='bottom')

        self.u_status = ctk.CTkLabel(bar, text="", font=ctk.CTkFont(size=11),
                                      text_color=("gray45", "gray55"))
        self.u_status.pack(side='left', padx=14)

        self.u_progress = ctk.CTkProgressBar(bar, width=280)
        self.u_progress.set(0)

        self.u_btn = ctk.CTkButton(
            bar, text="☁️  Upload to Intune", width=190, height=38,
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._do_upload,
        )
        self.u_btn.pack(side='right', padx=14, pady=10)

    # Detection sub-frames ---------------------------------------------------

    def _detect_file_frame(self, parent) -> ctk.CTkFrame:
        f = ctk.CTkFrame(parent, fg_color="transparent")
        r = self._row(f)
        self.det_file_path = self._field(r, "Folder path",
                                          r"C:\Program Files\App", width=290)
        self.det_file_name = self._field(r, "File or folder name", "app.exe", width=190)
        r2 = self._row(f)
        self.det_file_type = self._combo(r2, "Detection type",
                                          ["exists", "doesNotExist"], "exists", width=160)
        return f

    def _detect_reg_frame(self, parent) -> ctk.CTkFrame:
        f = ctk.CTkFrame(parent, fg_color="transparent")
        r = self._row(f)
        self.det_reg_key   = self._field(r, "Registry key path",
                                          r"HKEY_LOCAL_MACHINE\SOFTWARE\...", width=360)
        self.det_reg_value = self._field(r, "Value name (optional)", "", width=160)
        r2 = self._row(f)
        self.det_reg_type  = self._combo(r2, "Detection type",
                                          ["exists", "doesNotExist", "string", "integer", "version"],
                                          "exists", width=160)
        return f

    def _detect_msi_frame(self, parent) -> ctk.CTkFrame:
        f = ctk.CTkFrame(parent, fg_color="transparent")
        r = self._row(f)
        self.det_msi_code = self._field(r, "MSI Product Code",
                                         "{xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx}", width=320)
        self.det_msi_ver  = self._field(r, "Version (optional)", "1.0.0", width=120)
        return f

    def _switch_detect(self, value: str):
        for f in self._detect_frames.values():
            f.pack_forget()
        self._detect_frames[value].pack(fill='x')

    def _get_detection_rule(self) -> dict:
        t = self.detect_type.get()
        if t == "File / Folder":
            return {
                "@odata.type":        "#microsoft.graph.win32LobAppFileSystemDetection",
                "path":               self.det_file_path.get(),
                "fileOrFolderName":   self.det_file_name.get(),
                "check32BitOn64System": False,
                "detectionType":      self.det_file_type.get(),
            }
        if t == "Registry":
            return {
                "@odata.type":          "#microsoft.graph.win32LobAppRegistryDetection",
                "keyPath":              self.det_reg_key.get(),
                "valueName":            self.det_reg_value.get(),
                "check32BitOn64System": False,
                "detectionType":        self.det_reg_type.get(),
            }
        # MSI
        rule: dict = {
            "@odata.type": "#microsoft.graph.win32LobAppProductCodeDetection",
            "productCode": self.det_msi_code.get(),
        }
        if self.det_msi_ver.get():
            rule["productVersion"]         = self.det_msi_ver.get()
            rule["productVersionOperator"] = "equal"
        return rule

    # Auth -------------------------------------------------------------------

    def _do_auth(self):
        cfg = self.config_data
        if not cfg.get('tenant_id') or not cfg.get('client_id'):
            messagebox.showerror("Not configured",
                                  "Enter Tenant ID and Client ID in Settings first.")
            self.tabs.set("⚙️  Settings")
            return

        self.graph = GraphClient(cfg['tenant_id'], cfg['client_id'])
        flow = self.graph.start_device_flow()

        code = flow.get('user_code', '')
        url  = flow.get('verification_uri', 'https://microsoft.com/devicelogin')

        self.auth_code_label.configure(text=f"  Code: {code}  ")
        self.auth_btn.configure(state='disabled', text="Waiting…")
        self.auth_status_label.configure(
            text=f"Go to {url}  →  enter code: {code}",
            text_color=("gray45", "gray55"),
        )
        webbrowser.open(url)

        def poll():
            ok = self.graph.complete_device_flow()
            if ok:
                self.after(0, lambda: self.auth_status_label.configure(
                    text="✓  Authenticated", text_color="#22c55e"))
                self.after(0, lambda: self.auth_btn.configure(
                    state='normal', text="🔑  Re-authenticate"))
                self.after(0, lambda: self.auth_code_label.configure(text=""))
            else:
                self.after(0, lambda: self.auth_status_label.configure(
                    text="✗  Authentication failed", text_color="#ef4444"))
                self.after(0, lambda: self.auth_btn.configure(
                    state='normal', text="🔑  Authenticate"))

        threading.Thread(target=poll, daemon=True).start()

    # Upload -----------------------------------------------------------------

    def _do_upload(self):
        if not self.graph or not self.graph.token:
            messagebox.showerror("Not authenticated", "Authenticate first.")
            return

        required = {
            '.intunewin file':   self.u_file.get(),
            'Display Name':      self.u_displayname.get(),
            'Publisher':         self.u_publisher.get(),
            'Install command':   self.u_install_cmd.get(),
            'Uninstall command': self.u_uninstall_cmd.get(),
        }
        missing = [k for k, v in required.items() if not v.strip()]
        if missing:
            messagebox.showerror("Missing fields", "Required: " + ", ".join(missing))
            return

        app_info = {
            'display_name':     self.u_displayname.get(),
            'description':      self.u_description.get("1.0", "end").strip(),
            'publisher':        self.u_publisher.get(),
            'version':          self.u_version.get(),
            'install_cmd':      self.u_install_cmd.get(),
            'uninstall_cmd':    self.u_uninstall_cmd.get(),
            'run_as':           self.u_runas.get(),
            'restart_behavior': self.u_restart.get(),
            'architecture':     self.u_arch.get(),
            'min_os':           self.u_minos.get(),
            'detection_rule':   self._get_detection_rule(),
        }
        intunewin = self.u_file.get()

        self.u_btn.configure(state='disabled')
        self.u_progress.set(0)
        self.u_progress.pack(side='left', padx=8)
        self.u_status.configure(text="Creating app in Intune…")

        def run():
            try:
                app_id = self.graph.create_win32_app(app_info)
                self.after(0, lambda: self.u_status.configure(text="Uploading content…"))

                def progress(pct: float):
                    self.after(0, lambda p=pct: self.u_progress.set(p))
                    self.after(0, lambda p=pct: self.u_status.configure(
                        text=f"Uploading…  {int(p * 100)} %"
                    ))

                self.graph.upload_content(app_id, intunewin, progress)
                self.after(0, self._upload_done)
            except Exception as e:
                self.after(0, lambda err=e: self._upload_error(str(err)))

        threading.Thread(target=run, daemon=True).start()

    def _upload_done(self):
        self.u_btn.configure(state='normal')
        self.u_progress.set(1.0)
        self.u_status.configure(text="✓  Uploaded successfully", text_color="#22c55e")
        messagebox.showinfo("Success", "App uploaded to Intune successfully!")

    def _upload_error(self, msg: str):
        self.u_btn.configure(state='normal')
        self.u_progress.pack_forget()
        self.u_status.configure(text="✗  Upload failed", text_color="#ef4444")
        messagebox.showerror("Upload failed", msg)

    # -----------------------------------------------------------------------
    # Settings tab
    # -----------------------------------------------------------------------

    def _build_settings_tab(self):
        tab = self.tabs.tab("⚙️  Settings")
        scroll = ctk.CTkScrollableFrame(tab, fg_color="transparent")
        scroll.pack(fill='both', expand=True)

        # Azure app registration
        az = self._section(scroll, "AZURE APP REGISTRATION")
        ctk.CTkLabel(
            az,
            text=(
                "Create an App Registration in Azure Portal:\n"
                "  1.  Azure Portal  →  App registrations  →  New registration\n"
                "  2.  API permissions  →  Add  →  DeviceManagementApps.ReadWrite.All (Delegated)\n"
                "  3.  Authentication  →  Enable 'Allow public client flows'"
            ),
            font=ctk.CTkFont(size=11),
            text_color=("gray45", "gray60"),
            justify='left',
        ).pack(anchor='w', padx=4, pady=(0, 10))

        r1 = self._row(az)
        self.s_tenant = self._field(r1, "Tenant ID",
                                     "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx", width=380)
        r2 = self._row(az)
        self.s_client = self._field(r2, "Client ID (App Registration)",
                                     "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx", width=380)

        # Tool path
        tool = self._section(scroll, "INTUNEWINAPPUTIL.EXE")
        ctk.CTkLabel(
            tool,
            text="Download from: github.com/microsoft/Microsoft-Win32-Content-Prep-Tool",
            font=ctk.CTkFont(size=11),
            text_color=("gray45", "gray60"),
        ).pack(anchor='w', padx=4, pady=(0, 6))
        self.s_tool = self._browse_field(tool, "IntuneWinAppUtil.exe path", mode='exe')

        # Load saved values
        self.s_tenant.insert(0, self.config_data.get('tenant_id', ''))
        self.s_client.insert(0, self.config_data.get('client_id', ''))
        self.s_tool.insert(0,   self.config_data.get('tool_path', ''))

        ctk.CTkButton(
            scroll, text="💾  Save Settings", width=160,
            command=self._save_settings,
        ).pack(anchor='w', padx=12, pady=16)

    def _save_settings(self):
        self.config_data.update({
            'tenant_id': self.s_tenant.get().strip(),
            'client_id': self.s_client.get().strip(),
            'tool_path': self.s_tool.get().strip(),
        })
        save_config(self.config_data)
        messagebox.showinfo("Saved", "Settings saved.")


# ---------------------------------------------------------------------------

if __name__ == '__main__':
    app = App()
    app.mainloop()
