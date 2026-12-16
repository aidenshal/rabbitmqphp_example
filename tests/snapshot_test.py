"""Test the actual provisioning format without printing or touching real credentials."""
import hashlib
import base64
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'deploy/hosts'))
import accounts
import broker


class Provision(unittest.TestCase):
    def test_accounts(self):
        old = accounts.ROOT
        self.addCleanup(setattr, accounts, 'ROOT', old)
        with TemporaryDirectory() as work:
            folder = Path(work)
            for node in accounts.NODES.values():
                accounts.ROOT = folder/node
                values = accounts.create(node)
                key = accounts.ROOT/'snapshot.password'
                raw = base64.b64decode(values['aw_copy_' + node])
                self.assertEqual(hashlib.sha256(raw[:4] + key.read_bytes().strip()).digest(), raw[4:])
                self.assertNotIn(key.read_text().strip(), json.dumps(values))
                previous = key.read_bytes()
                accounts.create(node)
                self.assertEqual(previous, key.read_bytes())
                (folder/(node + '.json')).write_text(json.dumps(values))
            config = broker.definitions(folder, set())
            self.assertEqual(len(config['users']), 6)
            self.assertEqual(len(config['bindings']), 9)
            self.assertEqual(len(config['queues']), 9)
            for row in config['permissions']:
                if row['user'].startswith('aw_import_'):
                    self.assertEqual(row['vhost'], 'applyweek_' + row['user'].split('_')[-1])
                    self.assertNotRegex('testQueue', row['read'])
                elif row['user'] == 'aw_copy_source':
                    self.assertNotRegex('testExchange', row['write'])
                else:
                    self.assertEqual(row['write'], '^$')
                    self.assertRegex('applyweek.copy.' + row['user'][8:], row['read'])
                    self.assertNotRegex('applyweek.errors', row['read'])


if __name__ == '__main__':
    import os
    os.umask(0o077)
    unittest.main()
