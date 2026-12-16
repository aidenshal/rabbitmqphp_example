#!/usr/bin/env python3
"""Build a frontend once, test it on QA, then promote that exact archive."""
import argparse
import fcntl
import hashlib
import io
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
from datetime import datetime, timezone
from tempfile import TemporaryDirectory

REPO = Path(__file__).resolve().parents[1]
PACKAGES = Path.home() / "applyweek-packages"
QA = Path.home() / "applyweek-deploy/qa"
DEV = QA.parent / "dev"
PROD = Path("/srv/applyweek/prod/published")
CONFIG = {DEV: Path.home() / "applyweek-dev-frontend", QA: Path.home() / "applyweek-qa-frontend", PROD: Path("/var/www")}
INI = ("host.ini", "testRabbitMQ.ini")


def settings(folder):
    # Only the existing QA release links local.ini.
    return INI + ("local.ini",) if folder == CONFIG[QA] else INI


def check(condition, message):
    if not condition:
        raise ValueError(message)


def sources(version):
    """Exact public files, including the two older layouts used for rollback."""
    check(re.fullmatch(r"(0|[1-9][0-9]*)(\.(0|[1-9][0-9]*)){2}", version), "Invalid version")
    number = tuple(map(int, version.split(".")))
    files = set("""get_host_info.inc path.inc rabbitMQLib.inc
        sample/dashboard.php sample/jobs.php sample/login.php sample/logout.php
        sample/register.php sample/register_api.php
        sample/assets/register.css sample/assets/register.js""".split())
    if number >= (1, 0, 11):
        files.update(("sample/auth-header.php", "sample/assets/style.css", "sample/assets/skyline.svg"))
    if number > (1, 0, 11):
        files.update(("sample/plan.php", "sample/planner.php", "sample/assets/planner.css"))
    return files


def package(version):
    sources(version)
    return PACKAGES / f"applyweek-frontend-{version}.tar.gz"


def read_archive(data, expected):
    # Read only ordinary, explicitly allowed files. Never extract links or arbitrary paths.
    files = {}
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        for item in archive:
            if item.isdir() and item.name in ("sample", "sample/assets"):
                continue
            check(item.isfile() and item.name in expected and item.name not in files,
                  "Unexpected archive member")
            check(0 < item.size <= 2_000_000, f"Empty or oversized {item.name}")
            files[item.name] = archive.extractfile(item).read()
    check(files.keys() == expected, f"Missing files {sorted(expected - files.keys())}")
    return files


def write_files(stage, files):
    for name, content in files.items():
        path = stage / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        if path.suffix in (".php", ".inc"):
            subprocess.run(["php", "-l", str(path)], check=True, stdout=subprocess.DEVNULL)


def build(version, revision):
    path = package(version)
    check("sample/planner.php" in sources(version), "Versions through 1.0.11 are legacy releases")
    PACKAGES.mkdir(mode=0o700, exist_ok=True)
    check(not path.exists(), "Version already published. Choose a new number.")
    git = ["git", "-C", str(REPO)]
    commit = subprocess.check_output(git + ["rev-parse", "--verify", "--end-of-options",
                                            revision + "^{commit}"], text=True).strip()
    names = sources(version)
    data = subprocess.check_output(git + ["archive", "--format=tar", commit, "--", *sorted(names)])
    files = read_archive(data, names)
    files["SOURCE_COMMIT"] = (commit + "\n").encode()
    files["sample/version.txt"] = (version + "\n").encode()
    with TemporaryDirectory(dir=PACKAGES) as temp:
        stage = Path(temp)
        write_files(stage, files)
        with tarfile.open(stage / "archive", "w:gz") as archive:
            for name in sorted(files):
                archive.add(stage / name, arcname=name)
        digest = hashlib.sha256((stage / "archive").read_bytes()).hexdigest()
        (stage / "checksum").write_text(f"{digest}  {path.name}\n")
        os.link(stage / "checksum", str(path) + ".sha256")
        os.link(stage / "archive", path)  # Publish atomically, never overwrite.
    print(version, digest, commit)


def built_line(version):
    path = package(version)
    if "sample/planner.php" in sources(version):
        digest, filename = Path(str(path) + ".sha256").read_text().split()
        check(filename == path.name, "Wrong checksum file")
    else:
        # Historical packages predate the build checksum file.
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return version + " " + digest


def record(line):
    version, digest = line.split()
    sources(version)
    check(re.fullmatch("[a-f0-9]{64}", digest), "Invalid checksum")
    return version, digest


def verified_files(line):
    version, digest = record(line)
    data = package(version).read_bytes()
    check(hashlib.sha256(data).hexdigest() == digest, "Archive checksum changed")
    files = read_archive(data, sources(version) | {"SOURCE_COMMIT", "sample/version.txt"})
    check(files["sample/version.txt"].strip() == version.encode(), "Wrong package version")
    check(re.fullmatch(b"[a-f0-9]{40}", files["SOURCE_COMMIT"].strip()), "Bad source commit")
    files["PACKAGE_SHA256"] = (digest + "\n").encode()
    return files


def link_config(stage, folder):
    for name in settings(folder):
        config = folder / name
        check(config.is_file(), f"Missing configuration {name}")
        (stage / name).symlink_to(config)


def stage_dev(line):
    DEV.mkdir(mode=0o700, parents=True, exist_ok=True)
    release = prepare(DEV, line)
    current = DEV / "current"
    if current.is_symlink() and current.resolve() != release:
        replace(DEV, "previous", current.resolve(strict=True))
    replace(DEV, "current", release)
    replace(DEV, "last-installed", line)
    print("Staged Dev", line)


def preview(line):
    # Use Dev settings, leaving the regular Dev site and QA untouched.
    with TemporaryDirectory() as temp:
        write_files(Path(temp), verified_files(line))
        link_config(Path(temp), Path.home() / "applyweek-dev-frontend")
        print("Previewing", line, flush=True)
        subprocess.run(["php", "-S", "127.0.0.1:8086", "-t", "sample"], cwd=temp, check=True)


def replace(root, name, value):
    with TemporaryDirectory(dir=root) as temp:
        path = Path(temp) / name
        if isinstance(value, Path):
            path.symlink_to(value)
        else:
            path.write_text(value.strip() + "\n")
        path.replace(root / name)


def history(root, status, line, note):
    timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with (root / "release-history.log").open("a") as log:
        print(timestamp, status, line, "-", " ".join(note.split()), file=log)
    print(status, line, note)


def request(line):
    verified_files(line)
    check(not (QA / "processing").exists(), "An installation is already in progress")
    with TemporaryDirectory(dir=QA) as temp:
        pending = Path(temp) / "pending"
        pending.write_text(line + "\n")
        os.link(pending, QA / "request")  # Do not replace another pending request.
    print("Queued QA", line)


def verify_directory(root, release, files):
    check(release.is_dir() and not release.is_symlink(), "Expected a real release directory")
    paths = {str(p.relative_to(release)) for p in release.rglob("*") if p.is_symlink() or not p.is_dir()}
    check(paths == files.keys() | set(settings(CONFIG[root])), "Unexpected release contents")
    for name, content in files.items():
        path = release / name
        check(not path.is_symlink() and path.read_bytes() == content, f"Changed {name}")
    for name in settings(CONFIG[root]):
        link = release / name
        check(link.is_file() and link.readlink() == CONFIG[root] / name,
              f"Wrong or unavailable configuration link {name}")


def prepare(root, line):
    version, _ = record(line)
    release = root / "releases" / version
    files = verified_files(line)
    release.parent.mkdir(mode=0o750, exist_ok=True)
    if not release.exists():
        with TemporaryDirectory(dir=root) as temp:
            stage = Path(temp) / version
            write_files(stage, files)
            link_config(stage, CONFIG[root])
            stage.rename(release)
    verify_directory(root, release, files)
    return release


def install():
    processing = QA / "processing"
    (QA / "request").rename(processing)
    try:
        line = processing.read_text().strip()
        record(line)
        try:
            release = prepare(QA, line)
        except Exception:
            history(QA, "FAIL", line, "Installation checks failed. Current release unchanged.")
            raise
        replace(QA, "current", release)
        processing.replace(QA / "last-installed")
        print("Installed QA", line)
    finally:
        if processing.exists():
            processing.replace(QA / "failed")


def active_qa(version):
    check(not (QA / "request").exists() and not (QA / "processing").exists(), "QA is busy")
    line = (QA / "last-installed").read_text().strip()
    check(record(line)[0] == version, "Wrong installed QA version")
    release = QA / "releases" / version
    check((QA / "current").resolve() == release, "QA pointer disagrees with last-installed")
    return line


def review(version, reason, conditional=False):
    line = active_qa(version)
    if reason is None:
        verify_directory(QA, QA / "releases" / version, verified_files(line))
        replace(QA, "last-good", line)
        note = ("Operator authorized promotion conditional on automated Dev, QA and log checks"
                if conditional else "Reviewer approved after QA tests")
        history(QA, "GOOD", line, note)
    else:
        good = (QA / "last-good").read_text().strip()
        check(line != good, "Use a previous known-good version to roll back an approved build")
        replace(QA, "failed", line)
        history(QA, "FAIL", line, reason)
        request(good)


def stage_production(version):
    # Stage and verify the release without switching the public symlink.
    line = active_qa(version)
    check((QA / "last-good").read_text().strip() == line, "No matching QA approval")
    verify_directory(QA, QA / "releases" / version, verified_files(line))
    return line, prepare(PROD, line)


def production(version, reason):
    current = (PROD / "current").resolve(strict=True)
    if reason is None:
        line, target = stage_production(version)
        check(target != current, "Already in production")
        replace(PROD, "previous", current)
        action, reason = "PROMOTE", "QA-approved archive"
    else:
        check(current == PROD / "releases" / version, "Unexpected production version")
        target = (PROD / "previous").resolve(strict=True)
        if target == PROD.parent / "releases/1.0.10":
            # First migration only. Keep the original administrator-owned tree intact.
            line = "1.0.10 legacy"
        else:
            check(target.parent == PROD / "releases", "Unexpected rollback path")
            line = target.name + " " + (target / "PACKAGE_SHA256").read_text().strip()
            verify_directory(PROD, target, verified_files(line))
        check(target != current and (target / "sample/jobs.php").is_file(), "No previous release")
        action = "ROLLBACK"
        reason = f"From {version}. {reason}"
    replace(PROD, "current", target)
    replace(PROD, "last-installed", line)
    history(PROD, action, line, reason)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("install", help="run by the QA systemd watcher")
    for name in ("build", "stage-dev", "preview", "request", "approve", "approve-tested", "reject", "stage-prod", "promote", "rollback"):
        sub = commands.add_parser(name)
        sub.add_argument("version")
        if name == "build":
            sub.add_argument("revision", nargs="?", default="HEAD")
        if name in ("reject", "rollback"):
            sub.add_argument("reason")
    args = parser.parse_args()
    check(os.geteuid() != 0, "Run as the release owner, never root")
    os.umask(0o077)
    if args.action == "build":
        return build(args.version, args.revision)
    if args.action in ("preview", "request"):
        line = built_line(args.version)
        if args.action == "preview":
            return preview(line)
    QA.mkdir(parents=True, exist_ok=True)
    with (QA / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if args.action == "stage-dev":
            return stage_dev(built_line(args.version))
        if args.action == "install":
            return install()
        sources(args.version)
        if args.action == "request":
            request(line)
        elif args.action == "approve-tested":
            line = active_qa(args.version)
            for folder in (QA, DEV):
                check((folder / "smoke-passed").read_text().strip() == line and
                      (folder / "last-installed").read_text().strip() == line, "Missing test evidence")
            review(args.version, None, conditional=True)
        elif args.action in ("approve", "reject"):
            review(args.version, getattr(args, "reason", None))
        else:
            os.umask(0o027)
            if args.action == "stage-prod":
                line, target = stage_production(args.version)
                print("Verified Production candidate", line)
            else:
                production(args.version, getattr(args, "reason", None))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
    except (ValueError, OSError, tarfile.TarError, subprocess.CalledProcessError) as error:
        sys.exit(f"Release stopped. {error}")
