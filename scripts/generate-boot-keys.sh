#!/usr/bin/env bash
# Run once on a trusted workstation, outside CI.
set -euo pipefail
umask 077
ulimit -c 0
if (( $# != 1 )) || [[ -n ${CI:-} ]]; then
    echo "Run locally: bash scripts/generate-boot-keys.sh NEW_PRIVATE_DIRECTORY" >&2
    exit 2
fi
repo=$(dirname "$(dirname "$(realpath -e "$0")")")
dest=$(realpath -m -- "$1")
if [[ "$dest" == "$repo" || "$dest" == "$repo/"* ]]; then
    echo "Choose encrypted storage outside the checkout." >&2
    exit 2
fi
# Never reuse an existing directory, even after a partial generation.
mkdir -m 700 -- "$dest"
cd -- "$dest"
openssl req -new -x509 -newkey rsa:3072 -nodes -sha256 -days 3650 \
    -subj '/CN=MertensiaOS Secure Boot/' \
    -addext 'basicConstraints=critical,CA:FALSE' \
    -addext 'keyUsage=critical,digitalSignature' \
    -addext 'extendedKeyUsage=codeSigning' \
    -keyout mok.key -out mok.pem
openssl genrsa -out pcr.key 3072
openssl x509 -in mok.pem -noout -fingerprint -sha256
echo "Back up mok.key, mok.pem and pcr.key offline before provisioning GitHub."
