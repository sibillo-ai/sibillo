# The device service for Linux (ADR-0148, specs/contracts/device-service.md), built and checked in containers only:
#
#   docker build --file deploy/images/device/Dockerfile --tag IMAGE .
#
# gives an image whose /out holds the static binaries, the .deb and .rpm packages, the tarballs and SHA256SUMS;
# `docker create IMAGE` and `docker cp CONTAINER:/out/. DIR` copy them out.
FROM golang:1.27.4-trixie@sha256:430985542100b871e108ccc00e8dcc5eef08ca14ee5825e98ebf563d8ffec4ee AS build
ENV GOTOOLCHAIN=local GOFLAGS=-buildvcs=false CGO_ENABLED=0 GOOS=linux
WORKDIR /src
COPY src/device/ ./
# The module has no dependency, is formatted, and passes vet (ADR-0148).
RUN test "$(go list -m all)" = "sibillo.org/device" || { echo "the module has dependencies:"; go list -m all; exit 1; }
RUN unformatted="$(gofmt -l .)"; test -z "$unformatted" || { echo "not formatted: $unformatted"; exit 1; }
RUN go vet ./...
RUN mkdir /out \
 && GOARCH=amd64 go build -trimpath -ldflags "-s -w -buildid=" -o /out/sibillo-device-linux-amd64 . \
 && GOARCH=arm64 go build -trimpath -ldflags "-s -w -buildid=" -o /out/sibillo-device-linux-arm64 . \
 && GOARCH=arm GOARM=7 go build -trimpath -ldflags "-s -w -buildid=" -o /out/sibillo-device-linux-armv7 .

FROM debian:13.2-slim@sha256:4bcb9db66237237d03b55b969271728dd3d955eaaa254b9db8a3db94550b1885 AS package
RUN apt-get update \
 && apt-get install --yes --no-install-recommends rpm \
 && rm -rf /var/lib/apt/lists/*
COPY --from=build /out/ /out/
COPY deploy/packages/ /packages/
RUN sh /packages/build.sh /out
