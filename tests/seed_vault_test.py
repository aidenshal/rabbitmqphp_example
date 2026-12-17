"""Check the safety gates without SSH, privileged commands, keys, or databases."""
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'deploy/replica'))
import transfer
import vault


class SeedSafety(unittest.TestCase):
    def test_existing_file_is_never_formatted(self):
        with TemporaryDirectory() as temp, patch.object(vault, 'run') as run:
            existing = Path(temp) / 'existing'
            existing.write_text('already here')
            for path in (existing, Path(temp) / 'link'):
                if path != existing:
                    path.symlink_to(existing)
                with self.assertRaises(FileExistsError):
                    vault.create_image(path, 'fake')
            run.assert_not_called()
            self.assertEqual(existing.read_text(), 'already here')

    def test_existing_seed_blocks_a_second_image(self):
        base = MagicMock()
        base.resolve.return_value = base
        base.stat.return_value.st_uid = 0
        base.stat.return_value.st_mode = 0o711
        base.__truediv__.return_value.exists.return_value = True
        with patch.object(vault, 'BASE', base), patch.object(vault.os, 'chmod'), \
                patch.object(vault, 'preflight'), patch.object(vault, 'create_image') as create, \
                patch.object(vault.os, 'umask'):
            with self.assertRaisesRegex(RuntimeError, 'already exists'):
                vault.main(Path('/unused'), '')
            base.__truediv__.assert_called_once_with('verified')
            create.assert_not_called()

    def test_transfer_refuses_unknown_paths_and_existing_launcher(self):
        src = '/home/aiden_shal/.applyweek-seed.aaaaaaaa'
        dst = '/home/aidens/.applyweek-replica.bbbbbbbb'
        with TemporaryDirectory() as temp, patch.object(transfer, 'remote') as remote:
            launcher = Path(temp) / 'launch'
            for a, b in [(src+'; echo bad',dst), (src,dst+'/..')]:
                with self.assertRaises(RuntimeError):
                    transfer.transfer(a,b,launcher)
            launcher.touch()
            with self.assertRaisesRegex(RuntimeError, 'existing launcher'):
                transfer.transfer(src,dst,launcher)
            remote.assert_not_called()

    def test_corrupt_delivery_fails_before_sudo(self):
        with TemporaryDirectory() as temp, patch.object(transfer, 'remote') as remote:
            launcher = Path(temp) / 'launch'
            remote.side_effect = [b'', b'/dev/shm/aw-seed-abcdefghij', b'a'*64, b'x'*400, b'b'*64, b'']
            with self.assertRaisesRegex(RuntimeError, 'Delivery mismatch'):
                transfer.transfer('/home/aiden_shal/.applyweek-seed.aaaaaaaa',
                                  '/home/aidens/.applyweek-replica.bbbbbbbb', launcher)
            self.assertFalse(launcher.exists())
            self.assertIn('unlink', remote.call_args.args[1])


if __name__ == '__main__':
    unittest.main()
