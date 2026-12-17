"""Check three HTTPS addresses from a tailnet client. No sign-ins or route changes."""
from hashlib import sha256
from http.client import HTTPSConnection, HTTPException
import importlib.util
from pathlib import Path
import re
import ssl
import sys

spec = importlib.util.spec_from_file_location('pages', Path(__file__).with_name('check_pages.py'))
pages = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pages)
ORIGINAL = '100.86.240.7'
# Public certificate fingerprints recorded over SSH, never private keys.
ORIGIN = 'bc385f9704678b0b23c33360afc672b7c9833f24fe199e2f0ecfc57ade6d4b40'
GATEWAYS = {
    '30c79db5f7df9b75565acb574e5fd0fe975e4fc038f24f8d0458f70a8594d65d': 'Server 1',
    '040a62bef52316027e63a302493d1a772a563e9e860dfbd434070362f993ae4f': 'Server 4',
}


class Entry(HTTPSConnection):
    observed = set()

    def __init__(self, name, port, context):
        super().__init__(name, port, timeout=10, context=context)

    def connect(self):
        super().connect()
        leaf = sha256(self.sock.getpeercert(binary_form=True)).hexdigest()
        expected = {ORIGIN: 'original'} if self.host == ORIGINAL else GATEWAYS
        if leaf not in expected:
            self.close()
            raise ValueError('Unexpected certificate. Verify the pins before proceeding.')
        self.observed.add(expected[leaf])


def verify(folder, dns):
    if not re.fullmatch(r'applyweek\.[a-z0-9-]+\.ts\.net', dns):
        raise ValueError('Use the private ApplyWeek service DNS name.')
    shared = folder / 'ApplyWeek-Gateway-Certificates' / 'ApplyWeek-HTTPS.crt'
    for host, cert in [(ORIGINAL, folder/'ApplyWeek-site.crt'), (pages.ADDRESS, shared), (dns, shared)]:
        Entry.observed.clear()
        print('Checking', host)
        pages.check_pages(host, 443, cert, Entry)
        print('Verified HTTPS via', ', '.join(sorted(Entry.observed)))
    print('PASS 21 signed-out checks for release 1.0.12. No account or role changes.')


if __name__ == '__main__':
    if len(sys.argv) != 3:
        sys.exit('Usage: verify_entry.py CERTIFICATE_PARENT SERVICE_DNS')
    try:
        verify(Path(sys.argv[1]), sys.argv[2])
    except (ValueError, OSError, HTTPException) as error:
        sys.exit('HOLD '+str(error))
