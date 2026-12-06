// Вкладка дока «Изменения»: три области в одном окне.
// - «Условия пересчёта»: станки A05_01 с отметкой «в работе», партия, момент прогноза, удаление строк справочника,
//   список набранных изменений и «Пересчитать». Черновик хранит App (format.pendingFromRun), здесь только разметка.
// - «Что изменилось» / «Сравнение»: diff двух прогонов плотными таблицами — перенесённые операции, блокировки,
//   поля карт, вопросы, прогноз, документы. Коды операций и станков — ссылки: щелчок выбирает объект в окне.
// - «Документ»: письмо или записка с изменением условий текстом или файлом; сервер сам находит в нём изменения,
//   проверяет каждое по цитате и пересчитывает. Ниже — что применено, что отклонено и что осталось технологу.
// - «История прогонов»: щелчок по строке открывает прогон, «Сравнить» сравнивает его с открытым (раньше → позже).
// data-testid: conditions, machines, machine-toggle-<id>, batch-input, asof-input, drop-input, pending-changes,
// rerun-button, diff-view, diff-minutes, diff-moved, diff-blocked, diff-ops, diff-cards, diff-questions, diff-forecast,
// diff-docs, history, history-<id>, compare-<id>, intake, intake-text, intake-file, intake-button, intake-accepted,
// intake-rejected, intake-unparsed.

import { useEffect, useState, type ChangeEvent, type FormEvent, type ReactNode } from 'react';
import {
  DASH, FIELD_RU, SEVERITY_RU, STATUS_RU, cap, collectChanges, docFileLabel, fieldValue, labeled, machineOn, num,
  questionParts, reasonRu, ruText, runTime, seconds, shortType, textLines, toggleMachine, type PendingChanges,
} from '../../format';
import type {
  BeforeAfter, Diff, DiffCard, DiffChangedOp, DiffQuestion, IntakeRequest, IntakeSummary, Machine, RerunRequest,
  RunListItem, RunStatus, RunSummary,
} from '../../types';
import { toUpload } from '../../uploadkit';
import { Icon } from '../../icons';
import { PartSwitch, Ref, Refs, usePart } from '../kit';
import { changeRu, toneWord } from './text';
import './ChangesTab.css';

/** Показанный diff: собственный diff перезапуска или сравнение двух прогонов из истории. */
export interface ShownDiff {
  diff: Diff;
  /** «Что изменилось» или «Сравнение». */
  title: string;
  /** Подписи сравниваемых прогонов; null — пару «до → после» не показывать. */
  before: string | null;
  after: string | null;
  /** id прогона «после» для ссылок на добавленные документы; по умолчанию — последняя часть пути diff.after. */
  runId?: string | null;
}

export interface ChangesTabProps {
  /** Открытый прогон: его станки, партия и момент прогноза — база для пересчёта. */
  run: RunSummary | null;
  /** Прогоны по убыванию id (как /api/runs). */
  runs: RunListItem[];
  /** Черновик изменений условий. */
  pending: PendingChanges;
  onPendingChange: (next: PendingChanges) => void;
  /** Идёт расчёт: поля, отметки и кнопки заблокированы. */
  busy: boolean;
  /** «Пересчитать»: тело POST /api/rerun. */
  onRerun: (body: RerunRequest) => void;
  /** «Прочитать и пересчитать»: тело POST /api/intake. */
  onIntake?: (body: IntakeRequest) => void;
  shown: ShownDiff | null;
  onOpenRun: (id: string) => void;
  /** Сравнить два прогона: before — раньше, after — позже. */
  onCompare: (before: string, after: string) => void;
}

const ARROW = ' → ';

/* ---------- Условия пересчёта ---------- */

/** aria-invalid только у неверного поля. */
const invalidAttr = (bad: boolean): 'true' | undefined => (bad ? 'true' : undefined);

function Conditions({ run, pending, onPendingChange, busy, onRerun }: {
  run: RunSummary; pending: PendingChanges; onPendingChange: (next: PendingChanges) => void; busy: boolean;
  onRerun: (body: RerunRequest) => void;
}) {
  const machines: Machine[] = run.machines || [];
  const { set, drop, asOf, labels, errors, invalid } = collectChanges(run, pending);
  const canRerun = !busy && labels.length > 0 && errors.length === 0;

  const field = (name: 'batch' | 'asOf' | 'drop') => (e: ChangeEvent<HTMLInputElement>) => {
    onPendingChange({ ...pending, [name]: e.target.value });
  };
  const onSubmit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!canRerun) return;
    onRerun({ base: run.id, set, drop, as_of: asOf });
  };

  return (
    <form className="chg-form" autoComplete="off" onSubmit={onSubmit}>
      <table className="grid" data-testid="machines">
        <thead>
          <tr><th className="fit">Станок</th><th>Модель</th><th className="wide">Тип</th><th className="fit">В работе</th></tr>
        </thead>
        <tbody>
          {machines.map((m) => {
            const on = machineOn(m, pending);
            const changed = on !== (m.available !== false);
            return (
              <tr key={m.id} className={changed ? 'chg-edited' : undefined} data-changed={changed ? 1 : 0}>
                <td className="fit"><Ref to={{ t: 'machine', id: m.id }}>{m.id}</Ref></td>
                <td title={m.model ?? undefined}>{m.model || DASH}</td>
                <td className="wide" title={m.equipment_type ?? undefined}>{shortType(m.equipment_type) || DASH}</td>
                <td className="fit">
                  <label className="check">
                    <input
                      type="checkbox" data-testid={`machine-toggle-${m.id}`} checked={on} disabled={busy}
                      onChange={() => onPendingChange(toggleMachine(m, pending))}
                    />
                    <span className={on ? undefined : 'bad'}>{on ? 'в работе' : 'выключен'}</span>
                  </label>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <div className="form">
        <label className="form-row">
          <span>Партия, шт</span>
          <input
            className="field n" type="number" min={1} step={1} data-testid="batch-input" disabled={busy}
            aria-describedby="chg-error" aria-invalid={invalidAttr(invalid.batch)} value={pending.batch} onChange={field('batch')}
          />
        </label>
        <label className="form-row">
          <span>Момент прогноза</span>
          <input
            className="field c" type="text" inputMode="numeric" data-testid="asof-input" disabled={busy} spellCheck={false}
            placeholder="28.11.2026 09:00" aria-describedby="chg-error" aria-invalid={invalidAttr(invalid.asOf)}
            value={pending.asOf} onChange={field('asOf')}
          />
        </label>
        <label className="form-row">
          <span>Удалить строку</span>
          <input
            className="field c" type="text" data-testid="drop-input" disabled={busy} spellCheck={false}
            placeholder="A06_01.T05" aria-describedby="chg-error" aria-invalid={invalidAttr(invalid.drop)}
            value={pending.drop} onChange={field('drop')}
          />
        </label>
        {labels.length > 0
          ? <ul className="pending" data-testid="pending-changes" aria-live="polite">{labels.map((l) => <li key={l}>{cap(l)}</li>)}</ul>
          : <p data-testid="pending-changes" aria-live="polite">Изменений нет</p>}
        <p className="err" id="chg-error" role="alert" hidden={!errors.length}>{errors.join('. ')}</p>
        <div>
          <button type="submit" className="btn primary" data-testid="rerun-button" disabled={!canRerun}>
            <Icon name="rerun" />Пересчитать
          </button>
        </div>
      </div>
    </form>
  );
}

/* ---------- Что изменилось ---------- */

/** Статус прогона словом с цветом. */
function StatusWord({ status }: { status: RunStatus | null }) {
  if (!status) return <>{DASH}</>;
  const [text, tone] = labeled(STATUS_RU, status);
  return <span className={toneWord(tone)}>{text}</span>;
}

/** Причина переноса: «M02: недоступен (A05_01.available = no)» → «M02 выключен»; иначе — текст бэкенда по-русски. */
function moveReason(reason: string | null): string {
  if (!reason) return '';
  const off = /^(\S+): недоступен \(A05_01\.available = no\)$/.exec(reason);
  return off ? `${off[1]} выключен` : ruText(reason);
}

/** Риск без кода станка в начале (станок уже в соседнем столбце): «M02 1.3e-07 (low)» → «1,3 × 10⁻⁷ (низкий)». */
const riskRu = (text: string | null): string => ruText((text || '').replace(/^[A-Z]+\d+\s+/, '')) || DASH;

/** Риск «было → стало»: одинаковый уровень в скобках пишем один раз, у нового значения. */
function riskMove(before: string | null, after: string | null): string {
  const a = riskRu(before);
  const b = riskRu(after);
  const level = /\s*\([^()]+\)$/.exec(a)?.[0];
  return `${level && b.endsWith(level) ? a.slice(0, -level.length) : a}${ARROW}${b}`;
}

/** Поле карты без кода перехода: «P10A требование и контроль» → «требование и контроль». */
const cardField = (field: string): string => field.replace(/^P\w*\d\w*\s+/, '');

/** Изменение поля операции, кроме станка и времени партии. */
interface OtherField {
  key: string;
  seq: string;
  field: string;
  before: string;
  after: string;
}

function otherFields(changed: readonly DiffChangedOp[]): OtherField[] {
  const out: OtherField[] = [];
  for (const c of changed) {
    for (const [field, v] of Object.entries(c.changes || {}) as [string, BeforeAfter<unknown> | undefined][]) {
      if (field === 'machine_id' || field === 't_batch' || !v) continue;
      out.push({
        key: `${c.key}-${field}`, seq: c.seq, field: FIELD_RU[field] || field,
        before: fieldValue(field, v.before), after: fieldValue(field, v.after),
      });
    }
  }
  return out;
}

/** Заголовок и причина заблокированной позиции: имя от A3 обычно уже с причиной через двоеточие. */
function blockedParts(name: string | null | undefined, reasonCode: string | null | undefined): { title: string; reason: string } {
  const [head = '', ...rest] = textLines(name);
  const reason = rest.length ? rest.join('. ') : cap(reasonRu(reasonCode) ?? '');
  return { title: head, reason };
}

/** Часть diff с собственным заголовком и таблицей. */
function Block({ title, testId, children }: { title: string; testId?: string; children: ReactNode }) {
  return (
    <div className="chg-block" data-testid={testId}>
      <h4 className="chg-title">{title}</h4>
      {children}
    </div>
  );
}

/** Станок-ссылка или тире. */
const MachineRef = ({ id }: { id: string | null }) => (id ? <Ref to={{ t: 'machine', id }}>{id}</Ref> : <span className="dim">{DASH}</span>);

function QuestionRows({ list, sign }: { list: readonly DiffQuestion[]; sign: '+' | '−' }) {
  return (
    <>
      {list.map((q) => {
        const { severity, head, rest } = questionParts(q.text);
        const [word, tone] = severity ? labeled(SEVERITY_RU, severity, '') : ['', ''] as const;
        return (
          <tr key={`${sign}-${q.qid}`}>
            <td className={`fit ${sign === '+' ? 'warn' : 'ok'}`}>{sign === '+' ? 'новый' : 'снят'}</td>
            <td className={`fit ${toneWord(tone) ?? ''}`}>{word || DASH}</td>
            <td className="wrap">{head}{rest ? `. ${rest}` : ''}</td>
          </tr>
        );
      })}
    </>
  );
}

function DiffBody({ shown }: { shown: ShownDiff }) {
  const { diff, before, after, runId } = shown;
  const changed = diff.changed || [];
  const moved = changed.filter((c) => c.changes?.machine_id && c.changes.machine_id.before !== c.changes.machine_id.after);
  const other = otherFields(changed);
  const blocked = diff.blocked || [];
  const blockedSeq = new Set(blocked.map((o) => o.seq));
  // Заблокированная операция показана своей таблицей — в «добавлены» её не повторяем
  const added = (diff.added || []).filter((o) => !(o.status === 'blocked' && blockedSeq.has(o.seq)));
  const removed = diff.removed || [];
  const cards: DiffCard[] = (diff.process_cards || []).filter((c) => c.card_before && c.card_after);
  const cardRows = cards.flatMap((c) => [
    ...(c.card_before !== c.card_after
      ? [{ key: `${c.key}-no`, card: c.card_after as string, field: 'номер карты', before: c.card_before as string, after: c.card_after as string }]
      : []),
    ...(c.fields || []).map((f) => ({
      key: `${c.key}-${f.field}`, card: c.card_after as string, field: cardField(f.field),
      before: ruText(f.before) || DASH, after: ruText(f.after) || DASH,
    })),
  ]);
  const q = diff.questions || { added: [], removed: [] };
  const qAdded = q.added || [];
  const qRemoved = q.removed || [];
  const forecast = diff.forecast || [];
  const docs = diff.docs || { added: [], removed: [] };
  const docsAdded = docs.added || [];
  const docsRemoved = docs.removed || [];
  const tm = diff.total_minutes || { before: null, after: null };
  // Времени партии нет у стороны с заблокированной операцией — разницу не считаем
  const known = tm.before !== null && tm.after !== null;
  const dMin = known ? (tm.after as number) - (tm.before as number) : 0;
  const minSide = (v: number | null) => (v === null ? 'не определено' : num(v, 1));
  const delta = !known ? '' : Math.abs(dMin) < 0.05 ? 'без изменений' : `${dMin > 0 ? '+' : '−'}${num(Math.abs(dMin), 1)}`;
  const st = diff.status || { before: null, after: null };
  const changes = (diff.changes || []).map((c) => cap(changeRu(c)));
  const docRun = runId || (diff.after || '').split(/[\\/]/).filter(Boolean).pop() || '';
  const nothing = !moved.length && !blocked.length && !added.length && !removed.length && !other.length && !cardRows.length
    && !qAdded.length && !qRemoved.length && !forecast.length && !docsAdded.length && !docsRemoved.length && Math.abs(dMin) < 0.05;

  return (
    <div data-testid="diff-view">
      <dl className="props chg-summary">
        {before && after && [<dt key="t">Прогоны</dt>, <dd key="d">{before}{ARROW}{after}</dd>]}
        {changes.length > 0 && [<dt key="t">Условия</dt>, <dd key="d">{changes.join('; ')}</dd>]}
        {st.before !== st.after && [
          <dt key="t">Статус</dt>,
          <dd key="d"><StatusWord status={st.before} />{ARROW}<StatusWord status={st.after} /></dd>,
        ]}
        <dt>Время партии, мин</dt>
        <dd data-testid="diff-minutes">
          <span className="c">{minSide(tm.before)}{ARROW}{minSide(tm.after)}</span>
          {delta && <span className={`chg-delta${dMin > 0.05 ? ' warn' : dMin < -0.05 ? ' ok' : ''}`}>{delta}</span>}
        </dd>
      </dl>
      {nothing && <p className="empty">Маршрут и карты не изменились</p>}

      {blocked.length > 0 && (
        <Block title="Заблокированные операции" testId="diff-blocked">
          <table className="grid">
            <thead><tr><th className="fit">Оп.</th><th>Операция</th><th>Причина</th><th className="fit">Элементы</th></tr></thead>
            <tbody>
              {blocked.map((o) => {
                const { title, reason } = blockedParts(o.name, o.reason_code);
                return (
                  <tr key={`${o.seq}-${o.op_code ?? ''}`} className="blocked">
                    <td className="fit"><Ref to={{ t: 'op', id: o.seq }}>{o.seq}</Ref></td>
                    <td className="wrap">{title}</td>
                    <td className="wrap">{reason || DASH}</td>
                    <td className="fit"><Refs ids={o.features || []} to={(id) => ({ t: 'feature', id })} /></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </Block>
      )}

      {moved.length > 0 && (
        <Block title={`Операции сменили станок: ${num(moved.length, 0)}`} testId="diff-moved">
          <table className="grid">
            <thead>
              <tr>
                <th className="fit">Оп.</th><th>Операция</th><th className="fit">Было</th><th className="fit">Стало</th>
                <th className="wide">Причина</th><th>Риск</th>
              </tr>
            </thead>
            <tbody>
              {moved.map((c) => {
                const m = c.changes.machine_id as BeforeAfter<string | null>;
                const risk = c.risk && c.risk.before !== c.risk.after ? c.risk : null;
                const reason = moveReason(c.reason);
                return (
                  <tr key={c.key} title={reason || undefined}>
                    <td className="fit"><Ref to={{ t: 'op', id: c.seq }}>{c.seq}</Ref></td>
                    <td title={c.name}>{c.name}</td>
                    <td className="fit"><MachineRef id={m.before} /></td>
                    <td className="fit"><MachineRef id={m.after} /></td>
                    <td className="wide" title={reason}>{reason || DASH}</td>
                    <td className="c" title={risk ? `${riskRu(risk.before)}${ARROW}${riskRu(risk.after)}` : undefined}>
                      {risk ? riskMove(risk.before, risk.after) : DASH}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </Block>
      )}

      {(added.length > 0 || removed.length > 0 || other.length > 0) && (
        <Block title="Операции" testId="diff-ops">
          <table className="grid">
            <thead><tr><th className="fit">Оп.</th><th>Изменение</th><th>Было</th><th>Стало</th></tr></thead>
            <tbody>
              {added.map((o) => (
                <tr key={`a-${o.key}`}>
                  <td className="fit"><Ref to={{ t: 'op', id: o.seq }}>{o.seq}</Ref></td>
                  <td className="ok">добавлена</td><td className="dim">{DASH}</td><td className="c">{o.machine_id || DASH}</td>
                </tr>
              ))}
              {removed.map((o) => (
                <tr key={`r-${o.key}`}>
                  <td className="fit c">{o.seq}</td>
                  <td className="bad">удалена</td><td className="c">{o.machine_id || DASH}</td><td className="dim">{DASH}</td>
                </tr>
              ))}
              {other.map((f) => (
                <tr key={f.key}>
                  <td className="fit"><Ref to={{ t: 'op', id: f.seq }}>{f.seq}</Ref></td>
                  <td>{f.field}</td><td className="wrap">{f.before}</td><td className="wrap">{f.after}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Block>
      )}

      {cardRows.length > 0 && (
        <Block title={`Карты изменились: ${num(new Set(cardRows.map((r) => r.card)).size, 0)}`} testId="diff-cards">
          <table className="grid">
            <thead><tr><th className="fit">Карта</th><th className="fit">Поле</th><th>Было</th><th>Стало</th></tr></thead>
            <tbody>
              {cardRows.map((r) => (
                <tr key={r.key}>
                  <td className="fit c">{r.card}</td><td className="fit">{r.field}</td>
                  <td className="wrap">{r.before}</td><td className="wrap">{r.after}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Block>
      )}

      {(qAdded.length > 0 || qRemoved.length > 0) && (
        <Block title="Вопросы технологу" testId="diff-questions">
          <table className="grid">
            <thead><tr><th className="fit">Изменение</th><th className="fit">Важность</th><th>Вопрос</th></tr></thead>
            <tbody>
              <QuestionRows list={qAdded} sign="+" />
              <QuestionRows list={qRemoved} sign="−" />
            </tbody>
          </table>
        </Block>
      )}

      {forecast.length > 0 && (
        <Block title="Прогноз отказов" testId="diff-forecast">
          <table className="grid">
            <thead><tr><th className="fit">Станок</th><th>Было</th><th>Стало</th></tr></thead>
            <tbody>
              {forecast.map((f) => (
                <tr key={f.machine_id}>
                  <td className="fit"><MachineRef id={f.machine_id} /></td>
                  <td className="c">{ruText(f.before) || DASH}</td><td className="c">{ruText(f.after) || DASH}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Block>
      )}

      {(docsAdded.length > 0 || docsRemoved.length > 0) && (
        <Block title="Документы" testId="diff-docs">
          <table className="grid">
            <thead><tr><th className="fit">Изменение</th><th>Документ</th></tr></thead>
            <tbody>
              {docsAdded.map((name) => (
                <tr key={`a-${name}`}>
                  <td className="fit ok">добавлен</td>
                  <td title={name}>
                    {docRun
                      ? <a href={`/runs/${encodeURIComponent(docRun)}/out/${encodeURIComponent(name)}`}>{docFileLabel(name)}</a>
                      : docFileLabel(name)}
                  </td>
                </tr>
              ))}
              {docsRemoved.map((name) => (
                <tr key={`r-${name}`}><td className="fit bad">удалён</td><td title={name}>{docFileLabel(name)}</td></tr>
              ))}
            </tbody>
          </table>
        </Block>
      )}
    </div>
  );
}

/* ---------- Документ с изменением условий ---------- */

/** Итог разбора документа, по которому пересчитан открытый прогон. */
function IntakeResult({ intake, runId }: { intake: IntakeSummary; runId: string }) {
  return (
    <>
      <Block title={`Применено по документу «${intake.document}» (${intake.reader})`} testId="intake-accepted">
        {intake.accepted.length > 0 ? (
          <table className="grid">
            <thead><tr><th>Что изменено</th><th>Было</th><th>Стало</th><th>Цитата документа</th><th className="wide">Кто предложил</th></tr></thead>
            <tbody>
              {intake.accepted.map((item) => (
                <tr key={item.what}>
                  <td>{item.what}</td><td title={item.old}>{item.old || DASH}</td><td>{item.new || DASH}</td>
                  <td>{item.quote}</td><td className="wide">{item.source}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : <p className="empty">Нет</p>}
      </Block>
      {intake.rejected.length > 0 && (
        <Block title="Отклонено предохранителем" testId="intake-rejected">
          <table className="grid">
            <thead><tr><th>Предложение</th><th>Причина</th><th>Цитата документа</th><th className="wide">Кто предложил</th></tr></thead>
            <tbody>
              {intake.rejected.map((item) => (
                <tr key={`${item.what}|${item.quote}`}>
                  <td>{item.what}</td><td className="bad">{item.reason}</td><td>{item.quote}</td><td className="wide">{item.source}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Block>
      )}
      {intake.unparsed.length > 0 && (
        <Block title="Упомянуто в документе, но не применено: решает технолог" testId="intake-unparsed">
          <ul className="pending">{intake.unparsed.map((line) => <li key={line}>{line}</li>)}</ul>
        </Block>
      )}
      <p className="chg-doc-link">
        <a href={`/runs/${encodeURIComponent(runId)}/${intake.notice.split('/').map(encodeURIComponent).join('/')}`}>
          Извещение об изменении (.docx)
        </a>
      </p>
    </>
  );
}

function DocumentIntake({ run, busy, onIntake }: { run: RunSummary; busy: boolean; onIntake: (body: IntakeRequest) => void }) {
  const [text, setText] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const [error, setError] = useState('');
  const ready = !busy && (file !== null || text.trim().length > 0);

  const onSubmit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!ready) return;
    setError('');
    try {
      if (file) {
        const upload = await toUpload(file);
        onIntake({ base: run.id, name: upload.name, content: upload.content });
      } else {
        onIntake({ base: run.id, text });
      }
    } catch {
      setError('Файл не удалось прочитать');
    }
  };

  return (
    <div className="chg-doc">
      <form className="form" autoComplete="off" onSubmit={(e) => { void onSubmit(e); }}>
        <textarea
          className="field chg-doc-text" data-testid="intake-text" rows={5} spellCheck={false} disabled={busy || file !== null}
          aria-label="Текст документа с изменением условий"
          placeholder="Станок M02 выведен в ремонт. Партия увеличена до 50 шт. Инструмент T05 списан."
          value={text} onChange={(e) => setText(e.target.value)}
        />
        <div className="chg-doc-row">
          <span className="chg-doc-file">
            {/* Своя кнопка вместо системной: подпись системного поля выбора файла не переводится */}
            <label className="btn" aria-disabled={busy}>
              <input
                type="file" hidden data-testid="intake-file" accept=".txt,.md,.docx,.pdf" disabled={busy}
                onChange={(e) => { setFile(e.target.files?.[0] ?? null); e.target.value = ''; }}
              />
              {file ? file.name : 'Выбрать файл'}
            </label>
            {file && <button type="button" className="btn" disabled={busy} onClick={() => setFile(null)}>Убрать файл</button>}
          </span>
          <button type="submit" className="btn primary" data-testid="intake-button" disabled={!ready}>
            <Icon name="rerun" />Прочитать и пересчитать
          </button>
        </div>
        <p className="err" role="alert" hidden={!error}>{error}</p>
      </form>
      {run.intake ? <IntakeResult intake={run.intake} runId={run.id} /> : null}
    </div>
  );
}

/* ---------- История прогонов ---------- */

/** Время базового прогона для подписи перезапуска: только часы, если день тот же. */
function baseTime(run: RunListItem, runs: readonly RunListItem[]): string | null {
  if (!run.base) return null;
  const base = runs.find((r) => r.id === run.base);
  if (!base) return null;
  const [baseDay, baseClock] = runTime(base).split(' ');
  const [day] = runTime(run).split(' ');
  return baseClock && baseDay === day ? baseClock : runTime(base);
}

function History({ runs, current, busy, onOpenRun, onCompare }: {
  runs: RunListItem[]; current: RunListItem | null; busy: boolean; onOpenRun: (id: string) => void;
  onCompare: (before: string, after: string) => void;
}) {
  if (!runs.length) return <p className="empty">Прогонов ещё нет</p>;
  return (
    <table className="grid chg-history" data-testid="history">
      <thead>
        <tr>
          <th className="fit">Время</th><th className="fit wide">Деталь</th><th className="fit wide">Статус</th><th>Изменения</th>
          <th className="fit n wide">Длит., с</th><th className="fit" aria-label="Сравнение" />
        </tr>
      </thead>
      <tbody>
        {runs.map((r) => {
          const isCurrent = current?.id === r.id;
          const changes = (r.changes || []).map((c) => cap(changeRu(c)));
          const from = baseTime(r, runs);
          const what = changes.length ? changes.join('; ') : r.base ? 'Перезапуск' : 'Базовый прогон';
          const [statusText, tone] = r.status ? labeled(STATUS_RU, r.status) : [DASH, ''] as const;
          // Прогоны разных деталей не сравниваем: diff по операциям у них бессмыслен
          const sameKind = Boolean(current) && (current?.part ?? '') === (r.part ?? '');
          // Имена папок прогонов начинаются со времени: сортировка строк даёт «раньше → позже»
          const pair = current ? [current.id, r.id].sort() : null;
          return (
            <tr
              key={r.id} className="pick"
              aria-selected={isCurrent} data-testid={`history-${r.id}`} title={[r.id, r.part, statusText].filter(Boolean).join(' · ')}
              onClick={() => { if (!busy && !isCurrent) onOpenRun(r.id); }}
            >
              <td className="fit c">
                {/* В узком доке столбца «Статус» нет: состояние прогона — точкой у времени */}
                <span className={`dot narrow ${toneWord(tone) ?? 'off'}`} />{runTime(r)}
              </td>
              <td className="fit c wide">{r.part || DASH}</td>
              <td className={`fit wide ${toneWord(tone) ?? ''}`}>{statusText}</td>
              <td title={(r.changes || []).join('\n') || undefined}>
                {what}{from && <span className="chg-from"> из {from}</span>}
              </td>
              <td className="fit n wide">{r.duration_s != null ? seconds(r.duration_s) : DASH}</td>
              <td className="fit">
                {isCurrent ? <span>открыт</span> : (
                  <button
                    type="button" className="link" data-testid={`compare-${r.id}`} disabled={busy || !sameKind}
                    title={!current ? 'Сначала откройте прогон' : sameKind ? 'Сравнить с открытым прогоном' : 'Прогоны разных деталей'}
                    onClick={(e) => { e.stopPropagation(); if (pair && !busy && sameKind) onCompare(pair[0], pair[1]); }}
                  >
                    Сравнить
                  </button>
                )}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

export function ChangesTab({
  run, runs, pending, onPendingChange, busy, onRerun, onIntake, shown, onOpenRun, onCompare,
}: ChangesTabProps) {
  const current = run ? runs.find((r) => r.id === run.id) ?? { id: run.id, part: run.part } as RunListItem : null;
  // На экране один раздел. Появилось сравнение (пересчёт закончился, выбраны два прогона) — открывается «Что изменилось»
  const [part, setPartId] = usePart<'cond' | 'doc' | 'diff' | 'history'>('changes', shown ? 'diff' : run ? 'cond' : 'history');
  useEffect(() => { if (shown) setPartId('diff'); }, [shown, setPartId]);
  return (
    <div className="chg-tab parts" data-testid="changes-tab">
      <PartSwitch
        label="Раздел изменений" value={part} onChange={setPartId}
        items={[
          { id: 'cond', label: 'Условия пересчёта' },
          { id: 'doc', label: 'Документ' },
          { id: 'diff', label: 'Что изменилось' },
          { id: 'history', label: 'История прогонов', note: runs.length || null },
        ]}
      />
      <div className="cols chg-cols one">
        <section data-testid="conditions" data-on={part === 'cond'}>
          <div className="sub-head name">Условия пересчёта</div>
          <div className="sub-body">
            {run
              ? <Conditions run={run} pending={pending} onPendingChange={onPendingChange} busy={busy} onRerun={onRerun} />
              : <p className="empty">Сначала рассчитайте деталь</p>}
          </div>
        </section>
        <section data-testid="intake" data-on={part === 'doc'}>
          <div className="sub-head name">Документ с изменением условий</div>
          <div className="sub-body">
            {run && onIntake
              ? <DocumentIntake run={run} busy={busy} onIntake={onIntake} />
              : <p className="empty">Сначала рассчитайте деталь</p>}
          </div>
        </section>
        <section data-on={part === 'diff'}>
          <div className={shown?.title ? 'sub-head' : 'sub-head name'}>{shown?.title ?? 'Что изменилось'}</div>
          <div className="sub-body">
            {shown
              ? <DiffBody shown={shown} />
              : <p className="empty">Измените условие в разделе «Условия пересчёта» и нажмите «Пересчитать»</p>}
          </div>
        </section>
        <section data-on={part === 'history'}>
          <div className="sub-head name">История прогонов</div>
          <div className="sub-body">
            <History runs={runs} current={current} busy={busy} onOpenRun={onOpenRun} onCompare={onCompare} />
          </div>
        </section>
      </div>
    </div>
  );
}
