# The network guard (ADR-0021, ADR-0053, ADR-0114): installs the egress table
# in the sandbox engine's network namespace. Run in that namespace, with
# NET_ADMIN and nothing else, never with host networking (SBX-025). Built from
# the repository root: `docker build -f deploy/images/netguard/Dockerfile .`
FROM python:3.13.18-slim-trixie@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534

RUN apt-get update \
    && apt-get install --yes --no-install-recommends nftables \
    && rm -rf /var/lib/apt/lists/*

COPY src/netguard/sibillo_netguard /opt/netguard/sibillo_netguard
ENV PYTHONPATH=/opt/netguard PYTHONDONTWRITEBYTECODE=1

# Unhealthy while the table is missing and for 10 seconds after it was
# last found missing; the sandbox driver stops sandboxes meanwhile.
HEALTHCHECK --interval=1s --timeout=30s --start-period=5m --retries=1 \
    CMD ["python", "-m", "sibillo_netguard", "check"]
STOPSIGNAL SIGTERM
CMD ["python", "-m", "sibillo_netguard"]
