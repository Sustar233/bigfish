import test from 'node:test';
import assert from 'node:assert/strict';
import net from 'node:net';
import fs from 'node:fs';
import {EventEmitter} from 'node:events';
import {callBroker, ownerIdentity} from './owner-tools.mjs';

const session = {agent:{session:{id:'onebot-private-1000000001'}}};

function connection(t) {
    t.mock.method(fs, 'readFileSync', () => JSON.stringify({
        owner_qq:'1000000001', bot_qq:'1000000003', onebot_url:'http://127.0.0.1:13101'
    }));
    const socket = new EventEmitter();
    socket.write = t.mock.fn();
    socket.destroy = error => {
        if (error) socket.emit('error', error);
        socket.emit('close');
    };
    t.mock.method(net, 'createConnection', () => socket);
    return socket;
}

test('refuses incomplete, identical or non-local account settings', t => {
    const cfg = {owner_qq:'1000000001', bot_qq:'1000000003', onebot_url:'http://127.0.0.1:13101'};
    const read=t.mock.method(fs, 'readFileSync');
    for(const change of [{owner_qq:null},{bot_qq:cfg.owner_qq},{onebot_url:'http://example.com'}]){
        read.mock.mockImplementation(() => JSON.stringify({...cfg,...change}));
        assert.throws(ownerIdentity, /账号配置/);
    }
});

test('decodes split Chinese characters and keeps one complete response', async t => {
    const socket = connection(t);
    const pending = callBroker({action:'status'}, session);
    socket.emit('connect');
    const job = {result:'已处理，回执正常。'};
    const bytes = Buffer.from(JSON.stringify({ok:true, job})+'\n');
    for (const byte of bytes) socket.emit('data', Buffer.from([byte]));
    assert.deepEqual(await pending, job);
});

test('premature close settles the request without retrying', async t => {
    const socket = connection(t);
    const pending = callBroker({action:'run'}, session);
    socket.emit('connect');
    socket.emit('data', Buffer.from('{"ok":'));
    socket.destroy();
    await assert.rejects(pending, /未确认/);
    assert.equal(socket.write.mock.callCount(), 1);
});

test('oversized response fails within the byte budget', async t => {
    const socket = connection(t);
    const pending = callBroker({action:'status'}, session);
    socket.emit('data', Buffer.alloc(65537));
    await assert.rejects(pending, /过大/);
});

test('rejects non-owner and group sessions before connecting', t => {
    connection(t);
    for (const id of ['onebot-group-1000000001','onebot-private-10000000010']) {
        assert.throws(() => callBroker({}, {agent:{session:{id}}}), /仅限/);
    }
    assert.equal(net.createConnection.mock.callCount(),0);
});
