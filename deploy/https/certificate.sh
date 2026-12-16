#!/usr/bin/env bash
# Create a short-lived classroom certificate in a new, private directory.
set -euo pipefail
umask 077
target=${1:?Supply a new directory for this certificate}
mkdir -m 700 -- "$target"
openssl req -x509 -newkey rsa:3072 -nodes -sha256 -days 90 \
    -subj '/CN=sample.test' \
    -addext 'subjectAltName=DNS:sample.test,DNS:www.sample.test,IP:192.168.64.7' \
    -addext 'basicConstraints=critical,CA:FALSE' \
    -addext 'extendedKeyUsage=serverAuth' \
    -keyout "$target/site.key" -out "$target/site.crt"
openssl x509 -in "$target/site.crt" -noout -fingerprint -sha256 -dates
