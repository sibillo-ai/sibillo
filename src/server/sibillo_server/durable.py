"""Names shared by the API, which enqueues runs and reads their events, and the worker (ADR-0034, ADR-0052)."""

from __future__ import annotations

from dbos import DBOSClient

from sibillo_server.releases import release_version

APPLICATION_NAME = "sibillo"
# Changed by hand when workflows change between releases: in-flight workflows recover only on a compatible
# version (ADR-0034).
WORKFLOW_REVISION = "2026.10.1"
# The release and the workflow revision: every release changes it, so that none recovers the workflows of another,
# whose pickled inputs and steps it may not read (ADR-0156).
APPLICATION_VERSION = f"{release_version()}+{WORKFLOW_REVISION}"
RUN_QUEUE = "runs"
RUN_WORKFLOW = "sibillo.run"
EVENTS_STREAM = "events"
# Delegated runs, on a queue of their own, partitioned by the delegating run (AGT-035, ADR-0136).
DELEGATION_QUEUE = "delegations"
DELEGATION_WORKFLOW = "sibillo.delegation"


def create_client(database_url: str) -> DBOSClient:
    """A client of the durable execution engine, connected like the rest of the process (TEN-004)."""
    return DBOSClient(system_database_url=database_url, application_name=APPLICATION_NAME, use_listen_notify=True)
