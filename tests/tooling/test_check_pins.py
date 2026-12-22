"""Tests for tools/check_pins.py (REPO-012)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tools.check_pins import check

from tests.tooling.marks import mark

DIGEST = "sha256:" + "a" * 64
DOCKERFILE = f"""# A build of two stages.
FROM python:3.13.9-slim-trixie@{DIGEST} AS base
RUN true

FROM base AS final
FROM sandbox-image AS sandbox
"""
COMPOSE = f"""name: sibillo
x-server: &server
  image: sibillo/server:local
  build:
    context: ..
    dockerfile: deploy/images/server/Dockerfile

services:
  api:
    <<: *server
  postgres:
    image: postgres:17.6@{DIGEST}
  engine:
    image: sibillo/engine:local
    build:
      context: ..
      additional_contexts:
        sandbox-image: service:sandbox
"""
# The project's own images, pulled by channel, and built by a checkout with the second Compose file (ADR-0149).
PULLING = f"""name: sibillo
x-server: &server
  image: ghcr.io/sibillo-ai/server:${{SIBILLO_VERSION:-alpha}}

services:
  api:
    <<: *server
  postgres:
    image: postgres:17.6@{DIGEST}
  engine:
    image: ghcr.io/sibillo-ai/engine:${{SIBILLO_VERSION:-alpha}}
"""
BUILDING = """services:
  api:
    image: sibillo/server:${SIBILLO_IMAGE_TAG:-local}
    build:
      context: ..
      dockerfile: deploy/images/server/Dockerfile
  engine:
    image: sibillo/engine:${SIBILLO_IMAGE_TAG:-local}
    build:
      context: ..
      dockerfile: deploy/images/engine/Dockerfile
      additional_contexts:
        sandbox-image: service:sandbox
  sandbox:
    image: sibillo/sandbox:${SIBILLO_IMAGE_TAG:-local}
    build:
      context: ..
      dockerfile: deploy/images/sandbox/Dockerfile
"""
PACKAGE = {"name": "web", "packageManager": "pnpm@12.14.0+sha512." + "b" * 128}
DEPENDABOT = """version: 2
updates:
  - package-ecosystem: github-actions
    directory: /
    open-pull-requests-limit: 0
    groups:
      security:
        applies-to: security-updates
        patterns: ["*"]
  - package-ecosystem: uv
    directory: /
    open-pull-requests-limit: 0
    groups:
      security:
        applies-to: security-updates
        patterns: ["*"]
  - package-ecosystem: npm
    directory: /src/web
    open-pull-requests-limit: 0
    groups:
      security:
        applies-to: security-updates
        patterns: ["*"]
  - package-ecosystem: pip
    directory: /deploy/images/sandbox
    open-pull-requests-limit: 0
    groups:
      security:
        applies-to: security-updates
        patterns: ["*"]
"""


@mark.spec("REPO-012", "OPS-012")
class CheckPinsTest(unittest.TestCase):
    def problems(
        self,
        dockerfile: str = DOCKERFILE,
        compose: str = COMPOSE,
        package: dict[str, str] | None = None,
        dependabot: str = DEPENDABOT,
        building: str | None = None,
    ) -> list[str]:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "deploy" / "images" / "server").mkdir(parents=True)
            (root / "deploy" / "images" / "server" / "Dockerfile").write_text(dockerfile)
            (root / "deploy" / "compose.yaml").write_text(compose)
            if building is not None:
                (root / "deploy" / "compose.build.yaml").write_text(building)
            (root / "src" / "web").mkdir(parents=True)
            (root / "src" / "web" / "package.json").write_text(json.dumps(PACKAGE if package is None else package))
            (root / ".github").mkdir()
            (root / ".github" / "dependabot.yml").write_text(dependabot)
            return check(root)

    def assertProblem(
        self,
        fragment: str,
        dockerfile: str = DOCKERFILE,
        compose: str = COMPOSE,
        package: dict[str, str] | None = None,
        dependabot: str = DEPENDABOT,
        building: str | None = None,
    ) -> None:
        found = self.problems(dockerfile, compose, package, dependabot, building)
        self.assertTrue(any(fragment in problem for problem in found), found)

    def test_pinned_files_pass(self) -> None:
        self.assertEqual(self.problems(), [])

    def test_a_base_image_by_tag_is_refused(self) -> None:
        self.assertProblem("python:3.13.9-slim-trixie", dockerfile=DOCKERFILE.replace(f"@{DIGEST}", ""))

    def test_a_platform_flag_does_not_hide_an_image(self) -> None:
        self.assertProblem("debian:13.2", dockerfile=DOCKERFILE + "FROM --platform=$BUILDPLATFORM debian:13.2\n")

    def test_an_unknown_bare_name_is_refused(self) -> None:
        # A name that is neither a stage nor a build context is an image of Docker Hub.
        self.assertProblem("alpine", dockerfile=DOCKERFILE + "FROM alpine\n")

    def test_a_pulled_image_by_tag_is_refused(self) -> None:
        self.assertProblem("postgres:17.6", compose=COMPOSE.replace(f"@{DIGEST}", ""))

    def test_built_images_need_no_digest(self) -> None:
        self.assertEqual(self.problems(compose=COMPOSE), [])

    def test_the_projects_images_by_channel_and_a_build_file_pass(self) -> None:
        self.assertEqual(self.problems(compose=PULLING, building=BUILDING), [])

    def test_a_project_image_by_a_fixed_tag_is_refused(self) -> None:
        self.assertProblem(
            "ghcr.io/sibillo-ai/engine:0.1.0",
            compose=PULLING.replace("engine:${SIBILLO_VERSION:-alpha}", "engine:0.1.0"),
            building=BUILDING,
        )

    def test_an_image_of_another_owner_by_tag_is_refused(self) -> None:
        self.assertProblem("ghcr.io/someone/engine", compose=PULLING.replace("sibillo-ai/engine", "someone/engine"))

    def test_an_image_the_build_file_does_not_build_is_refused(self) -> None:
        without = BUILDING.replace(
            "    build:\n      context: ..\n      dockerfile: deploy/images/sandbox/Dockerfile\n", ""
        )
        self.assertProblem("sibillo/sandbox", compose=PULLING, building=without)

    def test_the_package_manager_carries_its_hash(self) -> None:
        self.assertProblem("packageManager", package={"name": "web", "packageManager": "pnpm@12.14.0"})

    def test_dependabot_watches_every_ecosystem(self) -> None:
        for ecosystem in ("github-actions", "uv", "npm", "pip"):
            with self.subTest(ecosystem=ecosystem):
                without = DEPENDABOT.replace(f"package-ecosystem: {ecosystem}\n", "package-ecosystem: other\n")
                self.assertProblem(f"does not watch {ecosystem}", dependabot=without)

    def test_dependabot_proposes_no_updates_of_versions(self) -> None:
        for limit in ("", "    open-pull-requests-limit: 5\n"):
            with self.subTest(limit=limit):
                # Only the last entry, pip, breaks the rule: each entry is checked on its own.
                head, _, tail = DEPENDABOT.rpartition("    open-pull-requests-limit: 0\n")
                self.assertProblem("pip needs 'open-pull-requests-limit: 0'", dependabot=head + limit + tail)

    def test_dependabot_groups_the_security_updates_of_each_ecosystem(self) -> None:
        head, _, tail = DEPENDABOT.rpartition("applies-to: security-updates")
        self.assertProblem("pip does not group", dependabot=head + "applies-to: version-updates" + tail)

    def test_an_ecosystem_without_security_updates_is_refused(self) -> None:
        docker = "  - package-ecosystem: docker\n    directory: /deploy/images/server\n"
        self.assertProblem("docker needs", dependabot=DEPENDABOT + docker)


if __name__ == "__main__":
    unittest.main()
