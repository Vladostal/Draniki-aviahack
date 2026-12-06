// Помощник технолога: диалог по текущему прогону. Два вида:
// - docked: панель стоит в потоке окна (правая область), всегда открыта, без кнопки в углу и ручки ширины —
//   размером управляет каркас окна; «Закрыть» и Esc в поле зовут onClose;
// - без docked: кнопка в правом нижнем углу и боковая панель поверх окна.
// Помощник отвечает только по данным прогона (запросы к его базе на сервере, cncplan/assistant); под каждым
// ответом — «Откуда данные»: запросы и полученные строки. Документы в другом формате приходят файлами.
// Помощник знает и само окно: на вопрос «куда нажать» называет надписи окна — рядом с ними стоит значок, щелчок
// открывает вкладку и подсвечивает место (uiPlaces.ts). Пока расчёта нет, он отвечает только про окно.
// Чаты сохраняются в браузере (chats.ts): «Новый чат» начинает пустой, прежний остаётся в «Истории», его можно
// открыть и продолжить — вопросы идут по прогону этого чата. Смена прогона начинает новый чат.
// Ширину панели поверх окна оператор тянет за левый край (мышью или стрелками с клавиатуры), она запоминается в браузере.

import {
  useCallback, useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type KeyboardEvent,
  type PointerEvent as ReactPointerEvent,
} from 'react';
import type { Api } from '../api';
import { ruText } from '../format';
import { Icon } from '../icons';
import {
  chatWhen, loadChats, newChatId, removeChat, runTime, saveChats, upsertChat, type Chat, type Turn,
} from '../chats';
import type { AssistantMessage, RunSummary } from '../types';
import { showPlace, splitPlaces } from '../uiPlaces';
import './Assistant.css';

/** Пользователь просит меньше движения: ответ сразу целиком. */
const prefersReducedMotion = (): boolean =>
  typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;

/** Свойства помощника технолога. */
export interface AssistantProps {
  api: Api;
  /** Показанный прогон; без него помощнику не по чему отвечать. */
  run: RunSummary | null;
  /** Панель в потоке окна: всегда открыта, без кнопки в углу и без ручки ширины. */
  docked?: boolean;
  /** «Закрыть» у панели в потоке окна; без него кнопки закрытия нет. */
  onClose?: () => void;
}

/** Примеры вопросов в пустом диалоге: щелчок отправляет вопрос. */
export const SUGGESTIONS = [
  'Почему чистовая операция на этом станке?',
  'Какой риск отказа у станков?',
  'Что заблокировано и что уточнить?',
  'Дай маршрутную карту в PDF',
  'Где изменить условие и пересчитать?',
];
/** Примеры, пока расчёта нет: помощник подсказывает по окну. */
export const START_SUGGESTIONS = [
  'С чего начать?',
  'Как загрузить несколько деталей сразу?',
  'Что где в этом окне?',
];

/** Ширина панели, px: по умолчанию, пределы и шаг стрелками. */
export const PANEL_W = { initial: 460, min: 360, max: 960, step: 40 } as const;
const WIDTH_KEY = 'cncplan-assistant-width';
/** Поле ввода растёт до стольких пикселей, дальше прокручивается. */
const INPUT_MAX = 168;

/** ResizeObserver, если он есть (в jsdom тестов его нет): иначе пустышка. */
class ResizeObserverSafe {
  private ro: ResizeObserver | null;
  constructor(cb: () => void) { this.ro = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(cb); }
  observe(el: Element) { this.ro?.observe(el); }
  disconnect() { this.ro?.disconnect(); }
}

const cell = (value: unknown) => (value === null || value === undefined ? '–' : String(value));

/** Ширина в пределах: не уже min и не шире окна без полосы слева. */
function clampWidth(w: number): number {
  const room = typeof window === 'undefined' ? PANEL_W.max : Math.max(PANEL_W.min, window.innerWidth - 120);
  return Math.round(Math.min(Math.max(w, PANEL_W.min), Math.min(PANEL_W.max, room)));
}

/** Сохранённая ширина панели помощника в границах окна; нет её — исходная. */
function savedWidth(): number {
  try {
    const v = Number(localStorage.getItem(WIDTH_KEY));
    if (Number.isFinite(v) && v > 0) return clampWidth(v);
  } catch { /* приватный режим */ }
  return PANEL_W.initial;
}

/**
 * Ответ строками для показа: числа, уровни и даты по-русски (ruText), маркеры списка в начале строки убраны —
 * строка и так стоит отдельно.
 */
export function answerLines(text: string): string[] {
  return ruText(text)
    // Момент ISO «2026-11-28T09:00:00+03:00» → «28.11.2026 09:00»
    .replace(/(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::\d{2}(?:\.\d+)?)?(?:[+-]\d{2}:\d{2}|Z)?/g, '$3.$2.$1 $4:$5')
    .split('\n')
    .map((line) => line.replace(/^\s*(?:[-–—•*]|\d+[.)])\s+/, '').trim())
    .filter(Boolean);
}

/**
 * Появление ответа по словам: доля показанного текста растёт ~0,6 с. Возвращает, сколько слов видно.
 * Без движения (prefers-reduced-motion) или для старых реплик — сразу весь текст.
 */
function useReveal(words: number, animate: boolean): number {
  const [shown, setShown] = useState(animate ? 0 : words);
  useEffect(() => {
    if (!animate || prefersReducedMotion()) { setShown(words); return; }
    setShown(0);
    const step = Math.max(1, Math.ceil(words / 24));
    const timer = setInterval(() => {
      setShown((n) => {
        const next = Math.min(words, n + step);
        if (next >= words) clearInterval(timer);
        return next;
      });
    }, 26);
    return () => clearInterval(timer);
  }, [words, animate]);
  return shown;
}

/** Строка ответа: надписи окна из «ёлочек» — кнопки со значком, щелчок показывает место в окне. */
function PlaceText({ text }: { text: string }) {
  return (
    <>
      {splitPlaces(text).map((part, i) => (typeof part === 'string' ? part : (
        <button key={i} type="button" className="as-place" data-testid="assistant-place" title="Показать в окне"
          onClick={() => showPlace(part.place)}>
          <Icon name={part.place.icon} />{part.label}
        </button>
      )))}
    </>
  );
}

/** Текст ответа помощника: строки, появляются по словам; полный текст — для диктора и поиска. */
function BotText({ text, animate }: { text: string; animate: boolean }) {
  const lines = answerLines(text);
  const words = lines.map((l) => l.split(/(\s+)/));
  const total = words.reduce((sum, w) => sum + w.length, 0);
  const shown = useReveal(total, animate);
  let left = shown;
  return (
    <div className="as-text">
      <span className="sr">{lines.join('\n')}</span>
      <div aria-hidden="true">
        {words.map((parts, i) => {
          const take = Math.max(0, Math.min(parts.length, left));
          left -= parts.length;
          return take > 0 ? <p key={i}><PlaceText text={parts.slice(0, take).join('')} /></p> : null;
        })}
      </div>
    </div>
  );
}

/** Помощник технолога: диалог по данным прогона с историей чатов. */
export function Assistant({ api, run, docked = false, onClose }: AssistantProps) {
  const [open, setOpen] = useState(false);
  /** Панель на экране: в потоке окна — всегда, поверх окна — после нажатия кнопки. */
  const shown = docked || open;
  const [chats, setChats] = useState<Chat[]>(() => loadChats());
  /** Открытый чат; null — новый, ещё без вопросов. */
  const [chatId, setChatId] = useState<string | null>(null);
  const [view, setView] = useState<'chat' | 'history'>('chat');
  /** Ответ, который только что пришёл, — «чат:номер реплики»: он появляется по словам, открытые из истории — сразу. */
  const [fresh, setFresh] = useState<string | null>(null);
  const [draft, setDraft] = useState('');
  const [busy, setBusy] = useState(false);
  const [width, setWidth] = useState(savedWidth);
  const [dragging, setDragging] = useState(false);
  const listRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const runId = run?.id ?? '';
  const current = chats.find((c) => c.id === chatId) ?? null;
  const turns = current?.turns ?? [];
  /** Прогон, по которому идут вопросы: у открытого чата — его собственный. */
  const chatRun = current?.runId || runId;

  // Новый прогон — новый чат; прежние остаются в истории
  useEffect(() => { setChatId(null); setView('chat'); setFresh(null); }, [runId]);
  useEffect(() => { saveChats(chats); }, [chats]);
  // Новая реплика — видна внизу списка (и пока ответ появляется по словам)
  useEffect(() => {
    const list = listRef.current;
    if (!list) return;
    list.scrollTop = list.scrollHeight;
    const grow = new ResizeObserverSafe(() => { list.scrollTop = list.scrollHeight; });
    const inner = list.lastElementChild;
    if (inner) grow.observe(inner);
    return () => grow.disconnect();
  }, [turns, busy, view]);
  // Поле ввода растёт по тексту до INPUT_MAX
  useLayoutEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, INPUT_MAX)}px`;
  }, [draft, shown]);
  // Открыли панель — курсор сразу в поле
  useEffect(() => { if (open) inputRef.current?.focus(); }, [open, runId]);
  // Панель в потоке окна: курсор в поле только при появлении, смена прогона фокус не забирает
  useEffect(() => { if (docked) inputRef.current?.focus(); }, [docked]);
  const close = () => { if (docked) onClose?.(); else setOpen(false); };

  const saveWidth = useCallback((w: number) => {
    const v = clampWidth(w);
    setWidth(v);
    try { localStorage.setItem(WIDTH_KEY, String(v)); } catch { /* приватный режим */ }
  }, []);

  /** Тянем левый край: ширина = от курсора до правого края окна. */
  const onGripDown = (e: ReactPointerEvent<HTMLDivElement>) => {
    e.preventDefault();
    const grip = e.currentTarget;
    grip.setPointerCapture(e.pointerId);
    setDragging(true);
    const move = (ev: PointerEvent) => setWidth(clampWidth(window.innerWidth - ev.clientX));
    const up = (ev: PointerEvent) => {
      grip.removeEventListener('pointermove', move);
      grip.removeEventListener('pointerup', up);
      grip.removeEventListener('pointercancel', up);
      setDragging(false);
      saveWidth(window.innerWidth - ev.clientX);
    };
    grip.addEventListener('pointermove', move);
    grip.addEventListener('pointerup', up);
    grip.addEventListener('pointercancel', up);
  };
  const onGripKey = (e: KeyboardEvent<HTMLDivElement>) => {
    e.stopPropagation();
    if (e.key === 'ArrowLeft') { e.preventDefault(); saveWidth(width + PANEL_W.step); }
    if (e.key === 'ArrowRight') { e.preventDefault(); saveWidth(width - PANEL_W.step); }
    if (e.key === 'Home') { e.preventDefault(); saveWidth(PANEL_W.initial); }
  };

  /** Дописывает реплику в чат id (новый чат создаётся с первым вопросом) и поднимает его наверх истории. */
  const append = (id: string, meta: Pick<Chat, 'runId' | 'part'>, turn: Turn) => setChats((list) => {
    const old = list.find((c) => c.id === id);
    const base: Chat = old ?? { id, ...meta, title: '', updated: 0, turns: [] };
    return upsertChat(list, { ...base, turns: [...base.turns, turn], updated: Date.now() });
  });

  const send = async (text: string) => {
    const question = text.trim();
    if (!question || busy) return;
    const id = chatId ?? newChatId();
    // Чат, начатый до расчёта, продолжается по появившемуся прогону
    const meta = current ? { runId: chatRun, part: current.part ?? run?.part ?? null } : { runId, part: run?.part ?? null };
    const history: AssistantMessage[] = [
      ...turns.filter((t) => !t.error).map((t) => ({ role: t.role, content: t.text })),
      { role: 'user', content: question },
    ];
    const answerAt = turns.length + 1;
    setChatId(id);
    setView('chat');
    append(id, meta, { role: 'user', text: question });
    setDraft('');
    setBusy(true);
    try {
      const reply = await api.ask(meta.runId, history);
      append(id, meta, { role: 'assistant', text: reply.answer, reply });
    } catch (e) {
      const message = e instanceof Error ? e.message : String(e);
      append(id, meta, { role: 'assistant', text: `Помощник не ответил: ${message}`, error: true });
    } finally {
      setFresh(`${id}:${answerAt}`);
      setBusy(false);
    }
  };

  const startChat = () => { setChatId(null); setView('chat'); setFresh(null); inputRef.current?.focus(); };
  const openChat = (id: string) => { setChatId(id); setView('chat'); setFresh(null); };
  const dropChat = (id: string) => {
    setChats((list) => removeChat(list, id));
    if (id === chatId) setChatId(null);
  };

  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    // Enter — отправить, Shift+Enter — новая строка, Esc — закрыть; клавиши экранов (1–4) в поле не перехватываются
    e.stopPropagation();
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      void send(draft);
    }
    if (e.key === 'Escape') close();
  };

  if (!shown) {
    return (
      <button type="button" className="as-open" data-testid="assistant-open" aria-label="Помощник" onClick={() => setOpen(true)}>
        <Icon name="chat" />
        <span className="as-open-l">Помощник</span>
      </button>
    );
  }

  const lastBot = turns.length - 1;

  return (
    <aside
      className={docked ? 'assistant docked' : 'assistant'} data-testid="assistant" aria-label="Помощник технолога"
      data-dragging={dragging ? 'on' : 'off'} style={docked ? undefined : { '--as-w': `${width}px` } as CSSProperties}
    >
      {!docked && (
        <div
          className="as-grip" role="separator" aria-orientation="vertical" aria-label="Ширина помощника" tabIndex={0}
          aria-valuemin={PANEL_W.min} aria-valuemax={PANEL_W.max} aria-valuenow={width}
          onPointerDown={onGripDown} onKeyDown={onGripKey} onDoubleClick={() => saveWidth(PANEL_W.initial)}
        />
      )}
      <div className="as-head">
        <h2>{view === 'history' ? 'История' : 'Помощник'}</h2>
        {chats.length > 0 && (
          <button type="button" className="as-icon" aria-label="История чатов" title="История чатов" disabled={busy}
            aria-pressed={view === 'history'} data-testid="assistant-history-open"
            onClick={() => setView(view === 'history' ? 'chat' : 'history')}>
            <Icon name="history" />
          </button>
        )}
        {(turns.length > 0 || view === 'history') && (
          <button type="button" className="as-icon" aria-label="Новый чат" title="Новый чат" disabled={busy}
            data-testid="assistant-new" onClick={startChat}>
            <Icon name="fresh" />
          </button>
        )}
        {(!docked || onClose) && (
          <button type="button" className="as-icon" aria-label="Закрыть помощника" title="Закрыть" onClick={close}>
            <Icon name="close" />
          </button>
        )}
      </div>

      <div className="as-list" ref={listRef}>
        {view === 'history' ? (
          <ul className="as-chats" data-testid="assistant-history">
            {chats.map((c) => (
              <li key={c.id} className={c.id === chatId ? 'on' : undefined}>
                <button type="button" className="as-chat" onClick={() => openChat(c.id)}>
                  <span className="as-chat-t">{c.title}</span>
                  <span className="as-chat-m">
                    {c.part ?? 'Деталь'}, {c.runId === runId ? 'этот прогон' : 'другой прогон'}, {chatWhen(c.updated)}
                  </span>
                </button>
                <button type="button" className="as-icon" aria-label={`Удалить чат «${c.title}»`} title="Удалить чат"
                  onClick={() => dropChat(c.id)}>
                  <Icon name="close" />
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <div className="as-flow">
            {current && current.runId && current.runId !== runId && (
              <p className="as-other" data-testid="assistant-other-run">
                Чат по другому прогону {current.part ?? ''}
                {runTime(current.runId) !== null ? ` (${chatWhen(runTime(current.runId) as number)})` : ''}: вопросы идут по нему.
              </p>
            )}
            {!current && turns.length === 0 && (
              <div className="as-empty">
                <p className="as-hello">{runId ? 'Спросите про техпроцесс или про окно' : 'Расчёта пока нет: подскажу, куда нажать'}</p>
                <div className="as-suggests">
                  {(runId ? SUGGESTIONS : START_SUGGESTIONS).map((s, i) => (
                    <button type="button" key={s} className="as-suggest" style={{ '--i': i } as CSSProperties}
                      onClick={() => { void send(s); }}>
                      <span>{s}</span><Icon name="arrow" />
                    </button>
                  ))}
                </div>
              </div>
            )}
            {turns.map((t, i) => (
              // Класс реплики — as-user / as-bot: голое «assistant» совпало бы с классом самой панели (.assistant, position: fixed)
              <div key={i} className={`as-turn ${t.role === 'user' ? 'as-user' : 'as-bot'}${t.error || t.reply?.blocked ? ' bad' : ''}`}
                data-testid={`assistant-${t.role}`}>
                {t.role === 'user' ? <p className="as-text">{t.text}</p> : <BotText text={t.text} animate={fresh === `${chatId}:${i}`} />}
                {t.reply && t.reply.files.length > 0 && (
                  <div className="as-files">
                    {t.reply.files.map((f) => (
                      <a key={f.url} className="as-file" href={f.url} download={f.name}><Icon name="file" />{f.name}</a>
                    ))}
                  </div>
                )}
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
                        {Math.max(q.row_count ?? 0, q.rows.length) > 8 && (
                          <p className="as-none">Ещё строк: {Math.max(q.row_count ?? 0, q.rows.length) - 8}</p>
                        )}
                      </div>
                    ))}
                  </details>
                )}
              </div>
            ))}
            {busy && (
              <div className="as-typing" data-testid="assistant-typing" aria-label="Помощник ищет ответ">
                <i /><i /><i />
              </div>
            )}
          </div>
        )}
      </div>
      <p className="sr" role="status" aria-live="polite">
        {busy ? 'Помощник ищет ответ' : fresh === `${chatId}:${lastBot}` && turns[lastBot]?.role === 'assistant'
          ? answerLines(turns[lastBot].text).join(' ') : ''}
      </p>

      <form className="as-form" onSubmit={(e) => { e.preventDefault(); void send(draft); }}>
        <textarea
          ref={inputRef} className="as-input" data-testid="assistant-input" rows={1} value={draft}
          aria-label="Вопрос помощнику" placeholder={chatRun ? 'Спросите про техпроцесс или куда нажать' : 'Спросите, куда нажать'}
          onChange={(e) => setDraft(e.target.value)} onKeyDown={onKey}
        />
        <button type="submit" className="as-send" data-testid="assistant-send" aria-label="Спросить"
          disabled={busy || !draft.trim()}>
          <Icon name="send" />
        </button>
      </form>
    </aside>
  );
}
