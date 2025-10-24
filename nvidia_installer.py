#!/usr/bin/env python3
# rocky10_nvidia_installer.py
# Bulletproof NVIDIA installer/manager for Rocky Linux 10 (KDE/Wayland)
# - Forces MOK enrollment first if Secure Boot is ON (interactive, reliable)
# - Uses NVIDIA Open Kernel Modules by default (new GPUs like RTX 5090 require them)
# - Fixes CUDA/NVIDIA repo arch mapping (x86_64→x86_64, aarch64→sbsa)
# - FIX: mokutil expects DER, not PEM — we import MOK_DER now
# - GUI with pkexec; CLI fallback if no display

import os
import sys
import threading
import queue
import shutil
import subprocess
from typing import Optional
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

APP_TITLE = "Rocky 10 NVIDIA Driver Installer (Open Modules First)"
REPO_URL_FMT = "http://developer.download.nvidia.com/compute/cuda/repos/rhel10/{arch}/cuda-rhel10.repo"
NVIDIA_PROP_PKGS = "'cuda-drivers*' 'nvidia-driver*' 'akmod-nvidia*' 'kmod-nvidia*'"
BLACKLIST_FILE = "/etc/modprobe.d/blacklist-nouveau.conf"
KERNEL_ARGS = "rd.driver.blacklist=nouveau nouveau.modeset=0 nvidia_drm.modeset=1"

MOK_PUB = "/var/lib/dkms/mok.pub"   # PEM (for reference)
MOK_KEY = "/var/lib/dkms/mok.key"   # PEM key
MOK_DER = "/var/lib/dkms/mok.der"   # DER (for mokutil)

HAS_DISPLAY = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))

# ------------------------------
# Simple UI helpers
# ------------------------------

def show_info(t, m):
    if HAS_DISPLAY: messagebox.showinfo(t, m)
    else: print(f"[INFO] {t}: {m}")

def show_warn(t, m):
    if HAS_DISPLAY: messagebox.showwarning(t, m)
    else: print(f"[WARN] {t}: {m}")

def show_err(t, m):
    if HAS_DISPLAY: messagebox.showerror(t, m)
    else: print(f"[ERROR] {t}: {m}")

# ------------------------------
# Core helpers
# ------------------------------

def is_root() -> bool:
    try: return os.geteuid() == 0
    except AttributeError: return False

def run_stream(cmd, log, env=None) -> int:
    log(f"$ {cmd}\n")
    proc = subprocess.Popen(["bash","-lc",cmd],
                            stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT,
                            bufsize=1, env=env, text=True)
    for line in proc.stdout:
        try: log(line)
        except Exception: pass
    proc.stdout.close()
    rc = proc.wait()
    log(f"[exit code: {rc}]\n\n")
    return rc

def run_checked(cmd, log):
    rc = run_stream(cmd, log)
    if rc != 0:
        raise RuntimeError(f"Command failed: {cmd}")

def read_os_release():
    d={}
    try:
        with open("/etc/os-release","r") as f:
            for ln in f:
                ln=ln.strip()
                if "=" in ln:
                    k,v=ln.split("=",1)
                    d[k]=v.strip('"')
    except Exception: pass
    return d

def require_rocky10_or_die(log):
    osr = read_os_release()
    if osr.get("ID")!="rocky" or not osr.get("VERSION_ID","").startswith("10"):
        log("[ERROR] This app is intended for Rocky Linux 10.\n")
        raise SystemExit(1)

def ensure_root_or_pkexec(log) -> bool:
    if is_root(): return True
    if HAS_DISPLAY and shutil.which("pkexec"):
        log("[INFO] Relaunching with pkexec (root required)…\n")
        try:
            os.execvp("pkexec", ["pkexec", sys.executable] + sys.argv)
        except Exception as e:
            show_err("pkexec failed", f"Could not relaunch with pkexec:\n{e}")
            return False
    else:
        show_warn("Root required", "Re-run with:\n  sudo -E python3 rocky10_nvidia_installer.py")
        return False

def arch_dir_for_nvidia(log) -> str:
    try:
        m = subprocess.check_output(["bash","-lc","uname -m"], text=True).strip()
    except Exception as e:
        log(f"[WARN] uname -m failed: {e}\nAssuming x86_64\n")
        m="x86_64"
    if m=="x86_64": return "x86_64"
    if m in ("aarch64","arm64"): return "sbsa"
    log(f"[WARN] Unrecognized arch '{m}', using x86_64 repo.\n")
    return "x86_64"

def sb_enabled(log) -> bool:
    try:
        out = subprocess.check_output(["bash","-lc","mokutil --sb-state || true"], text=True)
        return "SecureBoot enabled" in out
    except Exception:
        return False

def ensure_mok_files(log):
    """Ensure we have a DKMS MOK (PEM + KEY) and a DER copy for mokutil."""
    os.makedirs("/var/lib/dkms", exist_ok=True)
    if not os.path.exists(MOK_PUB) or not os.path.exists(MOK_KEY):
        log("No DKMS MOK found. Generating a new MOK (self-signed)…\n")
        # Generate a 2048-bit RSA key + self-signed cert (5 years)
        run_checked(
            f"openssl req -new -x509 -newkey rsa:2048 -keyout {MOK_KEY} -out {MOK_PUB} "
            f"-nodes -days 1825 -subj \"/CN=DKMS module signing key\"",
            log
        )
    # Always maintain a DER copy for mokutil
    run_checked(f"openssl x509 -in {MOK_PUB} -inform PEM -out {MOK_DER} -outform DER", log)

def mok_enrolled(log) -> bool:
    """Return True if our DKMS MOK is enrolled (trusted by shim/kernel)."""
    rc = run_stream(f"mokutil --test-key {MOK_DER}", log)
    return rc == 0

def force_mok_first_if_needed(log) -> bool:
    """If Secure Boot enabled and MOK not enrolled → import DER interactively and stop."""
    if not sb_enabled(log):
        log("[SB] Secure Boot is disabled. Skipping MOK enforcement.\n")
        return True
    log("[SB] Secure Boot is ENABLED. Enforcing MOK enrollment FIRST.\n")
    ensure_mok_files(log)
    if mok_enrolled(log):
        log("[SB] DKMS MOK is already enrolled. OK to proceed.\n")
        return True

    log(
        "[ACTION REQUIRED] Your DKMS MOK is NOT enrolled.\n"
        "We will now start interactive enrollment (DER). You will choose a one-time password.\n"
        "At next reboot, a BLUE MokManager screen will appear → Enroll MOK → Continue → Yes → enter that password → Reboot.\n\n"
    )
    rc = run_stream(f"mokutil --import {MOK_DER}", log)
    if rc != 0:
        show_err("MOK import failed", "Could not start MOK import. Check mokutil output in the log.")
        return False

    show_info(
        "Reboot required",
        "MOK import request created.\n\n"
        "→ Reboot now\n"
        "→ At the blue MokManager screen: Enroll MOK → Continue → Yes → type the password you set → Reboot\n\n"
        "After the second reboot, re-run this installer and continue."
    )
    return False  # Block further steps until after enrollment/reboot

# ------------------------------
# Install/switch/verify steps
# ------------------------------

def step_detect(log):
    log("=== Detecting GPU & current state ===\n")
    run_stream("lspci -nnk | grep -A3 -E 'VGA|3D|Display|NVIDIA' || true", log)
    run_stream("rpm -qa | egrep -i 'nvidia-open|cuda-drivers|nvidia-driver|akmod-nvidia|kmod-nvidia' || true", log)
    run_stream("mokutil --sb-state || true", log)
    out = subprocess.getoutput("journalctl -k -b | grep -F 'requires use of the NVIDIA open kernel modules' || true")
    if out.strip():
        log("[RECOMMEND] Kernel reports this GPU REQUIRES the NVIDIA OPEN kernel modules.\n")
    if subprocess.call(["bash","-lc","nvidia-smi >/dev/null 2>&1"]) == 0:
        log("[OK] nvidia-smi works; driver is bound and responding.\n")
    else:
        log("[WARN] nvidia-smi failed (driver not loaded yet). That’s expected before install.\n")

def step_preinstall(log):
    require_rocky10_or_die(log)
    log("=== Preinstall (repos, headers, blacklist nouveau, dracut) ===\n")

    log("[SAFE] Running system update with critical library protection...\n")
    run_checked(
        "dnf -y update "
        "--exclude='openssl-libs*' --exclude='glibc*' --exclude='systemd*' "
        "|| dnf -y upgrade --best --allowerasing --skip-broken",
        log
    )

    run_checked(
        "dnf -y install epel-release dnf-plugins-core kernel-devel-matched "
        "kernel-headers gcc dkms openssl grubby dracut mokutil --nobest --skip-broken",
        log
    )

    archdir = arch_dir_for_nvidia(log)
    run_stream("rm -f /etc/yum.repos.d/cuda-rhel10.repo", log)
    run_checked(f"dnf -y config-manager --add-repo '{REPO_URL_FMT.format(arch=archdir)}'", log)
    run_checked("dnf clean all", log)
    run_checked("dnf makecache", log)

    content = "blacklist nouveau\noptions nouveau modeset=0\n"
    log(f"Writing {BLACKLIST_FILE}\n")
    try:
        with open(BLACKLIST_FILE, "w") as f: f.write(content)
    except Exception:
        run_checked(f"tee {BLACKLIST_FILE} >/dev/null <<'EOF'\n{content}EOF", log)

    run_checked(f"grubby --args='{KERNEL_ARGS}' --update-kernel=ALL", log)
    run_checked("dracut --force", log)
    log("[OK] Preinstall complete.\n")

def step_install_open(log):
    require_rocky10_or_die(log)
    log("=== Install NVIDIA Open Kernel Modules ===\n")
    run_stream(f"dnf -y remove {NVIDIA_PROP_PKGS} || true", log)
    run_checked("dnf -y install nvidia-open", log)
    run_checked(f"grubby --args='{KERNEL_ARGS}' --update-kernel=ALL", log)
    run_checked("dracut --force", log)
    log("[OK] Open modules installed. Reboot required to load them.\n")

def step_switch_open(log):
    require_rocky10_or_die(log)
    log("=== Switch to OPEN kernel modules ===\n")
    step_preinstall(log)
    run_stream(f"dnf -y remove {NVIDIA_PROP_PKGS} || true", log)
    run_checked("dnf -y install nvidia-open", log)
    run_checked("dracut --force", log)
    log("[OK] Switched to OPEN modules. Reboot recommended.\n")

def step_switch_proprietary(log):
    require_rocky10_or_die(log)
    log("=== Switch to PROPRIETARY kernel modules ===\n")
    log("[NOTE] New GPUs (e.g., RTX 5090/GB202) may REQUIRE open modules. If you see that message in logs, use OPEN.\n")
    step_preinstall(log)
    run_stream("dnf -y remove 'nvidia-open*' || true", log)
    run_checked("dnf -y install cuda-drivers", log)
    run_checked("dracut --force", log)
    log("[OK] Switched to proprietary stack. If Secure Boot blocks the module, enroll MOK or disable SB.\n")

def step_verify(log):
    log("=== Verify ===\n")
    run_stream('echo "XDG_SESSION_TYPE=$XDG_SESSION_TYPE"', log)
    out = subprocess.getoutput("lspci -nnk | grep -A3 -E 'VGA|3D|Display|NVIDIA' || true")
    log(out + "\n")
    if "Kernel driver in use: nvidia" not in out:
        log("[FAIL] NVIDIA device not bound to 'nvidia' driver yet.\n")
    run_stream("lsmod | egrep '^nvidia |^nvidia_drm |^nvidia_modeset ' || true", log)
    rc = run_stream("nvidia-smi", log)
    if rc == 0: log("[OK] nvidia-smi succeeded.\n")
    else: log("[FAIL] nvidia-smi failed.\n")
    run_stream("modinfo nvidia | grep -i -E '^version:|signer|sig_key' || true", log)
    log("[DONE] Verification finished.\n")

def step_clean_old(log):
    """Remove old/conflicting NVIDIA stacks and leftover bits, then rebuild initramfs."""
    require_rocky10_or_die(log)
    log("=== Clean old NVIDIA stacks ===\n")
    run_stream("systemctl stop nvidia-persistenced 2>/dev/null || true", log)
    # Remove both proprietary and open stacks if present
    run_stream("dnf -y remove 'cuda-drivers*' 'nvidia-driver*' 'akmod-nvidia*' 'kmod-nvidia*' 'nvidia-open*' || true", log)
    # Remove stray kernel module dirs
    run_stream("find /usr/lib/modules -type d -name 'nvidia*' -prune -exec rm -rf {} + 2>/dev/null || true", log)
    # Optional: drop old repo (will be re-added by Preinstall)
    run_stream("rm -f /etc/yum.repos.d/cuda-rhel10.repo || true", log)
    run_stream("dracut --force", log)
    log("[OK] Cleanup complete. A reboot is recommended before reinstalling.\n")

def step_diag_bundle(log):
    """Collect GPU/driver/system diagnostics into a tarball in $HOME."""
    require_rocky10_or_die(log)
    log("=== Generate diagnostic bundle ===\n")
    out_dir = os.path.expanduser("~/nvidia_diag")
    try:
        os.makedirs(out_dir, exist_ok=True)
    except Exception:
        out_dir = "/tmp/nvidia_diag"; os.makedirs(out_dir, exist_ok=True)
    cmds = [
        ("os-release", "cat /etc/os-release"),
        ("uname", "uname -a"),
        ("sb-state", "mokutil --sb-state || true"),
        ("mok-test", f"mokutil --test-key {MOK_DER} || true"),
        ("lspci", "lspci -nnk | grep -A3 -E 'VGA|3D|Display|NVIDIA' || true"),
        ("lsmod", "lsmod | egrep '^nvidia|^nvidia_drm|^nvidia_modeset' || true"),
        ("rpm-nvidia", "rpm -qa | egrep -i 'nvidia-open|cuda-drivers|nvidia-driver|akmod-nvidia|kmod-nvidia' || true"),
        ("repos", "dnf repolist"),
        ("glxinfo", "glxinfo -B 2>&1 || true"),
        ("vulkaninfo", "vulkaninfo 2>&1 | head -n 200 || true"),
        ("nvidia-smi", "nvidia-smi 2>&1 || true"),
        ("dmesg-nvidia", "dmesg | egrep -i 'nvidia|nouveau' | tail -n 500 || true"),
        ("journal-nvidia", "journalctl -k -b | egrep -i 'nvidia|nouveau' | tail -n 800 || true"),
    ]
    for name, cmd in cmds:
        run_stream(f"{cmd} > '{out_dir}/{name}.txt'", log)
    # include config snippets if present
    run_stream(f"[ -f {BLACKLIST_FILE} ] && cp -a {BLACKLIST_FILE} '{out_dir}/' || true", log)
    run_stream("cp -a /etc/yum.repos.d/cuda-rhel10.repo '{out_dir}/' 2>/dev/null || true", log)
    tar_path = os.path.expanduser("~/nvidia_support_$(date +%F_%H%M%S).tar.gz")
    run_stream(f"tar -C '{out_dir}' -czf {tar_path} .", log)
    log(f"[OK] Diagnostic archive created: {tar_path}\n")

# ------------------------------
# Safe flow (SB gate → Detect → Preinstall → Install Open)
# ------------------------------

def verify_critical_libs(log) -> bool:
    critical = [
        "/usr/lib64/libcrypto.so.3",
        "/usr/lib64/libssl.so.3",
        "/usr/lib64/libc.so.6"
    ]
    missing = [lib for lib in critical if not os.path.exists(lib)]
    if missing:
        log(f"[CRITICAL] Missing system libraries: {missing}\n")
        log("Run: dnf reinstall openssl-libs glibc\n")
        return False
    return True

def step_secureboot_gate_then_install(log):
    require_rocky10_or_die(log)

    if not verify_critical_libs(log):
        show_err("System Integrity", "Critical libraries missing. Repair system first.")
        return

    if not ensure_root_or_pkexec(log):
        return

    # Gate on Secure Boot + MOK first (using DER)
    if not force_mok_first_if_needed(log):
        log("[STOP] Finish MOK enrollment, then re-run this installer.\n")
        return

    # Continue normally
    step_detect(log)
    step_preinstall(log)
    step_install_open(log)
    show_info(
        "Reboot required",
        "Drivers installed.\n\nReboot now to load the NVIDIA modules, then click '3) Verify'."
    )

# ------------------------------
# CLI fallback
# ------------------------------

def run_cli():
    def clog(s): sys.stdout.write(s); sys.stdout.flush()

    clog(f"{APP_TITLE} — CLI mode\n")
    clog("===============================================\n")

    if not is_root():
        if not ensure_root_or_pkexec(clog): return
        if not is_root():
            clog("[ERROR] Failed to obtain root privileges. Exiting.\n")
            return

    while True:
        clog(
            "\nChoose an action (recommended order):\n"
            " 1) Enroll MOK Now (if Secure Boot is enabled)\n"
            " 2) Safe Install (SB gate → Detect → Preinstall → Install Open)\n"
            " 3) Verify\n"
            " 4) Switch → Open\n"
            " 5) Switch → Proprietary\n"
            " 6) Detect Only\n"
            " 7) Preinstall Only\n"
            " 8) Clean old NVIDIA stacks\n"
            " 9) Generate diagnostic bundle\n"
            " r) Reboot Now\n"
            " q) Quit\n"
        )
        c = input("Select: ").strip().lower()
        try:
            if c in ("q","quit","exit"): break
            if c == "r":
                run_stream("systemctl reboot", clog); continue
            if c == "1":
                def _enroll(log):
                    if not sb_enabled(log):
                        show_info("Secure Boot", "Secure Boot is disabled; MOK is not required.")
                        return
                    ensure_mok_files(log)
                    if mok_enrolled(log):
                        show_info("MOK", "Your DKMS MOK is already enrolled. You can continue.")
                        return
                    log("Starting interactive MOK import (DER)… You will be asked to create a one-time password.\n")
                    run_stream(f"mokutil --import {MOK_DER}", log)
                    show_info(
                        "Reboot to enroll",
                        "MOK import request created.\n\n"
                        "→ Reboot now\n"
                        "→ At the blue MokManager screen: Enroll MOK → Continue → Yes → type the password → Reboot\n"
                    )
                _enroll(clog)
            elif c == "2": step_secureboot_gate_then_install(clog)
            elif c == "3": step_verify(clog)
            elif c == "4": step_switch_open(clog)
            elif c == "5": step_switch_proprietary(clog)
            elif c == "6": step_detect(clog)
            elif c == "7": step_preinstall(clog)
            elif c == "8": step_clean_old(clog)
            elif c == "9": step_diag_bundle(clog)
            else: clog("Invalid selection.\n")
        except SystemExit:
            pass
        except Exception as e:
            clog(f"[ERROR] {e}\n")

# ------------------------------
# GUI (KDE/Wayland friendly)
# ------------------------------

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("1100x720")
        self.worker = None
        self.log_q = queue.Queue()
        self._make_widgets()
        self._poll_log()

        if not is_root():
            if not ensure_root_or_pkexec(self._log):
                self._log("[ERROR] Not running as root. Most actions will fail.\n")

        osr = read_os_release()
        if osr.get("ID")!="rocky" or not osr.get("VERSION_ID","").startswith("10"):
            messagebox.showwarning("OS check", "This tool is meant for Rocky Linux 10.")

        # If Secure Boot is ON and MOK not enrolled, pin a big banner
        if sb_enabled(self._log):
            try:
                ensure_mok_files(self._log)
                enrolled = mok_enrolled(self._log)
            except Exception:
                enrolled = False
            if not enrolled:
                show_warn(
                    "MOK enrollment required",
                    "Secure Boot is enabled and the DKMS MOK is not enrolled.\n\n"
                    "Click \"1) Enroll MOK Now\" below to start enrollment.\n"
                    "You will set a one-time password, reboot, complete the blue screen, and reboot again.\n"
                )

    def _make_widgets(self):
        # Top instructional label
        hdr = ttk.Label(self, text="Recommended order: 1) Enroll MOK (if SB) → reboot → 2) Safe Install → reboot → 3) Verify", anchor="w")
        hdr.pack(fill="x", padx=10, pady=(10,4))

        # Row 0 — Numbered primary flow buttons
        r0 = ttk.Frame(self); r0.pack(fill="x", padx=10, pady=6)
        ttk.Button(r0, text="1) Enroll MOK Now (if SB enabled)",
                   command=lambda: self._run(self._enroll_mok_now)).pack(side="left", padx=5)
        ttk.Button(r0, text="2) Safe Install (SB gate → Detect → Preinstall → Install Open)",
                   command=lambda: self._run(step_secureboot_gate_then_install)).pack(side="left", padx=5)
        ttk.Button(r0, text="3) Verify", command=lambda: self._run(step_verify)).pack(side="left", padx=5)

        # Row 1 — secondary actions in sensible order
        r1 = ttk.Frame(self); r1.pack(fill="x", padx=10, pady=(0,6))
        btns = [
            ("Switch → Open", step_switch_open),
            ("Switch → Proprietary", step_switch_proprietary),
            ("Detect", step_detect),
            ("Preinstall", step_preinstall),
            ("Clean old NVIDIA stacks", step_clean_old),
            ("Generate diagnostic bundle", step_diag_bundle),
        ]
        for label, fn in btns:
            ttk.Button(r1, text=label, command=lambda f=fn: self._run(f)).pack(side="left", padx=5)

        # Status/progress
        status = ttk.Frame(self); status.pack(fill="x", padx=10, pady=(0,6))
        self.pb = ttk.Progressbar(status, mode="indeterminate"); self.pb.pack(side="left", fill="x", expand=True)
        self.status = ttk.Label(status, text="Idle"); self.status.pack(side="left", padx=8)

        # Log area
        lf = ttk.Frame(self); lf.pack(fill="both", expand=True, padx=10, pady=6)
        self.text = tk.Text(lf, wrap="word"); self.text.configure(font=("Courier New",10))
        ys = ttk.Scrollbar(lf, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=ys.set)
        self.text.pack(side="left", fill="both", expand=True); ys.pack(side="left", fill="y")

        # Bottom controls
        btm = ttk.Frame(self); btm.pack(fill="x", padx=10, pady=(0,10))
        ttk.Button(btm, text="Save Log…", command=self._save_log).pack(side="left")
        ttk.Button(btm, text="Clear Log", command=lambda: self.text.delete("1.0","end")).pack(side="left", padx=6)
        ttk.Button(btm, text="Reboot Now", command=lambda: self._run(lambda l: run_stream('systemctl reboot', l))).pack(side="right")

    def _log(self, s: str): self.log_q.put(s)

    def _poll_log(self):
        try:
            while True:
                s = self.log_q.get_nowait()
                self.text.insert("end", s)
                self.text.see("end")
        except queue.Empty:
            pass
        self.after(50, self._poll_log)

    def _set_status(self, t): self.after(0, lambda: self.status.config(text=t))
    def _stop_pb(self): self.after(0, self.pb.stop)

    def _run(self, fn):
        if self.worker and self.worker.is_alive():
            messagebox.showwarning("Busy", "Please wait for the current task to finish.")
            return
        self._set_status(f"Running: {getattr(fn,'__name__','task')}…")
        self.pb.start(12)
        def runner():
            try:
                fn(self._log)
                self._log(f"[DONE] {getattr(fn,'__name__','task')}\n")
                self._set_status("Done")
            except SystemExit:
                self._set_status("Exited")
            except Exception as e:
                self._log(f"[ERROR] {e}\n")
                self._set_status("Error")
            finally:
                self._stop_pb()
        self.worker = threading.Thread(target=runner, daemon=True); self.worker.start()

    # Guided MOK enrollment (GUI button)
    def _enroll_mok_now(self, log):
        if not sb_enabled(log):
            show_info("Secure Boot", "Secure Boot is disabled; MOK is not required.")
            return
        ensure_mok_files(log)
        if mok_enrolled(log):
            show_info("MOK", "Your DKMS MOK is already enrolled. You can continue.")
            return
        log("Starting interactive MOK import (DER)… You will be asked to create a one-time password.\n")
        rc = run_stream(f"mokutil --import {MOK_DER}", log)
        if rc == 0:
            show_info(
                "Reboot to enroll",
                "MOK import request created.\n\n"
                "→ Reboot now\n"
                "→ At the blue MokManager screen: Enroll MOK → Continue → Yes → type the password → Reboot\n"
            )
        else:
            show_err("MOK import failed", "Check the log for errors. Ensure mokutil is present and Secure Boot is ON.")

    def _save_log(self):
        p = filedialog.asksaveasfilename(
            title="Save log", defaultextension=".txt",
            initialfile="rocky10_nvidia_installer.log",
            filetypes=[("Text files","*.txt"), ("All files","*.*")]
        )
        if not p: return
        try:
            with open(p,"w") as f: f.write(self.text.get("1.0","end"))
            messagebox.showinfo("Saved", f"Log saved to:\n{p}")
        except Exception as e:
            messagebox.showerror("Save failed", str(e))

# ------------------------------
# Main
# ------------------------------

def main():
    global HAS_DISPLAY
    if HAS_DISPLAY:
        try:
            app = App(); app.mainloop(); return
        except tk.TclError as exc:
            print(f"[WARN] GUI init failed ({exc}). Falling back to CLI.")
            HAS_DISPLAY=False
    run_cli()

if __name__ == "__main__":
    main()
