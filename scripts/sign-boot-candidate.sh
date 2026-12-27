#!/usr/bin/env bash
# Read single-line base64 PEMs from stdin, never from argv or inherited secrets.
set +x
set -euo pipefail
ulimit -c 0
umask 077
efi=${1:?EFI directory required}
expected=${2:?PCR public key SHA-256 required}
[[ $expected =~ ^[0-9a-f]{64}$ ]]
keys=$(mktemp -d /dev/shm/mertensia-sign.XXXXXXXX)
trap 'rm -rf -- "$keys"' EXIT
trap 'exit 1' HUP INT TERM
for file in mok.pem mok.key pcr.key; do
    IFS= read -r encoded
    printf '%s' "$encoded" | base64 --decode > "$keys/$file"
    unset encoded
done
exec </dev/null
openssl x509 -in "$keys/mok.pem" -checkend 0 -noout
openssl x509 -in "$keys/mok.pem" -pubkey -noout > "$keys/mok.pub"
for name in mok pcr; do
    openssl rsa -passin pass: -in "$keys/$name.key" -check -noout
    openssl pkey -passin pass: -in "$keys/$name.key" -pubout > "$keys/$name.actual"
done
if ! cmp -s "$keys/mok.pub" "$keys/mok.actual" || cmp -s "$keys/mok.pub" "$keys/pcr.actual"; then
    echo "Expected a matching Secure Boot key and a separate PCR key." >&2
    exit 1
fi
printf '%s  %s\n' "$expected" "$keys/pcr.actual" | sha256sum --check --status
unset MERTENSIA_TEST_SERIAL
# The private directory stays mode 0700. Use normal modes for payload files.
umask 022
bash "$(dirname "$0")/seal-payload.sh" localhost/mertensiaos:verified localhost/mertensiaos:sealed \
    "$efi/linuxx64.efi.stub" "$efi/systemd-bootx64.efi" \
    "$keys/mok.pem" "$keys/mok.key" "$keys/pcr.key"
