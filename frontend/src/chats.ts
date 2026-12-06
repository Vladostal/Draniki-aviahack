// История чатов помощника: каждый диалог хранится в браузере (localStorage) вместе с прогоном, по которому
// он шёл. «Новый чат» начинает пустой диалог, прежний остаётся в истории: его можно открыть и продолжить —
// вопросы снова идут по его прогону. Хранится не больше MAX_CHATS последних чатов; из ответов сохраняются
// только показываемые строки запросов (MAX_ROWS), чтобы история не упиралась в объём localStorage.

import type { AssistantReply } from './types';

/** Ключ истории чатов в localStorage. */
export const CHATS_KEY = 'cncplan-assistant-chats';
/** Сколько последних чатов хранится. */
export const MAX_CHATS = 30;
/** Строк запроса в «Откуда данные» показывается столько же. */
export const MAX_ROWS = 8;
const TITLE_MAX = 70;

/** Реплика диалога: вопрос оператора или ответ помощника с запросами и файлами. */
export interface Turn {
  role: 'user' | 'assistant';
  text: string;
  reply?: AssistantReply;
  error?: boolean;
}

/** Сохранённый чат: прогон, деталь, название по первому вопросу, время последней реплики, реплики. */
export interface Chat {
  id: string;
  runId: string;
  part: string | null;
  title: string;
  updated: number;
  turns: Turn[];
}

/** Название чата — первый вопрос оператора, коротко. */
export function chatTitle(turns: Turn[]): string {
  const first = turns.find((t) => t.role === 'user')?.text.replace(/\s+/g, ' ').trim() ?? '';
  if (!first) return 'Без вопросов';
  return first.length > TITLE_MAX ? `${first.slice(0, TITLE_MAX - 1).trimEnd()}…` : first;
}

/** Новый id чата: время создания и случайный хвост, чтобы два чата в одну миллисекунду не совпали. */
export function newChatId(now = Date.now()): string {
  return `${now.toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

/** Ответ без лишних строк запросов: в истории хватает показанных. */
function compact(turn: Turn): Turn {
  if (!turn.reply) return turn;
  const queries = turn.reply.queries.map((q) => ({ ...q, rows: q.rows.slice(0, MAX_ROWS), row_count: q.row_count ?? q.rows.length }));
  return { ...turn, reply: { ...turn.reply, queries } };
}

/** Запись из localStorage похожа на чат: повреждённые и чужие записи отбрасываются. */
function isChat(value: unknown): value is Chat {
  const c = value as Chat;
  return !!c && typeof c.id === 'string' && typeof c.runId === 'string' && typeof c.title === 'string'
    && typeof c.updated === 'number' && Array.isArray(c.turns);
}

/** Чаты из хранилища, новые сверху; битые записи пропускаются. */
export function loadChats(storage: Storage | undefined = globalThis.localStorage): Chat[] {
  try {
    const raw = JSON.parse(storage?.getItem(CHATS_KEY) ?? '[]');
    return Array.isArray(raw) ? raw.filter(isChat).sort((a, b) => b.updated - a.updated) : [];
  } catch {
    return [];
  }
}

/** Сохраняет чаты; не влезли в хранилище — отбрасывает самые старые и пробует ещё раз. */
export function saveChats(chats: Chat[], storage: Storage | undefined = globalThis.localStorage): void {
  let list = chats.slice(0, MAX_CHATS);
  while (storage) {
    try {
      storage.setItem(CHATS_KEY, JSON.stringify(list));
      return;
    } catch {
      if (list.length <= 1) return; // приватный режим или переполнено даже одним чатом
      list = list.slice(0, list.length - 1);
    }
  }
}

/** Чат с новыми репликами — наверх списка (без пустых: пустой чат не сохраняется). */
export function upsertChat(chats: Chat[], chat: Chat): Chat[] {
  const rest = chats.filter((c) => c.id !== chat.id);
  if (!chat.turns.length) return rest;
  const stored = { ...chat, title: chatTitle(chat.turns), turns: chat.turns.map(compact) };
  return [stored, ...rest].slice(0, MAX_CHATS);
}

/** История без удалённого чата. */
export function removeChat(chats: Chat[], id: string): Chat[] {
  return chats.filter((c) => c.id !== id);
}

/** Время прогона по его имени («20261205T133111-…», UTC) или null. */
export function runTime(runId: string): number | null {
  const m = /^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})/.exec(runId);
  return m ? Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +m[6]) : null;
}

/** Когда был чат: «сегодня, 16:31», «вчера, 09:05» или «03.12, 18:20». */
export function chatWhen(updated: number, now = Date.now()): string {
  const d = new Date(updated);
  const time = `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
  const day = (t: number) => new Date(t).toDateString();
  if (day(updated) === day(now)) return `сегодня, ${time}`;
  if (day(updated) === day(now - 86_400_000)) return `вчера, ${time}`;
  return `${String(d.getDate()).padStart(2, '0')}.${String(d.getMonth() + 1).padStart(2, '0')}, ${time}`;
}
