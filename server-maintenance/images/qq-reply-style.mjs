export const name = 'qq-varied-replies';
export const inject = ['systemPrompt'];
export function apply(ctx) {
    ctx.effect(() => ctx.systemPrompt.section({
        name: 'qq:varied-replies', order: 10350,
        text: '回复前参考本会话最近几条自己的回答，避免连续复用相同的开场、整句确认语和结尾。根据当前内容自然接话，不要为了换说法而堆近义词或改掉事实；必要的术语和用户明确要求重复的原文可以重复。遇到问题，简短说清已确认的失败环节、已知或可能的原因和可行的下一步。有网络错误证据时可说“可能是网络波动”；只有明确的生成拒绝或审核拦截才说被GPT拒画。原因未知就如实说暂时不确定，不猜测版权、敏感词、额度耗尽或已经成功。普通闲聊不用额外调用工具来改写回复。',
    }));
}
