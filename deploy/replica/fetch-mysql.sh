#!/bin/bash
# Stage a private Ubuntu 24.04 MySQL 8.4 runtime. Never install packages or start services.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
unset LD_PRELOAD LD_LIBRARY_PATH MYSQL_HOME MYSQL_PWD APT_CONFIG
umask 077
die() { echo "STOP $*" >&2; exit 1; }
[[ $EUID != 0 ]] || die 'Run as the ordinary operator, without sudo.'
. /etc/os-release
[[ $ID == ubuntu && $VERSION_ID == 24.04 && $(dpkg --print-architecture) == amd64 ]] ||
    die 'This build targets Ubuntu 24.04 amd64 only.'
for program in python3 curl gpgv apt-get dpkg-deb ldd; do
    command -v "$program" >/dev/null || die "Missing prerequisite $program"
done
here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$HOME/.cache"
cache="$HOME/.cache/applyweek-mysql84"
work=$(mktemp -d "$HOME/.cache/.mysql84.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$work/out/root" "$work/debs" "$work/keys"
cd "$work"
export GNUPGHOME="$work/keys" MYSQL_TEST_LOGIN_FILE=/nonexistent
python3 -IB "$here/mysql-packages.py"
root="$work/out/root"
for package in debs/*.deb; do dpkg-deb -x "$package" "$root"; done
base="$root/usr"
lib="$base/lib/x86_64-linux-gnu"
binaries=("$base/sbin/mysqld" "$base/bin/mysql" "$base/bin/mysqldump")
for file in "${binaries[@]}"; do [[ -x $file ]] || die "Missing executable $file"; done

# Use a fresh Ubuntu-signed index only if the host lacks a runtime library.
# APT_CONFIG is read before the system configuration, so host hooks and sources stay out.
private_apt() {
    mkdir -p apt/{empty,lists/partial,cache/archives/partial,logs,downloads}
    local apt_dir="$work/apt"
    cat > apt/apt.conf <<EOF
Dir::Etc::parts "$apt_dir/empty";
Dir::Etc::main "$apt_dir/no-main";
Dir::Etc::sourcelist "$apt_dir/ubuntu.list";
Dir::Etc::sourceparts "$apt_dir/empty";
Dir::State::lists "$apt_dir/lists";
Dir::Cache "$apt_dir/cache";
Dir::Log "$apt_dir/logs";
Acquire::Languages "none";
Acquire::Retries "2";
APT::Update::Error-Mode "any";
EOF
    echo 'deb [arch=amd64 signed-by=/usr/share/keyrings/ubuntu-archive-keyring.gpg] https://archive.ubuntu.com/ubuntu noble main universe' > apt/ubuntu.list
    export APT_CONFIG="$apt_dir/apt.conf"
    apt-get -q update
}

missing() {
    LD_LIBRARY_PATH="$lib" ldd "${binaries[@]}" | awk '/=> not found/ {print $1}' | sort -u
}
for attempt in 1 2 3; do
    needs=$(missing)
    [[ -n $needs ]] || break
    packages=()
    for name in $needs; do
        case "$name" in
            libaio.so.1t64) packages+=(libaio1t64) ;;
            libmecab.so.2) packages+=(libmecab2) ;;
            libnuma.so.1) packages+=(libnuma1) ;;
            libtirpc.so.3) packages+=(libtirpc3t64) ;;
            libtinfo.so.6) packages+=(libtinfo6) ;;
            libgssapi_krb5.so.2) packages+=(libgssapi-krb5-2) ;;
            libkrb5.so.3) packages+=(libkrb5-3) ;;
            libsasl2.so.2) packages+=(libsasl2-2) ;;
            *) die "Review missing prerequisite $name" ;;
        esac
    done
    if [[ $attempt == 1 ]]; then private_apt; fi
    (cd apt/downloads && apt-get -q download "${packages[@]}")
    for package in apt/downloads/*.deb; do dpkg-deb -x "$package" "$root"; done
done
[[ -z $(missing) ]] || die 'Runtime libraries are incomplete.'
mapfile -t messages < <(find "$base/share" -path '*/english/errmsg.sys' -type f)
[[ ${#messages[@]} == 1 ]] || die 'Expected one English server message catalog.'
lcdir=${messages[0]%/english/errmsg.sys}
mapfile -t plugins < <(find "$base/lib" -type d -path '*/mysql/plugin')
[[ ${#plugins[@]} == 1 ]] || die 'Expected one MySQL plugin directory.'
plugin=${plugins[0]}
# Scope this library path to the private binaries, never the system linker.
for file in "${binaries[@]}"; do
    line=$(LD_LIBRARY_PATH="$lib" "$file" --no-defaults --version)
    [[ "$line" =~ [[:space:]]8\.4\.[0-9]+ ]] || die 'Unexpected MySQL version'
    echo "${line//$root/}"
done
LD_LIBRARY_PATH="$lib" "$base/sbin/mysqld" --no-defaults --validate-config \
    --basedir="$base" --datadir="$work" --lc-messages-dir="$lcdir" \
    --plugin-dir="$plugin" --skip-networking --mysqlx=OFF --secure-file-priv=NULL
{
    printf 'basedir=%s\n' "$cache/root/usr"
    printf 'lc-messages-dir=%s\n' "$cache/root${lcdir#"$root"}"
    printf 'plugin-dir=%s\n' "$cache/root${plugin#"$root"}"
    printf 'library-dir=%s\n' "$cache/root/usr/lib/x86_64-linux-gnu"
} > out/paths.txt
(cd debs && sha256sum *.deb) > out/packages.sha256
if [[ -d apt/downloads ]]; then
    (cd apt/downloads && sha256sum *.deb) >> out/packages.sha256
fi
if [[ -e "$cache" || -L "$cache" ]]; then
    [[ -d "$cache" && ! -L "$cache" ]] && diff -qr --no-dereference out "$cache" >/dev/null ||
        die "A different cache exists at $cache. Keep it intact and review it."
else
    mv -Tn out "$cache"
    [[ ! -e out ]] || die 'Another process created the cache first.'
fi
cat "$cache/paths.txt"
echo 'PASS verified and staged MySQL 8.4. No server was started.'
