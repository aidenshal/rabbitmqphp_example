"""Offline template and policy checks. No listeners, role changes or network calls."""
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('gate_install', Path(__file__).with_name('install.py'))
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)
render = installer.renderer.render
DNS = 'applyweek.example.ts.net'
VIP = '100.119.222.239'


class StaticGateway(unittest.TestCase):
    def test_loopback_primary_and_redirect_policy(self):
        for host in ('it490server', 'it490server4'):
            config = render(host, DNS, VIP)
            listeners = [line.strip() for line in config.splitlines() if line.strip().startswith('bind ')]
            self.assertEqual(len(listeners), 1)
            self.assertTrue(listeners[0].startswith('bind 127.0.0.1:9444 ssl crt '))
            self.assertIn('default_backend original', config)
            self.assertIn('100.86.240.7:443 ssl', config)
            self.assertIn('verify required verifyhost sample.test', config)
            self.assertNotIn('verify none', config)
            self.assertNotIn('@', config)
            self.assertIn('retries 0', config)
            self.assertIn('retry-on none', config)
            self.assertIn('!app_location', config)
            self.assertNotIn('redirect location', config)

    def test_local_gate_is_only_on_server_4(self):
        primary = render('it490server', DNS, VIP)
        self.assertNotIn('9443', primary)
        self.assertNotIn('lua-load', primary)
        standby = render('it490server4', DNS, VIP)
        self.assertIn('lua.applyweek_route', standby)
        self.assertIn('127.0.0.1:9443 ssl', standby)
        self.assertIn('verify required verifyhost localhost', standby)
        self.assertIn('deny_status 503', standby)
        self.assertIn('use_backend local_origin if { var(txn.route) -m str local }', standby)

    def test_only_expected_hosts_and_names(self):
        for host, name, ip in [('it490server3', DNS, VIP), ('it490server', 'applyweek.example.com', VIP),
                               ('it490server', DNS+'\nfrontend test', VIP),
                               ('it490server4', DNS, '100.86.240.7'),
                               ('it490server', DNS, '192.168.64.7')]:
            with self.assertRaises(ValueError):
                render(host, name, ip)

    def test_no_automatic_advertisement(self):
        unit = (installer.HERE/'applyweek-gateway.service').read_text()
        self.assertIn('DynamicUser=yes', unit)
        self.assertIn('LoadCredential=service.pem:', unit)
        self.assertIn('ExecStartPre='+str(installer.BINARY)+' -c ', unit)
        for path in ['install.py', 'health.py', 'applyweek-gateway.service']:
            self.assertNotIn('tailscale serve', (installer.HERE/path).read_text())


if __name__ == '__main__':
    unittest.main()
