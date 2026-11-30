"""The repositories of the device service, written by the repository image (DEV-013, ADR-0149).

See specs/contracts/releases.md and the device service section of
specs/contracts/test-harness.md. The repository image is built once per test
session unless `SIBILLO_TEST_REPOSITORY_IMAGE` names it. A throwaway OpenPGP
key is made in it, a primary key that only certifies and a signing subkey,
exported as a release exports them; the site is served from the host.
"""

from __future__ import annotations

import functools
import http.server
import os
import subprocess
import threading
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from tests.support.device_service import BUILD_SECONDS, ROOT, docker

PASSPHRASE = "a throwaway passphrase of the tests"  # noqa: S105 - a test value
# The key is made as the maintainer makes theirs (README), smaller so that it is made quickly.
MAKE_KEY = """set -eu
export GNUPGHOME="$(mktemp -d)"
gpg --batch --pinentry-mode loopback --passphrase-file /key/passphrase \\
    --quick-generate-key "$1 <packages@example.invalid>" rsa3072 cert never
primary=$(gpg --list-keys --with-colons | awk -F: '/^fpr/{print $10; exit}')
gpg --batch --pinentry-mode loopback --passphrase-file /key/passphrase --quick-add-key "$primary" rsa3072 sign 2y
subkey=$(gpg --list-keys --with-colons "$primary" | awk -F: '/^sub/{getline; print $10; exit}')
gpg --armor --export "$primary" > "/key/$1.public.asc"
gpg --batch --pinentry-mode loopback --passphrase-file /key/passphrase \\
    --armor --export-secret-subkeys "$subkey!" > "/key/$1.subkey.asc"
"""


def repository_image() -> str:
    """The repository image: `SIBILLO_TEST_REPOSITORY_IMAGE`, or built once for the session."""
    given = os.environ.get("SIBILLO_TEST_REPOSITORY_IMAGE")
    if given:
        return given
    image = f"sibillo-test/repository:{uuid.uuid4().hex[:12]}"
    result = subprocess.run(  # noqa: S603 - a fixed command
        ["docker", "build", "--quiet", "--file", "deploy/images/repository/Dockerfile", "--tag", image, "."],  # noqa: S607
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=BUILD_SECONDS,
        check=False,
    )
    assert result.returncode == 0, f"the repository image did not build:\n{result.stdout}\n{result.stderr}"
    return image


@dataclass(frozen=True)
class Keys:
    """A directory of throwaway keys: `<name>.public.asc`, `<name>.subkey.asc`, and `passphrase`."""

    directory: Path

    def public(self, name: str) -> Path:
        return self.directory / f"{name}.public.asc"

    def subkey(self, name: str) -> Path:
        return self.directory / f"{name}.subkey.asc"


def make_keys(image: str, directory: Path, *names: str) -> Keys:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "passphrase").write_text(PASSPHRASE)
    for name in names:
        docker(
            "run", "--rm", "--user", f"{os.getuid()}:{os.getgid()}", "--volume", f"{directory}:/key",
            "--entrypoint", "sh", image, "-c", MAKE_KEY, "make-key", name,
            timeout=300,
        )  # fmt: skip
    return Keys(directory)


@dataclass(frozen=True)
class Ran:
    code: int
    stdout: str
    stderr: str


def run_repository(
    image: str, keys: Keys, signer: str, public: str, arguments: list[str], mounts: dict[Path, str], **environment: str
) -> Ran:
    """`sibillo-repository ARGUMENTS`, signing with `signer`'s subkey and told that `public` is the project's key."""
    volumes = [f"--volume={keys.directory}:/key:ro"] + [f"--volume={host}:{inside}" for host, inside in mounts.items()]
    variables = {
        "SIBILLO_SIGNING_KEY_FILE": f"/key/{keys.subkey(signer).name}",
        "SIBILLO_SIGNING_PASSPHRASE_FILE": "/key/passphrase",
        "SIBILLO_SIGNING_PUBLIC_KEY_FILE": f"/key/{keys.public(public).name}",
        **environment,
    }
    result = subprocess.run(  # noqa: S603 - the docker CLI with arguments of the tests
        [  # noqa: S607
            "docker",
            "run",
            "--rm",
            "--user",
            f"{os.getuid()}:{os.getgid()}",
            *volumes,
            *(f"--env={name}={value}" for name, value in variables.items()),
            image,
            *arguments,
        ],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    return Ran(result.returncode, result.stdout, result.stderr)


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return


@contextmanager
def serve(directory: Path, port: int) -> Generator[str]:
    """`directory`, served over HTTP at `port` of 127.0.0.1, as GitHub Pages serves the site."""
    handler = functools.partial(_Quiet, directory=str(directory))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()
