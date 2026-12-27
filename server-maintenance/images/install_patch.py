"""Apply small, backed-up patches to the current deployed bridges, preserving other edits."""
import ast
from datetime import datetime
import hashlib
import json
from pathlib import Path
import secrets
import shutil
import subprocess

ROOT = Path('/home/ubuntu/server-maintenance/images')
PRIVATE = ROOT / '.private'
BRIDGE = Path('/home/ubuntu/qq-codex/bridge/bridge.py')
PLUGIN = Path('/home/ubuntu/.dsh/profiles/web/node_modules/dsh-onebot-qq/lib')
METER = Path('/home/ubuntu/server-maintenance/usage/usage_meter.py')


def patch_bridge(source):
    if 'from image_commands import image_command' in source:
        return source
    command = '    def command(self, text, key):\n'
    usage = "sys.path.insert(0, '/home/ubuntu/server-maintenance/usage')"
    if source.count(command) != 1 or source.count(usage) != 1:
        raise ValueError('Unexpected private image command location')
    source = source.replace(command, command +
        "        from image_commands import image_command\n"
        "        image_reply = image_command(text, key, str(self.config['bot_qq']))\n"
        "        if image_reply is not None:\n"
        "            return image_reply, None\n")
    source = source.replace(usage, usage + "\nsys.path.insert(0, '/home/ubuntu/server-maintenance/images')")
    return source.replace("/清空：新话题，保留档案",
        "生图：描述\\n/生图状态\\n/取消生图 画单号\\n/清空：新话题，保留档案")


def patch_harness(source):
    if "from './codex-image.js'" in source:
        if 'handleImageInbound(inbound,' not in source:
            raise ValueError('Review the legacy image handler before upgrading')
        return source
    anchor = '        // Route commands before media/quote expansion.'
    if source.count(anchor) != 1:
        raise ValueError('Unexpected Harness image command location')
    seam = '''        const imageReply = await handleImageInbound(inbound, this.ctx.selfId());
        if (imageReply !== null) {
            await this.ctx.sendToChat(chatId, imageReply);
            return;
        }
'''
    return ("import { handleImageInbound } from './codex-image.js';\n"
            + source.replace(anchor, seam + anchor))


def main():
    originals = {p: p.read_bytes() for p in (BRIDGE, PLUGIN / 'inbound.js', METER)}
    updates = {p: raw.decode() for p, raw in originals.items()}
    updates[BRIDGE] = patch_bridge(updates[BRIDGE])
    inbound = PLUGIN / 'inbound.js'
    updates[inbound] = patch_harness(updates[inbound])
    if "'qq_image_generation'" not in updates[METER]:
        anchor = 'PROJECTS = {\n'
        assert updates[METER].count(anchor) == 1
        updates[METER] = updates[METER].replace(anchor, anchor + " 'qq_image_generation': 'QQ生图（Codex）',\n")
    ast.parse(updates[BRIDGE])
    ast.parse(updates[METER])
    subprocess.run(['/home/ubuntu/.local/node/bin/node', '--input-type=module', '--check'],
        input=updates[inbound], text=True, capture_output=True, check=True)
    clients = {PLUGIN/name: (ROOT/name).read_bytes() for name in
               ('codex-image.js','image_intents.json','response-phrases.js','response_phrases.json')}
    backup = PRIVATE / ('backup-' + datetime.now().strftime('%Y%m%d-%H%M%S'))
    backup.mkdir(mode=0o700)
    report = {}
    for p, body in updates.items():
        assert p.read_bytes() == originals[p], 'Source changed during patch; retry from current code'
        shutil.copy2(p, backup / p.name)
        if body != originals[p].decode():
            p.write_text(body)
        report[str(p)] = hashlib.sha256(p.read_bytes()).hexdigest()
    for path, data in clients.items():
        if path.exists():
            shutil.copy2(path, backup/path.name)
        path.write_bytes(data)
        report[str(path)] = hashlib.sha256(data).hexdigest()
    token = PRIVATE / 'client-token'
    if not token.exists():
        token.write_text(secrets.token_urlsafe(48))
    token.chmod(0o600)
    (PRIVATE / 'deployment.json').write_text(json.dumps({'backup': str(backup), 'hashes': report}, indent=2))
    print(json.dumps({'backup': str(backup), 'patched': len(updates)}))


if __name__ == '__main__':
    main()
