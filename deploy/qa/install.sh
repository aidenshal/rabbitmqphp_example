#!/usr/bin/env bash
set -euo pipefail
umask 077

qa="$HOME/applyweek-deploy/qa"
packages="$HOME/applyweek-packages"
config="$HOME/applyweek-qa-frontend"

# Claim the request so systemd sees that it has been picked up.
mv -T "$qa/request" "$qa/processing"
read -r version checksum < "$qa/processing"
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
[[ "$checksum" =~ ^[0-9a-f]{64}$ ]]

archive="$packages/applyweek-frontend-$version.tar.gz"
release="$qa/releases/$version"
stage=$(mktemp -d "$qa/.install.XXXXXX")
trap 'rm -rf "$stage"' EXIT

printf '%s  %s\n' "$checksum" "$archive" | sha256sum --check
tar -xzf "$archive" -C "$stage"
[[ "$(cat "$stage/sample/version.txt")" == "$version" ]]
php -l "$stage/sample/login.php"
php -l "$stage/sample/dashboard.php"

# Use the same environment config that passed the QA login test.
for file in testRabbitMQ.ini host.ini local.ini; do
    test -r "$config/$file"
    ln -s "$config/$file" "$stage/$file"
done

printf '%s\n' "$checksum" > "$stage/PACKAGE_SHA256"
if [[ -d "$release" ]]; then
    # A published version must always identify the same package.
    [[ "$(cat "$release/PACKAGE_SHA256")" == "$checksum" ]]
else
    mv -T "$stage" "$release"
fi

ln -s "$release" "$qa/.next-release"
mv -Tf "$qa/.next-release" "$qa/current"
mv -T "$qa/processing" "$qa/last-installed"
printf 'Installed ApplyWeek frontend %s on QA\n' "$version"
