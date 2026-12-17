"""Run as the receiver account after start. Allow just its group to use the socket."""
from pathlib import Path
import os
import stat
import time

path = Path('/run/applyweek-receiver/db.sock')
for _ in range(160):
    if path.is_socket():
        entry = path.lstat()
        if not stat.S_ISSOCK(entry.st_mode) or entry.st_uid != os.geteuid() or entry.st_gid != os.getegid():
            raise SystemExit('Check socket ownership')
        path.chmod(0o660)
        break
    time.sleep(0.25)
else:
    raise SystemExit('Timed out waiting for the private socket')
