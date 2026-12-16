"""Run the log check against temporary files and simulated units, without sudo."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

SCRIPT = (Path(__file__).resolve().parents[1] / 'deploy/hosts/check-logs.sh').read_text()
MOCKS = """
hostname() { echo "$NODE"; }
systemctl() {
    if [[ $1 == is-active ]]; then [[ $3 != "$DOWN" ]]
    elif [[ $2 == "$DOWN" ]]; then echo exit-code
    else echo success
    fi
}
"""


class CheckLogs(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.files = {}
        self.rows = {}
        for env, char in [('dev', 'a'), ('qa', 'b'), ('prod', 'c')]:
            path = self.root / env / 'events.jsonl'
            path.parent.mkdir()
            self.files[env] = path
            row = dict(environment=env, event='registration_duplicate', source_host='it490server2',
                       timestamp='2026-12-16T10:30:00+00:00', received_at='2026-12-16T10:30:01+00:00')
            path.write_text(json.dumps(row) + '\n')
            if env != 'prod':
                row['event_id'] = char * 32
                self.append(env, row)
            self.rows[env] = row

    def append(self, env, row):
        with self.files[env].open('a') as out:
            print(json.dumps(row), file=out)

    def check(self, node='it490server', down='', since=None, ok=False):
        source = MOCKS + SCRIPT.replace('$EUID == 0', '1 == 1')
        source = source.replace('/var/log/applyweek', str(self.root))
        result = subprocess.run(['bash', '-c', source, 'fixture'] + ([] if since is None else [since]),
                                env=dict(os.environ, NODE=node, DOWN=down), capture_output=True, text=True)
        self.assertEqual(result.stderr, '')
        self.assertEqual(len(result.stdout.splitlines()), 1)
        self.assertNotIn('PRIVATE', result.stdout)
        data = json.loads(result.stdout)
        self.assertEqual(result.returncode, 0 if ok else 1, data)
        if not ok:
            self.assertEqual(set(data), {'error'})
        return data

    def test_equal_manifests(self):
        expected = {env: hashlib.sha256(path.read_bytes()).hexdigest() for env, path in self.files.items()}
        for suffix in ('', '2', '3', '4'):
            self.assertEqual(self.check('it490server' + suffix, ok=True), expected)

    def test_units(self):
        self.check(down='applyweek-mirror@dev.timer')
        self.check(down='applyweek-mirror@qa.service')
        self.check('it490server3', down='applyweek-prod-logwriter.service')
        self.check('it490server3', down='applyweek-snapshots.service')

    def test_freshness(self):
        self.check(since='1999999999')
        os.utime(self.files['prod'], (0, 0))
        self.check()
        self.check('it490server3', ok=True)
        self.files['qa'].write_text(self.files['qa'].read_text().splitlines()[0] + '\n')
        self.check('it490server3')

    def test_invalid_data_after_valid_proof(self):
        self.append('dev', dict(self.rows['dev'], password='PRIVATE'))
        self.check()

    def test_cross_environment_replay(self):
        self.append('prod', dict(self.rows['dev'], environment='prod'))
        self.check()


if __name__ == '__main__':
    unittest.main()
