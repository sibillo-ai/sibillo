#!/bin/sh
# sibillo-repository: signs a release of the device service and writes the
# site with its apt and rpm repositories (DEV-013, ADR-0149). See
# specs/contracts/releases.md.
#
#   sibillo-repository sign DIR
#   sibillo-repository site RELEASES CONTENT OUT
#
# The key comes as files: SIBILLO_SIGNING_KEY_FILE, the armored signing
# subkey; SIBILLO_SIGNING_PASSPHRASE_FILE, its passphrase; and
# SIBILLO_SIGNING_PUBLIC_KEY_FILE, the project's public key, whose primary key
# the signing key must belong to.
set -eu

ARCHITECTURES="amd64 arm64 armhf"
SITE_URL="${SIBILLO_SITE_URL:-https://sibillo.org}"

fail() {
    echo "sibillo-repository: $*" >&2
    exit 1
}

# Any command that fails makes the whole run fail with 1, as the contract says.
trap 'status=$?; if [ "$status" -ne 0 ]; then exit 1; fi' EXIT

first_fingerprint() {
    gpg --batch --with-colons --import-options show-only --import "$1" 2>/dev/null |
        awk -F: '/^fpr/ { print $10; exit }'
}

load_key() {
    key="${SIBILLO_SIGNING_KEY_FILE:-}"
    passphrase="${SIBILLO_SIGNING_PASSPHRASE_FILE:-}"
    public="${SIBILLO_SIGNING_PUBLIC_KEY_FILE:-}"
    [ -r "$key" ] || fail "SIBILLO_SIGNING_KEY_FILE names no readable file"
    [ -r "$passphrase" ] || fail "SIBILLO_SIGNING_PASSPHRASE_FILE names no readable file"
    [ -r "$public" ] || fail "SIBILLO_SIGNING_PUBLIC_KEY_FILE names no readable file"
    GNUPGHOME="$(mktemp -d)"
    export GNUPGHOME
    expected="$(first_fingerprint "$public")"
    given="$(first_fingerprint "$key")"
    [ -n "$expected" ] || fail "SIBILLO_SIGNING_PUBLIC_KEY_FILE holds no key"
    if [ "$given" != "$expected" ]; then
        fail "the signing key is not the project's key: its primary key is ${given:-none}, not $expected"
    fi
    gpg --batch --quiet --pinentry-mode loopback --passphrase-file "$passphrase" --import "$key" 2>/dev/null
    # The subkey that signs and whose secret is here: the primary key's secret stays offline.
    signer="$(gpg --batch --with-colons --list-secret-keys |
        awk -F: '/^ssb/ { usable = ($12 ~ /s/ && $15 != "#") } /^fpr/ && usable { print $10; exit }')"
    [ -n "$signer" ] || fail "the signing key holds no signing subkey with its secret"
}

sign_file() {
    gpg --batch --quiet --yes --pinentry-mode loopback --passphrase-file "$passphrase" \
        --local-user "$signer!" --digest-algo SHA512 "$@"
}

sign_release() {
    dir="$1"
    [ -d "$dir" ] || fail "$dir is not a directory"
    load_key
    for rpm in "$dir"/*.rpm; do
        [ -e "$rpm" ] || continue
        rpmsign --addsign \
            --define "_openpgp_sign gpg" \
            --define "_gpg_path $GNUPGHOME" \
            --define "_gpg_name $signer!" \
            --define "_openpgp_sign_id $signer!" \
            --define "_gpg_sign_cmd_extra_args --batch --pinentry-mode loopback --passphrase-file $passphrase" \
            "$rpm" > /dev/null
    done
    (
        cd "$dir"
        rm -f SHA256SUMS SHA256SUMS.asc
        find . -maxdepth 1 -type f ! -name 'SHA256SUMS*' -printf '%f\n' | LC_ALL=C sort |
            xargs sha256sum > SHA256SUMS.new
        mv SHA256SUMS.new SHA256SUMS
    )
    sign_file --armor --detach-sign --output "$dir/SHA256SUMS.asc" "$dir/SHA256SUMS"
}

write_site() {
    releases="$1"
    content="$2"
    out="$3"
    [ -d "$releases" ] || fail "$releases is not a directory"
    [ -d "$content" ] || fail "$content is not a directory"
    mkdir -p "$out"
    load_key
    cp -R "$content/." "$out/"
    cp "$public" "$out/sibillo.asc"

    # apt: one suite, stable, of one component, main (releases.md).
    mkdir -p "$out/apt/pool/main"
    find "$releases" -mindepth 2 -maxdepth 2 -name '*.deb' -exec cp {} "$out/apt/pool/main/" \;
    gpg --batch --yes --dearmor --output "$out/apt/sibillo-archive-keyring.gpg" "$public"
    (
        cd "$out/apt"
        for architecture in $ARCHITECTURES; do
            mkdir -p "dists/stable/main/binary-$architecture"
            apt-ftparchive --arch "$architecture" packages pool/main > "dists/stable/main/binary-$architecture/Packages"
            gzip -9 --no-name --keep --force "dists/stable/main/binary-$architecture/Packages"
        done
        apt-ftparchive \
            -o APT::FTPArchive::Release::Origin=Sibillo \
            -o APT::FTPArchive::Release::Label=Sibillo \
            -o APT::FTPArchive::Release::Suite=stable \
            -o APT::FTPArchive::Release::Codename=stable \
            -o "APT::FTPArchive::Release::Architectures=$ARCHITECTURES" \
            -o APT::FTPArchive::Release::Components=main \
            -o APT::FTPArchive::Release::Description="The device service of Sibillo" \
            release dists/stable > dists/stable/Release.new
        mv dists/stable/Release.new dists/stable/Release
    )
    sign_file --armor --detach-sign --output "$out/apt/dists/stable/Release.gpg" "$out/apt/dists/stable/Release"
    sign_file --clearsign --output "$out/apt/dists/stable/InRelease" "$out/apt/dists/stable/Release"

    # rpm: one repository for every architecture, which dnf filters.
    mkdir -p "$out/rpm"
    find "$releases" -mindepth 2 -maxdepth 2 -name '*.rpm' -exec cp {} "$out/rpm/" \;
    createrepo_c --quiet --update "$out/rpm"
    sign_file --armor --detach-sign --output "$out/rpm/repodata/repomd.xml.asc" "$out/rpm/repodata/repomd.xml"
    cat > "$out/rpm/sibillo.repo" <<REPO
[sibillo]
name=Sibillo
baseurl=$SITE_URL/rpm
enabled=1
gpgcheck=1
repo_gpgcheck=1
gpgkey=$SITE_URL/sibillo.asc
REPO
}

case "${1:-}" in
    sign)
        [ "$#" -eq 2 ] || fail "usage: sibillo-repository sign DIR"
        sign_release "$2"
        ;;
    site)
        [ "$#" -eq 4 ] || fail "usage: sibillo-repository site RELEASES CONTENT OUT"
        write_site "$2" "$3" "$4"
        ;;
    *)
        fail "usage: sibillo-repository sign DIR | site RELEASES CONTENT OUT"
        ;;
esac
