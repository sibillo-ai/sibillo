"""The sandbox driver recovers from a check that failed as it started (SBX-015, ADR-0169).

As after a power cut, when the sandbox engine is still settling: the driver
is given a Docker that fails for a while.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any, cast

import pytest
from aiodocker.exceptions import DockerError

from sibillo_sandboxd import isolation as module
from sibillo_sandboxd.config import BUILT_IN_MINIMUM_RELEASE, DriverConfiguration
from sibillo_sandboxd.isolation import Check, Isolation

RELEASE = "runsc version release-20261116.0\n"


class Engine:
    """As much of the engine's Docker as the checks ask for; it fails `failures` times."""

    def __init__(self, failures: int = 0, *, release: str = RELEASE, busy_removal: bool = False) -> None:
        self.failures = failures
        self.release = release
        self.busy_removal = busy_removal
        self.probes = 0
        self.system = SimpleNamespace(info=self._info)
        self.containers = SimpleNamespace(run=self._run)

    async def _info(self) -> dict[str, Any]:
        runtimes = {"runsc": {"path": "/nowhere/on/this/host/runsc"}}
        return {"OSType": "linux", "Architecture": "x86_64", "CgroupVersion": "2", "Runtimes": runtimes}

    async def _run(self, _config: dict[str, Any], *, name: str) -> Any:
        self.probes += 1
        self.fail()

        async def wait(**_timeout: float) -> None: ...

        async def log(**_streams: bool) -> list[str]:
            return [self.release]

        async def delete(*, force: bool) -> None:
            if self.busy_removal:
                raise DockerError(409, f"removal of container {name} is already in progress")

        return SimpleNamespace(wait=wait, log=log, delete=delete)

    def fail(self) -> None:
        if self.failures > 0:
            self.failures -= 1
            raise DockerError(500, "the engine is not ready")


def _isolation(engine: Engine, disks: Engine) -> Isolation:
    async def nothing(*_: object) -> int:
        return 0

    async def check_disks() -> str:
        disks.probes += 1
        disks.fail()
        return "/dev/loop0"

    sandboxes = SimpleNamespace(
        start=nothing, stop_idle=nothing, reap_files=nothing, stop_all=nothing, disks=SimpleNamespace(check=check_disks)
    )
    configuration = SimpleNamespace(runtime="runsc", image="sandbox", minimum_release=BUILT_IN_MINIMUM_RELEASE)
    isolation = Isolation(cast(Any, engine), cast(DriverConfiguration, configuration), cast(Any, sandboxes))

    async def check_egress() -> bool:
        isolation.state.egress_table = Check(True, "in place")
        return True

    async def run_canary() -> None:
        state = isolation.state
        verified = state.platform.ok and state.isolation_runtime.ok and state.release.ok
        state.canary = Check(verified, "passed" if verified else "waiting")

    cast(Any, isolation).check_egress = check_egress
    cast(Any, isolation).run_canary = run_canary
    return isolation


async def _followed(isolation: Isolation, seconds: float) -> None:
    """Start the driver's checks and follow them until isolation is verified, or for some time."""
    await isolation.startup()
    monitor = asyncio.create_task(isolation.monitor())
    try:
        async with asyncio.timeout(seconds):
            while not isolation.state.ready:  # noqa: ASYNC110 - the driver tells nobody
                await asyncio.sleep(0.01)
    except TimeoutError:
        pass
    finally:
        monitor.cancel()


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module, "MONITOR_INTERVAL_SECONDS", 0.01)
    monkeypatch.setattr(module, "VERIFY_INTERVAL_SECONDS", 0.02, raising=False)


@pytest.mark.spec("SBX-015")
def test_checks_that_failed_as_the_driver_started_are_made_again() -> None:
    isolation = _isolation(Engine(failures=3), Engine(failures=2))
    asyncio.run(_followed(isolation, 5))
    assert isolation.state.ready, isolation.state.health()


@pytest.mark.spec("SBX-015")
def test_a_probe_that_cannot_be_removed_still_tells_the_release() -> None:
    isolation = _isolation(Engine(busy_removal=True), Engine())
    asyncio.run(isolation.check_runtime())
    assert isolation.state.isolation_runtime.ok, isolation.state.isolation_runtime.detail
    assert isolation.state.runtime_version == "release-20261116.0"


@pytest.mark.spec("SBX-015", "SBX-017")
def test_a_runtime_that_is_too_old_stays_refused_and_is_not_read_again() -> None:
    engine = Engine(release="runsc version release-20200101.0\n")
    isolation = _isolation(engine, Engine())
    asyncio.run(_followed(isolation, 0.3))
    assert not isolation.state.ready
    assert isolation.state.refusal_code() == "driver.runtime_too_old"
    assert engine.probes == 1
