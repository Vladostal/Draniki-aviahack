// «Что изменилось»: применённые изменения строкой под заголовком, крупные числа (только ненулевые), переносы операций
// между станками, блокировки, затем короткие строки: операции, карты, вопросы, прогноз, документы.
// Операции, карты и документы — перечислением в тексте, не чипами. Сырые коды бэкенда переводятся словами.
// Группа C (port:change). Источник: clay: index.html 70–72; app.js renderDiff (703–789).
// Секцию #diff-block (и её скрытие) даёт App; здесь — только содержимое .diff.
// data-testid: diff-view, diff-moved, diff-minutes, diff-cards, diff-questions, diff-blocked.

import { Fragment, type ReactNode } from 'react';
import type { BeforeAfter, Diff, DiffCard, DiffChangedOp, DiffQuestion, RunStatus } from '../types';
import {
  FIELD_RU, SEVERITY_RU, STATUS_RU, docFileLabel, fieldValue, labeled, num, plural, questionParts, reasonRu, ruText, showKey,
} from '../format';
import { Icon } from '../icons';
import { changeRu, cssVars, toneClass } from './ui';
import './DiffView.css';

export interface DiffViewProps {
  diff: Diff;
  /** «Что изменилось» (собственный diff перезапуска) или «Сравнение» (два прогона из истории). */
  title: string;
  /** Подписи сравниваемых прогонов (format.runTime); null — не показывать пару «до → после». */
  before: string | null;
  after: string | null;
  /** id прогона «после» для ссылок на добавленные документы; по умолчанию — последняя часть пути diff.after. */
  runId?: string | null;
}

/** Перенос операций с одного станка на другой по одной причине. */
interface Move {
  key: string;
  before: string | null;
  after: string | null;
  reason: string | null;
  risk: BeforeAfter<string | null> | null;
  ops: string[];
}

/** Изменение поля операции (кроме станка и времени): «OP30: статус назначена → заблокирована». */
interface OtherField {
  key: string;
  op: string;
  field: string;
  before: string;
  after: string;
}

/** Задержка появления строки: переменная --i для animation-delay (как style="--i:N" в clay). */
const stagger = (i: number) => cssVars({ '--i': i });

/** Стрелка «было → стало» внутри строки текста, с пробелами вокруг. */
const Arrow = () => <> <Icon name="arrow" className="ico-in" /> </>;

/** Перечисление через запятую. */
const list = (items: readonly string[]) => items.join(', ');

/** Статус прогона по-русски; неизвестный — как есть, пустой — пусто (как в clay). */
const statusRu = (s: RunStatus | null): string => (s ? (STATUS_RU[s]?.[0] ?? s) : '');

/**
 * Причина переноса: «M02: недоступен (A05_01.available = no)» повторяет строку «M02 выключен» под заголовком —
 * тогда не показываем; иначе — через ruText (он заменяет «(A05_01.available = no)» на «выключен в A05_01»).
 */
function moveReason(reason: string | null, changes: readonly string[]): string {
  if (!reason) return '';
  const off = /^(\S+): недоступен \(A05_01\.available = no\)$/.exec(reason);
  if (off) return changes.includes(`${off[1]} выключен`) ? '' : `${off[1]} выключен`;
  return ruText(reason);
}

/** Риск без кода станка в начале (станок уже виден в переносе): «M02 1.3e-07 (low)» → «1,3 × 10⁻⁷ (низкий)». */
const riskRu = (text: string | null): string => ruText((text || '').replace(/^[A-Z]\d+\s+/, '')) || '—';

/** Переносы между станками и прочие изменившиеся поля операций (время по операциям — только в итоговом числе). */
function splitChanges(changed: readonly DiffChangedOp[]): { moves: Move[]; other: OtherField[] } {
  const moves = new Map<string, Move>();
  const other: OtherField[] = [];
  for (const c of changed) {
    const label = c.op_code || c.key;
    const m = c.changes?.machine_id;
    if (m && m.before !== m.after) {
      const key = `${m.before}→${m.after}→${c.reason || ''}`;
      let move = moves.get(key);
      if (!move) {
        move = { key, before: m.before, after: m.after, reason: c.reason, risk: c.risk ?? null, ops: [] };
        moves.set(key, move);
      }
      move.ops.push(label);
    }
    for (const [field, v] of Object.entries(c.changes || {}) as [string, BeforeAfter<unknown> | undefined][]) {
      if (field === 'machine_id' || field === 't_batch' || !v) continue;
      other.push({
        key: `${c.key}-${field}`, op: label, field: FIELD_RU[field] || field,
        before: fieldValue(field, v.before), after: fieldValue(field, v.after),
      });
    }
  }
  return { moves: [...moves.values()], other };
}

/** Поле карты без кода перехода: «P10A требование и контроль» → «требование и контроль». */
const cardField = (field: string): string => field.replace(/^P\w*\d\w*\s+/, '');

/**
 * Карты, которые остались в прогоне и изменились: поля и перенумерация.
 * Добавленные и удалённые карты (пустой card_before или card_after) уже видны в строках «Операции» и «Документы».
 */
function splitCards(cards: readonly DiffCard[]) {
  const kept = cards.filter((c) => c.card_before && c.card_after);
  const changed = kept.filter((c) => (c.fields || []).length);
  const renumbered = kept.filter((c) => c.card_before !== c.card_after);
  const ids = [...new Set(changed.map((c) => c.card_after as string))];
  const fields = [...new Set(changed.flatMap((c) => (c.fields || []).map((f) => cardField(f.field))))];
  const count = new Set([...changed, ...renumbered].map((c) => c.key)).size;
  return { ids, fields, renumbered, count };
}

/** Вопрос в diff: «[blocker] текст» → первая фраза, цвет по важности. */
function DiffQuestionItem({ q, sign }: { q: DiffQuestion; sign: '+' | '−' }) {
  const { severity, head } = questionParts(q.text);
  const tone = severity ? toneClass(labeled(SEVERITY_RU, severity, '')[1]) : '';
  return <li><span className={tone}>{sign} {head}</span></li>;
}

/** Крупное число diff с подписью. */
function DiffMetric({ n, label, testId }: { n: string; label: string; testId: string }) {
  return (
    <div className="metric" data-testid={testId}>
      <p className="metric-n"><span>{n}</span></p>
      <p className="metric-l">{label}</p>
    </div>
  );
}

export function DiffView({ diff, title, before, after, runId }: DiffViewProps) {
  const { moves, other } = splitChanges(diff.changed || []);
  const movedOps = moves.reduce((s, m) => s + m.ops.length, 0);
  const cards = splitCards(diff.process_cards || []);
  const q = diff.questions || { added: [], removed: [] };
  const qAdded = q.added || [];
  const qRemoved = q.removed || [];
  const blocked = diff.blocked || [];
  const blockedSeq = new Set(blocked.map((o) => o.seq));
  // Заблокированная операция уже показана отдельной карточкой — в «добавлены» её не повторяем
  const added = (diff.added || []).filter((o) => !(o.status === 'blocked' && blockedSeq.has(o.seq)));
  const removed = diff.removed || [];
  const forecast = diff.forecast || [];
  const docs = diff.docs || { added: [], removed: [] };
  const tm = diff.total_minutes || { before: null, after: null };
  const dMin = (tm.after ?? 0) - (tm.before ?? 0);
  const minText = Math.abs(dMin) < 0.05 ? '±0' : `${dMin > 0 ? '+' : '−'}${num(Math.abs(dMin), 1)}`;
  const st = diff.status || { before: null, after: null };
  const changes = (diff.changes || []).map(changeRu);
  const docRun = runId || (diff.after || '').split(/[\\/]/).filter(Boolean).pop() || '';

  // Короткие строки под переносами: операции, карты, вопросы, прогноз, документы.
  const extra: ReactNode[] = [];
  if (added.length || removed.length || other.length) {
    const opName = (o: { op_code: string | null; seq: string | null }) => o.op_code || `поз. ${o.seq}`;
    extra.push(
      <p key="ops" className="diff-row">
        <b>Операции:</b>{' '}
        {added.length > 0 && <span className="tx-sage">добавлены {list(added.map(opName))}</span>}
        {added.length > 0 && removed.length > 0 && '; '}
        {removed.length > 0 && <span className="tx-bad">удалены {list(removed.map(opName))}</span>}
        {other.map((f, i) => (
          <Fragment key={f.key}>
            {(i > 0 || added.length > 0 || removed.length > 0) && '; '}
            {f.op}: {f.field} {f.before}<Arrow />{f.after}
          </Fragment>
        ))}
      </p>,
    );
  }
  if (cards.ids.length) {
    extra.push(
      <p key="cards" className="diff-row">
        <b>Изменённые карты:</b> {list(cards.ids)}
        {cards.fields.length > 0 && <>; {plural(cards.fields.length, ['поле', 'поля', 'полей'])} {list(cards.fields)}</>}
      </p>,
    );
  }
  if (cards.renumbered.length) {
    extra.push(
      <p key="renum" className="diff-row">
        <b>Новые номера карт:</b>{' '}
        {cards.renumbered.map((c, i) => (
          <Fragment key={c.key}>{i > 0 && ', '}{c.card_before}<Arrow />{c.card_after}</Fragment>
        ))}
      </p>,
    );
  }
  if (qAdded.length || qRemoved.length) {
    extra.push(
      <Fragment key="questions">
        <p className="diff-sub">Вопросы технологу</p>
        <ul className="diff-list">
          {qAdded.map((x) => <DiffQuestionItem key={`a-${x.qid}`} q={x} sign="+" />)}
          {qRemoved.map((x) => <DiffQuestionItem key={`r-${x.qid}`} q={x} sign="−" />)}
        </ul>
      </Fragment>,
    );
  }
  if (forecast.length) {
    extra.push(
      <Fragment key="forecast">
        <p className="diff-sub">Прогноз</p>
        <ul className="diff-list">
          {forecast.map((f) => (
            <li key={f.machine_id}>{f.machine_id}: {ruText(f.before) || '—'}<Arrow />{ruText(f.after) || '—'}</li>
          ))}
        </ul>
      </Fragment>,
    );
  }
  const docsAdded = docs.added || [];
  const docsRemoved = docs.removed || [];
  if (docsAdded.length || docsRemoved.length) {
    extra.push(
      <p key="docs" className="diff-row" data-testid="diff-docs">
        <b>Документы:</b>{' '}
        {docsAdded.length > 0 && (
          <span>
            добавлены{' '}
            {docsAdded.map((name, i) => (
              <Fragment key={name}>
                {i > 0 && ', '}
                {docRun
                  ? <a className="diff-doc" href={`/runs/${encodeURIComponent(docRun)}/out/${encodeURIComponent(name)}`} title={name}>{docFileLabel(name)}</a>
                  : docFileLabel(name)}
              </Fragment>
            ))}
          </span>
        )}
        {docsAdded.length > 0 && docsRemoved.length > 0 && '; '}
        {docsRemoved.length > 0 && <span className="tx-bad">удалены {list(docsRemoved.map(docFileLabel))}</span>}
      </p>,
    );
  }
  const nothing = !moves.length && !blocked.length && !extra.length && Math.abs(dMin) < 0.05;

  return (
    <div className="diff" id="diff-view" data-testid="diff-view">
      <Fragment key={showKey(diff)}>
        <div className="diff-head">
          <h2>{title}</h2>
          {/* Что сравниваем и что поменяли — словами под заголовком, без пилюль */}
          <p className="diff-line">
            {before && after && <>{before}<Arrow />{after}{changes.length ? ': ' : ''}</>}
            {list(changes)}
            {st.before !== st.after && (
              <span className="diff-status tx-warn">
                {(before && after) || changes.length ? '. ' : ''}Статус: {statusRu(st.before)}<Arrow />{statusRu(st.after)}
              </span>
            )}
          </p>
        </div>
        {nothing ? (
          <p className="diff-empty">Маршрут и карты не изменились</p>
        ) : (
          <>
            {/* Крупно — только ненулевое; время на партию — всегда, это главное число пересчёта */}
            <div className="diff-nums">
              {movedOps > 0 && (
                <DiffMetric
                  testId="diff-moved" n={num(movedOps, 0)}
                  label={`${plural(movedOps, ['операция сменила', 'операции сменили', 'операций сменили'])} станок`}
                />
              )}
              <DiffMetric
                testId="diff-minutes" n={minText}
                label={`мин на партию, было ${num(tm.before, 1)}, стало ${num(tm.after, 1)}`}
              />
              {cards.count > 0 && (
                <DiffMetric
                  testId="diff-cards" n={num(cards.count, 0)}
                  label={plural(cards.count, ['карта изменилась', 'карты изменились', 'карт изменилось'])}
                />
              )}
              {qAdded.length + qRemoved.length > 0 && (
                <DiffMetric
                  testId="diff-questions" n={qRemoved.length ? `+${qAdded.length}/−${qRemoved.length}` : `+${qAdded.length}`}
                  label={qRemoved.length ? 'вопросы технологу' : plural(qAdded.length, ['новый вопрос технологу', 'новых вопроса технологу', 'новых вопросов технологу'])}
                />
              )}
            </div>
            <div className="diff-moves">
              {blocked.map((o, i) => {
                // Имя заблокированной позиции от A3 обычно уже содержит причину («…: нет строки справочника»)
                const why = o.name && /:\s/.test(o.name) ? o.name : [o.name, reasonRu(o.reason_code)].filter(Boolean).join(': ');
                return (
                  <div key={`b-${o.seq}-${o.op_code ?? ''}`} className="move blocked" style={stagger(i)} data-testid="diff-blocked">
                    <p className="move-ops tx-bad">{o.op_code || `поз. ${o.seq}`}</p>
                    <div className="move-what"><span className="bad">заблокирована</span></div>
                    {why && <p className="move-why">{ruText(why)}</p>}
                  </div>
                );
              })}
              {moves.map((m, i) => {
                const reason = moveReason(m.reason, changes);
                const risk = m.risk && m.risk.before !== m.risk.after ? m.risk : null;
                return (
                  <div key={m.key} className="move" style={stagger(i)}>
                    <p className="move-ops">{list(m.ops)}</p>
                    <div className="move-what">
                      <span className="old">{m.before || '—'}</span>
                      <Icon name="arrow" />
                      <span className="new">{m.after || '—'}</span>
                    </div>
                    {(reason || risk) && (
                      <p className="move-why">
                        {reason}
                        {reason && risk && '; '}
                        {risk && <>{reason ? 'риск' : 'Риск'} {riskRu(risk.before)}<Arrow />{riskRu(risk.after)}</>}
                      </p>
                    )}
                  </div>
                );
              })}
            </div>
            {extra}
          </>
        )}
      </Fragment>
    </div>
  );
}
