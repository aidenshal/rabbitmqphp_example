#!/usr/bin/env python3
"""Make a private, portable release report from the frontend server."""
import argparse
import base64
from datetime import datetime, timezone
import http.client
import json
from pathlib import Path
import re
import ssl
import subprocess
import tarfile
from tempfile import NamedTemporaryFile

import release


HERE = Path(__file__).resolve().parent
VERSION = r"(?:0|[1-9]\d{0,7})(?:\.(?:0|[1-9]\d{0,7})){2}"
DIGEST = r"[0-9a-f]{64}"
ERRORS = (OSError, ValueError, tarfile.TarError, EOFError)


def field(path, pattern):
    """Only allow an expected version, commit or checksum into the report."""
    try:
        value = path.read_text().strip()
        if re.fullmatch(pattern, value, re.ASCII):
            return value
    except (OSError, UnicodeError):
        pass
    return ""


def probe(port, route, certificate=None):
    """Use loopback only. Never send a session or follow a redirect."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        if port == 443:
            tls = ssl.create_default_context(cafile=certificate)
            conn.connect()
            conn.sock = tls.wrap_socket(conn.sock, server_hostname="sample.test")
        host = "sample.test" if port in (80, 443) else "127.0.0.1"
        conn.request("GET", route, headers={"Host": host})
        response = conn.getresponse()
        version = ""
        if response.status == 200 and route == "/version.txt":
            raw = response.read(64).decode("ascii").strip()
            if re.fullmatch(VERSION, raw):
                version = raw
        return response.status, version
    except (OSError, ValueError, http.client.HTTPException):
        return None, ""
    finally:
        conn.close()


def environment(root, certificate):
    """Compare what the web server sends with the release it should be serving."""
    qa = root == release.QA
    folder = root / "current"
    if not qa and not folder.exists():
        folder = root.parent / "releases/1.0.10"
    version = field(folder / "sample/version.txt", VERSION)
    sha = field(folder / "PACKAGE_SHA256", DIGEST)
    commit = field(folder / "SOURCE_COMMIT", "[0-9a-f]{40}")
    port = 8083 if qa else 443
    login, _ = probe(port, "/login.php", certificate)
    redirect = None
    if not qa:
        http, _ = probe(80, "/login.php")
        redirect = http in (301, 302, 307, 308)
        if login is None:
            port, login = 80, http
    _, served = probe(port, "/version.txt", certificate)
    has_plan = bool(served and "sample/plan.php" in release.sources(served))
    planner = None
    if has_plan:
        planner, _ = probe(port, "/plan.php", certificate)

    verified = False
    if version and sha:
        try:
            files = release.verified_files(f"{version} {sha}")
            release.verify_directory(root, folder.resolve(), files)
            verified = True
        except ERRORS:
            pass
    return dict(version=version, served=served, sha=sha, commit=commit, login=login,
                planner=planner, has_plan=has_plan,
                verified=verified, port=port, redirect=redirect)


def latest_package():
    versions = []
    for path in release.PACKAGES.glob("applyweek-frontend-*.tar.gz"):
        match = re.fullmatch(rf"applyweek-frontend-({VERSION})\.tar\.gz", path.name, re.ASCII)
        if match:
            versions.append(match.group(1))
    if not versions:
        return dict(version="", sha="", commit="")
    version = max(versions, key=lambda v: tuple(map(int, v.split("."))))
    try:
        line = release.built_line(version)
        files = release.verified_files(line)
        return dict(version=version, sha=release.record(line)[1],
                    commit=files["SOURCE_COMMIT"].decode().strip())
    except ERRORS:
        return dict(version=version, sha="", commit="")


def events():
    """Skip free-form notes and invalid fields. Do not copy log contents to a client."""
    rows = []
    for name, folder in [("QA", release.QA), ("Production", release.PROD)]:
        try:
            lines = (folder / "release-history.log").read_text().splitlines()
        except (OSError, UnicodeError):
            continue
        for line in lines:
            parts = line.split(maxsplit=4)
            if len(parts) < 4 or parts[1] not in ("GOOD", "FAIL", "PROMOTE", "ROLLBACK"):
                continue
            stamp, action, version, sha = parts[:4]
            if not re.fullmatch(VERSION, version, re.ASCII):
                continue
            if sha != "legacy" and not re.fullmatch(DIGEST, sha):
                continue
            try:
                when = datetime.fromisoformat(stamp).astimezone(timezone.utc)
            except (ValueError, OverflowError):
                continue
            rows.append(dict(time=when.strftime("%Y-%m-%d %H:%M:%S"), stage=name,
                             action=action, version=version, sha=sha))
    return sorted(rows, key=lambda row: row["time"], reverse=True)


def watcher():
    try:
        result = subprocess.run(["systemctl", "is-active", "--quiet", "applyweek-qa-install.path"],
                                capture_output=True, timeout=4)
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def snapshot(certificate=None):
    package = latest_package()
    qa = environment(release.QA, certificate)
    prod = environment(release.PROD, certificate)
    busy = any((release.QA / name).exists() for name in ("request", "processing"))
    approved = field(release.QA / "last-good", rf"{VERSION} {DIGEST}")
    rejected = field(release.QA / "failed", rf"{VERSION} {DIGEST}")
    previous = field(release.PROD / "previous/sample/version.txt", VERSION)
    version = package["version"]
    line = f"{version} {package['sha']}"
    try:
        installed = release.active_qa(qa["version"])
    except ERRORS:
        installed = ""

    def matches(site):
        return (site["verified"] and site["login"] == 200 and site["sha"] == package["sha"]
                and (not site["has_plan"] or site["planner"] in (302, 303))
                and site["served"] == site["version"] == version)

    built = bool(package["sha"])
    tested_site = built and matches(qa) and installed == line and not busy
    accepted = tested_site and approved == line
    published = accepted and matches(prod) and prod["port"] == 443
    return dict(time=datetime.now(timezone.utc).strftime("%b %d, %Y · %H:%M UTC"),
                package=package, qa=qa, prod=prod, busy=busy, watching=watcher(),
                approval=approved.split(" ")[0], history=events(), previous=previous,
                approval_matches=bool(approved and approved == installed), rejected=rejected == line,
                stages=[built, tested_site, accepted, published])


def render(data):
    html = (HERE / "console.html").read_text()
    artwork = (HERE.parent / "sample/assets/skyline.svg").read_bytes()
    html = html.replace("SKYLINE_DATA", base64.b64encode(artwork).decode())
    return html.replace("RELEASE_DATA", json.dumps(data).replace("<", "\\u003c"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path.home() / "ApplyWeek-Release.html")
    parser.add_argument("--certificate", help="public certificate used to verify sample.test")
    args = parser.parse_args()
    if args.output.suffix != ".html":
        parser.error("Choose an .html output path outside the website.")
    report = render(snapshot(args.certificate))
    # A private, atomic snapshot can be copied while a new report is being generated.
    with NamedTemporaryFile(mode="w", dir=args.output.parent, delete=False) as temp:
        temp.write(report)
    Path(temp.name).replace(args.output)
    print(args.output)


if __name__ == "__main__":
    main()
