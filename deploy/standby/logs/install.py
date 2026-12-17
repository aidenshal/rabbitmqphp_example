"""Install two optional units on Server 3. No service start or enable."""
import json
import os
from pathlib import Path
import pwd
import re
import socket
import stat
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent
ETC = Path("/etc/applyweek-standby-logs")
UNITS = Path("/etc/systemd/system")


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def credential(path):
    require(path.is_absolute(), "Use an absolute credential path.")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as source:
        status = os.fstat(source.fileno())
        require(stat.S_ISREG(status.st_mode) and status.st_uid in (0, pwd.getpwnam("aidens").pw_uid)
                and not status.st_mode & 0o077 and 0 < status.st_size < 512,
                "Use a private Server 3 operator or root file.")
        data = source.read(512)
    record = json.loads(data)
    require(isinstance(record, dict) and set(record) == {"user", "password"}
            and record["user"] == "aw_logs" and re.fullmatch("[a-f0-9]{64}", record["password"]),
            "Expected the aw_logs credential only.")
    return data


def install(path):
    require(os.geteuid() == 0 and socket.gethostname().split(".")[0] == "it490server3",
            "Install with sudo on Server 3 only.")
    os.umask(0o077)
    files = {ETC / "aw_logs.json": (credential(path), 0o600),
             ETC / "reader.py": ((HERE / "reader.py").read_bytes(), 0o644)}
    for name in ("applyweek-standby-logs-check.service", "applyweek-standby-logs.service"):
        files[UNITS / name] = ((HERE / name).read_bytes(), 0o644)
    if os.path.lexists(ETC):
        info = ETC.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and stat.S_IMODE(info.st_mode) == 0o755,
                "Review existing reader directory.")
    upgrades = {}
    for target, (data, mode) in files.items():
        if os.path.lexists(target):
            info = target.lstat()
            require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and stat.S_IMODE(info.st_mode) == mode,
                    "Review existing file permissions.")
            if target.read_bytes() != data:
                require(target.parent == UNITS and target.read_bytes() == data.replace(
                    b"# Pika's internal wakeup socket is an IPv4 loopback pair.\n"
                    b"IPAddressAllow=100.95.194.75/32 127.0.0.1/32\n",
                    b"IPAddressAllow=100.95.194.75/32\n"), "Existing installation differs. No overwrite.")
                upgrades[target] = data
    ETC.mkdir(exist_ok=True)
    ETC.chmod(0o755)
    for target, data in upgrades.items():
        with tempfile.NamedTemporaryFile(dir=UNITS, delete=False) as staged:
            staged.write(data)
            os.fchmod(staged.fileno(), 0o644)
        os.replace(staged.name, target)
    for target, (data, mode) in files.items():
        if not target.exists():
            with target.open("xb") as output:
                output.write(data)
                os.fchmod(output.fileno(), mode)
    subprocess.run(["/usr/bin/systemctl", "daemon-reload"], check=True, timeout=45)
    print("PASS staged separate Production error reader. No service enabled or started.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Provide the absolute path to aw_logs.json.")
    try:
        install(Path(sys.argv[1]))
    except RuntimeError as error:
        sys.exit("STOP " + str(error))
    except Exception as error:
        sys.exit("STOP staging reader. Review local paths and credential. " + type(error).__name__)
