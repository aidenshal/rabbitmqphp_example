"""Rehearse actual shared-source filters on two temporary, unprivileged MySQL servers."""
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'ha'))
from production_copy import Database, check_source, seed_spare, verify, require, ENV, SPARE_ID


def exercise(directory):
    base = Path(directory)
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    processes = []
    def start(role, options):
        home = base/role
        start_up = not home.exists()
        home.mkdir(mode=0o700,exist_ok=True)
        db = Database(home/'mysql.sock', base/'primary.cnf' if role=='primary' and not start_up else None)
        cmd = ['/usr/sbin/mysqld','--no-defaults', f'--datadir={home}/data',f'--socket={db.sock}',
               f'--pid-file={home}/my.pid', f'--tmpdir={home}', '--mysqlx=OFF',
               '--innodb-buffer-pool-size=32M','--innodb-log-buffer-size=4M',
               '--innodb-redo-log-capacity=16M','--max-connections=14','--table-open-cache=64',
               '--secure-file-priv=NULL','--event-scheduler=OFF','--skip-name-resolve']
        with open(home/'error.log','ab') as out:
            if start_up:
                subprocess.run(cmd+['--skip-networking','--initialize-insecure'],env=ENV,
                               stdout=out,stderr=out,check=True,timeout=60)
            proc = subprocess.Popen(cmd+options,env=ENV,stdout=out,stderr=out)
            processes.append(proc)
            db.wait()
        return db

    def stop():
        proc = processes.pop()
        proc.terminate()
        proc.wait(timeout=30)

    try:
        # The temporary source is first secured on a private socket, before enabling local TCP.
        bootstrap=start('primary',['--skip-networking','--skip-log-bin'])
        from production_copy import secret
        password=secret()
        bootstrap.sql(f"ALTER USER 'root'@'localhost' IDENTIFIED BY '{password}'")
        (base/'primary.cnf').write_text(f'[client]\npassword={password}\n')
        stop()
        primary = start('primary', ['--bind-address=127.0.0.1',f'--port={port}','--server-id=1',
                                   '--log-bin=lab-bin','--binlog-format=ROW','--gtid-mode=OFF'])
        schema='\n'.join((ROOT/'sql'/f).read_text() for f in
                         ('000_accounts.sql','001_applyweek_jobs.sql','002_planner.sql'))
        for database in ('applyweek_dev','applyweek_qa','login'):
            primary.sql(f'CREATE DATABASE {database} CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci; USE {database};\n'+schema)
        primary.sql("USE login; INSERT INTO applyweek_jobs VALUES ('120',JSON_OBJECT('title','demo'),UTC_TIMESTAMP(),UTC_TIMESTAMP())")
        options=[f'--server-id={SPARE_ID}','--skip-networking','--super-read-only=ON','--skip-log-bin',
                 '--relay-log=copy-relay','--replicate-do-db=login','--replicate-wild-do-table=login.%',
                 '--replica-parallel-workers=1','--relay-log-recovery=ON',
                 '--relay-log-purge=ON','--relay-log-space-limit=64M','--max-relay-log-size=8M']
        spare=start('standby',options)
        seed_spare(primary,spare,base/'primary/data/ca.pem',check_source(primary))
        for database in ('applyweek_dev','applyweek_qa','login'):
            primary.sql(f"USE {database}; INSERT INTO applyweek_jobs VALUES ('121',JSON_OBJECT('test','{database}'),UTC_TIMESTAMP(),UTC_TIMESTAMP())")
        primary.sql("USE applyweek_qa; UPDATE login.applyweek_jobs SET data=JSON_OBJECT('test','prod') WHERE job_id='121'")
        primary.sql("USE login; UPDATE applyweek_qa.applyweek_jobs SET data=JSON_OBJECT('test','qa') WHERE job_id='121'")
        verify(primary,spare,True)
        require(spare.sql('SELECT COUNT(*) FROM login.applyweek_jobs')=='2','Missing replicated write')
        try:
            spare.sql("DELETE FROM login.applyweek_jobs WHERE job_id='121'")
        except RuntimeError as error:
            require('1290' in str(error),'Unexpected result of write protection test')
        else:
            raise RuntimeError('Read-only test failed')
        stop()
        primary.sql("USE login; UPDATE applyweek_jobs SET data=JSON_OBJECT('title','changed') WHERE job_id='121'")
        spare=start('standby',options)
        verify(primary,spare,True)
        require(spare.sql("SELECT JSON_UNQUOTE(JSON_EXTRACT(data,'$.title')) FROM login.applyweek_jobs WHERE job_id='121'")=='changed','Restart recovery failed')
        print('PASS insert, rejection of direct writes, restart and catch-up from a shared primary')
    finally:
        while processes:
            stop()


if __name__=='__main__':
    require(os.geteuid()!=0 and sys.argv[1:]==['--run'],'Use --run as an ordinary Ubuntu user')
    os.umask(0o077)
    with TemporaryDirectory(prefix='aw-copy-') as temp:
        exercise(temp)
