"""Minute samples and bounded, metadata-only QQ outage reports. Run as ubuntu."""
import datetime as dt
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time
import urllib.request

HOME = Path('/home/ubuntu')
BOTS = {
    'codex': ('qq-account', 13001, 'qq-codex/bridge/.private/config.json'),
    'harness': ('qq-dsh-account', 13101, 'qq-dsh/napcat-runtime/.private/bridge-config.json'),
}
MARKERS = {
    'KickedOffLine': 'kick', '登录已失效': 'expired', '登录态已失效': 'expired',
    '进程重启请求': 'worker_restart', '自动快速登录失败': 'quick_login_failed',
    '账号状态变更为离线': 'offline', 'ECONNRESET': 'reset', 'ETIMEDOUT': 'timeout',
    'SIGSEGV': 'segfault', 'SIGABRT': 'abort', '其他设备登录': 'other_device',
}


def event(line):
    stamp, _, msg = line.partition(' ')
    tags = sorted({v for k, v in MARKERS.items() if k in msg})
    if not tags:
        return None
    try:
        t = int(dt.datetime.fromisoformat(stamp[:19]).replace(tzinfo=dt.timezone.utc).timestamp())
    except ValueError:
        return None
    codes = re.findall(r'(?i)\b(?:errcode|code|retcode)\b[" :=]+(-?\d{1,7})\b', msg)
    return t, tags, codes[:3]


def status(port, path):
    cfg = json.loads((HOME / path).read_text())

    def request(method):
        req = urllib.request.Request(f'http://127.0.0.1:{port}/'+method, b'{}',
            {'Content-Type':'application/json', 'Authorization':'Bearer '+cfg['onebot_token']})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=2) as res:
            return json.load(res)['data']
    try:
        state = request('get_status')
        if not state.get('online') or not state.get('good'):
            return 'offline'
        return 'ready' if str(request('get_login_info')['user_id']) == str(cfg['bot_qq']) else 'wrong_account'
    except (OSError, ValueError, KeyError, AttributeError, TypeError, http.client.HTTPException):
        return 'unavailable'


def read(*args):
    try:
        return subprocess.check_output(args, timeout=6, stderr=subprocess.STDOUT).decode(errors='replace')
    except subprocess.SubprocessError:
        return ''


def setup(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS sample(bot,t,state,started,meta,PRIMARY KEY(bot,t));
        CREATE TABLE IF NOT EXISTS incident(bot,t,duration,report,mail,PRIMARY KEY(bot,t));
    """)


def record(db, bot, t, state, meta):
    last = db.execute('SELECT state,started,t FROM sample WHERE bot=? ORDER BY t DESC LIMIT 1',
                      (bot,)).fetchone()
    was_up = last and last[0]=='ready'
    started = (last[1] if was_up and t-last[2]<150 else t) if state=='ready' else None
    db.execute('INSERT OR IGNORE INTO sample VALUES(?,?,?,?,?)',
               (bot,t,state,started,json.dumps(meta,separators=(',',':'))))
    if was_up and state!='ready':
        db.execute('INSERT OR IGNORE INTO incident VALUES(?,?,?,NULL,NULL)',(bot,t,last[2]-last[1]))
    for (when,) in db.execute('SELECT t FROM incident WHERE bot=? AND t<=? AND report IS NULL',
                              (bot,t-300)).fetchall():
        rows = db.execute('SELECT t,state,meta FROM sample WHERE bot=? AND t BETWEEN ? AND ? ORDER BY t',
                          (bot,when-360,when+360)).fetchall()
        report = [[ts,s,json.loads(m)] for ts,s,m in rows]
        db.execute('UPDATE incident SET report=? WHERE bot=? AND t=?',
                   (json.dumps(report,separators=(',',':')),bot,when))


def notify(db, now):
    # Existing maintenance already emails harness failures. Only cover new smallc losses.
    for (t,) in db.execute("""SELECT t FROM incident WHERE bot='codex' AND mail IS NULL
                               AND t BETWEEN ? AND ?""",(now-600,now-45)).fetchall():
        states = db.execute("SELECT state FROM sample WHERE bot='codex' AND t>=?",(t,)).fetchall()
        if len(states)<2 or ('ready',) in states:
            continue
        db.execute("UPDATE incident SET mail='reserved' WHERE bot='codex' AND t=?",(t,))
        db.commit()
        try:
            sys.path.insert(0,str(HOME/'qq-codex/bridge'))
            from qq_maintenance import mail
            mail('小 c 在线检查异常', f'{dt.datetime.fromtimestamp(t)} 起连续两次无法核实小 c 在线，请检查 QQ 登录和连接。')
            result = 'sent'
        except Exception as exc:
            result = type(exc).__name__
        db.execute("UPDATE incident SET mail=? WHERE bot='codex' AND t=?",(result,t))
        db.commit()


def main():
    os.umask(0o077)
    db = sqlite3.connect('incidents.sqlite')
    setup(db)
    route = read('ip','route','get','1.1.1.1').splitlines()[:1]
    tcp = [x.split() for x in Path('/proc/net/snmp').read_text().splitlines() if x.startswith('Tcp:')]
    net = dict(zip(*tcp)) if len(tcp)==2 else {}
    for bot,(name,port,path) in BOTS.items():
        now = int(time.time())
        prev = db.execute('SELECT max(t) FROM sample WHERE bot=?',(bot,)).fetchone()[0]
        since = max(now-600,(prev or now-60)-5)
        logs = read('sudo','-n','docker','logs','--timestamps','--since',str(since),name)
        top = read('sudo','-n','docker','top',name,'-eo','pid,comm')
        proc = read('sudo','-n','docker','inspect','-f','{{.RestartCount}} {{.State.OOMKilled}}',name)
        events = [e for x in logs.splitlines() if (e:=event(x))]
        meta = dict(route=hashlib.sha256(str(route).encode()).hexdigest()[:16] if route else None,
                    tcp={k:net.get(k) for k in ('RetransSegs','EstabResets','OutSegs','AttemptFails')},
                    pids=re.findall(r'(?m)^ *([0-9]+) +qq *$',top),
                    container=proc.strip() if re.fullmatch(r'\d+ (true|false)\s*',proc) else None,
                    events=events[-50:])
        record(db,bot,now,status(port,path),meta)
    db.execute('DELETE FROM sample WHERE t<?',(now-30*86400,))
    db.execute('DELETE FROM incident WHERE t<?',(now-30*86400,))
    db.commit()
    notify(db,now)


if __name__=='__main__':
    main()
