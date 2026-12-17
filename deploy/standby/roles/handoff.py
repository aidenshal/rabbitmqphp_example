"""Operator-supervised S2 -> S3 handoff primitives. Not a heartbeat or automatic promotion job."""
import contextlib
import fcntl
import hashlib
import hmac
import ipaddress
import json
import os
from pathlib import Path
import pwd
import re
import resource
import secrets
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, rsa, x25519
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

S2,S3=49002,49003
IPS={S2:'100.103.127.97',S3:'100.95.194.75'}
HOSTS={'it490server2':S2,'it490server3':S3}
USERS={S2:'aiden_shal',S3:'aidens'}
APPS={S2:'aw_prod_app',S3:'aw_s3_app'}
SERVICES={S2:'applyweek-hsb.service',S3:'applyweek-receiver.service'}
PORT=3313
STREAM="'aw_s2_stream'@'"+IPS[S2]+"'"
UNIT_DIR=Path('/etc/systemd/system')
BACKEND='applyweek-backend.service'
WORKER='applyweek-standby-worker.service'
LIVE='applyweek-quorum-worker.service'
OBSERVE='applyweek-quorum-observe.service'
PERMIT=Path('/run/applyweek-ha/permit.json')
AUTHORIZED=Path('/etc/applyweek-quorum-worker/authorized')
CODE=Path('/opt/applyweek-quorum-worker')
VAULT=Path('/var/lib/applyweek-receiver/vault')
SCRIPT=Path('/etc/applyweek-handoff/handoff.py')
STATE=Path('/var/lib/applyweek-handoff')
TICKET=Path('/run/applyweek-handoff.json')
UUID=r'[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}'
STEP={'ready':S3,'fence':S2,'reverse':S3,'rejoin':S2,'release':S3}
PREVIOUS={'ready':None,'fence':'ready','reverse':'fence','rejoin':'reverse','release':'rejoin'}
ENV={'PATH':'/usr/sbin:/usr/bin:/sbin:/bin','LC_ALL':'C'}
PINNED={
    'production_copy.py':'359abf9a5db21a77b3be49b0acd71d6fcf6356a57278e2f4bdce67151a85fc8b',
    'primary.py':'616803d46247c3315823e2255600cf3ec5fbd2ab6edf5bf7e0cf6ab6a76a7ed9',
    'receiver.py':'7b39f9bb63a5c44afb0f35e4d1f841fa11917b5a11d95053d6c22007f349c578',
}
PHP_FILES={
    'get_host_info.inc':'d538079c977ca06911b9c302ef4b2d1aa2f77cc376b92e0770b401296cafe602',
    'path.inc':'96887d26a81f849f05cdabd41fc82ab2b864c2919bfcbfd562b40332e01c44b2',
    'rabbitMQLib.inc':'74269f3c5fe8f5225687aacdf09b44e8978a2b31adf8eeb50f67ba5fbe9f1add',
    'login.php.inc':'7e23c0e5ee0b347d691b0b2ad6b517df772752ef3acb3862d6be4ff360bd2da0',
    'planner.php.inc':'5b7381c3ecd3569ee67464a34388d5860dbab8e6538932ec98f5c5983cbb0cd4',
    'testRabbitMQServer.php':'3453ee55c0388e18d92f819d54e2b1a0fd36d3fe289a0b0192de07470a4e442e',
    'logging/events.php':'b8974ef5f8ba11f3f2fb93f2931c2a0eba2c27fa14fc6f2f5d1c6f703734e955',
    'live_worker.php':'987a985c47a568362b4e7f42793d7986ba1f0962875ef848838c900ab7011893',
}
DEFINITIONS={
    S2:{
        LIVE:'69ad27deb94c03a3aaba9f0f3b7ead576bb95edecb099efe7c39f55c4cae4853',
        OBSERVE:'c9ddfbb1ff0ca8fd0a489f2171add47ef78143a6eda403229916c4b81cb9d609',
        'applyweek-rejoined-check.service':'0bec1d071f5c8353ea1d2dec843661f2779729334eddbc8f662111add0be349d',
        'applyweek-rejoined-check.timer':'7eb96d3008514544398710195fd7b5a716d851c85ce5c4a272b4970bba7391ee',
    },
    S3:{LIVE:'72ed000a53a9b52dd62f7528b9255868ae31a7fb94adb45d1e924db1feca42b5'},
}


class Hold(RuntimeError):
    """Only a fixed message from the local safety checks may reach the console."""


def check(ok,reason):
    if not ok:
        raise Hold(reason)


def encode(obj):
    return json.dumps(obj,sort_keys=True,separators=(',',':'),allow_nan=False).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def atomic(path,data,mode=0o600,uid=0,gid=0):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as tmp:
        tmp.write(data.encode() if isinstance(data,str) else data)
        os.fchown(tmp.fileno(),uid,gid)
        os.fchmod(tmp.fileno(),mode)
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name,path)
    folder=os.open(path.parent,os.O_DIRECTORY|os.O_RDONLY)
    try:
        os.fsync(folder)
    finally:
        os.close(folder)


def private(path):
    info=path.lstat()
    check(stat.S_ISREG(info.st_mode) and info.st_uid==0 and info.st_mode&0o077==0
          and info.st_nlink==1 and info.st_size<=32768,'Require a private, root-owned file')
    return path.read_bytes()


def ctl(*args):
    result=subprocess.run(['/usr/bin/systemctl',*args],env=ENV,cwd='/',capture_output=True,timeout=120)
    check(result.returncode==0,'Check systemd '+args[0])
    return result.stdout.decode().strip()


def inactive(unit):
    check(ctl('show',unit,'-p','ActiveState','--value')=='inactive','Stop '+unit+' before continuing')


def public(key):
    return key.public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw).hex()


def secret(key):
    return key.private_bytes(serialization.Encoding.Raw,serialization.PrivateFormat.Raw,
                             serialization.NoEncryption())


def derive(key,peer,run):
    other=x25519.X25519PublicKey.from_public_bytes(bytes.fromhex(peer))
    return HKDF(algorithm=hashes.SHA256(),length=32,salt=bytes.fromhex(run),
                info=b'ApplyWeek reverse stream').derive(key.exchange(other))


def checkpoint(value,number):
    file,pos=value
    prefix='prod-bin' if number==S2 else 's3-bin'
    check(re.fullmatch(prefix+r'\.\d{6,}',file) and type(pos) is int and 4<=pos<2**63,
          'Bad checkpoint')
    return [file,pos]


def current_ticket(step,number,uuid):
    ticket=json.loads(private(TICKET))
    check(ticket['step']==step and ticket['node']==number and ticket['uuid']==uuid and
          ticket['drained'] is True and ticket['supervised'] is True and
          re.fullmatch(UUID,ticket['peer_uuid']) and ticket['peer_uuid']!=uuid and
          all(re.fullmatch('[a-f0-9]{64}',ticket[k]) for k in ['run','peer_key']),
          'Supervisor approval incomplete')
    pins=json.loads(private(STATE/'approval.json'))
    check(pins=={k:ticket[k] for k in ['node','uuid','peer_uuid','run','peer_key']},
          'Approval file differs from the planned run')
    check(type(ticket['expires']) is int and 0<ticket['expires']-time.time()<=300,
          'Missing fresh supervisor approval')
    return ticket


def receipt(step,ticket,body,key,previous):
    data=dict(kind='ApplyWeek role handoff v1',step=step,node=ticket['node'],uuid=ticket['uuid'],
              peer_uuid=ticket['peer_uuid'],run=ticket['run'],issued=int(time.time()),
              previous=sha(encode(previous)),body=body)
    return dict(data=data,signature=key.sign(encode(data)).hex())


def incoming(step,ticket):
    prior=PREVIOUS[step]
    if prior is None:
        return None
    envelope=json.loads(private(STATE/'incoming.json'))
    data=envelope['data']
    peer=ed25519.Ed25519PublicKey.from_public_bytes(bytes.fromhex(ticket['peer_key']))
    peer.verify(bytes.fromhex(envelope['signature']),encode(data))
    check(data['step']==prior and data['node']==STEP[prior] and
          data['kind']=='ApplyWeek role handoff v1' and data['uuid']==ticket['peer_uuid']
          and data['peer_uuid']==ticket['uuid'] and data['run']==ticket['run']
          and type(data['issued']) is int and -5<=time.time()-data['issued']<300,
          'Unrelated or stale peer receipt')
    earlier=PREVIOUS[prior]
    previous=json.loads(private(STATE/(earlier+'.json'))) if earlier else None
    check(data['previous']==sha(encode(previous)),'Receipt chain mismatch')
    return envelope


class Endpoint:
    def __init__(self,number):
        self.number=number
        self.service=SERVICES[number]
        etc=Path('/etc/applyweek-hsb' if number==S2 else '/etc/applyweek-receiver')
        for name in (['primary.py','production_copy.py'] if number==S2 else ['receiver.py']):
            check(sha(private(etc/name))==PINNED[name],'Review installed helper '+name)
        sys.path.insert(0,str(etc))
        if number==S2:
            import primary as h
            from production_copy import status
            check(h.READY.is_file(),'Production primary marker missing')
            self.sql=h.NEW.sql
            self.state=lambda:status(h.NEW)
            self.rows=lambda:sha(b'\n'.join(h.NEW.rows()))
            self.wait=h.NEW.wait
            self.config=h.CONF
            sock=h.NEW.sock
            datadir=h.STORE
        else:
            import receiver as h
            h.mounted()
            self.sql=h.mysql
            self.state=h.state
            self.rows=h.row_hash
            self.wait=h.start
            self.config=etc/'receiver.cnf'
            sock=h.SOCKET
            datadir=h.STORE/'data'
        self.h=h
        self.uuid=self.sql('SELECT @@server_uuid')
        check(re.fullmatch(UUID,self.uuid),'Check local UUID')
        flags=self.sql('SELECT @@server_id,@@socket,@@datadir,@@log_bin,@@gtid_mode,@@binlog_format,@@log_replica_updates')
        check(flags.split()==[str(number),str(sock),str(datadir)+'/','1','OFF','ROW','1'],
              'Wrong database identity or logging settings')
        schemas=self.sql("SELECT schema_name FROM information_schema.schemata WHERE schema_name NOT IN "
                         "('sys','mysql','performance_schema','information_schema')")
        check(schemas=='login' and self.sql('SHOW TABLES IN login').split()==h.TABLES,
              'Expected only Production and five tables')
        check(self.sql("SELECT COUNT(*) FROM performance_schema.persisted_variables WHERE "
                       "VARIABLE_NAME IN ('read_only','super_read_only','skip_replica_start')")=='0',
              'Review persistent role overrides')

    def local_log(self):
        file,pos=self.sql('SHOW BINARY LOG STATUS').split()[:2]
        return checkpoint([file,int(pos)],self.number)

    def locked(self):
        user=APPS[self.number]
        check(self.sql('SELECT @@read_only,@@super_read_only').split()==['1','1'] and
              self.sql(f"SELECT CONCAT(host,':',account_locked) FROM mysql.user WHERE user='{user}'")=='localhost:Y',
              'Require locked local writer and both read-only flags')
        check(self.sql(f"SELECT COUNT(*) FROM information_schema.processlist WHERE user='{user}'")=='0',
              'Existing application connections')
        check(self.sql('SELECT @@server_uuid')==self.uuid,'Unexpected database restart or identity')
        check('super-read-only=ON' in self.config.read_text().splitlines(),'Missing boot fence')

    def follower(self,source,uuid,position,exact=True):
        self.locked()
        file,pos=checkpoint(position,source)
        check(self.sql('SELECT COUNT(*) FROM performance_schema.replication_connection_configuration')=='1',
              'Expected exactly one receiver channel')
        expected={'Source_Host':IPS[source],'Source_Port':str(3312 if source==S2 else PORT),
                  'Source_User':'aw_s3_stream' if source==S2 else 'aw_s2_stream',
                  'Source_UUID':uuid,'Source_Server_Id':str(source),'Source_SSL_Allowed':'Yes',
                  'Source_SSL_Verify_Server_Cert':'Yes','Replicate_Do_DB':'login',
                  'Replicate_Wild_Do_Table':'login.%','Replica_IO_Running':'Yes','Replica_SQL_Running':'Yes',
                  'Last_IO_Errno':'0','Last_SQL_Errno':'0'}
        for _ in range(30):
            state=self.state()
            if all(state.get(k)==v for k,v in expected.items()):
                break
            time.sleep(1)
        else:
            raise RuntimeError('Check peer, TLS, filters or replication threads')
        check(self.sql(f"SELECT SOURCE_POS_WAIT('{file}',{pos},20)").isdigit(),'Checkpoint pending')
        state=self.state()
        check(all(state.get(k)==v for k,v in expected.items()) and state.get('Seconds_Behind_Source')=='0',
              'Replication health changed')
        if exact:
            check([state['Relay_Source_Log_File'],int(state['Exec_Source_Log_Pos'])]==position and
                  [state['Source_Log_File'],int(state['Read_Source_Log_Pos'])]==position,
                  'Received and applied positions must equal the signed final position')
        return [state['Relay_Source_Log_File'],int(state['Exec_Source_Log_Pos'])]

    def restart(self,config):
        old=self.config.read_text()
        check('super-read-only=ON' in config.splitlines(),'Refuse writable startup')
        atomic(STATE/'before-restart.cnf',old)
        atomic(self.config,config,0o644)
        ctl('restart',self.service)
        self.wait()
        self.locked()


def reviewed(path,digest):
    info=path.lstat()
    check(stat.S_ISREG(info.st_mode) and info.st_uid==0 and info.st_nlink==1 and
          stat.S_IMODE(info.st_mode)==0o644 and path.resolve()==path and sha(path.read_bytes())==digest,
          'Review installed '+path.name)


def staged(number):
    check(not any(os.path.lexists(p) for p in (AUTHORIZED,PERMIT,STATE/'release.json')),
          'Review existing worker authorization')
    for name,digest in PHP_FILES.items():
        reviewed(CODE/name,digest)
    # Inactive alone is insufficient. A unit that does not exist may also look inactive.
    for name,digest in DEFINITIONS[number].items():
        path=UNIT_DIR/name
        reviewed(path,digest)
        properties='LoadState,UnitFileState,NeedDaemonReload,FragmentPath,DropInPaths'
        values=ctl('show',name,'--all','--property='+properties)
        props=dict(line.split('=',1) for line in values.splitlines() if '=' in line)
        check(props.get('LoadState')=='loaded' and props.get('NeedDaemonReload')=='no' and
              props.get('FragmentPath')==str(path) and props.get('DropInPaths')=='',
              'Check loaded unit '+name)
        if name!=OBSERVE:
            inactive(name)
            expected='disabled' if name.endswith('.timer') else 'static'
            check(props.get('UnitFileState')==expected,'Require dormant '+name)


def enrollment(number,run):
    # A matching run-specific proof prevents fencing S2 with missing or unrelated broker keys.
    folder=VAULT/'standby' if number==S3 else AUTHORIZED.parent
    info=folder.lstat()
    check(stat.S_ISDIR(info.st_mode) and info.st_uid==0 and stat.S_IMODE(info.st_mode)==0o700
          and folder.resolve()==folder,'Check local worker credential directory')
    record=json.loads(private(folder/'worker.json'))
    check(set(record)=={'worker_key','user','password'} and record['user']=='aw_worker' and
          re.fullmatch('[a-f0-9]{128}',record['worker_key']) and re.fullmatch('[a-f0-9]{64}',record['password']),
          'Review worker enrollment')
    pair=bytes.fromhex(record['worker_key'])
    check(public(x25519.X25519PrivateKey.from_private_bytes(pair[:32]))==pair[32:].hex(),
          'Worker key mismatch')
    return hmac.digest(bytes.fromhex(record['password']),b'ApplyWeek worker v1'+bytes.fromhex(run)+pair,'sha256').hex()


def ready(db,ticket,prior):
    db.locked()
    staged(S3)
    restricted(db)
    proof=enrollment(S3,ticket['run'])
    check((db.h.VAULT/'source.uuid').read_text().strip()==ticket['peer_uuid'],'Primary UUID mismatch')
    ctl('is-active','--quiet',WORKER)
    ctl('is-active','--quiet',db.h.TIMER)
    check(re.fullmatch(rb'user=aw_s3_app\npassword=[0-9a-f]{48}\ndatabase=login\nsocket='+
                       re.escape(db.h.SOCKET.encode())+b'\n',private(db.h.VAULT/'standby/writer.ini')),
          'Check locked standby writer settings')
    check(db.sql("SELECT COUNT(*) FROM mysql.user WHERE host<>'localhost'")=='0',
          'Unexpected pre-existing remote identity')
    check(db.sql('SELECT @@skip_networking')=='1','Check private receiver socket')
    state=db.state()
    point=[state['Source_Log_File'],int(state['Read_Source_Log_Pos'])]
    return {'received':db.follower(S2,ticket['peer_uuid'],point,False),'worker':proof}


def guard(unit):
    path=UNIT_DIR/(unit+'.d/90-fenced.conf')
    return path,'[Unit]\nConditionPathExists=!'+str(path)+'\n'


def guarded(units):
    for unit in units:
        path,text=guard(unit)
        check(path.read_text()==text and not path.is_symlink() and path.stat().st_uid==0 and
              str(path) in ctl('show',unit,'-p','DropInPaths','--value').split(),
              'A worker is missing its persistent guard')
        inactive(unit)


def inhibit(units):
    for unit in units:
        path,_=guard(unit)
        check(not os.path.lexists(path) and ctl('show',unit,'-p','LoadState','--value')=='loaded',
              'Check worker installation and existing guards')
    for unit in units:
        path,text=guard(unit)
        path.parent.mkdir(mode=0o755,exist_ok=True)
        check(not path.parent.is_symlink() and path.parent.stat().st_uid==0 and
              path.parent.stat().st_mode&0o022==0,'Check worker unit directory')
        atomic(path,text,0o644)
    ctl('daemon-reload')
    ctl('stop',*units)
    guarded(units)


def require_fence(db,quiet=True):
    db.locked()
    guarded([BACKEND,LIVE,OBSERVE])
    if quiet:
        check(db.sql('SELECT COUNT(*) FROM information_schema.innodb_trx '
                     'WHERE trx_mysql_thread_id<>CONNECTION_ID()')=='0','Check outstanding transactions')


def fence(db,ticket,prior):
    staged(S2)
    check(hmac.compare_digest(prior['worker'],enrollment(S2,ticket['run'])),
          'The two worker enrollments differ')
    db.h.verify_primary()
    db.h.config_test()
    check(db.config.read_text()==db.h.new_config(True),
          'Check original primary startup settings')
    check(db.sql("SELECT COUNT(*) FROM information_schema.processlist WHERE user='aw_s3_stream' "
                 "AND command LIKE 'Binlog Dump%'")=='1','Require active receiver')
    key=x25519.X25519PrivateKey.generate()
    atomic(STATE/'wrap.key',secret(key))
    atomic(STATE/'initial.cnf',db.config.read_text())
    # Persist the boot guard before locking the active app. Never restart a fenced writer on error.
    inhibit([BACKEND,LIVE,OBSERVE])
    atomic(db.config,db.config.read_text()+'super-read-only=ON\n',0o644)
    db.sql("SET SESSION sql_log_bin=0; ALTER USER 'aw_prod_app'@'localhost' ACCOUNT LOCK; "
           "SET GLOBAL super_read_only=ON")
    require_fence(db)
    final=db.local_log()
    digest=db.rows()
    require_fence(db)
    check(db.local_log()==final,'Source changed while fenced')
    return {'final':final,'digest':digest,'wrap':public(key)}


def store_file(db,filename,data):
    path=db.h.STORE/filename
    user=pwd.getpwnam('applyweek-receiver' if db.number==S3 else 'applyweek-hsb')
    check(not os.path.lexists(path) and not path.parent.is_symlink() and
          path.parent.stat().st_uid==user.pw_uid,'Check private database directory')
    atomic(path,data,0o600,user.pw_uid,user.pw_gid)
    return path


def certificates(db):
    # This private CA signs a single server certificate. Never export its signing key.
    now=datetime.now(timezone.utc)
    issuer=x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME,'ApplyWeek S3 stream')])
    ca=rsa.generate_private_key(public_exponent=65537,key_size=3072)
    server=rsa.generate_private_key(public_exponent=65537,key_size=3072)

    def sign(key,is_ca):
        name=issuer if is_ca else x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME,IPS[S3])])
        builder=(x509.CertificateBuilder().issuer_name(issuer).subject_name(name)
                 .public_key(key.public_key()).serial_number(x509.random_serial_number())
                 .not_valid_before(now-timedelta(minutes=5)).not_valid_after(now+timedelta(days=730))
                 .add_extension(x509.BasicConstraints(ca=is_ca,path_length=0 if is_ca else None),True))
        if not is_ca:
            builder=builder.add_extension(x509.SubjectAlternativeName(
                [x509.IPAddress(ipaddress.ip_address(IPS[S3]))]),False)
            builder=builder.add_extension(x509.ExtendedKeyUsage([x509.ExtendedKeyUsageOID.SERVER_AUTH]),False)
        return builder.sign(ca,hashes.SHA256()).public_bytes(serialization.Encoding.PEM)

    cert=sign(ca,True)
    store_file(db,'reverse-ca.pem',cert)
    store_file(db,'reverse-cert.pem',sign(server,False))
    store_file(db,'reverse-key.pem',server.private_bytes(serialization.Encoding.PEM,
               serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    return cert.decode()


def restricted(db):
    allow=ctl('show',db.service,'-p','IPAddressAllow','--value').split()
    deny=ctl('show',db.service,'-p','IPAddressDeny','--value').split()
    check(allow==[IPS[S2]+'/32'] and ('0.0.0.0/0' in deny or 'any' in deny),
          'Check receiver systemd IP restrictions')
    info=Path(db.h.SOCKET).lstat()
    check(stat.S_ISSOCK(info.st_mode) and stat.S_IMODE(info.st_mode)==0o660 and
          info.st_uid==pwd.getpwnam(db.h.NAME).pw_uid and info.st_gid==pwd.getpwnam(db.h.NAME).pw_gid,
          'Check private socket restrictions')


def stream_only(db):
    restricted(db)
    check(db.sql('SELECT @@bind_address,@@port,@@require_secure_transport,@@skip_name_resolve,'
                 '@@skip_replica_start').split()==[IPS[S3],str(PORT),'1','1','1'],
          'Check reverse listener')
    check(db.sql("SELECT user,host,ssl_type,account_locked FROM mysql.user WHERE host<>'localhost'").split()
          ==['aw_s2_stream',IPS[S2],'ANY','N'],'Require one TLS-only peer')
    check(db.sql("SELECT COUNT(*) FROM performance_schema.replication_connection_configuration")=='1' and
          db.state().get('Replica_IO_Running')=='No' and db.state().get('Replica_SQL_Running')=='No',
          'Forward channel must remain stopped')
    for unit in [WORKER,db.h.TIMER,db.h.PROBE]:
        inactive(unit)
    guarded([LIVE])


def local_admin_change(db,statement):
    # The regular read_only flag stays on. No grant or password is sent down either stream.
    db.locked()
    try:
        db.sql('SET SESSION sql_log_bin=0; SET GLOBAL super_read_only=OFF; '+statement)
    finally:
        db.sql('SET GLOBAL super_read_only=ON')
    db.locked()


def reverse(db,ticket,prior):
    staged(S3)
    final=checkpoint(prior['final'],S2)
    restricted(db)
    check(db.sql('SELECT @@skip_networking')=='1' and
          db.sql("SELECT COUNT(*) FROM mysql.user WHERE host<>'localhost'")=='0',
          'Unexpected receiver network settings')
    before=db.config.read_text()
    check(before.count('\nskip-networking\n')==1 and
          'skip-replica-start' not in before,'Check receiver startup profile')
    db.follower(S2,ticket['peer_uuid'],final)
    check(db.rows()==prior['digest'],'Fenced data does not match')
    inhibit([LIVE])
    ctl('disable','--now',db.h.TIMER,WORKER)
    ctl('stop',db.h.PROBE)
    db.follower(S2,ticket['peer_uuid'],final)
    db.sql('STOP REPLICA')
    state=db.state()
    check(state.get('Replica_IO_Running')=='No' and state.get('Replica_SQL_Running')=='No' and
          [state['Relay_Source_Log_File'],int(state['Exec_Source_Log_Pos'])]==final and
          [state['Source_Log_File'],int(state['Read_Source_Log_Pos'])]==final,
          'Forward channel moved during shutdown')
    check(db.rows()==prior['digest'],'Unexpected receiver changes')
    cert=certificates(db)
    password=secrets.token_hex(15)
    local_admin_change(db,f"CREATE USER {STREAM} IDENTIFIED BY '{password}' REQUIRE SSL "
                          f"WITH MAX_USER_CONNECTIONS 1; GRANT REPLICATION SLAVE ON *.* TO {STREAM}")
    # Keep the old channel metadata for a supervised recovery. Do not start it on reboot.
    settings=f"""
bind-address={IPS[S3]}
port={PORT}
skip-name-resolve
require-secure-transport=ON
skip-replica-start=ON
ssl-ca={db.h.STORE}/reverse-ca.pem
ssl-cert={db.h.STORE}/reverse-cert.pem
ssl-key={db.h.STORE}/reverse-key.pem
"""
    db.restart(before.replace('\nskip-networking\n',settings))
    stream_only(db)
    check(db.rows()==prior['digest'],'Check S3 snapshot after restart')
    key=x25519.X25519PrivateKey.generate()
    nonce=secrets.token_bytes(12)
    wrapped=AESGCM(derive(key,prior['wrap'],ticket['run'])).encrypt(nonce,password.encode(),encode(final))
    return dict(final=final,start=db.local_log(),digest=prior['digest'],ca=cert,
                public=public(key),nonce=nonce.hex(),sealed=wrapped.hex())


def rejoin(db,ticket,prior):
    require_fence(db)
    final=checkpoint(prior['final'],S2)
    start=checkpoint(prior['start'],S3)
    check(db.local_log()==final and db.rows()==prior['digest'],'Former primary changed')
    check(db.sql('SELECT COUNT(*) FROM performance_schema.replication_connection_configuration')=='0',
          'Former primary already has a channel')
    check(db.sql("SELECT COUNT(*) FROM information_schema.processlist WHERE user='aw_s3_stream'")=='0',
          'Old feed is still in use')
    cert=prior['ca'].encode()
    ca=x509.load_pem_x509_certificate(cert)
    check(ca.public_bytes(serialization.Encoding.PEM)==cert and
          ca.extensions.get_extension_for_class(x509.BasicConstraints).value.ca,
          'Expected one signed CA')
    key=x25519.X25519PrivateKey.from_private_bytes(private(STATE/'wrap.key'))
    password=AESGCM(derive(key,prior['public'],ticket['run'])).decrypt(
        bytes.fromhex(prior['nonce']),bytes.fromhex(prior['sealed']),encode(final)).decode()
    check(re.fullmatch('[a-f0-9]{30}',password),'Invalid stream identity')
    path=store_file(db,'reverse-ca.pem',cert)
    local_admin_change(db,f'ALTER USER {db.h.FEED} ACCOUNT LOCK')
    require_fence(db)
    db.restart(db.h.new_config(False)+"""super-read-only=ON
replicate-do-db=login
replicate-wild-do-table=login.%
relay-log=s2-relay
relay-log-recovery=ON
relay-log-space-limit=128M
max-relay-log-size=8M
replica-parallel-workers=1
""")
    require_fence(db)
    check(db.sql('SELECT @@skip_networking')=='1' and db.rows()==prior['digest'],
          'Check former primary after restart')
    db.sql(f"""CHANGE REPLICATION SOURCE TO SOURCE_HOST='{IPS[S3]}', SOURCE_PORT={PORT},
        SOURCE_USER='aw_s2_stream', SOURCE_PASSWORD='{password}', SOURCE_SSL=1,
        SOURCE_SSL_CA='{path}', SOURCE_SSL_VERIFY_SERVER_CERT=1,
        SOURCE_LOG_FILE='{start[0]}', SOURCE_LOG_POS={start[1]}, SOURCE_AUTO_POSITION=0,
        SOURCE_CONNECT_RETRY=5, SOURCE_RETRY_COUNT=86400, SOURCE_HEARTBEAT_PERIOD=2;
        START REPLICA""")
    db.follower(S3,ticket['peer_uuid'],start)
    check(db.rows()==prior['digest'],'Check rejoined data')
    require_fence(db)
    return dict(start=start,final=final,digest=prior['digest'],locked=True)


def require_permit(ticket):
    info=PERMIT.lstat()
    check(stat.S_ISREG(info.st_mode) and info.st_uid==0 and info.st_nlink==1 and info.st_size<=1024 and
          stat.S_IMODE(info.st_mode)==0o644,'Missing root-issued permit')
    value=json.loads(PERMIT.read_bytes())
    check(value['writer']==S3 and type(value['epoch']) is int and value['epoch']==ticket['epoch'] and
          value['epoch']>0 and type(value['expires']) is int and time.time()<value['expires'] and
          time.time()<ticket['expires'],'Require live permit for the approved S3 epoch')


def require_reverse_feed(db):
    check(db.sql("SELECT COUNT(*) FROM information_schema.processlist WHERE user='aw_s2_stream' "
                 f"AND command LIKE 'Binlog Dump%' AND host LIKE '{IPS[S2]}:%'")=='1',
          'Missing active return stream')


def release(db,ticket,prior):
    # A live lease alone cannot prove who wrote last. Demand the signed, rejoined S2 as well.
    local=json.loads(private(STATE/'reverse.json'))['data']['body']
    check(prior['locked'] is True and all(prior[k]==local[k] for k in ('digest','final','start')),
          'Mismatched rejoin receipt')
    db.locked()
    stream_only(db)
    require_reverse_feed(db)
    check(db.rows()==prior['digest'] and db.local_log()==prior['start'],'S3 changed while guarded')
    require_permit(ticket)
    db.unlock_attempted=True
    db.sql("SET SESSION sql_log_bin=0; SET GLOBAL super_read_only=OFF; "
           "ALTER USER 'aw_s3_app'@'localhost' ACCOUNT UNLOCK; SET GLOBAL read_only=OFF")
    check(db.sql('SELECT @@read_only,@@super_read_only').split()==['0','0'] and
          db.sql("SELECT account_locked FROM mysql.user WHERE user='aw_s3_app' AND host='localhost'")=='N',
          'Unexpected writer role')
    require_reverse_feed(db)
    guarded([LIVE])
    require_permit(ticket)
    return {'writer':S3,'epoch':ticket['epoch'],'worker_started':False}


def relock(db):
    # The S3 worker is still inhibited. Do not start either worker on any exception.
    db.sql('SET GLOBAL super_read_only=ON')
    try:
        db.sql("SET SESSION sql_log_bin=0; SET GLOBAL super_read_only=OFF; "
               "ALTER USER 'aw_s3_app'@'localhost' ACCOUNT LOCK")
    finally:
        db.sql('SET GLOBAL super_read_only=ON')
    db.locked()


def monitor(db):
    check(db.number==S2,'Monitor is only for the rejoined Server 2')
    handoff=json.loads(private(STATE/'rejoin.json'))
    key=ed25519.Ed25519PrivateKey.from_private_bytes(private(STATE/'identity.key'))
    key.public_key().verify(bytes.fromhex(handoff['signature']),encode(handoff['data']))
    data=handoff['data']
    check(data['uuid']==db.uuid and data['node']==S2 and data['step']=='rejoin' and
          data['body']['locked'] is True and db.sql('SELECT @@skip_networking')=='1',
          'Check rejoined receiver identity')
    require_fence(db,quiet=False)
    state=db.state()
    point=[state['Source_Log_File'],int(state['Read_Source_Log_Pos'])]
    print('PASS rejoined S2 receiver applied',*db.follower(S3,data['peer_uuid'],point,False))


def execute(step,db):
    if step=='inspect':
        print('Local database',db.number,db.uuid)
        print('read_only super_read_only skip_networking',db.sql(
              'SELECT @@read_only,@@super_read_only,@@skip_networking'))
        print('Local binary log',*db.local_log())
        return
    if step=='monitor':
        monitor(db)
        return
    check(os.environ.get('SUDO_USER')==USERS[db.number],'Use the local operator account and sudo')
    if step=='identity':
        STATE.mkdir(mode=0o700,exist_ok=True)
    info=STATE.lstat()
    check(stat.S_ISDIR(info.st_mode) and info.st_uid==0 and stat.S_IMODE(info.st_mode)==0o700,
          'Check root-only state')
    identity=STATE/'identity.key'
    if step=='identity' and not os.path.lexists(identity):
        atomic(identity,secret(ed25519.Ed25519PrivateKey.generate()))
    key=ed25519.Ed25519PrivateKey.from_private_bytes(private(identity))
    if step=='identity':
        print('Public identity',db.number,db.uuid,public(key))
        return

    check(STEP[step]==db.number,'Wrong host for this step')
    ticket=current_ticket(step,db.number,db.uuid)
    previous=incoming(step,ticket)
    operation={'ready':ready,'fence':fence,'reverse':reverse,'rejoin':rejoin,'release':release}[step]
    marker=STATE/(step+'.started')
    output=STATE/(step+'.json')
    check(not os.path.lexists(marker) and not os.path.lexists(output),'Already attempted. Review first.')
    atomic(marker,ticket['run']+'\n')
    TICKET.unlink()
    try:
        body=operation(db,ticket,previous['data']['body'] if previous else None)
        if step=='rejoin':
            ctl('enable','--now','applyweek-rejoined-check.timer')
            ctl('is-active','--quiet','applyweek-rejoined-check.timer')
        check(time.time()<ticket['expires'] and
              (previous is None or time.time()-previous['data']['issued']<300),'Approval expired')
        atomic(output,encode(receipt(step,ticket,body,key,previous)))
    except BaseException:
        if step=='release' and getattr(db,'unlock_attempted',False):
            relock(db)
        raise
    print('PASS',step,'private receipt',output)


def interrupted(*_):
    raise Hold('Operator session interrupted')


def main():
    check(os.geteuid()==0 and len(sys.argv)==2 and sys.argv[1] in [*STEP,'identity','monitor','inspect'],
          'Use sudo on the designated host with one command')
    check(Path(__file__)==SCRIPT and SCRIPT.resolve()==SCRIPT and
          all(p.stat().st_uid==0 and p.stat().st_mode&0o022==0 for p in [SCRIPT,SCRIPT.parent]),
          'Check root-owned installation')
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    for sig in (signal.SIGHUP,signal.SIGTERM,signal.SIGINT):
        signal.signal(sig,interrupted)
    number=HOSTS[socket.gethostname()]
    paths=([Path('/run/lock/applyweek-worker.lock'),Path('/var/backups/applyweek/migration.lock')]
           if number==S2 else [Path('/run/applyweek-receiver.lock')])
    with contextlib.ExitStack() as stack:
        for path in paths:
            # /run/lock may be world writable. Do not follow links or accept non-root files.
            fd=os.open(path,os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CREAT|os.O_WRONLY,0o600)
            stack.callback(os.close,fd)
            info=os.fstat(fd)
            check(stat.S_ISREG(info.st_mode) and info.st_uid==0 and info.st_nlink==1,'Check lock ownership')
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        execute(sys.argv[1],Endpoint(number))


if __name__=='__main__':
    try:
        main()
    except BaseException as error:
        # Keep even malformed receipts, SQL and private credential paths out of journald.
        reason=str(error) if isinstance(error,Hold) else type(error).__name__
        sys.exit('STOP '+reason+'. Check both database roles before proceeding.')
