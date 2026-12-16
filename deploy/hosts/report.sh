#!/bin/bash
set -eu
cd "$(dirname "$0")/../.."
[[ $(hostname -s) == it490server && $(id -un) == aiden_shal ]]
[[ $PWD == "$HOME/git/applyweek-rollout" ]]
units=$HOME/.config/systemd/user
mkdir -p "$units"
for name in applyweek-report.service applyweek-report.timer; do
    install --backup=numbered -m 0644 "systemd/user/$name" "$units/$name"
done
systemctl --user daemon-reload
systemctl --user start applyweek-report.service
systemctl --user enable --now applyweek-report.timer
systemctl --user list-timers applyweek-report.timer --no-pager
