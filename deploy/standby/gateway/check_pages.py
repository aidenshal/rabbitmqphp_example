"""Use the real Service IP in TLS and HTTP but connect to this host's local proxy only."""
from http.client import HTTPConnection
import socket
import ssl
import sys

ADDRESS = '100.119.222.239'
GATEWAY = '/etc/applyweek-gateway/service.crt'
STANDBY = '/etc/applyweek-standby/web/site.crt'


class LocalConnection(HTTPConnection):
    def __init__(self, name, port, context):
        super().__init__(name, timeout=8)
        self.context = context
        self.local_port = port

    def connect(self):
        raw = socket.create_connection(('127.0.0.1',self.local_port),timeout=self.timeout)
        self.sock = self.context.wrap_socket(raw,server_hostname=self.host)


def check_pages(name, port, certificate, connection_type=LocalConnection):
    context=ssl.create_default_context(cafile=certificate)
    for page in ['login.php','register.php','version.txt','assets/style.css',
                 'dashboard.php','jobs.php','plan.php']:
        connection=connection_type(name,port,context)
        try:
            connection.request('GET','/'+page,headers={'Connection':'close'})
            response=connection.getresponse()
            body=response.read(65536)
            if page in ('dashboard.php','jobs.php','plan.php'):
                ok=response.status==302 and response.getheader('Location') in ('login.php','/login.php')
            elif page=='version.txt':
                ok=response.status==200 and body.strip()==b'1.0.12'
            elif page.endswith('.css'):
                ok=response.status==200 and b'.auth' in body
            else:
                ok=response.status==200 and b'<form' in body and b'action="'+page.encode()+b'"' in body
            if not ok:
                sys.exit('HOLD check '+page+' HTTP '+str(response.status)+' on '+str(port))
            print('PASS',port,page,response.status)
        finally:
            connection.close()


if __name__=='__main__':
    host=socket.gethostname()
    if host not in ('it490server','it490server4'):
        sys.exit('Use the appropriate web host.')
    check_pages(ADDRESS,9444,GATEWAY)
    if host=='it490server4':
        check_pages('127.0.0.1',9443,STANDBY)
    print('PASS local HTTPS checks only. No login, traffic change or failover.')
