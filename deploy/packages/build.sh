#!/bin/sh
# Packages the device service's binaries in DIR as .deb, .rpm and tarballs, and writes SHA256SUMS
# (DEV-012, ADR-0148, specs/contracts/device-service.md). Runs in the package stage of
# deploy/images/device/Dockerfile, on Debian, with dpkg-deb and rpmbuild.
set -eu
out="$1"
here="$(cd "$(dirname "$0")" && pwd)"
work="$(mktemp -d)"
# The amd64 binary runs here: it gives the version and writes the files it installs itself.
native="$out/sibillo-device-linux-amd64"
version="$("$native" version | sed -n 's/^sibillo-device \([^ ]*\) .*/\1/p')"
test -n "$version"
"$native" unit /usr/bin/sibillo-device > "$work/sibillo-device.service"
"$native" sysusers > "$work/sibillo-device.conf"
"$native" tmpfiles > "$work/sibillo-device.tmpfiles"
epoch=0
export SOURCE_DATE_EPOCH="$epoch"

for arch in amd64 arm64 armv7; do
  case "$arch" in
    amd64) deb=amd64; rpm=x86_64 ;;
    arm64) deb=arm64; rpm=aarch64 ;;
    armv7) deb=armhf; rpm=armv7hl ;;
  esac
  binary="$out/sibillo-device-linux-$arch"

  # The Debian package.
  root="$work/deb-$arch"
  install -D -m 0755 "$binary" "$root/usr/bin/sibillo-device"
  install -D -m 0644 "$work/sibillo-device.service" "$root/usr/lib/systemd/system/sibillo-device.service"
  install -D -m 0644 "$work/sibillo-device.conf" "$root/usr/lib/sysusers.d/sibillo-device.conf"
  install -D -m 0644 "$work/sibillo-device.tmpfiles" "$root/usr/lib/tmpfiles.d/sibillo-device.conf"
  mkdir -p "$root/DEBIAN"
  sed -e "s/@VERSION@/$version/" -e "s/@ARCH@/$deb/" "$here/debian/control" > "$root/DEBIAN/control"
  for script in postinst prerm postrm; do
    install -m 0755 "$here/debian/$script" "$root/DEBIAN/$script"
  done
  dpkg-deb --root-owner-group --build "$root" "$out/sibillo-device_${version}_${deb}.deb" > /dev/null

  # The RPM package, from the same binary: nothing is compiled.
  rpmbuild -bb --quiet --target "$rpm" \
    --define "_topdir $work/rpm-$arch" \
    --define "_rpmdir $work/rpms" \
    --define "device_version $version" \
    --define "device_binary $binary" \
    --define "device_unit $work/sibillo-device.service" \
    --define "device_users $work/sibillo-device.conf" \
    --define "device_tmpfiles $work/sibillo-device.tmpfiles" \
    "$here/sibillo-device.spec"
  cp "$work/rpms/$rpm/sibillo-device-$version-1.$rpm.rpm" "$out/"

  # The tarball, whose binary sets itself up with `install`.
  tree="$work/tar-$arch/sibillo-device-$version-linux-$arch"
  install -D -m 0755 "$binary" "$tree/sibillo-device"
  tar --sort=name --owner=0 --group=0 --numeric-owner --mtime="@$epoch" \
    -C "$work/tar-$arch" -czf "$out/sibillo-device-$version-linux-$arch.tar.gz" "sibillo-device-$version-linux-$arch"
done

cd "$out"
sha256sum $(ls | grep -v '^SHA256SUMS$' | sort) > SHA256SUMS
rm -rf "$work"
