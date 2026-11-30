# The repository image (DEV-013, ADR-0149): the tools that sign the device
# service's packages and write its apt and rpm repositories, as the release
# workflow runs them (specs/contracts/releases.md). Built from the repository
# root: `docker build -f deploy/images/repository/Dockerfile .`
FROM debian:13.2-slim@sha256:4bcb9db66237237d03b55b969271728dd3d955eaaa254b9db8a3db94550b1885
RUN apt-get update \
    && apt-get install --yes --no-install-recommends apt-utils createrepo-c gnupg rpm gzip \
    && rm -rf /var/lib/apt/lists/*
COPY deploy/packages/repository.sh /usr/local/bin/sibillo-repository
RUN chmod 0755 /usr/local/bin/sibillo-repository
ENTRYPOINT ["/usr/local/bin/sibillo-repository"]
