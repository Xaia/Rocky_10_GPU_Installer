#!/usr/bin/env python3
# rocky10_nvidia_installer.py
# GUI installer/manager for NVIDIA drivers on Rocky Linux 10
# - Wayland/KDE friendly flow
# - Prefers NVIDIA Open Kernel Modules for newer GPUs (e.g., RTX 5090/GB202)
# - Includes Secure Boot / MOK helpers

import os
import sys
import threading
import queue
import shutil
import subprocess
import tempfile
from getpass import getpass
from typing import Optional
import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog

APP_TITLE = "Rocky 10 NVIDIA Driver Installer (Open Modules First)"
REPO_URL_FMT = "http://developer.download.nvidia.com/compute/cuda/repos/rhel10/{arch}/cuda-rhel10.repo"
NVIDIA_PROP_PKGS = "'cuda-drivers*' 'nvidia-driver*' 'akmod-nvidia*' 'kmod-nvidia*'"
BLACKLIST_FILE = "/etc/modprobe.d/blacklist-nouveau.conf"
KERNEL_ARGS = "rd.driver.blacklist=nouveau nouveau.modeset=0 nvidia_drm.modeset=1"

HAS_DISPLAY = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def show_info(title: str, message: str):
    if HAS_DISPLAY:
        messagebox.showinfo(title, message)
    else:
        print(f"[INFO] {title}: {message}")


def show_warning(title: str, message: str):
    if HAS_DISPLAY:
        messagebox.showwarning(title, message)
    else:
        print(f"[WARN] {title}: {message}")


def show_error(title: str, message: str):
    if HAS_DISPLAY:
        messagebox.showerror(title, message)
    else:
        print(f"[ERROR] {title}: {message}")


def ask_yes_no(title: str, message: str, default: Optional[bool] = None) -> bool:
    if HAS_DISPLAY:
        return messagebox.askyesno(title, message)
    prompt = " [y/n]: " if default is None else (" [Y/n]: " if default else " [y/N]: ")
    while True:
        resp = input(f"{title}: {message}{prompt}").strip().lower()
        if not resp and default is not None:
            return default
        if resp in ("y", "yes"):
            return True
        if resp in ("n", "no"):
            return False
        print("Please respond with 'y' or 'n'.")

# ------------------------------
# Utilities
# ------------------------------

def is_root() -> bool:
    try:
        return os.geteuid() == 0
    except AttributeError:
        return False

def read_os_release():
    data = {}
    try:
        with open("/etc/os-release", "r") as f:
            for line in f:
                line = line.strip()
                if "=" in line:
                    k, v = line.split("=", 1)
                    data[k] = v.strip('"')
    except Exception:
        pass
    return data

def require_rocky10_or_die(gui_log):
    osr = read_os_release()
    if osr.get("ID") != "rocky" or not osr.get("VERSION_ID", "").startswith("10"):
        gui_log("[ERROR] This app is intended for Rocky Linux 10.\n")
        raise SystemExit(1)

def run_shell_stream(cmd, gui_log, env=None):
    """Run a shell command streaming stdout/stderr to gui_log; return exit code."""
    gui_log(f"$ {cmd}\n")
    proc = subprocess.Popen(["bash", "-lc", cmd],
                            stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT,
                            bufsize=1,
                            env=env)
    for line in iter(proc.stdout.readline, b''):
        try:
            gui_log(line.decode(errors="replace"))
        except Exception:
            pass
    proc.stdout.close()
    rc = proc.wait()
    gui_log(f"[exit code: {rc}]\n\n")
    return rc

def run_checked(cmd, gui_log):
    rc = run_shell_stream(cmd, gui_log)
    if rc != 0:
        raise RuntimeError(f"Command failed: {cmd}")
        
def arch_dir_for_nvidia(gui_log) -> str:
    """Return NVIDIA repo subdir for this machine."""
    try:
        m = subprocess.check_output(["bash", "-lc", "uname -m"], text=True).strip()
    except Exception as e:
        gui_log(f"[WARN] uname -m failed: {e}\nAssuming x86_64\n")
        m = "x86_64"
    if m == "x86_64":
        return "x86_64"
    if m in ("aarch64", "arm64"):
        return "sbsa"   # NVIDIA uses 'sbsa' for ARM64
    gui_log(f"[WARN] Unrecognized arch '{m}', using x86_64 repo.\n")
    return "x86_64"


def ensure_root_or_pkexec(gui_log):
    if is_root():
        return True
    if HAS_DISPLAY and shutil.which("pkexec"):
        gui_log("[INFO] Relaunching with pkexec (root required)…\n")
        try:
            os.execvp("pkexec", ["pkexec", sys.executable] + sys.argv)
        except Exception as e:
            show_error("pkexec failed", f"Could not relaunch with pkexec:\n{e}")
            return False
    else:
        msg = (
            "This app needs root privileges.\n\n"
            "Please close and relaunch with:\n\n"
            "  sudo -E python3 rocky10_nvidia_installer.py"
        )
        show_warning("Root required", msg)
        return False

# ------------------------------
# Steps
# ------------------------------

def step_detect(gui_log):
    """Detect whether open modules are required; show recommendation."""
    gui_log("=== Detecting NVIDIA requirements ===\n")
    run_shell_stream("lspci -nnk | grep -A3 -E 'VGA|3D|Display|NVIDIA' || true", gui_log)
    run_shell_stream("rpm -qa | egrep -i 'nvidia-open|cuda-drivers|nvidia-driver|akmod-nvidia|kmod-nvidia' || true", gui_log)
    run_shell_stream("mokutil --sb-state || true", gui_log)

    # Look for the telltale kernel message (current boot)
    requires_open = False
    try:
        out = subprocess.check_output(
            ["bash","-lc","journalctl -k -b | grep -F 'requires use of the NVIDIA open kernel modules' || true"],
            text=True
        )
        requires_open = bool(out.strip())
        if requires_open:
            gui_log("[RECOMMEND] Kernel says this GPU requires the NVIDIA OPEN kernel modules.\n")
    except Exception:
        pass

    # Check nvidia-smi
    smi_ok = (subprocess.call(["bash","-lc","nvidia-smi >/dev/null 2>&1"]) == 0)
    if smi_ok:
        gui_log("[OK] nvidia-smi works; driver bound and responding.\n")
    else:
        gui_log("[WARN] nvidia-smi failed. For very new GPUs, use the OPEN modules.\n")

def step_preinstall(gui_log):
    """Preinstall: repos, headers, blacklist nouveau, dracut."""
    require_rocky10_or_die(gui_log)
    gui_log("=== Preinstall (repo, headers, blacklist nouveau, dracut) ===\n")
    run_checked("dnf -y update", gui_log)
    run_checked("dnf -y install epel-release dnf-plugins-core kernel-devel-matched kernel-headers gcc dkms", gui_log)
    # OLD:
    # arch = arch_uname_i(gui_log)
    # run_shell_stream(f"dnf -y config-manager --add-repo '{REPO_URL_FMT.format(arch=arch)}' || true", gui_log)
    
    # NEW:
    archdir = arch_dir_for_nvidia(gui_log)
    run_shell_stream(
        f"dnf -y config-manager --add-repo '{REPO_URL_FMT.format(arch=archdir)}' || true",
        gui_log
    )
    run_checked("dnf clean expire-cache", gui_log)
    run_checked(f"grubby --args='{KERNEL_ARGS}' --update-kernel=ALL", gui_log)

    # modprobe blacklist file
    content = "blacklist nouveau\noptions nouveau modeset=0\n"
    gui_log(f"Writing {BLACKLIST_FILE}\n")
    try:
        with open(BLACKLIST_FILE, "w") as f:
            f.write(content)
    except Exception:
        run_checked(f"tee {BLACKLIST_FILE} >/dev/null <<'EOF'\n{content}EOF", gui_log)

    run_checked("dracut --force", gui_log)
    gui_log("[OK] Preinstall complete.\n")

def step_install_open(gui_log):
    """Install open modules; remove proprietary; dracut."""
    require_rocky10_or_die(gui_log)
    gui_log("=== Install NVIDIA Open Kernel Modules ===\n")
    run_shell_stream(f"dnf -y remove {NVIDIA_PROP_PKGS} || true", gui_log)
    run_checked("dnf -y install nvidia-open", gui_log)
    run_checked(f"grubby --args='{KERNEL_ARGS}' --update-kernel=ALL", gui_log)
    run_checked("dracut --force", gui_log)
    gui_log("[OK] Open modules installed. Reboot required to load them.\n")

def step_switch_open(gui_log):
    """Switch to open modules (safe to re-run)."""
    require_rocky10_or_die(gui_log)
    gui_log("=== Switch to OPEN kernel modules ===\n")
    step_preinstall(gui_log)  # ensures repo + blacklist + dracut
    run_shell_stream(f"dnf -y remove {NVIDIA_PROP_PKGS} || true", gui_log)
    run_checked("dnf -y install nvidia-open", gui_log)
    run_checked("dracut --force", gui_log)
    gui_log("[OK] Switched to OPEN modules. Reboot recommended.\n")

def step_switch_proprietary(gui_log):
    """Switch to proprietary (not recommended for GPUs that require open modules)."""
    require_rocky10_or_die(gui_log)
    gui_log("=== Switch to PROPRIETARY kernel modules ===\n")
    gui_log("[NOTE] Newer GPUs (e.g., RTX 5090/GB202) may REQUIRE open modules. If you see that message in logs, use OPEN.\n")
    step_preinstall(gui_log)
    run_shell_stream("dnf -y remove 'nvidia-open*' || true", gui_log)
    run_checked("dnf -y install cuda-drivers", gui_log)
    run_checked("dracut --force", gui_log)
    gui_log("[OK] Switched to proprietary stack. If Secure Boot blocks the module, enroll MOK or disable SB.\n")

def step_verify(gui_log):
    """Verify binding + nvidia-smi."""
    gui_log("=== Verify ===\n")
    run_shell_stream('echo "XDG_SESSION_TYPE=$XDG_SESSION_TYPE"', gui_log)
    out = subprocess.getoutput("lspci -nnk | grep -A3 -E 'VGA|3D|Display|NVIDIA' || true")
    gui_log(out + "\n")
    if "Kernel driver in use: nvidia" not in out:
        gui_log("[FAIL] NVIDIA device not bound to 'nvidia' driver.\n")
    run_shell_stream("lsmod | egrep '^nvidia |^nvidia_drm |^nvidia_modeset ' || true", gui_log)
    rc = run_shell_stream("nvidia-smi", gui_log)
    if rc == 0:
        gui_log("[OK] nvidia-smi succeeded.\n")
    else:
        gui_log("[FAIL] nvidia-smi failed.\n")
    run_shell_stream("modinfo nvidia | grep -i '^version:' || true", gui_log)
    gui_log("[DONE] Verification finished.\n")

def step_secureboot_status(gui_log):
    """Show Secure Boot state, DKMS presence, and module signing."""
    gui_log("=== Secure Boot / MOK status ===\n")
    run_shell_stream("mokutil --sb-state || true", gui_log)
    run_shell_stream("ls -l /var/lib/dkms || true", gui_log)
    run_shell_stream("modinfo nvidia | grep -i -E 'signer|sig_key|^version:' || true", gui_log)
    gui_log(
        "\n[INFO] If Secure Boot is ENABLED and the NVIDIA module isn't signed (no 'signer:'), "
        "you'll need to enroll a MOK key (or disable SB).\n"
    )

def step_enroll_mok(gui_log, password):
    """Import DKMS MOK key for Secure Boot."""
    gui_log("=== Enroll DKMS MOK key ===\n")
    if not password:
        gui_log("[CANCELLED] No password provided.\n")
        return

    key_path = "/var/lib/dkms/mok.pub"
    if not os.path.exists(key_path):
        gui_log(f"[WARN] {key_path} not found. If using prebuilt kmods or nvidia-open, you may not need MOK.\n")
        gui_log("      If you're using DKMS-built modules, ensure DKMS created a key at that path.\n")

    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile("w", delete=False) as pw_file:
            tmp_path = pw_file.name
            pw_file.write(password)
            pw_file.write("\n")  # mokutil expects newline-terminated password

        rc = run_shell_stream(f"mokutil --import {key_path} --password {tmp_path}", gui_log)
        if rc == 0:
            gui_log(
                "[NEXT] Reboot, then at the blue MokManager screen:\n"
                "  Enroll MOK → Continue → Yes → type the password you just set → Reboot\n"
            )
        else:
            gui_log("[ERROR] mokutil import failed. Check that Secure Boot is enabled and the key path is correct.\n")
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                gui_log(f"[WARN] Could not remove temporary password file: {tmp_path}\n")

def step_run_all(gui_log):
    """Detect → Preinstall → Install Open (then user reboots and runs Verify)."""
    require_rocky10_or_die(gui_log)
    step_detect(gui_log)
    step_preinstall(gui_log)
    step_install_open(gui_log)
    gui_log("=== NEXT ===\n- Click 'Reboot Now' and after login, click 'Verify'.\n")


def run_cli():
    """Fallback CLI mode when no graphical display is available."""
    def cli_log(msg: str):
        sys.stdout.write(msg)
        sys.stdout.flush()

    cli_log(f"{APP_TITLE} — CLI mode\n")
    cli_log("===============================================\n")

    if not is_root():
        if not ensure_root_or_pkexec(cli_log):
            cli_log("[ERROR] Root privileges required. Exiting.\n")
            return
        if not is_root():
            cli_log("[ERROR] Failed to obtain root privileges. Exiting.\n")
            return

    def run_action(label: str, func, *, needs_password: bool = False):
        cli_log(f"\n--- {label} ---\n")
        try:
            if needs_password:
                pw = getpass("Enter new MOK password (will be required after reboot): ")
                if not pw:
                    cli_log("[CANCELLED] Empty password entered.\n")
                    return
                func(cli_log, password=pw)
            else:
                func(cli_log)
        except SystemExit:
            pass
        except Exception as exc:
            cli_log(f"[ERROR] {exc}\n")

    actions = {
        "1": ("Detect Requirements", step_detect, False),
        "2": ("Preinstall (Repo/Headers/Blacklist)", step_preinstall, False),
        "3": ("Install (Open Modules)", step_install_open, False),
        "4": ("Verify", step_verify, False),
        "5": ("Switch → Open", step_switch_open, False),
        "6": ("Switch → Proprietary", step_switch_proprietary, False),
        "7": ("Run All (Detect → Preinstall → Install Open)", step_run_all, False),
        "8": ("Secure Boot / MOK Status", step_secureboot_status, False),
        "9": ("Enroll MOK Key", step_enroll_mok, True),
    }

    while True:
        cli_log(
            "\nAvailable actions:\n"
            " 1) Detect Requirements\n"
            " 2) Preinstall (Repo/Headers/Blacklist)\n"
            " 3) Install (Open Modules)\n"
            " 4) Verify\n"
            " 5) Switch → Open\n"
            " 6) Switch → Proprietary\n"
            " 7) Run All (Detect → Preinstall → Install Open)\n"
            " 8) Secure Boot / MOK Status\n"
            " 9) Enroll MOK Key\n"
            " r) Reboot Now\n"
            " q) Quit\n"
        )
        choice = input("Select option: ").strip().lower()
        if choice in {"q", "quit", "exit"}:
            cli_log("Goodbye.\n")
            break
        if choice == "r":
            if ask_yes_no("Reboot", "Reboot now to load drivers?", default=False):
                run_shell_stream("systemctl reboot", cli_log)
            continue

        if choice not in actions:
            cli_log("[WARN] Invalid selection.\n")
            continue

        label, func_ref, needs_pw = actions[choice]
        run_action(label, func_ref, needs_password=needs_pw)
# ------------------------------
# GUI
# ------------------------------

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("1100x700")
        self.worker_thread = None1
        self.log_queue = queue.Queue()
        self._make_widgets()
        self._poll_log_queue()

        if not is_root():
            if not ensure_root_or_pkexec(self._log):
                self._log("[ERROR] Not running as root. Most actions will fail.\n")

        osr = read_os_release()
        if osr.get("ID") != "rocky" or not osr.get("VERSION_ID","").startswith("10"):
            messagebox.showwarning("OS check", "This tool is meant for Rocky Linux 10.")

    def _make_widgets(self):
        # Top buttons (row 1)
        row1 = ttk.Frame(self)
        row1.pack(fill="x", padx=10, pady=8)
        self.btn_detect = ttk.Button(row1, text="Detect Requirements", command=lambda: self._run_task(step_detect))
        self.btn_preinstall = ttk.Button(row1, text="Preinstall (Repo/Headers/Blacklist)", command=lambda: self._run_task(step_preinstall))
        self.btn_install_open = ttk.Button(row1, text="Install (Open Modules)", command=lambda: self._run_task(step_install_open))
        self.btn_verify = ttk.Button(row1, text="Verify", command=lambda: self._run_task(step_verify))
        for w in (self.btn_detect, self.btn_preinstall, self.btn_install_open, self.btn_verify):
            w.pack(side="left", padx=5)

        # Top buttons (row 2)
        row2 = ttk.Frame(self)
        row2.pack(fill="x", padx=10, pady=(0,8))
        self.btn_switch_open = ttk.Button(row2, text="Switch → Open", command=lambda: self._run_task(step_switch_open))
        self.btn_switch_prop = ttk.Button(row2, text="Switch → Proprietary", command=lambda: self._run_task(step_switch_proprietary))
        self.btn_run_all = ttk.Button(row2, text="Run All (Detect → Preinstall → Install Open)", command=lambda: self._run_task(step_run_all))
        self.btn_sb_status = ttk.Button(row2, text="Secure Boot / MOK Status", command=lambda: self._run_task(step_secureboot_status))
        self.btn_enroll_mok = ttk.Button(row2, text="Enroll MOK Key", command=lambda: self._run_task(step_enroll_mok))
        for w in (self.btn_switch_open, self.btn_switch_prop, self.btn_run_all, self.btn_sb_status, self.btn_enroll_mok):
            w.pack(side="left", padx=5)

        # Progress + status line
        status = ttk.Frame(self)
        status.pack(fill="x", padx=10, pady=(0,8))
        self.progress = ttk.Progressbar(status, mode="indeterminate")
        self.progress.pack(side="left", fill="x", expand=True)
        self.status_lbl = ttk.Label(status, text="Idle")
        self.status_lbl.pack(side="left", padx=8)

        # Log area
        log_frame = ttk.Frame(self)
        log_frame.pack(fill="both", expand=True, padx=10, pady=8)
        self.text = tk.Text(log_frame, wrap="word")
        self.text.configure(font=("Courier New", 10))
        yscroll = ttk.Scrollbar(log_frame, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=yscroll.set)
        self.text.pack(side="left", fill="both", expand=True)
        yscroll.pack(side="left", fill="y")

        # Bottom controls
        bottom = ttk.Frame(self)
        bottom.pack(fill="x", padx=10, pady=(0,10))
        ttk.Button(bottom, text="Save Log…", command=self.save_log).pack(side="left")
        ttk.Button(bottom, text="Clear Log", command=lambda: self.text.delete("1.0", "end")).pack(side="left", padx=6)
        ttk.Button(bottom, text="Reboot Now", command=self.reboot_now).pack(side="right")

    def _log(self, s: str):
        self.log_queue.put(s)

    def _set_status(self, text: str):
        self.after(0, lambda: self.status_lbl.config(text=text))

    def _stop_progress(self):
        self.after(0, self.progress.stop)

    def _poll_log_queue(self):
        try:
            while True:
                s = self.log_queue.get_nowait()
                self.text.insert("end", s)
                self.text.see("end")
        except queue.Empty:
            pass
        self.after(50, self._poll_log_queue)

    def _prepare_task_kwargs(self, func):
        if func is step_enroll_mok:
            pw = simpledialog.askstring(
                "MOK Enrollment Password",
                "Create a one-time password for MOK enrollment.\n"
                "You'll need to type this at the blue MokManager screen after reboot.",
                parent=self,
                show='*'
            )
            if pw is None:
                self._log("[CANCELLED] No password entered.\n")
                self._set_status("Cancelled")
                return None
            if not pw:
                self._log("[CANCELLED] Empty password entered.\n")
                self._set_status("Cancelled")
                return None
            return {"password": pw}
        return {}

    def _run_task(self, func):
        if self.worker_thread and self.worker_thread.is_alive():
            messagebox.showwarning("Busy", "A task is already running. Please wait until it finishes.")
            return
        kwargs = self._prepare_task_kwargs(func)
        if kwargs is None:
            return
        self._set_status(f"Running: {func.__name__}…")
        self.progress.start(12)

        def runner():
            try:
                func(self._log, **kwargs)
                self._log(f"[DONE] {func.__name__}\n")
                self._set_status("Done")
            except SystemExit:
                # already logged
                self._set_status("Exited")
            except Exception as e:
                self._log(f"[ERROR] {e}\n")
                self._set_status("Error")
            finally:
                self._stop_progress()
                self.worker_thread = None

        self.worker_thread = threading.Thread(target=runner, daemon=True)
        self.worker_thread.start()

    def save_log(self):
        path = filedialog.asksaveasfilename(
            title="Save log",
            defaultextension=".txt",
            initialfile="rocky10_nvidia_installer.log",
            filetypes=[("Text files","*.txt"), ("All files","*.*")]
        )
        if not path:
            return
        try:
            with open(path, "w") as f:
                f.write(self.text.get("1.0","end"))
            messagebox.showinfo("Saved", f"Log saved to:\n{path}")
        except Exception as e:
            messagebox.showerror("Save failed", str(e))

    def reboot_now(self):
        if ask_yes_no("Reboot", "Reboot now to load drivers?"):
            try:
                run_shell_stream("systemctl reboot", self._log)
            except Exception as e:
                messagebox.showerror("Reboot failed", str(e))

# ------------------------------
# Main
# ------------------------------

def main():
    global HAS_DISPLAY
    if HAS_DISPLAY:
        try:
            app = App()
            app.mainloop()
            return
        except tk.TclError as exc:
            print(f"[WARN] GUI initialization failed ({exc}). Falling back to CLI mode.")
            HAS_DISPLAY = False
    run_cli()

if __name__ == "__main__":
    main()
