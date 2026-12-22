"""A slow host has the time to start everything (OPS-001, ADR-0168).

`docker compose up --wait` stops at the first service it finds unhealthy, so
a health check must never call a service unhealthy while it still starts.
"""

from __future__ import annotations

import re
from typing import Any, cast

import pytest
import yaml

from tests.support.database import ROOT

DEPLOY = ROOT / "deploy"
START_SECONDS = 5 * 60
# The first start of the engine imports the sandbox image.
ENGINE_START_SECONDS = 15 * 60
CHECK_SECONDS = 10
# A check that starts Python and runs `nft`.
NETGUARD_CHECK_SECONDS = 30
UNITS = {"s": 1, "m": 60, "h": 3600}


def _seconds(duration: str) -> int:
    parts = re.findall(r"(\d+)([smh])", duration)
    assert "".join(number + unit for number, unit in parts) == duration, duration
    return sum(int(number) * UNITS[unit] for number, unit in parts)


def _checks() -> dict[str, tuple[int, int]]:
    """Each health check: how long its service may take to start, and how long the check may take."""
    compose = cast(dict[str, Any], yaml.safe_load((DEPLOY / "compose.yaml").read_text()))
    found: dict[str, tuple[int, int]] = {}
    for name, service in cast(dict[str, dict[str, Any]], compose["services"]).items():
        if (check := cast(dict[str, Any] | None, service.get("healthcheck"))) is not None:
            found[name] = (_seconds(str(check.get("start_period", "0s"))), _seconds(str(check["timeout"])))
    for dockerfile in sorted((DEPLOY / "images").glob("*/Dockerfile")):
        if (line := re.search(r"^HEALTHCHECK (.*)", dockerfile.read_text(), re.MULTILINE)) is not None:
            options = dict(re.findall(r"--([a-z-]+)=(\S+)", line.group(1)))
            found[dockerfile.parent.name] = (_seconds(options["start-period"]), _seconds(options["timeout"]))
    return found


@pytest.mark.spec("OPS-001")
def test_every_service_has_time_to_start_on_a_slow_host() -> None:
    checks = _checks()
    assert {"postgres", "api", "sandboxd", "backup", "search", "engine", "netguard"} <= set(checks)
    for name, (start, check) in checks.items():
        assert start >= (ENGINE_START_SECONDS if name == "engine" else START_SECONDS), name
        assert check >= (NETGUARD_CHECK_SECONDS if name == "netguard" else CHECK_SECONDS), name
