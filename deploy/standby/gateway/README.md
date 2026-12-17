# One private address for ApplyWeek

The Tailscale Service is `svc:applyweek` on `tcp:443`, with IPv4 TailVIP `100.119.222.239`. Confirm these values in the admin console before installation. The TailVIP is the shared address a student can bookmark. The existing Server 1 address `100.86.240.7` stays separate. Bookmarks and session cookies for that address do not automatically move to another hostname.

A browser opens one TLS connection through a Tailscale TCP forwarder to HAProxy on `127.0.0.1:9444`. HAProxy checks the Host header, opens a second verified TLS connection to the selected origin, and returns the response. Neither proxy path automatically retries a request. A connection loss after a form submission can leave the outcome unknown. Check the saved result before submitting the form again. [The proxy template](haproxy.cfg.in) permits the app's relative login and planner redirects and blocks absolute redirects to internal addresses. Session cookies remain on the shared address.

| Host | Default destination | Optional local destination |
| --- | --- | --- |
| Server 1 | Original HTTPS at 100.86.240.7 with the pinned certificate and name sample.test | None |
| Server 4 | The same verified Server 1 HTTPS origin | Private Apache at 127.0.0.1 port 9443 with its own pinned localhost certificate |

Two advertised hosts provide two entrances. Both initially depend on Server 1. Losing Server 1 while both gateways still point there can interrupt service. The Server 4 route requires a separate operator decision and a working backend. Staging and the login checks do not demonstrate host failover.

## Stage the listeners without advertising

1. Use a reviewed local checkout on Server 1 and Server 4. Keep Server 1's existing public certificate at `/etc/applyweek/site.crt`. On Server 4, obtain only that public file through an authenticated channel. The installer verifies its SHA-256 fingerprint and copies just the certificate. Server 4 also needs the [private web origin](../web/README.md).
2. Use the pinned Ubuntu package for the host's architecture. [package.py](package.py) extracts the single binary. It checks its SHA-256 digest, version, OpenSSL and Lua support. All required shared libraries must already be installed. Check the binary with `ldd` if needed. Avoid starting Ubuntu's default HAProxy service on these machines.
3. Run from the project root. Substitute the actual local paths. Check that the printed name matches the Service in the admin console. Stop on any error. Do not reissue or overwrite mismatched certificates automatically.

```bash
sudo /usr/bin/python3 -IB deploy/standby/gateway/package.py /absolute/path/to/haproxy.deb
dns="applyweek.$(tailscale status --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["MagicDNSSuffix"])')"
printf '%s\n' "$dns"
primary=/etc/applyweek/site.crt
# On Server 4, set primary to the authenticated copy of the Server 1 public certificate.
sudo /usr/bin/python3 -IB deploy/standby/gateway/install.py stage "$primary" "$dns"
python3 -IB deploy/standby/gateway/install.py status "$dns"
systemctl is-active applyweek-gateway.service
```

[install.py](install.py) checks the service identity and origin certificates, validates the rendered configuration with HAProxy, and enables only [the dedicated loopback unit](applyweek-gateway.service). Status checks the listening address and opens the login page twice using the service's DNS and IPv4 certificate identities. These requests stay on the local listener. Neither Tailscale policy nor the active site's routes change. The Server 4 checker files are staged but its timer remains inactive.

Each host generates an independent 90-day self-signed leaf for the same Service DNS and TailVIP. Only distribute `/etc/applyweek-gateway/service.crt` and verify both SHA-256 fingerprints over an authenticated channel. The two `service.pem` files contain different private keys. They remain root-only and reach HAProxy through systemd credentials. Configure explicit trust for both public leaves on authorized clients before use. If either leaf is missing or a browser warns about trust, stop. Never bypass certificate verification. Schedule reviewed certificate rotation before expiration. The installer intentionally stops if existing files differ. A new Server 1 origin certificate requires both gateways to receive a reviewed replacement pin.

## Shared address setup for a fresh installation

The classroom service already has two approved hosts. Do not rerun provisioning during a demonstration. These are separate operator steps for a fresh setup after approval. Review existing Tailscale Serve settings and access policies first. Both hosts must have a tag-based identity, and the agreed users must have access to the Service on TCP 443. Avoid changing device identities or SSH permissions during an active remote session. Follow [Tailscale Services setup, host approval and draining](https://tailscale.com/docs/features/tailscale-services). Verify client support for the Service route, especially on older Linux clients.

On each approved service host, check `tailscale serve status --json` for existing endpoints. For an unused service mapping, the following explicit command advertises the host. A pre-existing auto-approval policy could make it live immediately. Review that policy before running the command. The raw TCP mapping keeps the classroom certificate on the gateway.

```bash
sudo tailscale serve --service=svc:applyweek --tcp=443 tcp://127.0.0.1:9444
tailscale serve status --json
```

A network administrator should review and approve each advertisement separately. Keep the existing Production address available. From a different authorized device with both verified public leaves in a trust bundle, check the Service login page and allow the user to enter credentials privately. Never share passwords or cookie headers. A direct origin login alone does not validate the shared address.

```bash
curl -q --noproxy '*' --cacert /path/to/verified-service-leaves.pem -fsS \
    -o /dev/null -w 'Login HTTP %{http_code}\n' https://100.119.222.239/login.php
```

For an approved removal, first drain the affected endpoint with `sudo tailscale serve drain svc:applyweek`. Allow active connections to finish, then remove only its mapping with `sudo tailscale serve --service=svc:applyweek --tcp=443 off`. Avoid resetting all Serve settings. Check the remaining advertised hosts before relying on the shared address.

## Server 4 route control

These commands are reserved for a later approved handoff. Do not use them to test staging. The original Server 1 service host can still serve requests independently. Drain any route that cannot safely reach the intended writer before directing users to a different origin.

1. Confirm the active writer, fencing, replication status and serving worker outside this gateway. The readiness request is also supported by an observer, so a probe alone cannot authorize writes. Stop any observation-only worker on the serving queue. Verify that the Server 4 site's actual `rabbitMQLib.inc` resolves to `/etc/applyweek-ha/client/rabbitMQLib.inc`. The [connector](../web/connect.py) has already installed this link in the classroom setup.
2. Only then may an operator enable `applyweek-gateway-check.timer` and explicitly run `sudo /usr/bin/python3 -IB /etc/applyweek-gateway/health.py authorize-active` on Server 4. This checks the private HTTPS login form and requires a [fresh serving proof](../worker/README.md) under the web identity. A normal planner response cannot authorize a route. Changing the writer or epoch invalidates renewal. The root-owned selection and freshness files live in `/run`. [The timer](applyweek-gateway-check.timer) only refreshes readiness for an existing authorization.
3. [The route selector](route.lua) reads those small files every second. A missing selection means original routing. A local selection with stale readiness, an invalid marker or a failed check blocks traffic with HTTP 503. HAProxy also checks each site's login form every five seconds. A failed local origin cannot receive requests when HAProxy marks it down. Readiness lasts at most 45 seconds plus the selector's refresh interval. The process does not move requests between origins after an error.
4. After separately verifying the original path and approving its return, `sudo /usr/bin/python3 -IB /etc/applyweek-gateway/health.py original` selects Server 1 again. A reboot also clears volatile authorization and restores the default. Plan that behavior before restarting Server 4. This gateway cannot promote a database or issue a writer permit.

## Offline review

Run `python3 -IB deploy/standby/gateway/test_gateway.py` and `luac -p deploy/standby/gateway/route.lua`. The static checks do not open a listener, make a request, create a marker, or simulate a host failure. Review [HAProxy configuration](https://docs.haproxy.org/3.2/configuration.html) and its [Lua API](https://www.arpalert.org/src/haproxy-lua-api/3.0/index.html) when upgrading.

## Verify the two public certificates together

The first two unadvertised gateways shared the same self-signed subject. OpenSSL could verify either certificate alone but selected the wrong issuer when both leaves were in one file. The installer now uses a separate organizational unit per host. [The one-time correction](distinct_leaf.py) only accepts the original Server 4 test fingerprint, checks the new pair, and restores the earlier leaf on a failed health check. It is unnecessary for new installations.

Use copies of the two verified public certificates in a private review directory. This example does not install a system trust root.

```bash
cat Server-1.crt Server-4.crt > ApplyWeek-HTTPS.crt
openssl verify -purpose sslserver -verify_ip 100.119.222.239 -CAfile ApplyWeek-HTTPS.crt Server-1.crt Server-4.crt
```

Run `python3 -IB deploy/standby/gateway/check_pages.py` from the reviewed checkout on each web host. This sends seven signed-out requests to the local gateway. Server 4 also checks seven requests directly against the independent Apache copy. A login form and protected redirects do not test a signed-in path.
