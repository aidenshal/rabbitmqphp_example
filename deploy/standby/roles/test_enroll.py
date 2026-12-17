"""Offline envelope checks using invented credentials and in-memory keys only."""
import importlib.util
from pathlib import Path
import shutil
import time
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('enroll',Path(__file__).with_name('enroll.py'))
e = importlib.util.module_from_spec(spec)
spec.loader.exec_module(e)
r = e.r


class Enrollment(unittest.TestCase):
    def setUp(self):
        key = r.x25519.X25519PrivateKey.generate()
        fake = {'user':'aw_worker','password':'cd'*32,'worker_key':r.secret(key).hex()+r.public(key)}
        self.example = {'worker':fake,'time':int(time.time()),'id':'ab'*16}

    def test_round_trip_and_integrity(self):
        php = shutil.which('php')
        self.assertIsNotNone(php)
        pair = r.x25519.X25519PrivateKey.generate()
        public = bytes.fromhex(r.public(pair))
        private = r.secret(pair) + public
        run = e.subprocess.run

        def local_php(cmd,**kwargs):
            self.assertEqual(cmd[0],'/usr/bin/php')
            return run([php,*cmd[1:]],**kwargs)

        with patch.object(e.subprocess,'run',local_php):
            data = r.encode(self.example)
            packet = e.box('seal',public,data)
            plain = e.box('open',private,packet)
            self.assertTrue(e.check_packet(plain,self.example['id']) == r.encode(self.example['worker']))
            with self.assertRaises(r.Hold):
                e.box('open',private,packet[:-1]+bytes([packet[-1]^1]))

    def test_reject_wrong_or_stale_input(self):
        for changes in [{'id':'ff'*16},{'time':int(time.time())-1300},{'another':1}]:
            with self.assertRaises(r.Hold):
                e.check_packet(r.encode({**self.example,**changes}),self.example['id'])

    def test_reject_unexpected_credentials(self):
        for changes in [{'user':'aw_web'},{'database':'login'},{'worker_key':'ac'*64}]:
            with self.assertRaises(r.Hold):
                e.check_packet(r.encode({**self.example,'worker':{**self.example['worker'],**changes}}),
                               self.example['id'])


if __name__ == '__main__':
    unittest.main()
