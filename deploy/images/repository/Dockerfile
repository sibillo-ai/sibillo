# The repository image (DEV-013, ADR-0149): the tools that sign the device
# service's packages and write its apt and rpm repositories, as the release
# workflow runs them (specs/contracts/releases.md). Built from the repository
# root: `docker build -f deploy/images/repository/Dockerfile .`
FROM debian:13.8-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979
RUN apt-get update \
    && apt-get install --yes --no-install-recommends apt-utils createrepo-c gnupg rpm gzip \
    && rm -rf /var/lib/apt/lists/*
COPY deploy/packages/repository.sh /usr/local/bin/sibillo-repository
RUN chmod 0755 /usr/local/bin/sibillo-repository
ENTRYPOINT ["/usr/local/bin/sibillo-repository"]
