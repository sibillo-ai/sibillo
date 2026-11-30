"""The device service's signed releases and its apt and rpm repositories (DEV-013, REPO-014, ADR-0149).

See specs/contracts/releases.md. A release is signed and its site written by
the repository image, with a throwaway key made as the maintainer makes the
project's; the site is served from the host, and the service installed from
it with apt in Debian and with dnf in Fedora, with no other repository.
Nothing is installed on the host.
"""

from __future__ import annotations

import re
import shutil
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.support.device_service import DEBIAN_IMAGE, FEDORA_IMAGE, ROOT, ServiceContainer, free_port
from tests.support.repositories import Keys, make_keys, repository_image, run_repository, serve

RELEASE = "device-v0.1.0"
PROJECT = "project"
STRANGER = "stranger"


@dataclass(frozen=True)
class Site:
    url: str
    directory: Path
    release: Path
    keys: Keys
    image: str


def _version(release: Path) -> str:
    (deb,) = release.glob("sibillo-device_*_amd64.deb")
    match = re.fullmatch(r"sibillo-device_(.+)_amd64\.deb", deb.name)
    assert match
    return match.group(1)


@pytest.fixture(scope="module")
def image() -> str:
    return repository_image()


@pytest.fixture(scope="module")
def keys(image: str, tmp_path_factory: pytest.TempPathFactory) -> Keys:
    return make_keys(image, tmp_path_factory.mktemp("keys"), PROJECT, STRANGER)


@pytest.fixture(scope="module")
def site(image: str, keys: Keys, device_build: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Site]:
    """A device service release, signed, and the site written from it, served at a free port."""
    work = tmp_path_factory.mktemp("site")
    release = work / "releases" / RELEASE
    shutil.copytree(device_build, release)
    signed = run_repository(image, keys, PROJECT, PROJECT, ["sign", "/release"], {release: "/release"})
    assert signed.code == 0, signed.stderr
    port = free_port()
    url = f"http://127.0.0.1:{port}"
    out = work / "out"
    out.mkdir()
    written = run_repository(
        image, keys, PROJECT, PROJECT, ["site", "/releases", "/content", "/out"],
        {work / "releases": "/releases", ROOT / "docs" / "site": "/content", out: "/out"},
        SIBILLO_SITE_URL=url,
    )  # fmt: skip
    assert written.code == 0, written.stderr
    with serve(out, port):
        yield Site(url, out, release, keys, image)


@pytest.mark.spec("DEV-013", "REPO-014")
def test_a_release_carries_signed_packages_and_signed_checksums(site: Site) -> None:
    with ServiceContainer(FEDORA_IMAGE) as box:
        box.copy_in(site.keys.public(PROJECT), "/root/project.asc")
        box.copy_in(site.release, "/root/release")
        box.run("rpm --import /root/project.asc")
        for rpm in sorted(site.release.glob("*.rpm")):
            checked = box.run(f"rpm --checksig /root/release/{rpm.name}").stdout
            assert "signatures OK" in checked, checked
        box.run("cd /root/release && sha256sum --check --strict SHA256SUMS")
    with ServiceContainer(site.image) as box:
        box.copy_in(site.keys.public(PROJECT), "/root/project.asc")
        box.copy_in(site.release, "/root/release")
        box.run(
            "export GNUPGHOME=$(mktemp -d) && gpg --batch --import /root/project.asc"
            " && gpg --batch --verify /root/release/SHA256SUMS.asc /root/release/SHA256SUMS"
        )
    listed = {line.split()[1].lstrip("*") for line in (site.release / "SHA256SUMS").read_text().splitlines()}
    assert listed == {path.name for path in site.release.iterdir()} - {"SHA256SUMS", "SHA256SUMS.asc"}


@pytest.mark.spec("DEV-013")
def test_the_site_holds_the_page_the_key_and_both_repositories(site: Site) -> None:
    out = site.directory
    assert (out / "index.html").is_file()
    assert (out / "sibillo.asc").read_text() == site.keys.public(PROJECT).read_text()
    assert (out / "apt" / "sibillo-archive-keyring.gpg").read_bytes()[:1] != b"-", "the apt keyring is unarmored"
    for name in ("Release", "Release.gpg", "InRelease"):
        assert (out / "apt" / "dists" / "stable" / name).is_file(), name
    for architecture in ("amd64", "arm64", "armhf"):
        packages = out / "apt" / "dists" / "stable" / "main" / f"binary-{architecture}"
        assert (packages / "Packages").read_text().count("Package: sibillo-device") == 1, architecture
        assert (packages / "Packages.gz").is_file(), architecture
    assert {path.name for path in (out / "apt" / "pool" / "main").glob("*.deb")} == {
        path.name for path in site.release.glob("*.deb")
    }
    assert {path.name for path in (out / "rpm").glob("*.rpm")} == {path.name for path in site.release.glob("*.rpm")}
    assert (out / "rpm" / "repodata" / "repomd.xml.asc").is_file()
    repo = (out / "rpm" / "sibillo.repo").read_text()
    for line in (f"baseurl={site.url}/rpm", "gpgcheck=1", "repo_gpgcheck=1", f"gpgkey={site.url}/sibillo.asc"):
        assert line in repo.splitlines(), line


@pytest.mark.spec("DEV-013")
def test_apt_installs_the_service_from_the_signed_repository(site: Site) -> None:
    with ServiceContainer(DEBIAN_IMAGE) as box:
        box.copy_in(site.directory / "apt" / "sibillo-archive-keyring.gpg", "/etc/apt/keyrings/sibillo.gpg")
        box.run("rm -f /etc/apt/sources.list.d/* /etc/apt/sources.list")
        box.write(
            "/etc/apt/sources.list.d/sibillo.list",
            f"deb [signed-by=/etc/apt/keyrings/sibillo.gpg] {site.url}/apt stable main\n",
        )
        box.run("apt-get update", timeout=120)
        box.run("apt-get install --yes sibillo-device", timeout=180)
        assert _version(site.release) in box.run("sibillo-device version").stdout


@pytest.mark.spec("DEV-013")
def test_apt_refuses_the_repository_with_a_key_that_did_not_sign_it(site: Site, tmp_path: Path) -> None:
    stranger = tmp_path / "stranger.gpg"
    (tmp_path / "stranger").mkdir()
    ran = run_repository(
        site.image, site.keys, STRANGER, STRANGER, ["site", "/releases", "/content", "/out"],
        {site.release.parent: "/releases", ROOT / "docs" / "site": "/content", tmp_path / "stranger": "/out"},
    )  # fmt: skip
    assert ran.code == 0, ran.stderr
    shutil.copy(tmp_path / "stranger" / "apt" / "sibillo-archive-keyring.gpg", stranger)
    with ServiceContainer(DEBIAN_IMAGE) as box:
        box.copy_in(stranger, "/etc/apt/keyrings/sibillo.gpg")
        box.run("rm -f /etc/apt/sources.list.d/* /etc/apt/sources.list")
        box.write(
            "/etc/apt/sources.list.d/sibillo.list",
            f"deb [signed-by=/etc/apt/keyrings/sibillo.gpg] {site.url}/apt stable main\n",
        )
        updated = box.run("apt-get update", check=False, timeout=120)
        assert "not signed" in updated.stdout + updated.stderr or "NO_PUBKEY" in updated.stdout + updated.stderr
        assert box.run("apt-get install --yes sibillo-device", check=False, timeout=120).code != 0


@pytest.mark.spec("DEV-013")
def test_dnf_installs_the_service_from_the_signed_repository(site: Site) -> None:
    with ServiceContainer(FEDORA_IMAGE) as box:
        box.run(f"curl --fail --silent --show-error --output /etc/yum.repos.d/sibillo.repo {site.url}/rpm/sibillo.repo")
        box.run("dnf --assumeyes --disablerepo='*' --enablerepo=sibillo install sibillo-device", timeout=240)
        assert _version(site.release) in box.run("sibillo-device version").stdout


@pytest.mark.spec("DEV-013", "REPO-014")
def test_a_signing_key_that_is_not_the_projects_is_refused(
    image: str, keys: Keys, device_build: Path, tmp_path: Path
) -> None:
    release = tmp_path / RELEASE
    shutil.copytree(device_build, release)
    before = {path.name: path.read_bytes() for path in release.iterdir()}
    ran = run_repository(image, keys, STRANGER, PROJECT, ["sign", "/release"], {release: "/release"})
    assert ran.code == 1
    assert "not the project's key" in ran.stderr
    assert {path.name: path.read_bytes() for path in release.iterdir()} == before


@pytest.mark.spec("DEV-013")
def test_the_published_key_is_a_primary_key_that_only_certifies_with_a_signing_subkey(image: str) -> None:
    """The project's key, in the repository: what the site publishes and what release signatures are checked
    against (ADR-0149)."""
    key = ROOT / "deploy" / "packages" / "sibillo.asc"
    assert key.is_file(), "the project's public key is deploy/packages/sibillo.asc"
    with ServiceContainer(image) as box:
        box.copy_in(key, "/root/sibillo.asc")
        listed = box.run("gpg --batch --with-colons --import-options show-only --import /root/sibillo.asc").stdout
    records = [line.split(":") for line in listed.splitlines()]
    (primary,) = [record for record in records if record[0] == "pub"]
    # Lower-case letters are the key's own capabilities, upper-case ones those of the key with its subkeys.
    assert {letter for letter in primary[11] if letter.islower()} == {"c"}, "the primary key only certifies"
    subkeys = [record for record in records if record[0] == "sub"]
    assert any("s" in record[11] for record in subkeys), "a subkey signs"
    fingerprint = next(record[9] for record in records if record[0] == "fpr")
    page = (ROOT / "docs" / "site" / "index.html").read_text()
    grouped = " ".join(fingerprint[index : index + 4] for index in range(0, len(fingerprint), 4))
    assert fingerprint in page or grouped in page, "the site shows the key's fingerprint"
