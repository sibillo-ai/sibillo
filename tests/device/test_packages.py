"""The device service's build, packages and set-up (DEV-007, DEV-009, DEV-012, ADR-0148).

See specs/contracts/device-service.md. The packages are installed in fresh
containers of Debian and Fedora; nothing is installed on the host. No
container runs systemd, so the tests check what is written, and that nothing
starts the service unpaired.
"""

from __future__ import annotations

import hashlib
import re
import struct
from pathlib import Path

import pytest

from tests.support.device_service import BINARY, DEBIAN_IMAGE, FEDORA_IMAGE, ServiceContainer

ARCHITECTURES = {"amd64": 62, "arm64": 183, "armv7": 40}
DEB_ARCHITECTURES = {"amd64": "amd64", "arm64": "arm64", "armv7": "armhf"}
RPM_ARCHITECTURES = {"amd64": "x86_64", "arm64": "aarch64", "armv7": "armv7hl"}
PT_INTERP = 3
PT_DYNAMIC = 2


def _version(build: Path) -> str:
    (deb,) = build.glob("sibillo-device_*_amd64.deb")
    match = re.fullmatch(r"sibillo-device_(.+)_amd64\.deb", deb.name)
    assert match
    return match.group(1)


def _segments(path: Path) -> tuple[int, set[int]]:
    """The machine of an ELF file and the types of its program headers."""
    data = path.read_bytes()
    assert data[:4] == b"\x7fELF"
    wide = data[4] == 2
    order = "<" if data[5] == 1 else ">"
    (machine,) = struct.unpack_from(f"{order}H", data, 18)
    if wide:
        (offset,) = struct.unpack_from(f"{order}Q", data, 32)
        size, count = struct.unpack_from(f"{order}HH", data, 54)
    else:
        (offset,) = struct.unpack_from(f"{order}I", data, 28)
        size, count = struct.unpack_from(f"{order}HH", data, 42)
    types = {struct.unpack_from(f"{order}I", data, offset + index * size)[0] for index in range(count)}
    return machine, types


@pytest.mark.spec("DEV-009", "DEV-012")
def test_the_build_gives_static_binaries_packages_and_tarballs_for_each_architecture(device_build: Path) -> None:
    version = _version(device_build)
    for architecture, machine in ARCHITECTURES.items():
        binary = device_build / f"sibillo-device-linux-{architecture}"
        found, types = _segments(binary)
        assert found == machine, architecture
        # Static: no interpreter and no dynamic section, so it needs nothing installed beside it.
        assert PT_INTERP not in types, architecture
        assert PT_DYNAMIC not in types, architecture
        assert (device_build / f"sibillo-device_{version}_{DEB_ARCHITECTURES[architecture]}.deb").is_file()
        assert (device_build / f"sibillo-device-{version}-1.{RPM_ARCHITECTURES[architecture]}.rpm").is_file()
        assert (device_build / f"sibillo-device-{version}-linux-{architecture}.tar.gz").is_file()


@pytest.mark.spec("DEV-012")
def test_the_checksums_cover_every_file_of_the_build(device_build: Path) -> None:
    sums: dict[str, str] = {}
    for line in (device_build / "SHA256SUMS").read_text().splitlines():
        digest, name = line.split(maxsplit=1)
        sums[name.lstrip("*")] = digest
    files = {path.name for path in device_build.iterdir() if path.is_file() and path.name != "SHA256SUMS"}
    assert set(sums) == files
    for name, digest in sums.items():
        assert hashlib.sha256((device_build / name).read_bytes()).hexdigest() == digest, name


def _check_installed(box: ServiceContainer, binary: str, unit: str, users: str) -> None:
    """What a package or `install` leaves: the binary, the unit, the user, and nothing started or paired."""
    assert box.run(f"{binary} version").stdout.startswith("sibillo-device ")
    text = box.read(unit)
    for line in (
        "User=sibillo-device",
        "NoNewPrivileges=yes",
        "StateDirectory=sibillo-device",
        "LoadCredential=credential:/etc/sibillo-device/credential",
        "ConditionPathExists=/etc/sibillo-device/credential",
        "Restart=on-failure",
        "RestartPreventExitStatus=3 4",
        f"ExecStart={binary} run",
    ):
        assert line in text.splitlines(), f"{unit} lacks {line!r}:\n{text}"
    assert "sibillo-device" in box.read(users)
    entry = box.run("getent passwd sibillo-device").stdout.strip().split(":")
    assert entry[5] == "/var/lib/sibillo-device"
    assert entry[6].endswith(("nologin", "false"))
    assert int(entry[2]) < 1000
    # The group that may emit device events, with the service's user, and their spool (DEV-010).
    group = box.run("getent group sibillo-emit").stdout.strip().split(":")
    assert "sibillo-device" in group[3].split(","), group
    spool = box.run("stat -c '%a %U %G' /var/spool/sibillo-device/events").stdout.strip()
    assert spool == "2770 root sibillo-emit"
    # Not paired, and nothing runs.
    assert not box.exists("/etc/sibillo-device/credential")
    assert box.run("pgrep -x sibillo-device", check=False).code != 0


@pytest.mark.spec("DEV-012", "DEV-007", "DEV-010")
def test_the_debian_package_installs_the_binary_the_unit_and_the_user(device_build: Path) -> None:
    (deb,) = device_build.glob("sibillo-device_*_amd64.deb")
    with ServiceContainer(DEBIAN_IMAGE) as box:
        box.copy_in(deb, "/root/sibillo-device.deb")
        box.run("dpkg -i /root/sibillo-device.deb", timeout=120)
        _check_installed(
            box,
            "/usr/bin/sibillo-device",
            "/usr/lib/systemd/system/sibillo-device.service",
            "/usr/lib/sysusers.d/sibillo-device.conf",
        )
        assert "sibillo-device" in box.run("dpkg -s sibillo-device").stdout
        box.run("mkdir -p /etc/sibillo-device && echo keep > /etc/sibillo-device/config.json")
        box.run("dpkg -r sibillo-device", timeout=120)
        assert not box.exists("/usr/bin/sibillo-device")
        # The configuration is kept.
        assert box.read("/etc/sibillo-device/config.json") == "keep\n"


@pytest.mark.spec("DEV-012", "DEV-007", "DEV-010")
def test_the_rpm_package_installs_the_binary_the_unit_and_the_user(device_build: Path) -> None:
    (rpm,) = device_build.glob("sibillo-device-*-1.x86_64.rpm")
    with ServiceContainer(FEDORA_IMAGE) as box:
        box.copy_in(rpm, "/root/sibillo-device.rpm")
        box.run("rpm -i /root/sibillo-device.rpm", timeout=120)
        _check_installed(
            box,
            "/usr/bin/sibillo-device",
            "/usr/lib/systemd/system/sibillo-device.service",
            "/usr/lib/sysusers.d/sibillo-device.conf",
        )
        box.run("rpm -e sibillo-device", timeout=120)
        assert not box.exists("/usr/bin/sibillo-device")


@pytest.mark.spec("DEV-012", "DEV-009", "DEV-010")
def test_the_tarballs_binary_sets_itself_up_and_undoes_it(device_build: Path) -> None:
    version = _version(device_build)
    tarball = device_build / f"sibillo-device-{version}-linux-amd64.tar.gz"
    with ServiceContainer(DEBIAN_IMAGE) as box:
        box.copy_in(tarball, "/root/device.tar.gz")
        box.run("cd /root && tar -xzf device.tar.gz")
        box.run(f"/root/sibillo-device-{version}-linux-amd64/sibillo-device install", timeout=60)
        _check_installed(
            box,
            "/usr/local/bin/sibillo-device",
            "/etc/systemd/system/sibillo-device.service",
            "/etc/sysusers.d/sibillo-device.conf",
        )
        box.run("mkdir -p /etc/sibillo-device && echo keep > /etc/sibillo-device/config.json")
        box.run("sibillo-device uninstall", timeout=60)
        for path in (
            "/usr/local/bin/sibillo-device",
            "/etc/systemd/system/sibillo-device.service",
            "/etc/sysusers.d/sibillo-device.conf",
        ):
            assert not box.exists(path), path
        assert box.exists("/etc/sibillo-device/config.json")
        box.run(f"/root/sibillo-device-{version}-linux-amd64/sibillo-device install", timeout=60)
        box.run("sibillo-device uninstall --purge", timeout=60)
        assert not box.exists("/etc/sibillo-device")


@pytest.mark.spec("DEV-012")
def test_setting_up_needs_root(device_build: Path) -> None:
    with ServiceContainer(DEBIAN_IMAGE, binary=device_build / BINARY) as box:
        ran = box.run("sibillo-device install", user="nobody", check=False)
        assert ran.code != 0
        assert ran.stderr.strip()
        assert not box.exists("/etc/systemd/system/sibillo-device.service")


# The account the service runs as (DEV-007).

DROP_IN = "/etc/systemd/system/sibillo-device.service.d/account.conf"
SUDOERS = "/etc/sudoers.d/sibillo-device"


@pytest.mark.spec("DEV-007")
def test_the_owner_chooses_the_account_on_the_device(device_build: Path) -> None:
    with ServiceContainer(DEBIAN_IMAGE) as box:
        box.copy_in(device_build / BINARY, "/root/sibillo-device")
        box.run("/root/sibillo-device install", timeout=60)
        # By default: the dedicated user, without sudo.
        assert not box.exists(DROP_IN)
        assert not box.exists(SUDOERS)

        box.run("sibillo-device configure --sudo")
        assert box.read(SUDOERS).strip() == "sibillo-device ALL=(ALL) NOPASSWD: ALL"
        assert box.mode(SUDOERS) == "440 root"
        drop_in = box.read(DROP_IN).splitlines()
        assert "User=sibillo-device" in drop_in
        assert "NoNewPrivileges=no" in drop_in

        box.run("useradd --create-home alice")
        box.run("sibillo-device configure --as-user alice")
        drop_in = box.read(DROP_IN).splitlines()
        assert "User=alice" in drop_in
        assert "NoNewPrivileges=no" not in drop_in
        assert not box.exists(SUDOERS)

        box.run("sibillo-device configure --root")
        drop_in = box.read(DROP_IN).splitlines()
        assert "User=root" in drop_in
        assert "NoNewPrivileges=no" in drop_in

        box.run("sibillo-device configure --dedicated")
        assert not box.exists(DROP_IN)
        assert not box.exists(SUDOERS)

        unknown = box.run("sibillo-device configure --as-user nobody-at-all", check=False)
        assert unknown.code != 0
        assert not box.exists(DROP_IN)
        refused = box.run("sibillo-device configure --root", user="nobody", check=False)
        assert refused.code != 0
        assert not box.exists(DROP_IN)
