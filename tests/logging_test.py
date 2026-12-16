import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'logging'))
from writer import normalize
from mirror import save_copy


class LogTests(unittest.TestCase):
    def test_php_to_three_copies(self):
        # A fake exchange captures just the JSON payload produced by the real function.
        code = """
            define('AMQP_NOPARAM', 0);
            class AMQPConnection { function connect(){} function disconnect(){} }
            class AMQPChannel {}
            class AMQPExchange {
                function setName($name){}
                function publish($body, $key, $flags, $attrs) {
                    if ($key !== 'applyweek.errors') exit(2);
                    echo $body;
                }
            }
            require 'logging/events.php';
            applyweekEvent('registration_duplicate', $argv[1]);
        """
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            config = folder / 'test.ini'
            config.write_text('[testServer]\nVHOST=applyweek_qa\nBROKER_HOST=localhost\n'
                              'BROKER_PORT=5672\nUSER=test\nPASSWORD=discard-this\n')
            run = subprocess.run(['php', '-n', '-r', code, str(config)], cwd=ROOT,
                                 check=True, capture_output=True)
            self.assertNotIn(b'discard-this', run.stdout + run.stderr)
            record = normalize(run.stdout, 'qa')
            self.assertEqual(record['event'], 'registration_duplicate')
            self.assertIn(record['event_id'].encode(), run.stderr)
            self.assertEqual(normalize(run.stdout, 'prod')['event'], 'invalid_log_message')
            data = (json.dumps(record) + '\n').encode()
            for host in ['web', 'worker', 'collector']:
                copy = folder / host
                copy.mkdir()
                save_copy(copy, 'qa', data)
                save_copy(copy, 'qa', data)
                for env, invalid in [('dev', data), ('qa', data[:-1]), ('qa', b'')]:
                    with self.assertRaises(ValueError):
                        save_copy(copy, env, invalid)
                self.assertEqual((copy / 'events.jsonl').read_bytes(), data)

    def test_malformed(self):
        for body in [b'null', b'{', b'[]', b'{"environment":"qa"}']:
            self.assertEqual(normalize(body, 'qa')['event'], 'invalid_log_message')


if __name__ == '__main__':
    unittest.main()
