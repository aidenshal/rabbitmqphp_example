#!/bin/bash
# Run as aiden_shal on Server 1. Every step works on a single package.
set -euo pipefail
cd "$(dirname "$0")/../.."
[[ $(id -un) == aiden_shal && $(hostname -s) == it490server ]]
qa=$HOME/applyweek-deploy/qa
version=${2:-}
release() { python3 -B deploy/release.py "$@"; }
report() {
    tls=()
    if [[ -r /etc/applyweek/site.crt ]]; then tls=(--certificate /etc/applyweek/site.crt); fi
    python3 -B deploy/console.py "${tls[@]}"
}
if [[ ${1:-} == report ]]; then report; exit; fi
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo 'Supply the release number.'; exit 2; }
case "$1" in
    build)
        [[ -z $(git status --porcelain) && ! -e $qa/request && ! -e $qa/processing ]]
        systemctl is-active --quiet applyweek-qa-install.path
        release build "$version" HEAD
        # Install the exact watcher script. Keep older installer versions beside it.
        install -m 0700 --backup=numbered deploy/release.py "$qa/../release.py"
        install -m 0700 --backup=numbered deploy/qa/install.sh "$qa/install.sh"
        ;;
    qa)
        dev=$HOME/applyweek-deploy/dev
        cmp "$dev/smoke-passed" "$dev/last-installed"
        grep -Fqx "$version $(sha256sum "$HOME/applyweek-packages/applyweek-frontend-$version.tar.gz" | cut -c1-64)" "$dev/smoke-passed"
        php tools/readiness.php qa
        release request "$version"
        for attempt in {1..60}; do
            if [[ $(curl -fs --max-time 2 http://127.0.0.1:8083/version.txt || true) == "$version" && ! -e $qa/request && ! -e $qa/processing ]]; then break; fi
            sleep 1
        done
        [[ $(curl -fsS http://127.0.0.1:8083/version.txt) == "$version" ]]
        if ! python3 -B tests/live_smoke.py qa --version "$version" --run; then
            release reject "$version" "QA account workflow failed"
            exit 1
        fi
        cp "$qa/last-installed" "$qa/smoke-passed"
        printf '%s QA PASS - populated job and account checks passed\n' "$version" >> "$qa/test-results.txt"
        ;;
    approve)
        cmp "$qa/smoke-passed" "$qa/last-installed"
        release approve "$version"
        ;;
    promote)
        [[ -r /etc/applyweek/site.crt ]]
        cmp "$qa/smoke-passed" "$qa/last-installed"
        release promote "$version"
        if ! python3 -B tests/live_smoke.py prod --ca /etc/applyweek/site.crt --version "$version"; then
            release rollback "$version" "HTTPS checks failed"
            python3 -B tests/live_smoke.py prod --ca /etc/applyweek/site.crt
            exit 1
        fi
        ;;
    rollback)
        release rollback "$version" "${3:?Give the observed symptom}"
        python3 -B tests/live_smoke.py prod --ca /etc/applyweek/site.crt
        ;;
    *) echo 'Use build, qa, approve, promote, rollback or report.'; exit 2 ;;
esac
report
