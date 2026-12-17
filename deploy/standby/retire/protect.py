"""Retain the enrolled service keys in place under root ownership on Ubuntu."""
import base64
from contextlib import ExitStack
import fcntl
import hashlib
import hmac
import json
import os
from pathlib import Path
import pwd
import re
import resource
import socket
import stat
import sys


# The generated set stays on Server 2. Other machines receive only their subset.
ROLES = {"aw_web", "aw_collector", "aw_worker", "aw_logs"}
HOSTS = {
    "it490server": ("aiden_shal", {"cookie", "aw_web.json"}),
    "it490server2": ("aiden_shal", {"cookie", "hashes.json"} | {r+".json" for r in ROLES}),
    "it490server3": ("aidens", {"cookie", "hashes.json", "aw_logs.json"}),
    "it490server4": ("aiden", {"cookie", "aw_web.json", "aw_collector.json"}),
}
INSTALLED = {
    "aw_web": ("/etc/applyweek-ha/client/client.json", 0o640),
    "aw_collector": ("/etc/applyweek-ha/collector/client.json", 0o640),
    "aw_worker": ("/etc/applyweek-quorum-worker/worker.json", 0o600),
    "aw_logs": ("/etc/applyweek-standby-logs/aw_logs.json", 0o600),
}


def check(condition):
    if not condition:
        raise ValueError()


def directory(stack, path):
    # Pin every directory without following a symlink, including the user home.
    check(path.is_absolute() and ".." not in path.parts)
    parent = None
    for part in path.parts:
        parent = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        stack.callback(os.close, parent)
    return parent


def read(stack, parent, name, owners, mode):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    stack.callback(os.close, fd)
    info = os.fstat(fd)
    check(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid in owners
          and stat.S_IMODE(info.st_mode) == mode and 0 < info.st_size <= 2048)
    data = os.read(fd, 2049)
    check(len(data) == info.st_size and os.fstat(fd).st_ctime_ns == info.st_ctime_ns)
    return fd, data


def installed(filename, mode, uid=0):
    path = Path(filename)
    with ExitStack() as stack:
        return read(stack, directory(stack, path.parent), path.name, {uid}, mode)[1]


def verify(host, files):
    check(set(files) == HOSTS[host][1] and re.fullmatch(b"[a-f0-9]{56}", files["cookie"]))
    if host != "it490server2":
        uid = pwd.getpwnam("applyweek-mq").pw_uid
        check(hmac.compare_digest(files["cookie"], installed("/var/lib/applyweek-mq/.erlang.cookie", 0o400, uid)))
    values = {name[:-5]: json.loads(data) for name, data in files.items() if name.endswith(".json")}
    for role in ROLES.intersection(values):
        data = values[role]
        check(data["user"] == role and re.fullmatch("[a-f0-9]{64}", data["password"]))
        if host != "it490server2" or role == "aw_worker":
            check(data == json.loads(installed(*INSTALLED[role])))
    if "hashes" in values:
        check(set(values["hashes"]) == ROLES)
        for role, encoded in values["hashes"].items():
            digest = base64.b64decode(encoded, validate=True)
            check(len(digest) == 36)
            if role in values:
                computed = hashlib.sha256(digest[:4] + values[role]["password"].encode()).digest()
                check(hmac.compare_digest(digest[4:], computed))
    if host == "it490server2":
        pair = values["aw_worker"]["worker_key"]
        check(re.fullmatch("[a-f0-9]{128}", pair) and
              values["aw_web"]["worker_public"] == values["aw_collector"]["worker_public"] == pair[64:])


def protect(path, host, uid):
    user, names = HOSTS[host]
    prefix, leaf = ("identity", "private") if host == "it490server2" else ("services", "keys")
    check(path.parent.parent == Path("/home") / user and path.name == leaf
          and re.fullmatch(r"\.aw-" + prefix + r"\.[A-Za-z0-9]{8}", path.parent.name))
    with ExitStack() as stack:
        parent = os.fstat(directory(stack, path.parent))
        check(parent.st_uid == uid and stat.S_IMODE(parent.st_mode) == 0o700)
        folder = directory(stack, path)
        fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        info = os.fstat(folder)
        check(info.st_uid in (uid, 0) and stat.S_IMODE(info.st_mode) == 0o700)

        def snapshot(handles):
            check(set(os.listdir(folder)) == names)
            return {name: read(handles, folder, name, {uid, 0}, 0o600) for name in names}

        # Check the complete enrollment before changing ownership.
        handles = stack.enter_context(ExitStack())
        source = snapshot(handles)
        verify(host, {name: data for name, (_, data) in source.items()})
        if info.st_uid or info.st_gid:
            os.fchown(folder, 0, 0)
        # Locking the directory first prevents the operator replacing a child.
        # Reopen and compare inode identities and contents before touching files.
        locked = snapshot(handles)
        for name, (fd, data) in locked.items():
            old, previous = source[name]
            check(os.path.samestat(os.fstat(old), os.fstat(fd)) and hmac.compare_digest(previous, data))
        for fd, _ in locked.values():
            entry = os.fstat(fd)
            if entry.st_uid or entry.st_gid:
                os.fchown(fd, 0, 0)
        handles.close()
        new = os.fstat(directory(stack, path))
        check(os.path.samestat(info, new) and new.st_uid == new.st_gid == 0
              and stat.S_IMODE(new.st_mode) == 0o700)
        final = snapshot(stack)
        for name, (fd, data) in final.items():
            # On Linux an exclusive file lease also detects a still-open copy.
            if hasattr(fcntl, "F_SETLEASE"):
                fcntl.fcntl(fd, fcntl.F_SETLEASE, fcntl.F_WRLCK)
            current = os.fstat(fd)
            check(current.st_uid == current.st_gid == 0 and hmac.compare_digest(source[name][1], data))


if __name__ == "__main__":
    try:
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        host = socket.gethostname().split(".")[0]
        user = HOSTS[host][0]
        check(os.geteuid() == 0 and len(sys.argv) == 2 and os.environ.get("SUDO_USER") == user)
        protect(Path(sys.argv[1]), host, pwd.getpwnam(user).pw_uid)
        print("PASS verified local enrollment and protected the staging directory. All files retained.")
    except Exception:
        sys.exit("STOP check local enrollment, staging path, owner and modes. No files removed.")
