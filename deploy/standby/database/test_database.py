"""Static contracts and local fixtures only. Never start a service, connect to MySQL or switch roles."""
import hashlib
import sys
from pathlib import Path
import unittest
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parent))
import install as standby


class Standby(unittest.TestCase):
    def test_pin_approved_receiver(self):
        helper=standby.HERE.parents[2]/'deploy/continuous/receiver.py'
        self.assertEqual(hashlib.sha256(helper.read_bytes()).hexdigest(),standby.HELPER_HASH)
        for file in standby.FILES:
            self.assertTrue((standby.HERE.parents[2]/file).is_file())

    def test_source_is_never_enabled_for_network_access(self):
        before='[mysqld]\nserver-id=49003\nskip-networking\nsuper-read-only=ON\nskip-log-bin\nreplicate-do-db=login\nreplicate-wild-do-table=login.%\n'
        after=standby.candidate(before)
        self.assertIn('log-bin=s3-bin',after)
        self.assertEqual(after.replace(standby.LOG,'skip-log-bin'),before)
        for bad in [before.replace('49003','49002'),before.replace('=ON','=OFF'),
                    before.replace('skip-networking',''),after,before+'log-bin=other\n']:
            with self.assertRaises(RuntimeError):
                standby.candidate(bad)

    def test_setup_only_issues_service_accounts(self):
        sql=standby.account_sql('a'*48,'b'*48)
        for bad in ['ALTER USER','DROP ','STOP REPLICA','START REPLICA','RESET ',
                    'GLOBAL read_only=OFF','DELETE FROM','INSERT INTO','UPDATE login.',
                    'PASSWORD(','GRANT OPTION',' ON *.*']:
            self.assertNotIn(bad,sql)
        self.assertEqual(sql.count("CREATE USER IF NOT EXISTS"),2)
        self.assertEqual(sql.count("'aw_s3_probe'@'localhost'"),6)
        self.assertEqual(sql.count("'aw_s3_app'@'localhost'"),6)
        self.assertIn("ACCOUNT LOCK",sql)
        self.assertTrue(sql.endswith('SET GLOBAL super_read_only=ON;'))
        grants=[q for q in sql.splitlines() if q.startswith('GRANT') and 'aw_s3_probe' in q]
        self.assertEqual(len(grants),5)
        self.assertTrue(all(q.startswith('GRANT SELECT (') for q in grants))
        for field in ['password','token_hash','email','screenname']:
            self.assertNotIn(field,' '.join(grants))
        with self.assertRaises(RuntimeError):
            standby.account_sql("bad'",'b'*48)

    def test_writer_must_be_locked(self):
        target=Mock()
        target.mysql.return_value="aw_s3_app localhost N\naw_s3_probe localhost N"
        with self.assertRaisesRegex(RuntimeError,'writer lock'):
            standby.verify_accounts(target)

    def test_unhealthy_receiver_cannot_enter_maintenance(self):
        target=Mock()
        target.status.side_effect=RuntimeError('Unavailable')
        with self.assertRaisesRegex(RuntimeError,'Unavailable'):
            standby.prepare_database(target)
        target.systemctl.assert_called_once_with('is-active','--quiet',target.TIMER)
        target.mysql.assert_not_called()

    def test_worker_has_no_broker_route_or_writer_credential(self):
        unit=(standby.HERE/standby.SERVICE).read_text()
        for item in ['PrivateNetwork=yes','RestrictAddressFamilies=AF_UNIX','IPAddressDeny=any',
                     'LoadCredential=read.ini:', 'BindsTo=applyweek-receiver.service',
                     'WantedBy=applyweek-receiver.service','MemorySwapMax=0']:
            self.assertIn(item,unit)
        php=(standby.HERE/'worker.php').read_text()
        self.assertIn("dispatchRequest(['type' => 'planner_ready']",php)
        self.assertIn("MYSQLI_TRANS_START_READ_ONLY",php)
        for item in ['writer.ini','process_requests','admin.cnf','testRabbitMQ.ini']:
            self.assertNotIn(item,unit+php)

    def test_no_credential_storage_before_mount(self):
        r=Mock()
        r.mounted.side_effect=RuntimeError('locked')
        with self.assertRaisesRegex(RuntimeError,'locked'):
            standby.read_health(r)
        r.status.assert_not_called()


if __name__=='__main__':
    unittest.main()
