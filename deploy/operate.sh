#!/bin/bash
# Mac operator commands. Each host asks for its own sudo password in Terminal.
set -euo pipefail
cd "$(dirname "$0")/.."
action=${1:-help}
version=${2:-1.0.12}
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || exit 2
branch=review/applyweek
if [[ $action != replica-check ]]; then tip=$(git rev-parse "$branch"); fi
remote() {
    local dest folder socket=
    folder=applyweek-rollout
    case "$1" in
        1) dest=aiden_shal@192.168.64.7; socket=/tmp/applyweek-frontend-$(id -u)
           if [[ $action == verify && ! -S $socket ]]; then socket=/tmp/applyweek-web-maint-$(id -u); fi ;;
        2) dest=aiden_shal@192.168.64.9; socket=/tmp/applyweek-backend-$(id -u)
           if [[ ( $action == replica-check || $action == verify ) && -S /tmp/applyweek-seed-$(id -u) ]]; then
               socket=/tmp/applyweek-seed-$(id -u)
           fi ;;
        3) dest=aidens@100.95.194.75 ;;
        4) dest=aiden@100.86.153.21; folder=applyweek-collector-fix ;;
        *) exit 2 ;;
    esac
    opts=(-o StrictHostKeyChecking=yes -o UpdateHostKeys=no -o ClearAllForwardings=yes -o ConnectTimeout=10)
    if [[ -n $socket && -S $socket ]]; then opts+=(-S "$socket"); fi
    echo "Server $1" >&2
    # The installed health checkers are independent of the rollout checkout.
    if [[ $action == replica-check ]]; then
        ssh "${3:--t}" "${opts[@]}" "$dest" "set -e; $2"
        return
    fi
    ssh "${3:--t}" "${opts[@]}" "$dest" "set -e; cd ~/git/$folder; test \"\$(git rev-parse HEAD)\" = $tip || { echo 'Review revisions differ. Stop and synchronize.'; exit 1; }; test -z \"\$(git status --porcelain)\"; $2"
}
legacy_only='marker=/var/lib/applyweek-primary-ready
    if [ -e "$marker" ] || [ -L "$marker" ]; then
        echo "The old Server 2 receiver is retired. Use replica-check." >&2
        exit 1
    fi'

check_replica() {
    local checkpoint pattern='^(prod-bin\.[0-9]{6,}) ([0-9]+)$'
    # Keep interactive sudo prompts visible. Only the last line goes to Server 3.
    check_output=$(mktemp "${TMPDIR:-/tmp}/applyweek-check.XXXXXXXX")
    trap 'rm -f -- "$check_output"' EXIT
    remote 2 '
        marker=/var/lib/applyweek-primary-ready
        if [ -L "$marker" ]; then exit 1
        elif [ -f "$marker" ]; then
            sudo /usr/bin/python3 -IB /etc/applyweek-hsb/primary.py status
        elif [ ! -e "$marker" ]; then
            sudo /usr/bin/python3 -IB /etc/applyweek-hsb/production_copy.py --compare
            echo "Local comparison complete"
        else exit 1
        fi' | tee "$check_output"
    checkpoint=$(tail -n 1 "$check_output")
    checkpoint=${checkpoint%$'\r'}
    if [[ $checkpoint == "Local comparison complete" ]]; then return; fi
    # Only a binary log filename and numeric position may enter the SSH command.
    if [[ $checkpoint =~ $pattern ]]; then
        remote 3 "sudo /usr/bin/python3 -IB /etc/applyweek-receiver/receiver.py status ${BASH_REMATCH[1]} ${BASH_REMATCH[2]}"
    else
        echo 'Invalid Production checkpoint. Check Server 2.' >&2
        return 1
    fi
}
web="bash deploy/hosts/web.sh"
package="~/applyweek-packages/applyweek-frontend-$version.tar.gz"
case "$action" in
    verify) source deploy/verify.sh ;;
    replica-install)
        remote 2 "$legacy_only
            sudo /usr/bin/python3 -IB deploy/db/standby.py install" ;;
    replica-shutdown-check)
        remote 2 "$legacy_only
            sudo /usr/bin/python3 -IB deploy/db/standby.py check-shutdown" ;;
    replica-check)
        check_replica
        exit 0 ;;
    finish) source deploy/finish.sh ;;
    status)
        remote 1 'systemctl is-active applyweek-dev-web applyweek-qa-web applyweek-qa-install.path apache2; systemctl --user is-active applyweek-report.timer; for e in dev qa; do php tools/readiness.php "$e" || echo "Hold $e"; done'
        remote 2 'systemctl is-active applyweek-backend-dev applyweek-backend-qa applyweek-backend mysql; for e in dev qa prod; do php tools/planner_access.php "$e" || true; done'
        remote 3 'systemctl is-active rabbitmq-server applyweek-{dev,qa,prod}-logwriter; wc -l /var/log/applyweek/{dev,qa,prod}/events.jsonl; systemctl is-active applyweek-snapshots.timer || echo "Snapshots pending"'
        remote 4 'systemctl list-timers --all --no-pager "applyweek-collector*"'
        ;;
    prepare)
        # Run once before Dev. Keep Production on the original website version.
        remote 2 'sudo bash deploy/hosts/worker.sh dev'
        remote 1 'sudo bash deploy/https/install.sh'
        ;;
    logs)
        remote 3 'test -s ~/.config/applyweek/incoming/web.json && test -s ~/.config/applyweek/incoming/worker.json && test -s ~/.config/applyweek/incoming/source.json && test -s ~/.config/applyweek/incoming/collector.json || { echo "Broker setup files are not staged"; exit 1; }; sudo bash deploy/hosts/broker.sh'
        for id in 1 2 4; do remote "$id" 'sudo bash deploy/hosts/mirror.sh'; done
        ;;
    dev)
        remote 1 "test -f $package"
        remote 4 'sudo bash deploy/hosts/collector.sh dev'
        remote 1 "sudo bash deploy/hosts/dev.sh $version"
        ;;
    qa)
        remote 1 "test -f $package; cd ~/applyweek-deploy/dev; cmp smoke-passed last-installed; grep -Fqx \"$version \$(sha256sum $package | cut -c1-64)\" smoke-passed"
        remote 2 'sudo bash deploy/hosts/worker.sh qa'
        remote 4 'sudo bash deploy/hosts/collector.sh qa'
        remote 1 "$web qa $version"
        ;;
    approve)
        remote 1 "$web approve $version"
        ;;
    production)
        # Check release evidence before allowing any Production database work.
        # Older rollout trees always target the shared mysql.service socket.
        remote 2 'if test -f /var/lib/applyweek-primary-ready; then
            grep -Fq /var/lib/applyweek-primary-ready deploy/db/install.py &&
            grep -Fq /run/applyweek-hsb/mysql.sock deploy/db/install.py ||
                { echo "Update the reviewed rollout checkout for the dedicated primary first." >&2; exit 1; }
            php tools/planner_access.php prod
        fi' -T
        remote 1 "test -r /etc/applyweek/site.crt; cd ~/applyweek-deploy/qa; cmp last-good last-installed; cmp last-good smoke-passed; grep -Fqx \"$version \$(sha256sum $package | cut -c1-64)\" last-good"
        remote 1 "python3 -B deploy/release.py stage-prod $version"
        remote 2 'sudo bash deploy/hosts/worker.sh prod'
        remote 4 'sudo bash deploy/hosts/collector.sh prod'
        remote 1 "sudo bash deploy/hosts/check-prod.sh $version; $web promote $version"
        ;;
    standby)
        remote 1 'sudo bash deploy/pair/install.sh'
        ;;
    *)
        echo 'Use bash deploy/operate.sh STEP [version]. Default release is 1.0.12.'
        echo 'replica-install  Install the original local receiver before migration only'
        echo 'replica-check    Verify the Server 3 checkpoint or compare the original Server 2 copy'
        echo 'verify     Check the installed release, web pair, workers, timers and TLS without submitting forms'
        echo 'finish     Run all release stages with conditional approval after Dev, QA and log checks'
        echo 'status     Read the current state and refresh the private report'
        echo 'prepare    Back up and migrate Dev, switch its worker, then enable Apache TLS'
        echo 'logs       Install the broker and three mirror timers after account staging'
        echo 'dev        Import jobs, activate Dev and run the two-student check'
        echo 'qa         Verify Dev, migrate QA, import jobs, install and test the same package'
        echo 'approve    Record human acceptance of the tested QA release'
        echo 'production Promote only after explicit sign-off, verified QA and HTTPS'
        echo 'standby    Enable the second local Apache process after direct HTTPS works'
        exit 0 ;;
esac
bash deploy/refresh.sh
