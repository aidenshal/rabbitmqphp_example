"""Mirror small class-project logs from a read-only queue on the broker."""
import json
import os
from pathlib import Path
import subprocess
from tempfile import NamedTemporaryFile
import sys


def save_copy(directory, env, data):
    """Validate a complete snapshot before atomically replacing the previous one."""
    if env not in ('dev', 'qa', 'prod') or (data and not data.endswith(b'\n')):
        raise ValueError("Invalid or incomplete snapshot")
    for line in data.splitlines():
        item = json.loads(line)
        if not isinstance(item, dict) or item.get('environment') != env:
            raise ValueError("Wrong environment")
    target = directory / 'events.jsonl'
    if target.exists() and not data.startswith(target.read_bytes()):
        raise ValueError("Review rotation or changed history before replacing this log")
    with NamedTemporaryFile(dir=directory, delete=False) as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(stream.name, target)


if __name__ == '__main__':
    if len(sys.argv) != 2 or sys.argv[1] not in ('dev', 'qa', 'prod'):
        sys.exit("Usage: mirror.py dev|qa|prod")
    env = sys.argv[1]
    result = subprocess.run(['php', '-d', 'display_errors=stderr',
                             str(Path(__file__).with_name('snapshot.php')), env],
                            stdout=subprocess.PIPE, timeout=20)
    directory = Path('/var/log/applyweek') / env
    if result.returncode == 3:
        # Independent timers may run in either order. Never accept a stale copy forever.
        import time
        target = directory / 'events.jsonl'
        if target.exists() and time.time() - target.stat().st_mtime < 180:
            sys.exit(0)
        sys.exit('No recent snapshot for ' + env)
    result.check_returncode()
    save_copy(directory, env, result.stdout)
    print('Verified', env, 'event count', len(result.stdout.splitlines()))
