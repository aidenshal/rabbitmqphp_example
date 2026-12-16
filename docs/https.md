# HTTPS on Server 1

The class site uses a 90-day self-signed certificate for `sample.test`, `www.sample.test`, `192.168.64.7` and `100.86.240.7`. The certificate covers both IP addresses. Network rules determine which routes work. A browser can display a warning until it trusts this certificate. The installer leaves client trust settings, DNS and firewall rules unchanged.

The guided rollout uses the existing Tailscale route to `https://100.86.240.7/login.php` on the Mac. On this setup the VM interface blocks direct requests to port 443 from the Mac. Do not disable the firewall. Verify with the public certificate in the parent folder.

```bash
curl -q --noproxy '*' --cacert ../ApplyWeek-site.crt -fsS https://100.86.240.7/version.txt
```

## Rehearse

On Server 1 from the reviewed checkout, run as a regular user.

```bash
python3 -B tests/https_lab.py
```

This test starts Apache on temporary loopback ports. It checks redirected URLs, certificate names, PHP, styles, protected files and a same-URL process takeover. It keeps the live Apache configuration untouched.

## Enable HTTPS

Start with the original 1.0.10 site as the sole enabled site. Check there is no release in progress. To switch the web server over without promoting a new package, run on Server 1.

```bash
sudo bash deploy/https/install.sh
```

The installer creates `/srv/applyweek/prod/published/current` pointing to the existing 1.0.10 release. This is the stable path used by the [release tool](releases.md). It generates the certificate and private key in a root-only directory the first time, enables Apache TLS, checks the configuration and reloads Apache. It checks all three redirect targets, version numbers and the login form. Repeating the command keeps the existing key and current release. If the switch fails, it attempts to restore the previous Apache site and reload it. The private certificate directory and publication link stay available for a retry.

The original `001-sample.conf` and numbered release stay in place. Check `sudo apache2ctl -S`, `sudo apache2ctl configtest` and `sudo journalctl -u apache2 -n 25` after a failure. Resolve the problem before promoting any new release. If the class site addresses change or the certificate approaches expiry, schedule a certificate replacement and repeat verification on the demonstration computer.

## Verify

On Server 1, use the version currently served. The December 16 release is 1.0.12.

```bash
python3 -B tests/live_smoke.py prod --url https://192.168.64.7 --ca /etc/applyweek/site.crt --version 1.0.12
```

The [smoke test](live-smoke.md) uses GET requests only in Production. For a Mac check, copy only the public certificate over a known SSH connection. Keep the private key on Server 1.

```bash
scp aiden_shal@192.168.64.7:/etc/applyweek/site.crt ~/applyweek-site.crt
openssl x509 -in ~/applyweek-site.crt -noout -fingerprint -sha256 -enddate
```

Compare the fingerprint with the one printed by the installer before using this file. Then check the actual network path.

```bash
curl -q --noproxy '*' -sSI http://100.86.240.7/login.php
curl -q --noproxy '*' --cacert ~/applyweek-site.crt -sSI https://100.86.240.7/login.php
```

Expect HTTP 308 followed by HTTPS 200. Before a demo, check login with an approved test account, verify the session cookie has Secure and HttpOnly set without displaying its value, then check logout. If you need HTTPS on an external interface, separately confirm that the approved network policy permits port 443.

See [Apache TLS examples](https://httpd.apache.org/docs/2.4/ssl/ssl_howto.html).
