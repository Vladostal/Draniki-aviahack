// История чатов помощника: название по первому вопросу, порядок и предел числа чатов, сжатие строк запросов,
// чтение битого хранилища и переполнение localStorage.

import { describe, expect, it } from 'vitest';
import {
  CHATS_KEY, MAX_CHATS, MAX_ROWS, chatTitle, chatWhen, loadChats, removeChat, runTime, saveChats, upsertChat,
  type Chat,
} from './chats';
import type { AssistantReply } from './types';

const chat = (id: string, updated: number, question = `Вопрос ${id}`): Chat => ({
  id, runId: '20261205T120000-0000abcd', part: 'NP-03', title: '', updated, turns: [{ role: 'user', text: question }],
});

/** Хранилище в памяти; quota — сколько символов влезает. */
function memory(quota = Infinity): Storage {
  const data = new Map<string, string>();
  return {
    getItem: (k: string) => data.get(k) ?? null,
    setItem: (k: string, v: string) => { if (v.length > quota) throw new Error('QuotaExceededError'); data.set(k, v); },
    removeItem: (k: string) => { data.delete(k); },
    clear: () => data.clear(),
    key: () => null,
    get length() { return data.size; },
  } as Storage;
}

describe('chats', () => {
  it('название — первый вопрос, длинный обрезается', () => {
    expect(chatTitle([{ role: 'user', text: '  Почему OP60\n на M02?  ' }])).toBe('Почему OP60 на M02?');
    expect(chatTitle([{ role: 'user', text: 'а'.repeat(200) }])).toHaveLength(70);
    expect(chatTitle([])).toBe('Без вопросов');
  });

  it('новый или дополненный чат — наверх, пустой не хранится, не больше MAX_CHATS', () => {
    let list: Chat[] = [];
    for (let i = 0; i < MAX_CHATS + 5; i += 1) list = upsertChat(list, chat(`c${i}`, i));
    expect(list).toHaveLength(MAX_CHATS);
    expect(list[0].id).toBe(`c${MAX_CHATS + 4}`);
    list = upsertChat(list, { ...list[5], updated: 1000 });
    expect(list[0].id).toBe(`c${MAX_CHATS - 1}`);
    expect(upsertChat(list, { ...list[0], turns: [] })).toHaveLength(MAX_CHATS - 1);
    expect(removeChat(list, list[0].id)).toHaveLength(MAX_CHATS - 1);
  });

  it('из ответа хранятся только показываемые строки запроса, общее число строк сохраняется', () => {
    const rows = Array.from({ length: 50 }, (_, i) => [i]);
    const reply = { answer: 'ok', queries: [{ sql: 'SELECT 1', columns: ['n'], rows, row_count: 50, truncated: false }],
      files: [], mode: 'offline', blocked: false, unverified: [] } as AssistantReply;
    const [stored] = upsertChat([], { ...chat('a', 1), turns: [{ role: 'user', text: 'q' }, { role: 'assistant', text: 'ok', reply }] });
    expect(stored.turns[1].reply?.queries[0].rows).toHaveLength(MAX_ROWS);
    expect(stored.turns[1].reply?.queries[0].row_count).toBe(50);
  });

  it('хранилище: новые сверху, битые записи пропускаются, при переполнении отбрасываются старые', () => {
    const storage = memory();
    storage.setItem(CHATS_KEY, JSON.stringify([chat('old', 1), { id: 5 }, chat('new', 2)]));
    expect(loadChats(storage).map((c) => c.id)).toEqual(['new', 'old']);
    storage.setItem(CHATS_KEY, '{не json');
    expect(loadChats(storage)).toEqual([]);

    const one = JSON.stringify([chat('a', 3)]).length;
    const small = memory(one + 10);
    saveChats([chat('a', 3), chat('b', 2), chat('c', 1)], small);
    expect(loadChats(small).map((c) => c.id)).toEqual(['a']);
  });

  it('время: прогон по имени (UTC), чат — сегодня, вчера или дата', () => {
    expect(runTime('20261205T133111-6b1ae5a6')).toBe(Date.UTC(2026, 11, 5, 13, 31, 11));
    expect(runTime('NP-03')).toBeNull();
    const now = new Date(2026, 11, 5, 18, 0).getTime();
    expect(chatWhen(new Date(2026, 11, 5, 16, 31).getTime(), now)).toBe('сегодня, 16:31');
    expect(chatWhen(new Date(2026, 11, 4, 9, 5).getTime(), now)).toBe('вчера, 09:05');
    expect(chatWhen(new Date(2026, 11, 3, 18, 20).getTime(), now)).toBe('03.12, 18:20');
  });
});
