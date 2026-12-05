// Выбранная операция: код, название, строка фактов «M01», «91,6 мин на партию» (статус — словом, если не «назначена»)
// и кандидаты с вердиктами и риском. У заблокированной позиции — что уточнить (из вопросов технологу).
// Пояснения бэкенда — отдельными короткими строками (format.textLines), без склейки через «;» и «:».
// Источник: clay: index.html 80; app.js renderOpDetail (533–564), notAllowed (567); сортировка — format.sortCandidates.

import type { Candidate, Question, RouteOp } from '../types';
import {
  OP_STATUS_RU, VERDICT_RU, cap, labeled, levelRu, notAllowed, num, opLabel, reasonRu, risk, ruText, sortCandidates, textLines,
} from '../format';
import { Facts, toneClass } from './ui';
import './OpDetail.css';

export interface OpDetailProps {
  /** Выбранная операция или null — пустой блок. */
  op: RouteOp | null;
  /** Вопросы технологу прогона: у заблокированной позиции показывается, что уточнить. */
  questions?: readonly Question[];
}

/** У исключённого станка причина короче общего словаря (format.reasonRu): станок уже назван в карточке. */
const CANDIDATE_REASON_RU: Record<string, string> = {
  NOT_AVAILABLE: 'выключен',
  ACTIVE_FAILURE: 'в отказе',
  NOT_IN_A05_01: 'нет в A05_01',
};

/** Причина исключения станка: короткое слово по коду, иначе пояснение A3 без кодов в скобках. */
export function rejectText(c: Candidate): string {
  const word = c.reason_code ? CANDIDATE_REASON_RU[c.reason_code] ?? reasonRu(c.reason_code) : null;
  if (word) return word;
  return ruText(c.detail).replace(/\s*\([A-Z][A-Z0-9_]+\)/g, '');
}

/** Вопрос технологу, который касается операции (по номеру позиции или коду). */
function questionFor(op: RouteOp, questions: readonly Question[]): Question | undefined {
  return questions.find((q) => (q.affected_ops || []).some((a) => a === op.seq || (op.op_code != null && a === op.op_code)));
}

/**
 * Почему этот станок — короткими строками: пояснение A3; у заблокированной — что уточнить; единственный допустимый — словами.
 * «Замены нет: M01 (…)» у A3 значит «других допустимых станков нет» — пишем «Единственный допустимый станок M01».
 * Часть «исключены: M02 — недоступен…» не повторяем: исключённые станки с причиной видны карточками ниже.
 */
export function whyLines(op: RouteOp, shown: readonly Candidate[], questions: readonly Question[]): string[] {
  if (op.status === 'blocked') {
    const q = questionFor(op, questions);
    const ask = textLines(q?.what_to_clarify || q?.text);
    if (ask.length) return ask;
  }
  const effect = ruText(op.risk_effect)
    .replace(/^Замены нет:\s*(\S+)\s*\([^)]*\)/, 'Единственный допустимый станок $1')
    .replace(/;\s*исключены:.*$/, '');
  const why = textLines(effect);
  if (why.length) return why;
  if (op.status !== 'blocked' && shown.length === 1 && shown[0].verdict === 'chosen') {
    return [`A05 допускает для ${opLabel(op)} только этот станок`];
  }
  return [];
}

/** Карточка станка-кандидата: вердикт и риск с уровнем отдельными строками; у исключённого — только причина. */
function CandidateCard({ c }: { c: Candidate }) {
  const lines = c.verdict === 'rejected'
    ? [rejectText(c)]
    : c.risk != null ? [`${cap(levelRu(c.level))} риск`, risk(c.risk)] : [];
  return (
    <div className={`cand ${c.verdict}`}>
      <div className="cand-id"><span>{c.machine}</span><span className="cand-v">{VERDICT_RU[c.verdict] || c.verdict}</span></div>
      {lines.filter(Boolean).map((line, i) => <p className="cand-d" key={i}>{line}</p>)}
    </div>
  );
}

export function OpDetail({ op, questions = [] }: OpDetailProps) {
  if (!op) return <div className="op-detail" id="op-detail" data-testid="op-detail" />;
  const [statusText, statusTone] = labeled(OP_STATUS_RU, op.status);
  const cands = sortCandidates(op.candidates || []);
  const shown = cands.filter((c) => !notAllowed(c));
  // Станки, которых справочник A05 вообще не допускает к операции, — строкой фактов под карточками
  const skipped = cands.filter(notAllowed);
  // Название позиции от A3 бывает с причиной через «: » («Элемент H04 (…): нет строки справочника») —
  // название отдельно, причина — элементом строки под ним; иначе причина словами по коду
  const [name = '', ...nameReason] = textLines(op.name);
  const reasonWord = reasonRu(op.reason_code) ?? undefined;
  const reasons = nameReason.length ? nameReason : reasonWord && !op.name.includes(reasonWord) ? [cap(reasonWord)] : [];
  const why = whyLines(op, shown, questions);
  return (
    <div className="op-detail" id="op-detail" data-testid="op-detail">
      <div>
        <p className="od-code">{opLabel(op)}</p>
        <p className="od-name">{name || (op.status === 'blocked' ? 'Операция не назначена' : '')}</p>
        {/* «назначена» видно по узлу маршрута; словом — только условная и заблокированная */}
        <Facts
          className="od-meta"
          items={[
            <b key="m">{op.machine_id || 'Нет станка'}</b>,
            op.t_batch != null && `${num(op.t_batch, 1)} мин на партию`,
            op.status !== 'planned' && <span className={toneClass(statusTone)}>{cap(statusText)}</span>,
            ...reasons,
          ]}
        />
      </div>
      <div>
        {why.length > 0 && (
          <div data-testid="risk-effect">
            {why.map((line, i) => <p className="od-why" key={i}>{line}</p>)}
          </div>
        )}
        {shown.length > 0 && (
          <div className="cands" data-testid="candidates">
            {shown.map((c, i) => <CandidateCard key={`${c.machine}-${i}`} c={c} />)}
          </div>
        )}
        {skipped.length > 0 && (
          <Facts className="cands-skip" items={['Не допущены справочником A05', ...skipped.map((c) => c.machine)]} />
        )}
      </div>
    </div>
  );
}
