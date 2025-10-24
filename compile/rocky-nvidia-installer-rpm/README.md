# Rocky NVIDIA Installer RPM

This project provides an RPM package for the `nvidia_installer.py` script, which is designed to install and manage NVIDIA drivers on Rocky Linux 10. The script includes functionality for detecting the system, handling Secure Boot, and installing the appropriate drivers.

## Project Structure

```
rocky-nvidia-installer-rpm
├── SPECS
│   └── rocky-nvidia-installer.spec
├── SOURCES
│   └── nvidia_installer.py
├── BUILD
├── RPMS
├── SRPMS
└── README.md
```

## Files

- **SPECS/rocky-nvidia-installer.spec**: Contains the RPM spec file with metadata and build instructions for the `nvidia_installer.py` script.
- **SOURCES/nvidia_installer.py**: The main script for installing and managing NVIDIA drivers.
- **BUILD**: Directory used during the RPM build process.
- **RPMS**: Directory where the generated RPM packages will be stored.
- **SRPMS**: Directory where the source RPM packages will be stored.

## Building the RPM Package

To build the RPM package, follow these steps:

1. Ensure you have the necessary tools installed:
   ```bash
   sudo dnf install rpm-build rpmdevtools
   ```

2. Navigate to the project directory:
   ```bash
   cd rocky-nvidia-installer-rpm
   ```

3. Build the RPM package:
   ```bash
   rpmbuild -ba SPECS/rocky-nvidia-installer.spec
   ```

4. After the build process completes, the RPM package will be located in the `RPMS` directory.

## Installing the RPM Package

To install the generated RPM package, use the following command:

```bash
sudo dnf install RPMS/<your-package-name>.rpm
```

Replace `<your-package-name>` with the actual name of the RPM package generated.

## Usage

After installation, you can run the NVIDIA installer script using:

```bash
sudo nvidia_installer.py
```

Follow the on-screen instructions to manage your NVIDIA drivers.