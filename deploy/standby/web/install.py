"""Stage the approved 1.0.12 archive on Server 4 without publishing a route."""
import fcntl
import hashlib
from http.client import HTTPSConnection
import io
import os
from pathlib import Path
import pwd
import re
import socket
import ssl
import stat
import subprocess
import sys
import tarfile
import time

HERE = Path(__file__).resolve().parent
NAME = "applyweek-web4"
SERVICE = "applyweek-standby-web.service"
UNIT = Path("/etc/systemd/system") / SERVICE
ETC = Path("/etc/applyweek-standby/web")
VERSION = "1.0.12"
SITE = Path("/srv/applyweek-standby/web") / VERSION
ARCHIVE = Path("/home/aiden/applyweek-packages") / f"applyweek-frontend-{VERSION}.tar.gz"
DIGEST = "4eae446e4d549bd0e27e27f9dc01cb80d236b325a9a7caef3a83b69cbb20c51c"
FILES = set("""SOURCE_COMMIT path.inc get_host_info.inc rabbitMQLib.inc sample/version.txt
    sample/login.php sample/register.php sample/register_api.php sample/logout.php
    sample/jobs.php sample/dashboard.php sample/auth-header.php sample/plan.php sample/planner.php
    sample/assets/skyline.svg sample/assets/style.css sample/assets/planner.css
    sample/assets/register.css sample/assets/register.js""".split())
# Until provisioned, this instance has no real broker credentials and no live routing.
OFFLINE = b"""[testServer]
BROKER_HOST=127.0.0.1
BROKER_PORT=1
USER=disconnected
PASSWORD=disconnected
VHOST=testhost
EXCHANGE=disconnected
QUEUE=testQueue
"""


def check(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def run(*args):
    result = subprocess.run(args, cwd="/", env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"},
                            stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    check(result.returncode == 0, "Check " + str(args[0]) + " and the private web service journal.")
    return result.stdout.decode().strip()


def release(data):
    # Check the bytes we actually install. Never extract a path or link from an archive.
    check(hashlib.sha256(data).hexdigest() == DIGEST, "Release checksum mismatch")
    files = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        for item in archive:
            check(item.isfile() and item.name in FILES and item.name not in files
                  and 0 < item.size <= 2_000_000, "Unexpected archive member")
            files[item.name] = archive.extractfile(item).read()
    check(files.keys() == FILES, "Missing release files")
    check(files["sample/version.txt"].strip() == VERSION.encode() and
          re.fullmatch(rb"[a-f0-9]{40}", files["SOURCE_COMMIT"].strip()), "Wrong release metadata")
    return files


def directory(path):
    if not path.exists():
        directory(path.parent)
        path.mkdir()
        path.chmod(0o755)
    meta = path.lstat()
    check(stat.S_ISDIR(meta.st_mode) and meta.st_uid == 0 and not meta.st_mode & 0o022,
          "Check ownership of " + str(path))


def put(path, data, private=False, preserve=False):
    directory(path.parent)
    gid = pwd.getpwnam(NAME).pw_gid if private else 0
    mode = 0o640 if private else 0o644
    if os.path.lexists(path):
        meta = path.lstat()
        check(stat.S_ISREG(meta.st_mode) and meta.st_uid == 0 and meta.st_gid == gid
              and stat.S_IMODE(meta.st_mode) == mode, "Check access on "+str(path))
        check(preserve or path.read_bytes() == data, "Keep existing file for review: "+str(path))
        return
    with path.open("xb") as out:
        out.write(data)
        os.fchown(out.fileno(), 0, gid)
        os.fchmod(out.fileno(), mode)


def certificate():
    crt, key = ETC / "site.crt", ETC / "site.key"
    if not os.path.lexists(crt) and not os.path.lexists(key):
        run("openssl", "req", "-x509", "-newkey", "rsa:3072", "-nodes", "-sha256", "-days", "365",
            "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1",
            "-addext", "basicConstraints=critical,CA:FALSE", "-addext", "extendedKeyUsage=serverAuth",
            "-keyout", key, "-out", crt)
        os.chown(key, 0, pwd.getpwnam(NAME).pw_gid)
        key.chmod(0o640)
        crt.chmod(0o644)
    check(key.is_file() and crt.is_file(), "Keep the incomplete certificate for review")
    put(key, b"", private=True, preserve=True)
    put(crt, b"", preserve=True)
    run("openssl", "x509", "-in", crt, "-noout", "-checkend", "86400")
    run("openssl", "verify", "-purpose", "sslserver", "-CAfile", crt, "-verify_ip", "127.0.0.1", crt)


def get(path):
    context = ssl.create_default_context(cafile=str(ETC/"site.crt"))
    conn = HTTPSConnection("127.0.0.1", 9443, context=context, timeout=5)
    try:
        conn.request("GET", "/"+path)
        response = conn.getresponse()
        check(response.getheader("X-ApplyWeek-Origin") == "9443", "Unexpected origin")
        return response.status, response.getheader("Location"), response.read(200_000).decode()
    finally:
        conn.close()


def pages():
    code, _, body = get("version.txt")
    check(code == 200 and body.strip() == VERSION, "Check the live version")
    for page in ["login.php", "register.php"]:
        code, _, body = get(page)
        check(code == 200 and "<?" not in body and f'<form action="{page}"' in body
              and 'name="password"' in body, "Check "+page)
        if page == "register.php":
            check('name="career_level"' in body and 'name="keywords"' in body, "Check preference fields")
    for page in ["dashboard.php", "jobs.php", "plan.php"]:
        code, where, _ = get(page)
        check(code in (302, 303) and where == "login.php", "Check signed-out redirect for "+page)
    for page in ["planner.php", "auth-header.php"]:
        check(get(page)[0] == 403, "Check helper protection")


def status():
    run("systemctl", "is-active", "--quiet", SERVICE)
    addresses = [line.split()[3] for line in run("ss", "-Hlnt", "sport = :9443").splitlines()]
    check(addresses == ["127.0.0.1:9443"], "Check private listener")
    pages()
    print("PASS Server 4 private HTTPS 1.0.12, login, registration, 3 protected redirects and helper restrictions.")
    print("No account request or routing change. Check the broker separately before publishing.")


def prepare():
    check(ARCHIVE.is_file() and not ARCHIVE.is_symlink() and ARCHIVE.stat().st_size <= 4_000_000,
          "Supply the reviewed archive at "+str(ARCHIVE))
    files = release(ARCHIVE.read_bytes())
    php = run("php", "-r", "echo PHP_MAJOR_VERSION,'.',PHP_MINOR_VERSION;")
    check(re.fullmatch(r"8[.][0-9]+", php), "Check PHP version")
    module = Path("/usr/lib/apache2/modules") / f"libphp{php}.so"
    check(module.is_file() and Path("/usr/sbin/apache2").is_file()
          and Path("/etc/mime.types").is_file(), "Install Apache, matching mod_php and media-types")
    check("amqp" in run("php", "-m").splitlines(), "Install php-amqp")
    if run("ss", "-Hlnt", "sport = :9443"):
        check(UNIT.is_file() and UNIT.read_bytes() == (HERE/SERVICE).read_bytes(), "Port 9443 in use")
        status()
        return
    try:
        pwd.getpwnam(NAME)
    except KeyError:
        run("useradd", "--system", "--user-group", "--no-create-home", "--home-dir", "/nonexistent",
            "--shell", "/usr/sbin/nologin", NAME)
    account = pwd.getpwnam(NAME)
    check(account.pw_shell == "/usr/sbin/nologin" and run("id", "-Gn", NAME) == NAME,
          "Review existing web account")
    directory(ETC.parent)
    directory(ETC)
    directory(SITE)
    for name in sorted(files):
        if name != "rabbitMQLib.inc":
            put(SITE / name, files[name])
    for name, data in [("host.ini", b"; Private ApplyWeek frontend\n"),
                       ("testRabbitMQ.ini", OFFLINE), ("rabbitMQLib.inc", files["rabbitMQLib.inc"])]:
        put(ETC / name, data, private=True, preserve=True)
        link = SITE / name
        if not os.path.lexists(link):
            link.symlink_to(ETC / name)
        check(link.is_symlink() and os.readlink(link) == str(ETC / name), "Unexpected link "+name)
        run("runuser", "-u", NAME, "--", "test", "-r", link)
    certificate()
    config = (HERE/"apache.conf").read_text().replace("@PHP_MODULE@", str(module))
    put(ETC/"apache.conf", config.encode())
    put(UNIT, (HERE/SERVICE).read_bytes())
    run("systemctl", "daemon-reload")
    run("systemctl", "start", SERVICE)
    for _ in range(50):
        try:
            with socket.create_connection(("127.0.0.1", 9443), timeout=1):
                break
        except OSError:
            time.sleep(0.1)
    status()
    run("systemctl", "enable", SERVICE)
    print("PASS enabled "+SERVICE+" for the next boot.")


if __name__ == "__main__":
    try:
        check(socket.gethostname().split(".")[0] == "it490server4", "Run on Server 4")
        if sys.argv[1:] == ["status"]:
            status()
        else:
            check(sys.argv[1:] == ["prepare"] and os.geteuid() == 0 and os.environ.get("SUDO_USER") == "aiden",
                  "Use status or run prepare with sudo as aiden")
            os.umask(0o077)
            with open("/run/lock/applyweek-standby-web.lock", "a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                prepare()
    except RuntimeError as error:
        sys.exit("STOP "+str(error))
    except Exception as error:
        sys.exit("STOP "+type(error).__name__+" during private web setup. Check the local service.")
