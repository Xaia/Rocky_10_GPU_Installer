# Rocky 10 NVIDIA Installer

This project provides a tray-friendly GUI and CLI wrapper for reliably installing and managing the NVIDIA driver stack on Rocky Linux 10. It handles Secure Boot/MOK enrollment, selects the correct CUDA repository for the running architecture, and offers guided workflows for both the open and proprietary NVIDIA kernel modules.

## Prerequisites

- Rocky Linux 10 with GUI session (Wayland/X11)
- `python3`, `python3-pip`, `python3-tkinter`
- `rpm-build` (for RPM packaging)
- `openssl`, `mokutil`, `grubby`, `dnf`, `systemd`

Install the Python/Tk bindings if they are missing:

```bash
sudo dnf install python3 python3-pip python3-tkinter
```

## Run from source

```bash
chmod +x /home/xaia/Downloads/rocky_10_nvidia_installer.py
sudo -E python3  /home/xaia/Downloads/rocky_10_nvidia_installer.py
```

The script will auto-launch the Tk GUI when a display is available and gracefully fall back to an interactive CLI otherwise.

## Build a standalone GUI binary

For a self-contained executable (PyInstaller one-file build) run on Rocky 10:

```bash
./build.sh
```

This script spins up an isolated virtual environment, installs PyInstaller, and produces `dist/rocky10-nvidia-installer` with the console hidden for a clean GUI experience. Use `sudo ./dist/rocky10-nvidia-installer` to launch the bundled app.

### Package as an RPM

```bash
./build.sh
./build_rpm.sh
```

Ensure `python3`, `python3-pip`, `python3-tkinter`, and `rpm-build` are installed (`sudo dnf install python3 python3-pip python3-tkinter rpm-build`).
Install the package: `sudo dnf install ./rpmbuild/RPMS/x86_64/rocky10-nvidia-installer-1.0.0-1.el10.x86_64.rpm`.
Launch from the application menu (desktop entry installed) or run `sudo rocky10-nvidia-installer` from a terminal.

The resulting package is written to `rpmbuild/RPMS/x86_64/rocky10-nvidia-installer-<version>-1.el10.x86_64.rpm`. Install it with `sudo dnf install ./rpmbuild/RPMS/x86_64/rocky10-nvidia-installer-<version>-1.el10.x86_64.rpm`.

The RPM drops a launcher binary in `/usr/bin/rocky10-nvidia-installer` and a desktop entry in `/usr/share/applications/` so that the tool appears in graphical menus.

sudo mkdir -p /root/mok
sudo openssl req -new -x509 -newkey rsa:2048 -keyout /root/mok/MOK.priv -outform DER -out /root/mok/MOK.der -nodes -days 36500 -subj "/CN=Rocky NVIDIA MOK/"

sudo mokutil --import /root/mok/MOK.der
