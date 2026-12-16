# Optional Apache standby on Server 1

Two Apache processes stay warm on loopback ports 9101 and 9102. Both use the current Production release. The public Apache gateway handles HTTPS. The monitor requests the login page on both processes every three seconds. Two consecutive failed checks move new requests to the healthy process. The recovered process stays on standby. A request in flight can still fail during a switch.

This covers one web process failing. The host, public gateway, release files, monitor, broker and database remain shared dependencies. Losing Server 1 takes both processes down. Show this distinction in the demo and discuss [standby limits](standby.md).

The monitor runs as the system account applyweek-router. It writes only the active role name under /run/applyweek-route-map. The installer checks that www-data can read this file and cannot change its directory before enabling proxy rules. Keeping this public route separate from credentials lets Apache use the decision without granting it control over the monitor.

## Practice without affecting users

On Server 1, from the reviewed checkout, run as the ordinary account.

```bash
python3 -B tests/pair_lab.py
```

The lab starts three temporary Apache instances on private high ports. It checks the TLS certificate, rendered PHP, a test Secure cookie, query strings, helper access and a release switch. It stops only its own temporary processes. Watch the route change from one to two and back on the same address. The lab invokes the monitor directly, so each simulated failure needs two checks. It never signs in, changes systemd or contacts a broker.

## Optional installation

First finish [direct HTTPS](https.md) on Server 1 and confirm normal login and logout. Review the installer and units. Use a window when no frontend release is in progress.

```bash
sudo bash deploy/pair/install.sh
```

The installer requires a working direct TLS site and free origin ports. It starts the origins and monitor, checks both private sites, loads the optional gateway rules and verifies a routed HTTPS response. It enables boot startup after the checks pass. The public site remains the same URL. On failure it removes routing and checks direct HTTPS before stopping the pair. An existing pair is left alone.

```bash
systemctl is-active apache2 applyweek-origin@9101 applyweek-origin@9102 applyweek-router
cat /run/applyweek-route-map/routes
curl -fsS --noproxy '*' --resolve sample.test:443:127.0.0.1 --cacert /etc/applyweek/site.crt \
  -D - -o /dev/null https://sample.test/login.php | grep -Ei '^HTTP|^X-ApplyWeek-Origin:'
```

The origin header identifies the process that served this request. Use the lab to demonstrate failure. Test a real sign-in and sign-out through the gateway separately. Confirm the session cookie has the Secure flag without displaying its value. The login check alone cannot verify the database.

## Return to direct TLS

Only use this for an installed pair. Keep both processes running until direct HTTPS has been checked. The first command preserves the rules and refuses to overwrite an existing backup.

```bash
sudo mv -nT /etc/applyweek/web-routing.conf /etc/applyweek/web-routing.conf.disabled
sudo test ! -e /etc/applyweek/web-routing.conf && sudo apache2ctl configtest && sudo systemctl reload apache2
```

Repeat the curl check. Confirm HTTP 200 and no origin header. Only after that succeeds, remove the boot dependency and stop the extra processes.

```bash
sudo mv -nT /etc/systemd/system/apache2.service.d/80-applyweek-pair.conf /etc/systemd/system/apache2.service.d/80-applyweek-pair.conf.disabled
sudo test ! -e /etc/systemd/system/apache2.service.d/80-applyweek-pair.conf && sudo systemctl daemon-reload && sudo systemctl disable --now applyweek-router.service applyweek-origin@9101.service applyweek-origin@9102.service
```

Keep the disabled files for review. If direct HTTPS cannot be verified, leave both origins up and inspect the Apache journal before changing services.
