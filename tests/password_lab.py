"""Run the PHP tests against the project's short-lived, offline MySQL instance."""
import importlib.util
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("installer", ROOT / "deploy/db/install.py")
db = importlib.util.module_from_spec(spec)
spec.loader.exec_module(db)
db.check(os.geteuid() != 0, "Run the lab as an ordinary user")
os.umask(0o077)
with db.scratch() as sock:
    subprocess.run(["php", str(ROOT / "tests/password_maintenance.php"), str(sock)],
                   env=db.ENV, check=True, timeout=60)
