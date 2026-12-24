%global debug_package %{nil}

Name:           hust-network-auth-linux
Version:        1.0.1
Release:        1%{?dist}
Summary:        HUST campus network 802.1X authentication GUI (GTK4/libadwaita)
License:        MIT
URL:            https://github.com/JingYu520626/hust-network-auth-linux
Source0:        %{name}-%{version}.tar.gz
BuildArch:      noarch

Requires:       python3
Requires:       python3-gobject
Requires:       gtk4
Requires:       libadwaita
Requires:       NetworkManager
Requires:       polkit
Requires:       curl
Requires:       iproute
Requires:       iputils
Requires:       procps-ng
Requires(post):  systemd
Requires(postun): systemd

%description
GTK4 + libadwaita front end for the HUST (Huazhong University of Science and
Technology) campus network Ruijie 802.1X client. It exposes the client's
command-line options, can enable automatic authentication at boot, and can
disable the wired NIC and switch to WLAN in one click. The Ruijie client can
be downloaded automatically from the university's official mirror on first
use. A hust-netctl command line tool is also included.

%prep
%autosetup

%build
make check PYTHON=%{__python3}

%install
make install DESTDIR=%{buildroot} PREFIX=%{_prefix}

%post
if [ ! -e /etc/hust-8021x.conf ]; then
    install -m 0600 -o root -g root /dev/null /etc/hust-8021x.conf
fi
systemctl daemon-reload >/dev/null 2>&1 || :
update-desktop-database -q %{_datadir}/applications 2>/dev/null || :
gtk-update-icon-cache -q -t %{_datadir}/icons/hicolor 2>/dev/null || :

%postun
systemctl daemon-reload >/dev/null 2>&1 || :
update-desktop-database -q %{_datadir}/applications 2>/dev/null || :
gtk-update-icon-cache -q -t %{_datadir}/icons/hicolor 2>/dev/null || :

%files
%license LICENSE
%doc README.md
%{_bindir}/hust-network-auth-linux
%{_bindir}/hust-netctl
%dir %{_prefix}/lib/hust-network-auth-linux
%dir %{_prefix}/lib/hust-network-auth-linux/hust_network_auth_linux
%{_prefix}/lib/hust-network-auth-linux/hust_network_auth_linux/*.py
%{_prefix}/lib/systemd/system/hust-8021x.service
%{_datadir}/applications/io.github.jingyu520626.HustNetworkAuth.desktop
%{_datadir}/icons/hicolor/scalable/apps/io.github.jingyu520626.HustNetworkAuth.svg
%{_datadir}/metainfo/io.github.jingyu520626.HustNetworkAuth.metainfo.xml
%{_datadir}/polkit-1/actions/io.github.jingyu520626.HustNetworkAuth.policy
%{_datadir}/doc/hust-network-auth-linux/hust-8021x.conf.example

%changelog
* Thu Dec 24 2026 JingYu520626 <JingYu520626@users.noreply.github.com> - 1.0.1-1
- Redraw application icon: center the museum emblem in the monitor, add a
  thicker blue ring around the avatar, smooth the monitor stand, and use
  Sarasa UI for the subtitle

* Thu Dec 24 2026 JingYu520626 <JingYu520626@users.noreply.github.com> - 1.0.0-1
- Initial release: GUI, command line tool, boot autostart, WLAN switch,
  automatic Ruijie client download and automatic wired/WLAN NIC detection
