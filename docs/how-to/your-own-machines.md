# Your own machines

Let the assistant work on your Linux machines, with every command approved.

The assistant can work on your own Linux machines, a home server or a
laptop: run commands, read logs, change files (ADR-0148). Each machine runs
the device service, `sibillo-device`, which connects to Sibillo on its own,
so it needs no open port, and belongs to one person. Every command and every
file it touches is shown to that person, who approves it first.

Install it from the project's signed repositories at `sibillo.org`
(DEV-013, ADR-0149), on Debian and Ubuntu:

```bash
sudo install -d /etc/apt/keyrings
curl -fsSL https://sibillo.org/apt/sibillo-archive-keyring.gpg | sudo tee /etc/apt/keyrings/sibillo.gpg > /dev/null
echo "deb [signed-by=/etc/apt/keyrings/sibillo.gpg] https://sibillo.org/apt stable main" | sudo tee /etc/apt/sources.list.d/sibillo.list
sudo apt update && sudo apt install sibillo-device
```

on Fedora and RHEL:

```bash
sudo curl -fsSL -o /etc/yum.repos.d/sibillo.repo https://sibillo.org/rpm/sibillo.repo
sudo dnf install sibillo-device
```

and on any other Linux with systemd, unpack the tarball for its
architecture from the [releases](https://github.com/sibillo-ai/sibillo/releases)
and run `sudo ./sibillo-device install`. The package manager then updates
it with the rest of the machine. The repositories, the packages and each
release's `SHA256SUMS` are signed with the project's key,
[`sibillo.asc`](https://sibillo.org/sibillo.asc), whose fingerprint is
`8DA5 B7B0 AD21 B38A C172 7B4F 9F19 1BEA 3E92 AFF6`.

To build it from a checkout instead, in containers only:

```bash
docker build --file deploy/images/device/Dockerfile --tag sibillo-device-build .
docker cp "$(docker create sibillo-device-build true):/out/." device-build
```

`device-build/` then holds a `.deb` and an `.rpm` for `amd64`, `arm64` and
`armv7`, a tarball, and `SHA256SUMS`. Then pair it
with your account:

```bash
sudo sibillo-device pair https://sibillo.example
```

It shows a code: open **Settings**, then **Devices**, choose **Pair a
device** and type it. The app shows the machine's name and system and the
address the request came from: confirm only a code your own machine shows,
never one someone else gives you. The machine then appears among your
devices, and the assistant can ask it for things once you approve.

By default the service runs as its own user, `sibillo-device`, without
`sudo`, and sees only what any user of the machine sees. To let it work on
your own files, or to administer the machine, choose its account on the
machine itself:

```bash
sudo sibillo-device configure --as-user YOUR-USERNAME   # your files and checkouts
sudo sibillo-device configure --sudo                    # sudo without a password
sudo sibillo-device configure --root                    # everything
sudo sibillo-device configure --dedicated               # back to the default
```

Your devices show which account each one runs as. With `--sudo` or `--root`,
a command you approve without reading it can change anything on that
machine. `sudo sibillo-device status` says whether the service is connected,
and whether the machine or Sibillo needs an update to talk to the other.
**Revoke** in **Settings**, then **Devices**, disconnects a machine at once,
for good; `sudo sibillo-device uninstall --purge` removes the service from
it.
