Name:           mertensia-plasma
Version:        %{workspace_version}
Release:        %{workspace_release}.mertensia1
Summary:        MertensiaOS Plasma theme and background defaults
License:        MIT
BuildArch:      noarch
Provides:       plasma-lookandfeel-fedora = %{workspace_version}-%{workspace_release}
Provides:       system-backgrounds-kde
Requires:       plasma-workspace = %{workspace_version}-%{workspace_release}

%description
Select Breeze and the MertensiaOS wallpaper in place of the distribution
theme required by the packaged Plasma workspace.

%install
mkdir -p %{buildroot}%{_sysconfdir}/xdg
cat > %{buildroot}%{_sysconfdir}/xdg/kdeglobals <<'END'
[KDE]
LookAndFeelPackage=org.kde.breeze.desktop
END

%files
%{_sysconfdir}/xdg/kdeglobals
