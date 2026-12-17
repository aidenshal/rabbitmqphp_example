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


class ReplicaCheck(unittest.TestCase):
    def run_operator(self, action="replica-check", marker=True, checkpoint="prod-bin.000001 1234", fail=""):
        # Replace every external action. The fake SSH runs the same remote
        # shell conditionals against a temporary marker and stubbed sudo.
        stubs = r'''
git() {
    echo git >> "$HOME/actions"
    if [[ $1 == rev-parse ]]; then echo fixture; fi
}
ssh() {
    echo "ssh ${@: -2:1}" >> "$HOME/actions"
    (eval "${!#}")
}
sudo() {
    echo "$*" >> "$HOME/actions"
    if [[ $3 == */primary.py ]]; then printf 'Checked primary\r\n%s\r\n' "$CHECKPOINT"; fi
    if [[ -n $FAIL && $3 == *"$FAIL" ]]; then return 1; fi
}
'''
        with TemporaryDirectory() as folder:
            home = Path(folder)
            (home / "git/applyweek-rollout").mkdir(parents=True)
            (home / "deploy").mkdir()
            (home / "deploy/refresh.sh").write_text('echo refresh >> "$HOME/actions"\n')
            if marker:
                (home / "ready").touch()
            script = home / "deploy/operate.sh"
            source = (ROOT / "deploy/operate.sh").read_text()
            script.write_text(stubs + source.replace("/var/lib/applyweek-primary-ready", '"$HOME/ready"'))
            env = dict(os.environ, HOME=folder, CHECKPOINT=checkpoint, FAIL=fail)
            result = subprocess.run(["bash", str(script), action], env=env, capture_output=True, timeout=10)
            return result.returncode, (home / "actions").read_text().splitlines()

    def test_replica_modes(self):
        self.assertEqual(self.run_operator(marker=False), (0, [
            "ssh aiden_shal@192.168.64.9", "/usr/bin/python3 -IB /etc/applyweek-hsb/production_copy.py --compare"]))
        self.assertEqual(self.run_operator(), (0, [
            "ssh aiden_shal@192.168.64.9", "/usr/bin/python3 -IB /etc/applyweek-hsb/primary.py status",
            "ssh aidens@100.95.194.75", "/usr/bin/python3 -IB /etc/applyweek-receiver/receiver.py status prod-bin.000001 1234"]))
        self.assertNotEqual(self.run_operator(fail="receiver.py")[0], 0)
        self.assertNotEqual(self.run_operator(marker=False, fail="production_copy.py")[0], 0)

    def test_reject_unsafe_checkpoints_and_old_operations(self):
        for args in [dict(fail="primary.py"), dict(checkpoint="bad 123"), dict(checkpoint="prod-bin.000001 123; true")]:
            code, actions = self.run_operator(**args)
            self.assertNotEqual(code, 0)
            self.assertEqual(len(actions), 2)
        for action in ["replica-install", "replica-shutdown-check"]:
            code, actions = self.run_operator(action)
            self.assertNotEqual(code, 0)
            self.assertFalse(any("standby.py" in line for line in actions))
            code, actions = self.run_operator(action, marker=False)
            self.assertEqual(code, 0)
            self.assertTrue(any("standby.py" in line for line in actions))

    def test_block_legacy_production_installer(self):
        code, actions = self.run_operator("production")
        self.assertNotEqual(code, 0)
        self.assertIn("ssh aiden_shal@192.168.64.9", actions)
        self.assertFalse(any("192.168.64.7" in line or "worker.sh" in line for line in actions))


if __name__ == "__main__":
    unittest.main()
