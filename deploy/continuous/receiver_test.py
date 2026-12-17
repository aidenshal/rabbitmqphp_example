"""Offline checks using synthetic values. These never start MySQL or change systemd."""
import base64
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import receiver as r


def delivery():
    coord = "-- CHANGE REPLICATION SOURCE TO SOURCE_LOG_FILE='prod-bin.000001', SOURCE_LOG_POS=456;"
    schema = '\n'.join('CREATE TABLE `'+t+'` ();' for t in r.TABLES)
    return dict(version=1, server_id=49002, schema='login', uuid='00000000-0000-0000-0000-000000000001',
                file='prod-bin.000001', pos=456, collation='utf8mb4_unicode_ci', password='3'*30,
                ca='-----BEGIN CERTIFICATE-----', rows_sha256='2'*64,
                dump=base64.b64encode((coord+'\n'+schema).encode()).decode())


class Receiver(unittest.TestCase):
    def test_identity_and_starting_position(self):
        fields=delivery()
        self.assertEqual(r.validate(fields)[0],fields)
        for name,bad in [('pos',458), ('file','prod-bin.000002'), ('file',"bad'"),
                         ('schema','applyweek_qa'), ('server_id',1), ('collation',"x'"),
                         ('password',"bad'"), ('dump',base64.b64encode(b'wrong'))]:
            with self.subTest(name=name), self.assertRaises(RuntimeError):
                r.validate({**fields,name:bad})

    def test_checkpoint_and_tls(self):
        fields=delivery()
        info = dict(Source_UUID=fields['uuid'], Source_Server_Id='49002', Source_Host=r.SOURCE,
                    Source_Port=str(r.PORT), Source_User='aw_s3_stream', Source_SSL_Allowed='Yes',
                    Source_SSL_Verify_Server_Cert='Yes', Replicate_Do_DB='login',
                    Replicate_Wild_Do_Table='login.%', Replica_IO_Running='Yes',
                    Replica_SQL_Running='Yes', Last_IO_Errno='0', Last_SQL_Errno='0',
                    Seconds_Behind_Source='0', Relay_Source_Log_File=fields['file'], Exec_Source_Log_Pos='999',
                    Source_Log_File=fields['file'], Read_Source_Log_Pos='999')

        def mysql(q,**kwargs):
            if q.startswith('SELECT @@server_id'):
                return '49003 1 1 1'
            if q.startswith('SELECT schema_name'):
                return 'login'
            if q.startswith('SHOW TABLES'):
                return ' '.join(r.TABLES)
            if q.startswith('SELECT COUNT'):
                return '1'
            if q.startswith('SHOW REPLICA'):
                self.assertTrue(kwargs.get('headings'))
                return '\n'.join(k+': '+v for k,v in info.items())
            if q.startswith('SELECT SOURCE_POS_WAIT'):
                self.assertEqual(q,"SELECT SOURCE_POS_WAIT('prod-bin.000001',456,15)")
                return '0'
            raise AssertionError(q)

        with tempfile.TemporaryDirectory() as scratch, patch.object(r,'VAULT',Path(scratch)), \
             patch.object(r,'mounted'), patch.object(r,'mysql',mysql):
            (Path(scratch)/'source.uuid').write_text(fields['uuid'])
            out=StringIO()
            with redirect_stdout(out):
                r.status('prod-bin.000001','456')
            self.assertEqual(json.loads(out.getvalue())['pos'],999)
            self.assertNotIn('password',out.getvalue())
            for name in ['Source_SSL_Allowed','Source_SSL_Verify_Server_Cert',
                         'Replica_IO_Running','Replicate_Do_DB','Source_UUID','Source_Server_Id']:
                with self.subTest(name=name), patch.dict(info,{name:'No'}),self.assertRaises(RuntimeError):
                    r.status()
            with self.assertRaises(RuntimeError):
                r.status("x'",'456')

    def test_earlier_image_never_formatted(self):
        with tempfile.TemporaryDirectory() as scratch,patch.object(r,'ROOT',Path(scratch)), \
                patch.object(r,'command') as command, self.assertRaises(RuntimeError):
            r.prepare()
        command.assert_not_called()


if __name__ == '__main__':
    unittest.main()
