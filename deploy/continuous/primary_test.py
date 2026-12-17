"""Exercise the isolated move with synthetic rows only. No MySQL or systemd required."""
from pathlib import Path
import json
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock
sys.path.insert(0,str(Path(__file__).resolve().parent))
import primary as p
import receiver as r


class Move(unittest.TestCase):
    def test_service(self):
        unit=(p.ROOT/'systemd'/p.WORKER).read_text()
        new=p.worker_unit(unit)
        self.assertIn('Wants=applyweek-hsb.service',new)
        self.assertNotIn('mysql.service',new)
        self.assertIn('ExecStartPre=/usr/bin/test -S /run/applyweek-hsb/mysql.sock',new)
        with self.assertRaises(RuntimeError):
            p.worker_unit(new)

    def test_source_scope(self):
        self.assertIn('skip-networking',p.new_config(False))
        ready=p.new_config(True)
        self.assertIn('bind-address='+r.SOURCE,ready)
        self.assertIn('port='+str(r.PORT),ready)
        self.assertIn('require-secure-transport=ON',ready)
        self.assertNotIn('replicate-do-db',ready)

    def test_delivery_contract(self):
        dump="-- CHANGE REPLICATION SOURCE TO SOURCE_LOG_FILE='prod-bin.000002', SOURCE_LOG_POS=456;\n"
        dump+=''.join('CREATE TABLE '+chr(96)+t+chr(96)+' (id INT);\n' for t in p.TABLES)
        writer=Mock()
        writer.export.return_value=dump.encode()
        writer.rows.return_value=[b'INSERT INTO users VALUES (1);']
        writer.sql.side_effect=['utf8mb4_unicode_ci','a1234567-1234-4321-abcd-abcdefff0000']
        with tempfile.TemporaryDirectory() as name:
            work=Path(name)
            for file,data in [('stream','a'*30),('public.hex','b'*64),('replica-ca.pem','-----BEGIN CERTIFICATE-----')]:
                (work/file).write_text(data)
            with patch.multiple(p,NEW=writer,OLD=writer,WORK=work,STORE=work,atomic=Mock(),say=Mock(),
                                execute=lambda cmd,data,step: b'x'*48+data):
                p.delivery()
                message=p.atomic.call_args.args[1]
                packet,decoded=r.validate(json.loads(message[48:]))
                self.assertEqual(decoded,dump.encode())
                self.assertEqual(packet['pos'],456)
                with patch.object(p,'OLD',Mock(rows=Mock(return_value=[]))):
                    with self.assertRaisesRegex(RuntimeError,'Source changed'):
                        p.delivery()

    def test_never_restore_stale_data(self):
        with tempfile.TemporaryDirectory() as name, patch.object(p,'READY',Path(name)), patch.object(p,'system') as system:
            with self.assertRaisesRegex(RuntimeError,'Production is live'):
                p.reset_original()
            system.assert_not_called()


if __name__=='__main__':
    unittest.main()
