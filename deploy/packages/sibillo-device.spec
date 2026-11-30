# The RPM package of the device service, from a binary built already (DEV-012, ADR-0148).
Name:           sibillo-device
Version:        %{device_version}
Release:        1
Summary:        Sibillo device service
License:        AGPL-3.0-or-later
URL:            https://sibillo.org/
AutoReqProv:    no

%global debug_package %{nil}
%global __strip /bin/true
%global __brp_strip %{nil}
%global _build_id_links none

%description
Connects this machine to a Sibillo instance, so that its user's assistant can
run commands and read and change files on it, each call approved by the user
first. Pair it with: sudo sibillo-device pair <instance URL>

%install
install -D -m 0755 %{device_binary} %{buildroot}/usr/bin/sibillo-device
install -D -m 0644 %{device_unit} %{buildroot}/usr/lib/systemd/system/sibillo-device.service
install -D -m 0644 %{device_users} %{buildroot}/usr/lib/sysusers.d/sibillo-device.conf
install -D -m 0644 %{device_tmpfiles} %{buildroot}/usr/lib/tmpfiles.d/sibillo-device.conf

%files
/usr/bin/sibillo-device
/usr/lib/systemd/system/sibillo-device.service
/usr/lib/sysusers.d/sibillo-device.conf
/usr/lib/tmpfiles.d/sibillo-device.conf

%post
if ! getent passwd sibillo-device > /dev/null; then
  if command -v systemd-sysusers > /dev/null 2>&1; then
    systemd-sysusers sibillo-device.conf
  else
    useradd --system --home-dir /var/lib/sibillo-device --no-create-home --shell /usr/sbin/nologin \
      --comment "Sibillo device service" sibillo-device
  fi
fi
# The group that may emit device events, and their spool (DEV-010).
/usr/bin/sibillo-device setup-events
if [ -d /run/systemd/system ]; then
  systemctl daemon-reload || true
  systemctl try-restart sibillo-device.service || true
fi
exit 0

%preun
if [ "$1" = 0 ] && [ -d /run/systemd/system ]; then
  systemctl disable --now sibillo-device.service || true
fi
exit 0

%postun
if [ -d /run/systemd/system ]; then
  systemctl daemon-reload || true
fi
exit 0
