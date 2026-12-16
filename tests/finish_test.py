"""Simulate the Mac command using no network, real releases, passwords or sudo."""
from pathlib import Path
from tempfile import TemporaryDirectory
import os
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
STUB = """
set -euo pipefail
version=1.0.12
remote() {
    printf '%s %s\\n' "$1" "$2" >> actions
    case "$2" in
        *'sha256sum -c'*) echo "$PACKAGE" ;;
        *'cat /srv/'*) echo "$CURRENT" ;;
        *'cat /etc/applyweek/site.crt'*) echo 'public certificate fixture' ;;
        *'cat ~/.config/applyweek/checksums.json') echo "$MANIFEST" ;;
        *'cmp -s smoke-passed'*|*'last-good'*) return 1 ;;
        *'result='*) if [[ $FAIL == mirror ]]; then return 1; fi ;;
        *'approve-tested'*) echo approval >> steps ;;
    esac
}
openssl() { :; }
curl() { if [[ -f promoted ]]; then echo "$version"; else echo "$CURRENT"; fi; }
bash() {
    echo "$2" >> steps
    [[ "$FAIL" != "$2" ]] || return 1
    if [[ "$2" == production ]]; then touch promoted; fi
}
source "$SCRIPT"
"""


class Finish(unittest.TestCase):
    def simulate(self, fail="", version="1.0.10", correct=True):
        with TemporaryDirectory() as directory:
            root = Path(directory) / "checkout"
            root.mkdir()
            (root / 'steps').touch()
            settings = dict(os.environ, SCRIPT=str(ROOT / "deploy/finish.sh"), CURRENT=version, FAIL=fail,
                            PACKAGE=("4eae446e4d549bd0e27e27f9dc01cb80d236b325a9a7caef3a83b69cbb20c51c"
                                     if correct else "b"*64),
                            MANIFEST='{"dev":"%s","qa":"%s","prod":"%s"}' % ("a"*64, "b"*64, "c"*64))
            result = subprocess.run(["bash", "-c", STUB], cwd=root, env=settings, capture_output=True, text=True)
            self.assertEqual(result.returncode == 0, not fail and correct and version <= "1.0.12", result.stderr)
            return (root / "steps").read_text().splitlines()

    def test_stop(self):
        self.assertEqual(self.simulate(correct=False), [])
        self.assertEqual(self.simulate("dev"), ["dev"])
        for fail in ("qa", "mirror"):
            self.assertEqual(self.simulate(fail), ["dev", "qa"])

    def test_only_promote_once(self):
        self.assertEqual(self.simulate(), ["dev", "qa", "approval", "production"])
        self.assertEqual(self.simulate(version="1.0.12"), [])
        self.assertEqual(self.simulate(version="1.0.13"), [])


if __name__ == "__main__":
    unittest.main()
