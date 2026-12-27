"""Plan independent output files for an explicitly multi-image request."""
import hashlib
import re
import unicodedata
from collections import Counter


NUMBER = r'[0-9]+|[一二两三四五六七八九十百]+|多|几'
DIGITS = dict(zip('一二三四五六七八九', range(1, 10)), 两=2)
MAX_ORDERS = 4
MAX_IMAGES = 32


def order_id(ident, event):
    return event.split('/')[1] if event.startswith('\x00batch/') else ident


def order_rows(db, bot, order):
    """Use the stored batch keys, including older rows. Do not renumber failed images."""
    keys = [f'\x00batch/{order}/{i}' for i in range(1, MAX_IMAGES)]
    slots = ','.join('?' for _ in keys)
    # Separate lookups use the primary key and the (bot,event_key) unique index.
    # A single OR with a common bot predicate scans the account's entire history.
    return db.execute(f"""SELECT id,status,updated,event_key FROM (
        SELECT id,status,updated,event_key,created FROM jobs WHERE id=? AND bot=?
        UNION ALL
        SELECT id,status,updated,event_key,created FROM jobs WHERE bot=? AND event_key IN ({slots})
        ) ORDER BY created""", (order, bot, bot, *keys)).fetchall()


def pending_orders(db, bot):
    """Show active drawing orders before delivery issues, without exposing prompts."""
    rows = db.execute("""SELECT id,event_key FROM jobs WHERE bot=?
        AND status IN ('queued','generating','generated','sending','uncertain')
        ORDER BY status IN ('queued','generating') DESC,updated DESC,created DESC LIMIT ?""",
        (bot, MAX_IMAGES * MAX_ORDERS))
    orders = {}
    for ident, event in rows:
        order = order_id(ident, event)
        if order not in orders:
            orders[order] = progress(order_rows(db, bot, order), order)
            if len(orders) == MAX_ORDERS:
                break
    return list(orders.values())


def progress(rows, order):
    counts = Counter(row[1] for row in rows)
    sent = counts['sent'] + counts['sent_relayed']
    parts = [f'画单 {order}', f'已发 {sent}/{len(rows)} 张']
    for status, label in [('generating','生成中'), ('queued','排队中'), ('generated','待发送'),
                          ('sending','发送中'), ('uncertain','待核对'), ('failed','失败'),
                          ('delivery_failed','发送失败'), ('cancelled','已取消')]:
        if counts[status]:
            parts.append(f'{label} {counts[status]} 张')
    if counts['queued']:
        parts.append(f'取消未开始的图片可发「/取消生图 {order}」')
    return '，'.join(parts) + '。'


def number(value):
    if value.isdecimal():
        return int(value[:4])
    if value in ('多', '几'):
        return 3
    if value in DIGITS:
        return DIGITS[value]
    if '百' not in value and value.count('十') == 1:
        left, right = value.split('十')
        return 10 * DIGITS.get(left, 1) + DIGITS.get(right, 0)
    return 100


def prompts_for(prompt):
    text = unicodedata.normalize('NFKC', prompt).strip()
    # An explicit single composite is an output format in its own right.
    if re.search(r'(?:拼成|合成|排成|放在|放到|放进|拼在|合并成)\s*(?:同)?一[张幅]|(?:生成|画|制作)\s*一张.{0,8}(?:拼贴|宫格|拼图)', text):
        return [prompt]
    quantity = rf'({NUMBER})\s*[张幅]'
    match = re.search(r'(?<!不)(?:生成|画出|画|绘制|制作|输出|给我|来|需要|想要|要|出图|共|总计)\s*(?:出|共|一共|独立的)?\s*' + quantity, text)
    if not match:
        match = re.search(r'[,，；;、：:\s]\s*' + quantity + r'(?:独立|不同|单独|分别|图|插画|照片|海报|壁纸|[，,。！!]|$)', text)
    if not match:
        match = re.search(r'(?:再给我|给我|再来|做|出)\s*('+NUMBER+r')\s*(?:个|种)版本', text)
    if not match:
        match = re.match(quantity, text)
    if not match:
        match = re.search(r'(?:生成|create|generate|draw)\s*(\d+)\s*(?:separate\s+)?(?:images|pictures|illustrations)\b', text, re.I)
    if not match:
        match = re.search(r'(?:整|生|配|做|出|来|一组|一批|一套)\s*' + quantity, text)
    if not match:
        match = re.search(r'(?:头像|壁纸|插画|海报|封面|配图|图片)[，,：:\s]*(?:给我|来|做|出|要)?\s*' + quantity, text)
    if not match and re.search(r'(?:来|画|出|做|整|生成)(?:一组|一套|一批).{0,30}(?:头像|壁纸|插画|海报|封面|表情包|图片|配图|风景图)',text):
        # An unspecified set gets three variations.
        count = 3
    elif not match:
        return [prompt]
    else:
        count = number(match[1])
    if count == 1:
        return [prompt]
    if not 2 <= count <= MAX_IMAGES:
        raise ValueError('invalid_prompt')
    return [f'本次只生成整组 {count} 张中的第 {i} 张独立成图。若有顺序或分项，'
            f'只画对应第 {i} 项；共用主题则换一个构图。铺满单幅画面，禁止拼贴、分屏、宫格或展示整组。'
            f'\n原始整组要求：{prompt}' for i in range(1, count + 1)]


def enqueue(db, jobid, bot, key, prompt, now, kind, source):
    prompts = prompts_for(prompt)
    active = db.execute("""SELECT id,event_key FROM jobs WHERE status IN ('queued','generating')
                           LIMIT ?""", (MAX_IMAGES,)).fetchall()
    if len(active) + len(prompts) > MAX_IMAGES or len({order_id(*row) for row in active}) >= MAX_ORDERS:
        raise ValueError('busy')
    for index, description in enumerate(prompts):
        event = key if index == 0 else f'\x00batch/{jobid}/{index}'
        ident = jobid if index == 0 else hashlib.sha256((bot + '/' + event).encode()).hexdigest()[:16]
        db.execute('''INSERT INTO jobs
            (id,bot,event_key,prompt,status,created,updated,kind,source_message_id)
            VALUES (?,?,?,?,?,?,?,?,?)''',
            (ident,bot,event,description,'queued',now + index / 100000,now,kind,source))
    return len(prompts)
