"""Offline checker contract tests. No requests, role changes or marker-file operations."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

src = Path(__file__).resolve().parents[1]/'gateway/health.py'
spec = importlib.util.spec_from_file_location('health', src)
health = importlib.util.module_from_spec(spec)
spec.loader.exec_module(health)


def result(**overrides):
    proof = dict(mode='active', writer=49002, epoch=2, expires=1010)
    proof.update(overrides)
    return SimpleNamespace(returncode=0, stdout=json.dumps(proof).encode())


class ServingProof(unittest.TestCase):
    def test_no_observer_or_legacy_acceptance(self):
        for answer in [SimpleNamespace(returncode=0, stdout=b'PASS planner_ready through the Production queue.'),
                       result(mode='observe'), result(mode='observer'), result(mode=''),
                       result(writer=1), result(writer='49002'), result(writer=49002.0),
                       result(epoch=True), result(epoch=0), result(epoch='2'),
                       result(expires=1000), result(expires=1005), result(expires='1010'),
                       result(unexpected='text')]:
            with self.assertRaises((ValueError, RuntimeError)):
                health.serving_result(answer, 1000)
        failed = result()
        failed.returncode = 1
        with self.assertRaises(RuntimeError):
            health.serving_result(failed, 1000)

    def test_gateway_stamp_cannot_outlive_permit(self):
        for expiry in (1006, 1010, 1048, 1049, 1050, 2000):
            term, stamp = health.serving_result(result(expires=expiry), 1000)
            self.assertEqual(term, '49002 2')
            self.assertLessEqual(stamp, 1000)
            self.assertLess(stamp + 45 + 3, expiry)


if __name__ == '__main__':
    unittest.main()
