"""Offline tests using configuration data only. No broker, host or service changes."""
import base64
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import cluster as c


class ClusterTests(unittest.TestCase):
    def test_isolated_names_and_ports(self):
        for n, (machine, _, ip) in c.HOSTS.items():
            env = c.environment(n)
            config = c.config(n)
            units = c.units(n)
            self.assertIn(f'listeners.tcp.1 = {ip}:5678',config)
            self.assertIn(f'distribution.listener.interface = {ip}',config)
            self.assertEqual('14369',env['ERL_EPMD_PORT'])
            self.assertEqual('25678',env['RABBITMQ_DIST_PORT'])
            self.assertEqual('/opt/applyweek-mq/erlang',env['ERL_ROOTDIR'])
            self.assertEqual('/var/lib/applyweek-mq',env['HOME'])
            self.assertEqual('aw@awmq'+str(n),env['RABBITMQ_NODENAME'])
            self.assertIn(machine,c.inetrc())
            self.assertIn(ip.replace('.',','),c.inetrc())
            if n == c.SEED:
                self.assertNotIn('cluster_formation',config)
            else:
                self.assertIn('nodes.1 = aw@awmq3',config)
            broker = units['applyweek-mq.service']
            self.assertIn('IPAddressDeny=any',broker)
            self.assertIn('IPAddressAllow='+c.WORKER_IP+'/32',broker)
            self.assertNotIn(c.WORKER_IP,units['applyweek-mq-epmd.service'])
            self.assertNotIn('rabbitmq-server.service',''.join(units.values()))
            self.assertNotIn('/etc/hosts',''.join(units.values()))

    def test_private_import(self):
        values = {name:base64.b64encode(bytes(36)).decode() for name in c.RIGHTS}
        defs = c.definitions(values)
        self.assertEqual({q['name'] for q in defs['queues']},{c.REQUESTS,c.ERRORS})
        for queue in defs['queues']:
            self.assertEqual(queue['vhost'],'applyweek_live')
            self.assertEqual(queue['arguments']['x-queue-type'],'quorum')
            self.assertEqual(queue['arguments']['x-quorum-initial-group-size'],3)
            self.assertTrue(queue['durable'])
        self.assertEqual(defs['bindings'][0]['routing_key'],'jobs')
        self.assertTrue(all(user['tags']==[] for user in defs['users']))
        for wrong in [{},dict(values,extra=values['aw_web']),dict(values,aw_logs='bad')]:
            with self.assertRaises((RuntimeError,ValueError)):
                c.definitions(wrong)

    def test_private_input_mode(self):
        with tempfile.TemporaryDirectory() as d:
            source = Path(d)/'input'
            source.write_bytes(b'an invented fixture')
            source.chmod(0o644)
            with self.assertRaises(RuntimeError):
                c.private(source,source.stat().st_uid)
            source.chmod(0o600)
            self.assertEqual(c.private(source,source.stat().st_uid),source.read_bytes())
            link=Path(d)/'link'
            link.symlink_to(source)
            with self.assertRaises(OSError):
                c.private(link,source.stat().st_uid)

    def test_vhost_permissions_and_routes(self):
        users = [dict(user=name,tags=[]) for name in c.RIGHTS]
        hosts = [dict(name=c.HOST)]
        binds = [dict(source_name=c.TOPIC,destination_name=c.REQUESTS,
                      destination_kind='queue',routing_key='jobs')]
        c.verify_acl(users,hosts,c.permissions(),binds)
        wrong = c.permissions()
        wrong[0]['read']='.*'
        for args in [(users,hosts,wrong,binds),(users,hosts,c.permissions(),[]),
                     (users,hosts+[dict(name='applyweek_qa')],c.permissions(),binds),
                     (users+[dict(user='guest',tags=['administrator'])],hosts,c.permissions(),binds)]:
            with self.assertRaises(RuntimeError):
                c.verify_acl(*args)

    def test_healthy_cluster_and_queues(self):
        nodes=list(c.NODES.values())
        report=dict(disk_nodes=nodes,running_nodes=nodes,alarms=[],partitions={})
        self.assertEqual(c.member_check(report),set(nodes))
        with self.assertRaises(RuntimeError):
            c.member_check(dict(report,running_nodes=nodes+['rabbit@other']))
        with self.assertRaises(RuntimeError):
            c.member_check(dict(report,alarms=['memory']))
        state=dict(durable=True,type='quorum',members=nodes,online=nodes,
                   leader=nodes[0],state='running',consumers=0)
        records = [dict(name=q,**state) for q in [c.REQUESTS,c.ERRORS]]
        self.assertEqual(c.queue_check(records)[c.REQUESTS]['online'],3)
        for bad in [dict(type='classic'),dict(members=['other']),dict(durable=False)]:
            with self.assertRaises(RuntimeError):
                c.queue_check([records[0],dict(records[1],**bad)])

    def test_import_requires_healthy_cluster(self):
        with patch.object(c,'ctl',return_value=dict(disk_nodes=[],running_nodes=[])) as ctl:
            with self.assertRaises(RuntimeError):
                c.configure(c.SEED,Path('/never/read'),1)
            ctl.assert_called_once_with(c.SEED,'cluster_status')


if __name__=='__main__':
    unittest.main()
