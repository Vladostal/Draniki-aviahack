// «Что изменилось»: применённые изменения отдельными фактами под заголовком, крупные числа (только ненулевые),
// переносы операций между станками, блокировки, затем разделы: операции, карты, вопросы, прогноз, документы.
// Каждый факт — отдельным элементом (ui.Facts) или строкой списка, без склейки через «,», «;», «:» и «—».
// Сырые коды бэкенда переводятся словами.
// Группа C (port:change). Источник: clay: index.html 70–72; app.js renderDiff (703–789).
// Секцию #diff-block (и её скрытие) даёт App; здесь — только содержимое .diff.
// data-testid: diff-view, diff-moved, diff-minutes, diff-cards, diff-questions, diff-blocked.

import { Fragment, type ReactNode } from 'react';
import type { BeforeAfter, Diff, DiffCard, DiffChangedOp, DiffQuestion, RunStatus } from '../types';
import {
  DASH, FIELD_RU, SEVERITY_RU, STATUS_RU, cap, docFileLabel, fieldValue, labeled, num, plural, questionParts, reasonRu, ruText,
  showKey, textLines,
} from '../format';
import { Icon } from '../icons';
import { Facts, changeRu, cssVars, toneClass } from './ui';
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

/** Статус прогона словом с цветом: «Есть блокировки», «Готово». Пустой — null. */
function StatusWord({ status }: { status: RunStatus | null }) {
  if (!status) return null;
  const [text, tone] = STATUS_RU[status] ?? [status, 'warn'];
  return <span className={`diff-status ${toneClass(tone)}`}>{cap(text)}</span>;
}

/**
 * Заблокированная позиция: заголовок и причина отдельными строками. Имя от A3 обычно уже с причиной
 * («Элемент H04 (сквозное отверстие, +Z/-Z): нет строки справочника») → «Элемент H04» и «Нет строки справочника»;
 * уточнение в скобках у заголовка опускаем, оно есть в карточке операции и в вопросе технологу.
 */
function blockedLines(name: string | null | undefined, reasonCode: string | null | undefined): string[] {
  const [head = '', ...rest] = textLines(name);
  const title = head.replace(/\s*\([^)]*\)\s*$/, '');
  const reason = rest.length ? rest : [cap(reasonRu(reasonCode) ?? '')];
  return [title, ...reason].filter(Boolean);
}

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
const riskRu = (text: string | null): string => ruText((text || '').replace(/^[A-Z]\d+\s+/, '')) || DASH;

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

/** Вопрос в diff: «[blocker] текст» → первая фраза отдельными кусками («+ 060 Элемент H04», «Нет строки справочника»), цвет по важности. */
function DiffQuestionItem({ q, sign }: { q: DiffQuestion; sign: '+' | '−' }) {
  const { severity, head } = questionParts(q.text);
  const tone = severity ? toneClass(labeled(SEVERITY_RU, severity, '')[1]) : '';
  const [first = '', ...rest] = textLines(head);
  return <li><Facts as="span" className={tone || undefined} items={[`${sign} ${first}`, ...rest]} /></li>;
}

/** Крупное число diff с подписью; note — вторая строка подписи («545,6 → 1 007»). */
function DiffMetric({ n, label, note, testId }: { n: string; label: string; note?: ReactNode; testId: string }) {
  return (
    <div className="metric" data-testid={testId}>
      <p className="metric-n"><span>{n}</span></p>
      <p className="metric-l">{label}</p>
      {note && <p className="metric-l">{note}</p>}
    </div>
  );
}

/** Строка раздела: подпись и элементы отдельными кусками («Удалены», «OP50», «OP60»). */
function Row({ label, items, className }: { label: string; items: readonly ReactNode[]; className?: string }) {
  return <li className={className}><Facts as="span" items={[label, ...items]} /></li>;
}

/** Раздел под переносами: подзаголовок и список строк. */
function Section({ title, testId, children }: { title: string; testId?: string; children: ReactNode }) {
  return (
    <div className="diff-section" data-testid={testId}>
      <p className="diff-sub">{title}</p>
      <ul className="diff-list">{children}</ul>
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
  // Время партии нет у стороны с заблокированной операцией (сервер: full_batch_minutes = null) — разницу не считаем
  const known = tm.before !== null && tm.after !== null;
  const dMin = known ? (tm.after as number) - (tm.before as number) : 0;
  const minText = !known ? DASH : Math.abs(dMin) < 0.05 ? '±0' : `${dMin > 0 ? '+' : '−'}${num(Math.abs(dMin), 1)}`;
  const minSide = (v: number | null) => (v === null ? 'не определено' : num(v, 1));
  const st = diff.status || { before: null, after: null };
  const changes = (diff.changes || []).map(changeRu);
  const docRun = runId || (diff.after || '').split(/[\\/]/).filter(Boolean).pop() || '';
  const opName = (o: { op_code: string | null; seq: string | null }) => o.op_code || `поз. ${o.seq}`;

  // Разделы под переносами: операции, карты, вопросы, прогноз, документы — строками списка, не перечислением в тексте
  const extra: ReactNode[] = [];
  if (added.length || removed.length || other.length) {
    extra.push(
      <Section key="ops" title="Операции">
        {added.length > 0 && <Row className="tx-sage" label="Добавлены" items={added.map(opName)} />}
        {removed.length > 0 && <Row className="tx-bad" label="Удалены" items={removed.map(opName)} />}
        {other.map((f) => (
          <Row key={f.key} label={f.op} items={[cap(f.field), <>{f.before}<Arrow />{f.after}</>]} />
        ))}
      </Section>,
    );
  }
  if (cards.ids.length || cards.renumbered.length) {
    extra.push(
      <Section key="cards" title="Карты">
        {cards.ids.length > 0 && <Row label="Изменены" items={cards.ids} />}
        {cards.fields.length > 0 && (
          <Row label={cards.fields.length === 1 ? 'Поле' : 'Поля'} items={cards.fields} />
        )}
        {cards.renumbered.map((c) => (
          <Row key={c.key} label="Новый номер" items={[<>{c.card_before}<Arrow />{c.card_after}</>]} />
        ))}
      </Section>,
    );
  }
  if (qAdded.length || qRemoved.length) {
    extra.push(
      <Section key="questions" title="Вопросы технологу">
        {qAdded.map((x) => <DiffQuestionItem key={`a-${x.qid}`} q={x} sign="+" />)}
        {qRemoved.map((x) => <DiffQuestionItem key={`r-${x.qid}`} q={x} sign="−" />)}
      </Section>,
    );
  }
  if (forecast.length) {
    extra.push(
      <Section key="forecast" title="Прогноз">
        {forecast.map((f) => (
          <Row key={f.machine_id} label={f.machine_id} items={[<>{ruText(f.before) || DASH}<Arrow />{ruText(f.after) || DASH}</>]} />
        ))}
      </Section>,
    );
  }
  const docsAdded = docs.added || [];
  const docsRemoved = docs.removed || [];
  if (docsAdded.length || docsRemoved.length) {
    const docLink = (name: string) => (docRun
      ? <a className="diff-doc" href={`/runs/${encodeURIComponent(docRun)}/out/${encodeURIComponent(name)}`} title={name}>{docFileLabel(name)}</a>
      : docFileLabel(name));
    extra.push(
      <Section key="docs" title="Документы" testId="diff-docs">
        {docsAdded.length > 0 && <Row label="Добавлены" items={docsAdded.map(docLink)} />}
        {docsRemoved.length > 0 && <Row className="tx-bad" label="Удалены" items={docsRemoved.map(docFileLabel)} />}
      </Section>,
    );
  }
  const nothing = !moves.length && !blocked.length && !extra.length && Math.abs(dMin) < 0.05;

  return (
    <div className="diff" id="diff-view" data-testid="diff-view">
      <Fragment key={showKey(diff)}>
        <div className="diff-head">
          <h2>{title}</h2>
          {/* Что сравниваем, что поменяли и новый статус — отдельными элементами под заголовком, без пилюль */}
          <Facts
            className="diff-line"
            items={[
              before && after && <>{before}<Arrow />{after}</>,
              ...changes.map(cap),
              st.before !== st.after && <StatusWord status={st.after} />,
            ]}
          />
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
                testId="diff-minutes" n={minText} label={known ? 'мин на партию' : 'время на партию'}
                note={<>{minSide(tm.before)}<Arrow />{minSide(tm.after)}</>}
              />
              {cards.count > 0 && (
                <DiffMetric
                  testId="diff-cards" n={num(cards.count, 0)}
                  label={plural(cards.count, ['карта изменилась', 'карты изменились', 'карт изменилось'])}
                />
              )}
              {qAdded.length > 0 && (
                <DiffMetric
                  testId="diff-questions" n={`+${num(qAdded.length, 0)}`}
                  label={plural(qAdded.length, ['новый вопрос технологу', 'новых вопроса технологу', 'новых вопросов технологу'])}
                />
              )}
              {qRemoved.length > 0 && (
                <DiffMetric
                  testId="diff-questions-removed" n={`−${num(qRemoved.length, 0)}`}
                  label={plural(qRemoved.length, ['вопрос снят', 'вопроса сняты', 'вопросов снято'])}
                />
              )}
            </div>
            <div className="diff-moves">
              {blocked.map((o, i) => (
                <div key={`b-${o.seq}-${o.op_code ?? ''}`} className="move blocked" style={stagger(i)} data-testid="diff-blocked">
                  <p className="move-ops tx-bad">{opName(o)}</p>
                  <div className="move-what"><span className="bad">заблокирована</span></div>
                  {blockedLines(o.name, o.reason_code).map((line, j) => <p className="move-why" key={j}>{line}</p>)}
                </div>
              ))}
              {moves.map((m, i) => {
                const reason = moveReason(m.reason, changes);
                const risk = m.risk && m.risk.before !== m.risk.after ? m.risk : null;
                return (
                  <div key={m.key} className="move" style={stagger(i)}>
                    <Facts className="move-ops" items={m.ops} />
                    <div className="move-what">
                      <span className="old">{m.before || DASH}</span>
                      <Icon name="arrow" />
                      <span className="new">{m.after || DASH}</span>
                    </div>
                    {(reason || risk) && (
                      <Facts
                        className="move-why"
                        items={[cap(reason), risk && <>Риск {riskRu(risk.before)}<Arrow />{riskRu(risk.after)}</>]}
                      />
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
