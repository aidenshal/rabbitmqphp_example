#!/bin/bash
# Read-only classroom checks for 1.0.12. No SSH secrets or browser session required here.
set -euo pipefail
cd "$(dirname "$0")/../.."
folder=$PWD
certs=${1:?Pass the directory holding the three verified public certificates}
dns=${2:?Pass the private service DNS name}
uid=$(id -u)
echo "ApplyWeek | current status for 1.0.12"
date -u '+%Y-%m-%d %H:%M UTC'
echo "Signed-out pages and certificate checks"
python3 -IB deploy/standby/gateway/verify_entry.py "$certs" "$dns"
remote() {
    local n=$1 account socket role candidate
    local names
    local options=(-o BatchMode=yes -o StrictHostKeyChecking=yes -o UpdateHostKeys=no
        -o ConnectTimeout=10 -o ClearAllForwardings=yes -o ServerAliveInterval=10 -o ServerAliveCountMax=2)
    case "$n" in
        1) account=aiden_shal@192.168.64.7; names=(frontend web-maint) ;;
        2) account=aiden_shal@192.168.64.9; names=(backend seed) ;;
        3) account=aidens@100.95.194.75; names=() ;;
        4) account=aiden@100.86.153.21; names=() ;;
    esac
    if [[ "$n" -lt 3 ]]; then
        socket=""
        for role in "${names[@]}"; do
            candidate="/tmp/applyweek-$role-$uid"
            if [[ -S "$candidate" && -O "$candidate" ]] && ssh -S "$candidate" -O check "$account" >/dev/null 2>&1; then
                socket=$candidate
                break
            fi
        done
        if [[ ! "$socket" ]]; then echo 'Reconnect using ~/git_codex/ApplyWeek-Connect.command first.' >&2; return 1; fi
        options+=(-S "$socket")
    fi
    echo
    echo "Server $n"
    for check in deploy/hosts/role_check.py deploy/standby/check.py; do
        ssh "${options[@]}" "$account" '/usr/bin/python3 -IB -' < "$folder/$check"
    done
}
for machine in 1 2 3 4; do remote "$machine"; done
echo
echo 'PASS current service and signed-out checks. Failover, signed-in behavior and password formats are separate.'
