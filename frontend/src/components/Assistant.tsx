// Помощник технолога: кнопка в правом нижнем углу и боковая панель с диалогом по текущему прогону.
// Помощник отвечает только по данным прогона (запросы к его базе на сервере, cncplan/assistant); под каждым
// ответом — «Откуда данные»: запросы и полученные строки. Документы в другом формате приходят файлами.
// Диалог свой у каждого прогона: при смене прогона начинается заново.

import { useEffect, useRef, useState, type KeyboardEvent } from 'react';
import type { Api } from '../api';
import type { AssistantMessage, AssistantReply, RunSummary } from '../types';
import './Assistant.css';

export interface AssistantProps {
  api: Api;
  /** Показанный прогон; без него помощнику не по чему отвечать. */
  run: RunSummary | null;
}

/** Реплика в панели: вопрос оператора или ответ помощника с запросами и файлами. */
interface Turn {
  role: 'user' | 'assistant';
  text: string;
  reply?: AssistantReply;
  error?: boolean;
}

/** Примеры вопросов в пустом диалоге: щелчок отправляет вопрос. */
export const SUGGESTIONS = [
  'Почему чистовая операция на этом станке?',
  'Какие режимы при развёртывании?',
  'Что заблокировано и что уточнить?',
  'Какой риск отказа у станков?',
  'Дай маршрутную карту в PDF',
  'Весь комплект документов в Markdown',
];

const cell = (value: unknown) => (value === null || value === undefined ? '–' : String(value));

export function Assistant({ api, run }: AssistantProps) {
  const [open, setOpen] = useState(false);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [draft, setDraft] = useState('');
  const [busy, setBusy] = useState(false);
  const listRef = useRef<HTMLDivElement>(null);
  const runId = run?.id ?? '';

  // Новый прогон — новый диалог: ответы прошлого прогона к нему не относятся
  useEffect(() => { setTurns([]); }, [runId]);
  // Новая реплика — видна внизу списка
  useEffect(() => {
    const list = listRef.current;
    if (list) list.scrollTop = list.scrollHeight;
  }, [turns, busy]);

  const send = async (text: string) => {
    const question = text.trim();
    if (!question || busy || !runId) return;
    const history: AssistantMessage[] = [
      ...turns.filter((t) => !t.error).map((t) => ({ role: t.role, content: t.text })),
      { role: 'user', content: question },
    ];
    setTurns((current) => [...current, { role: 'user', text: question }]);
    setDraft('');
    setBusy(true);
    try {
      const reply = await api.ask(runId, history);
      setTurns((current) => [...current, { role: 'assistant', text: reply.answer, reply }]);
    } catch (e) {
      const message = e instanceof Error ? e.message : String(e);
      setTurns((current) => [...current, { role: 'assistant', text: `Помощник не ответил: ${message}`, error: true }]);
    } finally {
      setBusy(false);
    }
  };

  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    // Enter — отправить, Shift+Enter — новая строка; клавиши экранов (1–4) в поле не перехватываются
    e.stopPropagation();
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      void send(draft);
    }
  };

  if (!open) {
    return (
      <button type="button" className="btn-mid as-open" data-testid="assistant-open" onClick={() => setOpen(true)}>
        Помощник
      </button>
    );
  }

  return (
    <aside className="assistant" data-testid="assistant" aria-label="Помощник технолога">
      <div className="as-head">
        <h2>Помощник</h2>
        <button type="button" className="as-x" aria-label="Закрыть помощника" onClick={() => setOpen(false)}>×</button>
      </div>

      <div className="as-list" ref={listRef} aria-live="polite">
        {!runId && <p className="as-note">Сначала рассчитайте деталь: помощник отвечает по данным прогона.</p>}
        {runId && turns.length === 0 && (
          <div className="as-empty">
            <p className="as-note">Отвечаю только по данным этого прогона. Например:</p>
            {SUGGESTIONS.map((s) => (
              <button type="button" key={s} className="as-suggest" onClick={() => { void send(s); }}>{s}</button>
            ))}
          </div>
        )}
        {turns.map((t, i) => (
          // Класс реплики — as-user / as-bot: голое «assistant» совпало бы с классом самой панели (.assistant, position: fixed)
          <div key={i} className={`as-turn ${t.role === 'user' ? 'as-user' : 'as-bot'}${t.error || t.reply?.blocked ? ' bad' : ''}`}
            data-testid={`assistant-${t.role}`}>
            <p className="as-text">{t.text}</p>
            {t.reply?.files.map((f) => (
              <a key={f.url} className="as-file" href={f.url} download={f.name}>{f.name}</a>
            ))}
            {t.reply && t.reply.queries.length > 0 && (
              <details className="as-src">
                <summary>Откуда данные</summary>
                {t.reply.queries.map((q, j) => (
                  <div key={j} className="as-query">
                    <code>{q.sql}</code>
                    {q.rows.length > 0 ? (
                      <table>
                        <thead><tr>{q.columns.map((c) => <th key={c}>{c}</th>)}</tr></thead>
                        <tbody>
                          {q.rows.slice(0, 8).map((row, k) => (
                            <tr key={k}>{row.map((v, m) => <td key={m}>{cell(v)}</td>)}</tr>
                          ))}
                        </tbody>
                      </table>
                    ) : <p className="as-none">Строк нет</p>}
                    {q.rows.length > 8 && <p className="as-none">Ещё строк: {q.rows.length - 8}</p>}
                  </div>
                ))}
              </details>
            )}
          </div>
        ))}
        {busy && <p className="as-note as-wait">Ищу в данных прогона…</p>}
      </div>

      <div className="as-form">
        <textarea
          className="as-input" data-testid="assistant-input" rows={2} value={draft} disabled={!runId}
          placeholder="Вопрос по техпроцессу или «дай МК в PDF»" onChange={(e) => setDraft(e.target.value)} onKeyDown={onKey}
        />
        <button type="button" className="btn-mid as-send" data-testid="assistant-send" disabled={busy || !draft.trim() || !runId}
          onClick={() => { void send(draft); }}>
          Спросить
        </button>
      </div>
    </aside>
  );
}
