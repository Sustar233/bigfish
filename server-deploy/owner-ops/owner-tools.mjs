import net from 'node:net';
import fs from 'node:fs';
export const name='qq-owner-tools';
export const inject=['tools','systemPrompt'];
export function ownerIdentity(){
 const path='/home/ubuntu/qq-dsh/napcat-runtime/.private/bridge-config.json';
 const cfg=JSON.parse(fs.readFileSync(path,'utf8'));
 const owner=String(cfg.owner_qq), bot=String(cfg.bot_qq);
 if(![owner,bot].every(id=>/^[1-9]\d{4,11}$/.test(id)) || owner===bot ||
    cfg.onebot_url!=='http://127.0.0.1:13101')throw Error('QQ 私聊账号配置不匹配');
 return {owner,bot};
}
export function authorize(exec){
 const id=exec?.agent?.session?.id;
 const match=typeof id==='string' && /^onebot-private-([1-9]\d{4,11})(?:-[A-Za-z0-9_-]+)?$/.exec(id);
 if(!match || match[1]!==ownerIdentity().owner)throw Error('仅限本人QQ私聊');
 return id;
}
export function callBroker(args,exec,provider='codex'){
 const origin=authorize(exec);
 const owner=origin.split('-')[2];
 return new Promise((resolve,reject)=>{
  const s=net.createConnection('/run/qq-owner-ops/control.sock');
  const chunks=[];
  let size=0, complete=false;
  const timeout=setTimeout(()=>s.destroy(Error('任务接口超时，未确认结果，请先查询再决定是否重试。')),10000);
  s.on('close',()=>{
   clearTimeout(timeout);
   if(!complete)reject(Error('任务回执不完整，未确认结果，请先查询再决定是否重试。'));
  });
  s.on('connect',()=>s.write(JSON.stringify({...args,provider,owner,channel:'private',origin})+'\n'));
  s.on('data',chunk=>{
   if(complete)return;
   const end=chunk.indexOf(10);
   const part=end<0?chunk:chunk.subarray(0,end+1);
   size+=part.length;
   if(size>65536)return s.destroy(Error('任务回执过大，未确认结果。'));
   chunks.push(part);
   if(end<0)return;
   complete=true;
   s.destroy();
   try{
    const response=JSON.parse(Buffer.concat(chunks,size).toString('utf8'));
    if(!response.ok)reject(Error(response.error));
    else resolve(response.job);
   }catch{
    reject(Error('任务回执格式异常，未确认结果。'));
   }
  });
  s.on('error',reject);
 });
}
export async function apply(ctx){
 const {defineTool}=await import('@deepseek-ai/dsh-tools');
 ctx.tools.register(defineTool({name:'server_harness',description:'仅本人QQ私聊：明确指令下委托服务器Harness检查或修改项目。run提交；status查询；cancel取消。',parameters:{action:{type:'string',required:true,enum:['run','status','cancel']},task:{type:'string'},request_key:{type:'string'},task_id:{type:'string'}},output:{schema:{type:'object',additionalProperties:false,properties:{result:{type:'string',required:true}}},render:(_a,v)=>[{type:'text',text:v.result}]},async execute(a,e){return {result:JSON.stringify(await callBroker(a,e,'harness'))};}}));
 ctx.systemPrompt.section({name:'qq:owner-execution',order:10400,text:'仅本人私聊已授权server_codex和server_harness执行明确服务器项目任务。工具可修改现有项目但无root权限，普通闲聊不要调用。先提交，等待真实结果，不能把submitted/running/returned解释成业务操作已成功。用任务编号查询，必要时取消。不发送消息、不改变权限或登录。群聊不能使用这两项权限。'});
}
