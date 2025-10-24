Name:           rocky-nvidia-installer
Version:        1.0
Release:        1%{?dist}
Summary:        Bulletproof NVIDIA installer/manager for Rocky Linux 10

License:        MIT  # Adjust if your script has a different license
Source0:        nvidia_installer.py
Requires:       python3, tkinter, openssl, dnf-plugins-core, mokutil, dkms  # Key dependencies for the script

%description
A GUI/CLI tool for installing and managing NVIDIA drivers on Rocky Linux 10, with Secure Boot and MOK support.

%prep
%setup -q -c -T
cp %{SOURCE0} .

%build
# No build step needed for a script

%install
mkdir -p %{buildroot}/usr/bin
install -m 755 nvidia_installer.py %{buildroot}/usr/bin/rocky-nvidia-installer

%files
/usr/bin/rocky-nvidia-installer

%changelog
* Thu Oct 24 2025 Your Name <your.email@example.com> - 1.0-1
- Initial package