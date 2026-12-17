# Standby HTTPS origin on Server 4

The new Apache process serves the approved 1.0.12 website on `https://127.0.0.1:9443`. Only processes on Server 4 can reach that listener. The service has its own account, runtime files and local certificate. It cannot read the collector's home directory. No global Apache site or shared Tailscale route is enabled by this installer.

## Inspect the private origin

Run on Server 4 from the staged checkout as the regular operator.

```bash
systemctl is-active applyweek-standby-web.service
python3 -IB deploy/standby/web/install.py status
curl -q --noproxy '*' --cacert /etc/applyweek-standby/web/site.crt -fsS https://127.0.0.1:9443/version.txt
```

The status command checks which address Apache listens on, verifies the TLS certificate, reads the release version, checks both rendered forms, confirms three signed-out redirects and checks that PHP helpers cannot be fetched directly. No records are created. Account requests, external routing and takeover require separate verification.

## Prepare a new private origin

The host needs Apache binaries, the matching mod_php and CLI packages, the PHP AMQP and sodium extensions, OpenSSL and /etc/mime.types. The package path is `/home/aiden/applyweek-packages/applyweek-frontend-1.0.12.tar.gz`. The [installer](install.py) verifies the known SHA-256 and release file list before serving any files.

```bash
sudo /usr/bin/python3 -IB deploy/standby/web/install.py prepare
```

The [unit](applyweek-standby-web.service) launches the [Apache configuration](apache.conf) under `applyweek-web4`. Site files live under `/srv/applyweek-standby/web/1.0.12`. The three integration links outside the document root point to `/etc/applyweek-standby/web/`. Initial messaging settings are disconnected. Provision the [Production client](../client/README.md) separately and verify the backend before routing traffic. The local certificate covers localhost and the loopback address. Any shared browser endpoint needs its own matching certificate.

## Provision the private application path once

The original site installer starts with disconnected messaging. After the dedicated broker and Server 2 observer pass their own checks, [connect.py](connect.py) changes the private site's library link to the reviewed client in `/etc/applyweek-ha/client`. The old library stays in place for recovery. The connector checks the original settings, the listener, and the absence of a shared route before making the change. It restores the earlier link if the first planner check fails.

```bash
sudo /usr/bin/python3 -IB deploy/standby/web/connect.py
```

## Inspect the running timer

```bash
systemctl is-active applyweek-standby-planner.timer
journalctl -b -u applyweek-standby-planner.service -n 8 --no-pager -o cat
```

The timer asks the planner for a read-only result about every two minutes. The command runs as the web service account, loads the website's actual library and INI, and receives an encrypted reply from the Server 2 observer. It never submits credentials to the website or changes where the gateway sends traffic. A passing check establishes that the planner can answer. The observer cannot handle a customer login or update an application. Keep local routing inactive until a serving worker is verified separately.
