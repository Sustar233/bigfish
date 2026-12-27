"""Read-only server feature overview; never prints credentials or chat content."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
BRIDGE = ROOT.parent / 'server-deploy/qq-codex'
sys.path.append(str(BRIDGE) if (BRIDGE/'qq_notify.py').is_file() else '/home/ubuntu/qq-codex/bridge')
FIELDS = ('Id','LoadState','ActiveState','SubState','Result','ExecMainStatus','NextElapseUSecRealtime')


def unit_status(features):
    """Query systemd once, preserving the registry order even on incomplete results."""
    units = list(dict.fromkeys(unit for feature in features for unit in feature['units']))
    if not units:
        return {}
    try:
        result = subprocess.run(['systemctl','show','--property='+','.join((*FIELDS,'Names')), *units],
                                capture_output=True, text=True, timeout=12)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {unit: {'Id':unit,'error_type':type(exc).__name__} for unit in units}
    found = {}
    for block in result.stdout.split('\n\n'):
        properties = dict(line.split('=',1) for line in block.splitlines() if '=' in line)
        if not properties.get('Id'):
            continue
        for name in [properties['Id'], *properties.get('Names','').split()]:
            found[name] = {field:properties[field] for field in FIELDS if field in properties}
    return {unit: found.get(unit, {'Id':unit,'error_type':'NoUnitStatus'}) for unit in units}


def accounts():
    results = []
    for key, label in [('codex','小c'), ('harness','DeepSeek')]:
        try:
            from qq_notify import QQ
            state = QQ(key, timeout=3).login_state()
            results.append({'name':label, 'status':state, 'online':state == 'online', 'good':state == 'online'})
        except Exception as exc:
            results.append({'name':label, 'status':'unknown', 'error_type':type(exc).__name__})
    return results


def main():
    registry = json.loads((ROOT/'services.json').read_text(encoding='utf-8'))
    result = {'server': registry['server'], 'timezone': registry['timezone'], 'features': []}
    states = unit_status(registry['features'])
    for feature in registry['features']:
        units = [states[unit] for unit in feature['units']]
        result['features'].append({'id':feature['id'],'name':feature['name'],'root':feature['root'],'units':units})
    result['qq_accounts'] = accounts()
    result['monitor_summary']={}
    for label,path in [('gold','/home/ubuntu/gold-watch/.private/state.sqlite3'),('news',str(ROOT/'news/.private/news.sqlite3'))]:
        try:
            allowed=['last_check','last_error','zone'] if label=='gold' else ['last_collection','source_health','last_editor_failed','last_editor_error','last_digest_error']
            slots = ','.join('?' for _ in allowed)
            with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True,timeout=1)) as db:
                rows = db.execute(f'SELECT key,value FROM state WHERE key IN ({slots})', allowed)
                result['monitor_summary'][label] = {k:json.loads(v) for k,v in rows}
        except Exception as exc:result['monitor_summary'][label]={'error_type':type(exc).__name__}
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
