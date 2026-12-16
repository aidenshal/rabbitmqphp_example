# ApplyWeek release overview

Generate one offline HTML file on Server 1 from the checkout containing the [release tool](releases.md). Use the account that owns the QA packages. The HTML file contains its own styles, JavaScript, and skyline. It needs no web server.

```bash
python3 -B deploy/console.py --output "$HOME/ApplyWeek-Release.html"
```

For the course certificate, pass a readable copy of the verified **public** certificate. The following example assumes that copy is in the release owner's home directory. Keep the private key in its existing protected directory.

```bash
python3 -B deploy/console.py --certificate "$HOME/site.crt" --output "$HOME/ApplyWeek-Release.html"
```

On your Mac, copy and open the snapshot.

```bash
scp aiden_shal@192.168.64.7:ApplyWeek-Release.html ~/git_codex/
open ~/git_codex/ApplyWeek-Release.html
```

## What to demonstrate

1. Show the timestamp and highest version in the package folder. A checked build passed the release tool's archive checks. Versions through 1.0.11 predate the separate checksum files.
2. Show QA serving the same version it has installed. The tool checks the login page, the version endpoint, the signed-out planner redirect for newer builds, and the deployed files. The approval step additionally requires a matching version and SHA-256 in the QA approval record.
3. Click each abbreviated SHA-256 to copy the full value. Identical values mean the two packages have the same bytes. The Production stage also requires a verified HTTPS response from sample.test. The HTTP fallback can display the old Production site while HTTPS is unavailable.
4. Filter the history by site. Only validated metadata is included. Free-form reasons stay on Server 1. The commands panel offers checks and context-specific actions. Copying a command has no effect until someone runs it in a terminal.
5. Regenerate and copy the snapshot after any change. The report is a point-in-time view. Account tests, actual job searches, user isolation and approval remain separate [release steps](releases.md).

The generator uses loopback connections to QA on port 8083 and Production on ports 443 and 80. It sends no credentials, does not follow redirects and never skips certificate verification. The report is written privately outside the site. Keep it out of the public document root.

Run `python3 -B tests/console_test.py` to check approval, promotion, rollback, stale files, unavailable HTTPS and omission of free-form log notes in temporary directories.

### Automatic refresh on Server 1

From ~/git/applyweek-rollout run `bash deploy/hosts/report.sh` as the release owner. The user-level timer updates the private file every two minutes while the operator's user service manager runs. It selects the local public certificate when available. This does not open a listening port or turn on automatic promotion. To pause it use `systemctl --user disable --now applyweek-report.timer`.

On the Mac run `bash ~/git_codex/ApplyWeek/deploy/refresh.sh` and reopen ~/git_codex/ApplyWeek-Release.html. The script asks Server 1 for a new snapshot and replaces the local file only after a successful transfer.
