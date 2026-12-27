import assert from 'node:assert/strict';
import { handleImageInbound, parseImageCommand } from './codex-image.js';
for (const command of ['生图：小猪', '生图:小猪', '/生图 小猪'])
    assert.deepEqual(parseImageCommand(command), { action: 'generate', prompt: '小猪' });
for (const text of ['研究生图功能', '比如生图：小猪', '你好']) assert.equal(parseImageCommand(text), null);
assert.deepEqual(parseImageCommand('生图状态'), { action: 'status', prompt: '' });
const cancel = '/取消生图 0123456789abcdef';
assert.deepEqual(parseImageCommand(cancel), {action:'cancel', prompt:'0123456789abcdef'});
assert.equal(parseImageCommand(cancel, 1), null);
assert.equal(parseImageCommand(cancel.slice(0,-1)), null);
const msg = {kind:'private',messageId:'5',time:10,userId:'owner',text:cancel,media:[]};
const account = {owner:'owner',accounts:{bot:{port:13101}}};
for (const extra of [{voiceTranscript:cancel}, {replyId:'1'}, {forwardId:'2'}, {userId:'other'},
    {segments:[{type:'reply'}, {type:'text',data:{text:cancel}}]}]) {
    assert.equal(await handleImageInbound({...msg,...extra},'bot', account, ()=>assert.fail('cancelled')),null);
}
assert.equal(await handleImageInbound(msg,'bot',account,async text=>text),cancel);
const heatIsland = '生一张图片，需要这个图片向我解释什么是城市热岛效应，尽量写详细一点，并且说它的各种影响和其成因。';
assert.deepEqual(parseImageCommand(heatIsland), { action: 'generate', prompt: heatIsland });
assert.equal(parseImageCommand('生一张图片需要多久？'), null);
console.log('9 image command checks passed');
