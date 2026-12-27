import assert from 'node:assert/strict';
import { standbyPrivate } from './standby-private.js';
import { createPrivateRouter } from '../../server-deploy/owner-ops/private-modes.mjs';
import { loginIntent, handleSmallcLogin } from '../../server-deploy/qq-dsh/smallc-relogin.mjs';
const input={kind:'private',userId:'owner',messageId:'1',text:'/生图 小猪'};
let checks=0;
const deps={identity:async()=>({owner:'owner',bot:'bot'}),query:async()=>{checks++;return {active:true,reply:'等小c回来，不开功能。'};}};
assert.match(await standbyPrivate(input,'bot',deps),/不开功能/);
assert.equal(await standbyPrivate({...input,userId:'stranger'},'bot',deps),null);
assert.equal(await standbyPrivate({...input,kind:'group'},'bot',deps),null);
assert.equal(await standbyPrivate(input,'other-bot',deps),null);
assert.equal(checks,1);
assert.equal(await standbyPrivate(input,'bot',{...deps,query:async()=>({active:false,reply:null})}),null);
assert.match(await standbyPrivate(input,'bot',{...deps,query:async()=>{throw Error('bad');}}),/功能先不开/);
console.log('standby owner gate, active interception and recovery pass-through: passed');

const identity = () => ({owner:'1000000001',bot:'1000000003'});
const ctx = {selfId:()=>identity().bot};
let offered = true;
const loginChecks = [], replies = [], jobs = [];
const router = createPrivateRouter({
    identity, loginIntent,
    consumeOffer:async()=>{const value=offered; offered=false; return value;},
    broker: async () => jobs.push('work'),
    image: async () => jobs.push('image'),
    login: event=>handleSmallcLogin(event, ctx.selfId(),
        async (_,data)=>{replies.push(data);return {message_id:1};},
        {identity,helper:async mode=>{loginChecks.push(mode);return {status:'offline'};}})
});
async function standby(text, extra={}, mode='qq') {
    const event={kind:'private',userId:identity().owner,messageId:'7',text,...extra};
    return standbyPrivate(event,ctx.selfId(),{identity,query:async()=>({active:true,mode,reply:'值班中'}),
        recover:()=>router.recover(event,ctx)});
}
assert.equal(await standby('好'), '');
assert.equal(await standby('好'),'值班中');
assert.equal(await standby('我扫好了'),'');
assert.equal(await standby('重登小c'),'');
for (const text of ['重登小c，然后生图：鱼','不要重登小c','进入工作模式','帮我检查服务器','/生图 猪','重登小c，提醒我喝水'])
    assert.equal(await standby(text),'值班中');
assert.equal(await standby('重登小c',{},'model'),'值班中');
assert.equal(await standby('重登小c',{forwardId:'9'}),'值班中');
assert.equal(await standby('重登小c',{replyId:'9'}),'值班中');
assert.equal(await standby('重登小c',{userId:'1000000004'}),null);
assert.equal(await standby('重登小c',{kind:'group'}),null);
assert.deepEqual(loginChecks,['prepare','verify','prepare']);
assert.equal(replies.length,3);
assert.deepEqual(jobs,[]);
