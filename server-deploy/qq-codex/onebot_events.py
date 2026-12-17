"""OneBot event framing and reconnect policy shared by private and group feeds."""
import json
import time

LINE_LIMIT = 256 * 1024
EVENT_LIMIT = 512 * 1024
MAX_TIMESTAMP = 253402214400  # Last UTC day of year 9999, allowing room for UTC+8.


def valid_message(event):
    # Reject the whole message if a malformed segment could change its meaning.
    parts = event.get('message')
    timestamp = event.get('time')
    return (type(timestamp) in (int, float) and 0 <= timestamp < MAX_TIMESTAMP
            and type(event.get('message_id')) in (str, int)
            and isinstance(parts, list)
            and all(isinstance(s, dict) and isinstance(s.get('data', {}), dict)
                    and (s.get('type') != 'text' or isinstance(s.get('data', {}).get('text'), str))
                    for s in parts))


def events(response, stop, invalid):
    """Yield complete JSON objects. Discard a damaged frame through its blank line."""
    data = bytearray()
    discard = False
    while not stop.is_set():
        line = response.readline(LINE_LIMIT)
        if not line:
            return
        if len(line) >= LINE_LIMIT:
            # The next chunk might be the continuation of this line.
            raise ValueError('oversized SSE line')
        line = line.rstrip(b'\r\n')
        if line:
            if not discard and line.startswith(b'data:'):
                fragment = line[5:].removeprefix(b' ')
                if len(data) + len(fragment) + 1 > EVENT_LIMIT:
                    discard = True
                    data.clear()
                    invalid()
                else:
                    data.extend(fragment)
                    data.append(10)
            continue
        if discard:
            discard = False
        elif data:
            try:
                event = json.loads(data.decode('utf-8'))
                if not isinstance(event, dict):
                    raise ValueError('expected JSON object')
            except (ValueError, RecursionError):
                invalid()
            else:
                yield event
            finally:
                data.clear()


def listen(endpoint, stop, admit, log, *, bot=None):
    fields = {} if bot is None else {'bot': bot}
    connected = 'connected' if bot is None else 'group_feed_connected'
    waiting = 'waiting_for_qq' if bot is None else 'group_feed_waiting'

    def invalid():
        log('invalid_event_ignored' if bot is None else 'group_invalid_event', **fields)

    delay = 5
    while not stop.is_set():
        connected_at = None
        failure = 'stream_closed'
        try:
            endpoint.verify_account()
            with endpoint.request('_events', stream=True) as response:
                connected_at = time.monotonic()
                log(connected, **fields)
                for event in events(response, stop, invalid):
                    try:
                        admit(event)
                    except (TypeError, ValueError, OverflowError):
                        invalid()
        except Exception as exc:
            failure = type(exc).__name__
        if stop.is_set():
            return
        if connected_at is not None and time.monotonic() - connected_at >= 30:
            delay = 5
        log(waiting, error_type=failure, retry_seconds=delay, **fields)
        stop.wait(delay)
        delay = min(60, delay * 2)
