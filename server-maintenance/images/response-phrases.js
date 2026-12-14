import { readFile } from 'node:fs/promises';
const bank = JSON.parse(await readFile(new URL('./response_phrases.json', import.meta.url), 'utf8'));
const last = new Map();
export function responsePhrase(category, scope = '') {
    const options = bank[category] ?? bank.unavailable;
    const key = JSON.stringify([scope, category]);
    const index = ((last.get(key) ?? -1) + 1) % options.length;
    last.delete(key); last.set(key, index);
    if (last.size > 1024) last.delete(last.keys().next().value);
    return options[index];
}
