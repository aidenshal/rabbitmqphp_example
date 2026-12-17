"""Inspect the currently active roles. No tickets, transfers, service changes or simulated outages."""
import importlib.util
import json
import os
from pathlib import Path
import resource
import socket
import sys
import time

spec=importlib.util.spec_from_file_location('handoff',Path(__file__).with_name('handoff.py'))
roles=importlib.util.module_from_spec(spec)
spec.loader.exec_module(roles)


def main():
    r=roles
    r.check(os.geteuid()==0 and len(sys.argv)==1,'Run the local readiness check with sudo')
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    node=r.HOSTS[socket.gethostname()]
    db=r.Endpoint(node)
    r.check(not os.path.lexists(r.TICKET) and not os.path.lexists(r.PERMIT),
            'Review any existing handoff or live permit separately')
    r.ctl('is-active','--quiet',db.service)
    # Check only identities, settings, log positions and table metadata.
    if node==r.S2:
        r.ctl('is-active','--quiet',r.BACKEND)
        db.h.verify_primary()
        r.check(db.config.read_text()==db.h.new_config(True),'Check original primary settings')
        r.check(db.sql("SELECT COUNT(*) FROM information_schema.processlist WHERE user='aw_s3_stream' "
                       "AND command LIKE 'Binlog Dump%'")=='1','Expected one receiver')
        r.check(db.sql("SELECT @@super_read_only")=='0','Primary is locked')
        print('PASS 49002 Production writer, one TLS-required stream and five tables.',*db.local_log())
    else:
        r.ctl('is-active','--quiet',r.WORKER)
        r.ctl('is-active','--quiet',db.h.TIMER)
        db.locked()
        r.check(db.sql("SELECT @@skip_networking")=='1','Check socket-only replica')
        r.check(db.sql("SELECT COUNT(*) FROM mysql.user WHERE host<>'localhost'")=='0',
                'Review remote identities')
        current=db.state()
        position=[current['Source_Log_File'],int(current['Read_Source_Log_Pos'])]
        applied=db.follower(r.S2,(db.h.VAULT/'source.uuid').read_text().strip(),position,False)
        result=json.loads(Path('/run/applyweek-standby-worker/ready.json').read_bytes())
        r.check(result.get('ok') is True and result.get('planner_ready') is True and
                result.get('database_id')==node and result.get('consuming') is False and
                0 <= time.time()-result['time'] < 30, 'Stale or invalid standby worker check')
        print('PASS 49003 locked, correct TLS source, caught up, standby PHP ready.',*applied)
    print('PASS inspected the current role only. No change or takeover requested.')


if __name__=='__main__':
    try:
        main()
    except roles.Hold as error:
        sys.exit('HOLD '+str(error))
    except Exception as error:
        sys.exit('HOLD '+type(error).__name__+' while checking local metadata. Inspect the current role.')
