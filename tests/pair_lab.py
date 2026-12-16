"""Rehearse two private Apache processes behind a temporary local TLS gateway."""
import http.client
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import tempfile
import time

from https_lab import ROOT, Monitor, reserve, check, stop


def run(home):
    processes = []
    ports = {"one": reserve(), "two": reserve()}
    plain, tls = reserve(), reserve()
    check(len({*ports.values(), plain, tls}) == 4, "Retry to select distinct ports")
    subprocess.run(["bash", ROOT / "deploy/https/certificate.sh", home / "tls"],
                   check=True, stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    context = ssl.create_default_context(cafile=str(home / "tls/site.crt"))
    site = home / "current/sample"
    for version in ["first", "next"]:
        folder = home / version / "sample"
        folder.mkdir(parents=True)
        for source in ["login.php", "auth-header.php"]:
            shutil.copyfile(ROOT / "sample" / source, folder / source)
        (folder / "version.txt").write_text(version)
        (folder / "plan.php").write_text("""<?php
        setcookie('lab', 'ok', ['secure' => ($_SERVER['HTTPS'] ?? '') === 'on']);
        echo $_GET['view'] ?? '';
        """)
    (home / "current").symlink_to(home / "first")
    docroot = "/srv/applyweek/prod/published/current/sample"
    origin = (ROOT / "deploy/pair/origin.conf").read_text().replace(docroot, str(site))
    origin = origin.replace("/run/applyweek-origin-${AW_PORT}", str(home / "${AW_PORT}"))
    (home / "origin.conf").write_text(origin)
    for port in ports.values():
        (home / str(port)).mkdir()

    # Exercise the same gateway rules with temporary ports and a private route map.
    modules = ["mpm_prefork", "authz_core", "dir", "alias", "ssl", "rewrite", "proxy", "proxy_http"]
    prefix = f"""ServerRoot "{home}"
ServerName sample.test
DefaultRuntimeDir "{home}"
PidFile "{home}/gateway.pid"
ErrorLog "{home}/error.log"
Listen 127.0.0.1:{plain}
Listen 127.0.0.1:{tls}
"""
    for name in modules:
        prefix += f"LoadModule {name}_module /usr/lib/apache2/modules/mod_{name}.so\n"
    config = (ROOT / "deploy/https/applyweek.conf").read_text().replace(docroot, str(site))
    config = config.replace("*:80>", f"*:{plain}>").replace("*:443>", f"*:{tls}>")
    config = config.replace("/etc/applyweek", str(home)).replace("${APACHE_LOG_DIR}", str(home))
    (home / "gateway.conf").write_text(prefix + config)
    rules = (ROOT / "ha/web-routing.conf").read_text().replace("/run/applyweek-route-map", str(home))
    for source, target in zip([9101, 9102], ports.values()):
        rules = rules.replace(f":{source}/", f":{target}/")
    (home / "web-routing.conf").write_text(rules)

    def start(name):
        env = dict(os.environ)
        if name in ports:
            env["AW_PORT"] = str(ports[name])
        file = "gateway.conf" if name == "gateway" else "origin.conf"
        command = ["/usr/sbin/apache2", "-f", str(home / file)]
        subprocess.run(command + ["-t"], check=True, env=env)
        # Apache signals its process group during shutdown. Keep it separate from SSH.
        proc = subprocess.Popen(command + ["-DFOREGROUND"], env=env, cwd=home,
                                start_new_session=True)
        processes.append(proc)
        for _ in range(60):
            check(proc.poll() is None, "Apache failed to start")
            try:
                with socket.create_connection(("127.0.0.1", ports.get(name, tls)), 1):
                    return proc
            except OSError:
                time.sleep(.1)
        raise RuntimeError("Apache startup timed out")

    def get(path, node=None, status=200):
        conn = http.client.HTTPConnection("sample.test", tls, timeout=4)
        sock = socket.create_connection(("127.0.0.1", tls), timeout=4)
        conn.sock = context.wrap_socket(sock, server_hostname="sample.test")
        try:
            conn.request("GET", path, headers={"X-Forwarded-Proto": "http"})
            result = conn.getresponse()
            check(result.status == status, f"{path} returned {result.status}")
            if node:
                check(result.getheader("X-ApplyWeek-Origin") == str(ports[node]), f"Expected {node}")
            return result.read(), result.getheader("Set-Cookie") or ""
        finally:
            conn.close()

    def verify(node):
        check(b"Login | ApplyWeek" in get("/login.php", node)[0], "Rendered login")
        body, cookie = get("/plan.php?view=history", node)
        check(body == b"history" and "secure" in cookie.lower(), "TLS, query and cookie")

    try:
        one = start("one")
        two = start("two")
        monitor = Monitor(home, ports)
        check(monitor.poll() == "one", "Both processes must start")
        start("gateway")
        verify("one")
        get("/auth-header.php", status=503)
        check(get("/version.txt", "one")[0] == b"first", "First release")
        (home / "replacement").symlink_to(home / "next")
        (home / "replacement").replace(home / "current")
        check(get("/version.txt", "one")[0] == b"next", "Release switch")
        print("PASS Apache pair, TLS, PHP, Secure cookie, helper denied and release switch")
        for active, spare, process in [("one", "two", one), ("two", "one", two)]:
            stop(process)
            check(monitor.poll() == active, "First miss should keep the current route")
            time.sleep(1.1)
            check(monitor.poll() == spare, "Second miss should swap roles")
            verify(spare)
            check(get("/version.txt", spare)[0] == b"next", "New node sees same release")
            start(active)
            check(monitor.poll() == spare, "Recovered process should stay on standby")
        print("PASS same URL in both directions and recovery without switching back")
    except Exception:
        for log in home.rglob("error.log"):
            print(log.name, log.read_text()[-900:])
        raise
    finally:
        for process in reversed(processes):
            stop(process)


if __name__ == "__main__":
    check(os.geteuid() != 0, "Use an ordinary account")
    with tempfile.TemporaryDirectory(prefix="aw-pair-") as tmp:
        run(Path(tmp))
