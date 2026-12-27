"""Fixed private destinations. Callers own scheduling, persistence and retry decisions."""
import json
from functools import lru_cache
from pathlib import Path
import re
import urllib.request


HOME = Path('/home/ubuntu')
ENDPOINTS = {
    'codex': ('qq-codex/bridge/.private/config.json', 'http://127.0.0.1:13001'),
    'harness': ('qq-dsh/napcat-runtime/.private/bridge-config.json', 'http://127.0.0.1:13101'),
}


def config_for(label, home=HOME):
    path, url = ENDPOINTS[label]
    config = json.loads((home / path).read_text(encoding='utf-8'))
    for field in ('owner_qq', 'bot_qq'):
        value = config.get(field)
        if not isinstance(value, (int, str)) or not re.fullmatch(r'[1-9][0-9]{4,11}', str(value)):
            raise ValueError('Invalid QQ identity')
        config[field] = str(value)
    if (config['owner_qq'] == config['bot_qq'] or config.get('onebot_url') != url
            or not isinstance(config.get('onebot_token'), str) or not config['onebot_token'].strip()):
        raise ValueError('Invalid private QQ configuration')
    return config


def identities(home=HOME):
    """Pin both bot IDs and the common owner at service startup. Never return tokens."""
    configs = {key: config_for(key, home) for key in ENDPOINTS}
    owner = configs['codex']['owner_qq']
    bots = {key: cfg['bot_qq'] for key, cfg in configs.items()}
    if owner != configs['harness']['owner_qq'] or len(set(bots.values())) != len(bots):
        raise ValueError('Inconsistent QQ accounts')
    return owner, bots


@lru_cache(maxsize=1)
def private_binding():
    owner, bots = identities()
    return owner, bots['codex']


def owner_binding(config):
    return (str(config.get('owner_qq')), str(config.get('bot_qq'))) == private_binding()


class QQ:
    def __init__(self, label='codex', *, expected=None, timeout=15):
        if expected is None:
            owner, bots = identities()
            expected = (owner, bots[label])
        self.config = config_for(label)
        self.owner = self.config['owner_qq']
        self.bot = self.config['bot_qq']
        if expected != (self.owner, self.bot):
            raise ValueError('QQ identity changed during service lifetime')
        self.timeout = timeout
        self._verified = False
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(self, action, payload):
        req = urllib.request.Request(self.config['onebot_url']+'/'+action,
            data=json.dumps(payload).encode(), headers={
                'Authorization':'Bearer '+self.config['onebot_token'], 'Content-Type':'application/json'})
        with self.opener.open(req, timeout=self.timeout) as response:
            result = json.loads(response.read(65536))
        if result.get('status') != 'ok' or result.get('retcode') != 0:
            raise ValueError('QQ operation was not confirmed')
        return result.get('data') or {}

    def readiness(self):
        self._verified = False
        status = self.request('get_status', {})
        if status.get('online') is not True:
            return 'qq_offline'
        if status.get('good') is not True:
            return 'qq_degraded'
        if str(self.request('get_login_info', {}).get('user_id')) != self.bot:
            return 'qq_account_mismatch'
        self._verified = True
        return 'ready'

    def ready(self):
        return self.readiness() == 'ready'

    def login_state(self):
        return {'ready':'online', 'qq_offline':'offline', 'qq_degraded':'initializing',
                'qq_account_mismatch':'wrong_account'}.get(self.readiness(), 'unknown')

    def send(self, text):
        # Each send consumes a successful preflight, including on a lost receipt.
        if not self._verified:
            raise ValueError('QQ account is not verified for delivery')
        self._verified = False
        reply = self.request('send_private_msg', {'user_id': int(self.owner), 'auto_escape': True,
            'message': [{'type': 'text', 'data': {'text': text}}]})
        receipt = reply.get('message_id')
        if type(receipt) not in (str, int) or not str(receipt).strip():
            raise ValueError('Missing QQ delivery receipt')
        return reply
