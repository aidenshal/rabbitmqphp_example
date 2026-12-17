"""Manage a separate three-machine RabbitMQ cluster for the Production request path."""
import base64
import fcntl
import json
import os
from pathlib import Path
import pwd
import re
import resource
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time

# Every physical machine has one vote. The second Mac VM only connects as a client.
HOSTS = {3: ('it490server3', 'aidens', '100.95.194.75'),
         1: ('it490server', 'aiden_shal', '100.86.240.7'),
         4: ('it490server4', 'aiden', '100.86.153.21')}
WORKER_IP = '100.103.127.97'
SEED = 3
AMQP, EPMD, DIST = 5678, 14369, 25678
SERVICE = 'applyweek-mq'
MAP = SERVICE + '-epmd'
CHECK = SERVICE + '-check'
ETC = Path('/etc') / SERVICE
ROOT = Path('/opt') / SERVICE
ERLANG = ROOT / 'erlang/bin'
SBIN = ROOT / 'rabbit/sbin'
HOME = Path('/var/lib') / SERVICE
UNITS = Path('/etc/systemd/system')
INSTALLED = ETC / 'cluster.py'
HOST = 'applyweek_live'
REQUESTS, ERRORS, TOPIC = 'applyweek.requests', 'applyweek.errors', 'applyweek.topic'
NODES = {n: 'aw@awmq' + str(n) for n in HOSTS}
ENV = dict(PATH='/usr/sbin:/usr/bin:/sbin:/bin', LANG='C.UTF-8', LC_ALL='C.UTF-8')
# Clients use server-generated exclusive callback queues. All application queues
# and bindings are provisioned by the operator before a client can connect.
CLIENT = (r'^amq\.gen-.*$', r'^(applyweek\.topic|amq\.default)$', r'^amq\.gen-.*$')
RIGHTS = {
    'aw_web': CLIENT, 'aw_collector': CLIENT,
    'aw_worker': ('^$', r'^amq\.default$', r'^applyweek\.requests$'),
    'aw_logs': ('^$', '^$', r'^applyweek\.errors$'),
}


def require(condition, msg):
    if not condition:
        raise RuntimeError(msg)


def private(path, owner):
    require(path.is_absolute(), 'Use an absolute private file path')
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as f:
        st = os.fstat(f.fileno())
        require(stat.S_ISREG(st.st_mode) and st.st_uid in {0, owner} and not st.st_mode & 0o077
                and 1 <= st.st_size < 4096, 'Require a private operator or root input file')
        return f.read(4096)


def run(*args, env=None, as_broker=False, timeout=45, step='system command'):
    opts = {}
    if as_broker:
        account = pwd.getpwnam(SERVICE)
        opts.update(user=account.pw_uid, group=account.pw_gid, extra_groups=[])
    # Never echo raw CLI responses or the input files into the journal.
    result = subprocess.run(args, env=env or ENV, cwd='/', capture_output=True,
                            stdin=subprocess.DEVNULL, timeout=timeout, **opts)
    require(result.returncode == 0, step + ' failed')
    return result.stdout.decode()


def write(path, data, mode=0o644, broker=False):
    with path.open('xb') as f:
        f.write(data if isinstance(data, bytes) else data.encode())
        if broker:
            u = pwd.getpwnam(SERVICE)
            os.fchown(f.fileno(), u.pw_uid, u.pw_gid)
        os.fchmod(f.fileno(), mode)


def environment(n):
    ip = HOSTS[n][2]
    return dict(ENV, HOME=str(HOME), PATH=f"{ERLANG}:{ENV['PATH']}",
        ERL_ROOTDIR=str(ROOT/'erlang'),
        ERL_INETRC=str(ETC/'inetrc'), ERL_EPMD_PORT=str(EPMD), ERL_EPMD_ADDRESS=ip,
        ERL_CRASH_DUMP='/dev/null', RUNNING_UNDER_SYSTEMD='true',
        RABBITMQ_NODENAME=NODES[n], RABBITMQ_NODE_IP_ADDRESS=ip, RABBITMQ_NODE_PORT=str(AMQP),
        RABBITMQ_DIST_PORT=str(DIST), RABBITMQ_CTL_DIST_PORT_MIN='37678', RABBITMQ_CTL_DIST_PORT_MAX='37688',
        RABBITMQ_SERVER_ADDITIONAL_ERL_ARGS='+S 2:2 +A 8 -start_epmd false',
        RABBITMQ_CTL_ERL_ARGS='+S 1:1 +A 4 -start_epmd false -kernel inet_dist_use_interface {'+ip.replace('.',',')+'}',
        RABBITMQ_CONF_ENV_FILE=str(ETC/'empty.env'), RABBITMQ_CONFIG_FILE=str(ETC/'rabbitmq.conf'),
        RABBITMQ_ENABLED_PLUGINS_FILE=str(ETC/'enabled_plugins'),
        RABBITMQ_MNESIA_BASE=str(HOME/'db'), RABBITMQ_LOG_BASE=str(HOME/'logs'),
        RABBITMQ_PID_FILE=str(HOME/'node.pid'), RABBITMQ_PLUGINS_EXPAND_DIR=str(HOME/'plugins'))


def inetrc():
    records = ['{lookup, [file]}.', '{host,{127,0,0,1},["localhost"]}.']
    for n, (name, _, ip) in HOSTS.items():
        records.append('{host,{'+ip.replace('.',',')+'},["awmq'+str(n)+'","'+name+'"]}.')
    return '\n'.join(records)+'\n'


def config(n):
    ip = HOSTS[n][2]
    # The first node boots alone. Only a brand new data directory uses discovery.
    discovery = '' if n == SEED else f"""cluster_formation.peer_discovery_backend = classic_config
cluster_formation.classic_config.nodes.1 = {NODES[SEED]}
cluster_formation.classic_config.nodes.2 = {NODES[n]}
"""
    return f"""listeners.tcp.1 = {ip}:{AMQP}
distribution.listener.interface = {ip}
distribution.listener.port_range.min = {DIST}
distribution.listener.port_range.max = {DIST}
definitions.import_backend = local_filesystem
definitions.local.path = {ETC}/base.json
vm_memory_high_watermark.absolute = 320MiB
disk_free_limit.absolute = 1GiB
raft.wal_max_size_bytes = 8388608
heartbeat = 20
log.file.rotation.size = 5242880
log.file.rotation.count = 3
{discovery}"""


def permissions():
    return [dict(user=user, vhost=HOST, configure=c, write=w, read=r)
            for user, (c,w,r) in RIGHTS.items()]


def definitions(hashes):
    require(type(hashes) is dict and set(hashes) == set(RIGHTS), 'Expected four private application hashes')
    accounts = []
    for name in RIGHTS:
        digest = hashes[name]
        require(isinstance(digest,str) and len(base64.b64decode(digest,validate=True)) == 36,
                'Expected salted SHA-256 RabbitMQ account hashes')
        accounts.append(dict(name=name, password_hash=digest, tags=[],
                             hashing_algorithm='rabbit_password_hashing_sha256'))
    common = dict(vhost=HOST, durable=True, auto_delete=False)
    # Limit the classroom queues. Reject overflow so publishers can report it.
    queues = [dict(name=name, **common, arguments={'x-queue-type':'quorum',
                 'x-quorum-initial-group-size':3, 'x-max-length':limit,
                 'x-overflow':'reject-publish'}) for name,limit in [(REQUESTS,200),(ERRORS,2000)]]
    return dict(users=accounts, permissions=permissions(), queues=queues,
                exchanges=[dict(name=TOPIC, type='topic', internal=False, arguments={}, **common)],
                bindings=[dict(source=TOPIC, vhost=HOST, destination=REQUESTS,
                               destination_type='queue', routing_key='jobs', arguments={})])


def units(n):
    peers = ' '.join(v[2]+'/32' for v in HOSTS.values())
    ip = HOSTS[n][2]
    common = f"""[Service]
Type=exec
User={SERVICE}
Group={SERVICE}
EnvironmentFile={ETC}/broker.env
WorkingDirectory={HOME}
UMask=0077
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
NoNewPrivileges=yes
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK
IPAddressDeny=any
IPAddressAllow=127.0.0.1/32 ::1/128 {peers}
LimitCORE=0
Restart=on-failure
RestartSec=10
"""
    return {
        MAP+'.service': f"""[Unit]
Description=Private ApplyWeek cluster name mapper
After=tailscaled.service network-online.target
Wants=tailscaled.service network-online.target
{common}ExecStart={ERLANG}/epmd -address {ip} -port {EPMD}
MemoryMax=40M
""",
        SERVICE+'.service': f"""[Unit]
Description=ApplyWeek dedicated Production message broker
Wants={MAP}.service
After={MAP}.service
{common}IPAddressAllow={WORKER_IP}/32
ReadWritePaths={HOME}
ExecStart={SBIN}/rabbitmq-server
MemoryHigh=400M
MemoryMax=560M
LimitNOFILE=32768
TimeoutStopSec=90
[Install]
WantedBy=multi-user.target
""",
        CHECK+'.service': f"""[Unit]
Description=Verify ApplyWeek Production quorum members
After={SERVICE}.service
[Service]
Type=oneshot
ExecStart=/usr/bin/python3 -IB {INSTALLED} progress
ProtectHome=yes
ProtectSystem=strict
PrivateTmp=yes
NoNewPrivileges=yes
IPAddressDeny=any
IPAddressAllow=127.0.0.1/32 ::1/128 {peers}
LimitCORE=0
""",
        CHECK+'.timer': f"""[Unit]
Description=Monitor the Production message quorum
[Timer]
OnActiveSec=20
OnUnitInactiveSec=90
AccuracySec=5
[Install]
WantedBy=timers.target
"""}


def ctl(n, *args, json_output=True, target=None):
    fmt = ['--formatter','json'] if json_output else []
    result = run(SBIN/'rabbitmqctl', '-q', '-n', NODES[target or n], *args, *fmt,
                 as_broker=True, env=environment(n), step='Private RabbitMQ '+args[0])
    if not json_output:
        return
    try:
        return json.loads(result)
    except ValueError:
        raise RuntimeError('Unexpected '+args[0]+' JSON format') from None


def member_check(report, full=True):
    expected = set(NODES.values())
    running = set(report['running_nodes'])
    partitions = report.get('partitions', {})
    require(not (any(partitions.values()) if isinstance(partitions,dict) else partitions)
            and not report.get('alarms'), 'Review cluster partitions or resource alarms')
    require(running <= expected and running and set(report['disk_nodes']) <= expected, 'Unexpected cluster identities')
    if full:
        require(running == expected and set(report['disk_nodes']) == expected, 'Need all three Production brokers')
    return running


def wait_node(n):
    expected = {NODES[n], NODES[SEED]}
    for attempt in range(18):
        try:
            members = member_check(ctl(n,'cluster_status'),False)
            if expected <= members:
                print('PASS private RabbitMQ',NODES[n], 'online members',len(members),flush=True)
                return
        except RuntimeError:
            if attempt == 17:
                raise
        time.sleep(2)
    raise RuntimeError('Local member has not joined the designated cluster. No reset performed.')


def start_node(n):
    run('systemctl','daemon-reload',step='Load private service units')
    run('systemctl','start',MAP+'.service',step='Start dedicated EPMD')
    for attempt in range(20):
        try:
            with socket.create_connection(('127.0.0.1', EPMD), timeout=0.25):
                break
        except OSError:
            time.sleep(0.25)
    else:
        raise RuntimeError('Private EPMD has not started')
    if n!=SEED and not (HOME/'db').exists():
        require(NODES[SEED] in member_check(ctl(n,'cluster_status',target=SEED),False),
                'Cannot authenticate seed broker')
    run('systemctl','enable','--now',SERVICE+'.service',step='Start private Production broker')
    wait_node(n)


def queue_check(records):
    queues = {r['name']:r for r in records if r['name'] in (REQUESTS, ERRORS)}
    require(set(queues) == {REQUESTS,ERRORS},'Need both application queues')
    for name,row in queues.items():
        require(row['type']=='quorum' and row['durable'] is True and row['state']=='running',
                'Check durability and type for '+name)
        require(set(row['members']) == set(NODES.values()) == set(row['online']) and
                row['leader'] in NODES.values(), 'Expected three online members for '+name)
    return {name:dict(leader=r['leader'],online=len(r['online']),consumers=r['consumers'])
            for name,r in queues.items()}


def queue_state(n):
    return queue_check(ctl(n,'list_queues','-p',HOST,'name','type','durable','state',
                           'leader','members','online','consumers'))


def verify_acl(users, vhosts, rights, bindings):
    require({v['name'] for v in vhosts} == {HOST}, 'Unexpected vhost on dedicated cluster')
    require({u['user'] for u in users} == set(RIGHTS) and all(not u['tags'] for u in users),
            'Unexpected broker role or admin tags')
    expected = {r['user']:r for r in permissions()}
    require(len(rights)==len(expected) and {r['user'] for r in rights}==set(expected),'Check permission identities')
    for row in rights:
        require(all(row[k]==expected[row['user']][k] for k in ['read','write','configure']),
                'Unexpected permissions for '+row['user'])
    require(any(b['source_name']==TOPIC and b['destination_name']==REQUESTS and
                b['destination_kind']=='queue' and b['routing_key']=='jobs' for b in bindings),
            'Missing jobs binding')


def status(n,detail=True):
    member_check(ctl(n,'cluster_status'))
    queues = queue_state(n)
    if detail:
        verify_acl(ctl(n,'list_users'), ctl(n,'list_vhosts','name'), ctl(n,'list_permissions','-p',HOST),
                   ctl(n,'list_bindings','-p',HOST,'source_name','destination_name','destination_kind','routing_key'))
    print(json.dumps(dict(ok=True,host=HOST,members=3,queues=queues,permissions_checked=detail)))


def configure(n,hash_file,uid):
    require(n==SEED,'Provision on Server 3 only')
    member_check(ctl(n,'cluster_status'))
    data = definitions(json.loads(private(hash_file,uid)))
    require({v['name'] for v in ctl(n,'list_vhosts','name')} == {HOST}, 'Review initial vhost')
    users = {r['user'] for r in ctl(n,'list_users')}
    require(users <= set(RIGHTS), 'Unexpected accounts on isolated broker')
    if not users:
        # rabbitmqctl imports as the broker account. Keep the temporary hashes private.
        with tempfile.NamedTemporaryFile(dir='/run', mode='w') as f:
            json.dump(data,f)
            f.flush()
            os.fchown(f.fileno(),0,pwd.getpwnam(SERVICE).pw_gid)
            os.fchmod(f.fileno(),0o640)
            ctl(n,'import_definitions',f.name,json_output=False)
        time.sleep(3)
    status(n)
    run('systemctl','enable','--now',CHECK+'.timer',step='Start private quorum monitoring')
    print('PASS three Production brokers, scoped accounts, two replicated queues and timer')


def install(n,cookie_file,uid):
    cookie=private(cookie_file,uid).strip()
    require(re.fullmatch(b'[a-zA-Z0-9]{40,64}',cookie),'Check private cluster cookie')
    require(shutil.disk_usage('/var/lib').free > 2*1024**3,'Need 2 GiB disk available')
    require(int(Path('/proc/meminfo').read_text().split('MemAvailable:')[1].split()[0]) > 900*1024,
            'Check available memory')
    require(not ROOT.is_symlink() and not (ROOT/'rabbit').is_symlink(),'Review runtime location')
    if (ROOT/'erlang').is_symlink():
        require(n==1 and (ROOT/'erlang').resolve()==Path('/usr/lib/erlang'),'Review Erlang runtime')
    require((ROOT/'erlang/releases/27/OTP_VERSION').read_text().strip().startswith('27.3.4.6'),
            'Use the approved OTP release')
    paths=[ERLANG/'erl',ERLANG/'epmd',ERLANG/'escript',SBIN/'rabbitmqctl',SBIN/'rabbitmq-server']
    for path in paths:
        require(path.is_file() and os.access(path,os.X_OK),'Check private runtime '+str(path))
        for part in [path.resolve(),*path.resolve().parents]:
            require(part.stat().st_uid==0 and not part.stat().st_mode & 0o022,'Review ownership of '+str(part))
    expected = units(n)
    if ETC.exists():
        require(INSTALLED.read_bytes()==Path(__file__).read_bytes() and
                (HOME/'.erlang.cookie').read_bytes()==cookie and
                all((UNITS/filename).read_text()==body for filename,body in expected.items()),
                'Existing installation differs. No overwrite.')
        start_node(n)
        return
    for path in [HOME,*[UNITS/filename for filename in expected]]:
        require(not os.path.lexists(path),'Unexpected existing path '+str(path))
    for port in (AMQP,EPMD,DIST):
        require(not run('ss','-H','-lnt','sport = :'+str(port)).strip(),'Port already in use '+str(port))
    if n!=SEED:
        for port in (DIST,EPMD):
            with socket.create_connection((HOSTS[SEED][2],port),timeout=4):
                pass
    run('useradd','--system','--user-group','--no-create-home','--home-dir',HOME,
        '--shell','/usr/sbin/nologin',SERVICE,step='Create dedicated broker user')
    service=pwd.getpwnam(SERVICE)
    HOME.mkdir(mode=0o700)
    os.chown(HOME,service.pw_uid,service.pw_gid)
    ETC.mkdir()
    ETC.chmod(0o755)
    write(HOME/'.erlang.cookie',cookie,0o400,broker=True)
    write(ETC/'base.json',json.dumps({'vhosts':[dict(name=HOST)]})+'\n')
    write(ETC/'enabled_plugins','[].\n')
    write(ETC/'empty.env','')
    write(ETC/'inetrc',inetrc())
    write(ETC/'rabbitmq.conf',config(n))
    write(ETC/'broker.env',''.join(f'{key}="{value}"\n' for key,value in environment(n).items()))
    write(INSTALLED,Path(__file__).read_bytes(),0o600)
    for filename,body in expected.items():
        write(UNITS/filename,body)
    start_node(n)


def main(args):
    hostname=socket.gethostname().split('.')[0]
    n=next((k for k,(host,_,_) in HOSTS.items() if host==hostname),None)
    require(n is not None and os.geteuid()==0,'Use sudo on Server 3, 1 or 4')
    require(run('tailscale','ip','-4').strip()==HOSTS[n][2],'Unexpected Tailscale address')
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    if args in (['status'],['progress']):
        status(n,args==['status'])
        return
    owner=HOSTS[n][1]
    require(os.environ.get('SUDO_USER')==owner,'Launch from the local operator account')
    uid=pwd.getpwnam(owner).pw_uid
    with open('/run/lock/applyweek-mq.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if len(args)==2 and args[0]=='install':
            install(n,Path(args[1]),uid)
        elif len(args)==2 and args[0]=='configure':
            configure(n,Path(args[1]),uid)
        else:
            raise RuntimeError('Expected install COOKIE, configure HASHES, progress or status')


if __name__=='__main__':
    try:
        main(sys.argv[1:])
    except RuntimeError as error:
        sys.exit('STOP '+str(error))
    except Exception as error:
        sys.exit('STOP '+type(error).__name__+' during private cluster setup. Review local service state.')
