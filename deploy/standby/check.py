"""Read-only standby evidence for the four classroom hosts. Run as the regular operator."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

HOSTS = ['it490server','it490server2','it490server3','it490server4']


def verify(ok, reason):
    if not ok:
        raise ValueError(reason)


def read(*cmd):
    return subprocess.run(cmd, check=True, timeout=15, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                          env={'PATH':'/usr/sbin:/usr/bin:/sbin:/bin','LC_ALL':'C'}).stdout.strip()


def running(*units):
    for unit in units:
        verify(read('systemctl','is-active',unit)=='active',unit)
        verify(read('systemctl','is-enabled',unit)=='enabled',unit)


def dormant(unit, expected):
    for prop, value in [('ActiveState','inactive'),('UnitFileState',expected),('LoadState','loaded')]:
        verify(read('systemctl','show',unit,'-p',prop,'--value')==value,unit)


def evidence(unit, prefix, seconds):
    state = read('systemctl','show',unit,'-p','Result','--value')
    verify(state == 'success',unit)
    items = read('journalctl','--quiet','--boot','--no-pager','-n','20','-o','json',
                 '--output-fields=MESSAGE','_SYSTEMD_UNIT='+unit)
    for line in reversed(items.splitlines()):
        row = json.loads(line)
        if row['MESSAGE'].startswith(prefix):
            age = int(time.time()) - int(row['__REALTIME_TIMESTAMP'])//1000000
            verify(0 <= age <= seconds,'stale evidence')
            return row['MESSAGE'],age
    raise ValueError('missing journal evidence')


def web(node):
    running('applyweek-gateway')
    settings = json.loads(read('tailscale','serve','status','--json'))
    entry = settings['Services']['svc:applyweek']
    verify(entry == {'TCP':{'443':{'TCPForward':'127.0.0.1:9444'}}}
           and not settings.get('AllowFunnel'), 'check Serve mapping')
    print('PASS private HTTPS gateway mapping on TCP 443')
    if node==1:
        running('apache2','applyweek-router')
        qa = Path.home()/'applyweek-deploy/qa/last-good'
        prod = Path('/srv/applyweek/prod/published/last-installed')
        expected = ['1.0.12','4eae446e4d549bd0e27e27f9dc01cb80d236b325a9a7caef3a83b69cbb20c51c']
        verify(qa.read_text().split()==prod.read_text().split()==expected,'review next release')
        print('PASS QA approval and Production installation records match 1.0.12')
    else:
        running('applyweek-standby-web','applyweek-standby-planner.timer')
        message,age = evidence('applyweek-standby-planner.service','PASS planner_ready',300)
        verify(message.endswith('Listings present yes.'),'check job data')
        route = Path('/run/applyweek-gateway-route')
        verify(not os.path.lexists(route) or route.read_text()=='original\n','review routing')
        print('PASS original site selected, standby client read listings status',age,'seconds ago')


def databases(node):
    dormant('applyweek-quorum-worker.service','static')
    if node==2:
        running('applyweek-backend','applyweek-quorum-observe')
        dormant('applyweek-rejoined-check.timer','disabled')
        print('PASS original backend and observer active, separate serving worker inactive')
        return
    running('applyweek-mq-check.timer','applyweek-receiver-check.timer')
    verify(read('systemctl','is-active','applyweek-standby-worker')=='active','standby worker')
    state = json.loads(Path('/run/applyweek-standby-worker/ready.json').read_bytes())
    verify(state['ok'] is True and state['planner_ready'] is True and state['consuming'] is False
           and state['database_id']==49003 and 0 <= time.time()-state['time'] < 35,'standby database')
    print('PASS read-only planner on 49003, separate serving worker inactive')
    report,age = evidence('applyweek-mq-check.service','{',250)
    info = json.loads(report)
    queues = info['queues']
    verify(info['ok'] is True and info['host']=='applyweek_live' and info['members']==3
           and set(queues)=={'applyweek.requests','applyweek.errors'}
           and all(q['online']==3 for q in queues.values()),'broker membership')
    print('PASS both standby queues reported three online copies',age,'seconds ago')


def main():
    node = HOSTS.index(socket.gethostname()) + 1
    verify(os.geteuid()!=0 and len(sys.argv)==1,'regular operator only')
    if node in (1,3,4):
        running('applyweek-mq')
    if node in (1,4):
        web(node)
    else:
        databases(node)


if __name__=='__main__':
    try:
        main()
    except Exception as error:
        # Do not copy a journal record or configuration into the presentation.
        trace = error.__traceback__
        while trace.tb_next and trace.tb_next.tb_frame.f_globals is globals():
            trace = trace.tb_next
        sys.exit('HOLD check the unit or evidence at standby/check.py line '+str(trace.tb_lineno))
