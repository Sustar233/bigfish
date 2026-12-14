"""Bounded, per-conversation variation for deterministic replies; no model calls."""
from collections import OrderedDict
import json
from pathlib import Path
import threading

BANK = json.loads(Path(__file__).with_suffix('.json').read_text(encoding='utf-8'))
_last = OrderedDict()
_lock = threading.Lock()


def phrase(category, scope='', fallback=None):
    options = BANK.get(category)
    if not options:
        return fallback if fallback is not None else BANK['unavailable'][0]
    key = (str(scope), category)
    with _lock:
        index = (_last.pop(key, -1) + 1) % len(options)
        _last[key] = index
        while len(_last) > 1024:
            _last.popitem(last=False)
    return options[index]
