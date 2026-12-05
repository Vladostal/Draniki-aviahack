// Выбранная операция: код, название, строка «M01, 91,6 мин на партию» (статус — словом, если не «назначена»)
// и кандидаты с вердиктами и риском. У заблокированной позиции — что уточнить (из вопросов технологу).
// Источник: clay: index.html 80; app.js renderOpDetail (533–564), notAllowed (567); сортировка — format.sortCandidates.

import type { Candidate, Question, RouteOp } from '../types';
import {
  OP_STATUS_RU, VERDICT_RU, labeled, levelRu, notAllowed, num, opLabel, reasonRu, risk, ruText, sortCandidates,
} from '../format';
import { toneClass } from './ui';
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
function rejectText(c: Candidate): string {
  const word = c.reason_code ? CANDIDATE_REASON_RU[c.reason_code] ?? reasonRu(c.reason_code) : null;
  if (word) return word;
  return ruText(c.detail).replace(/\s*\([A-Z][A-Z0-9_]+\)/g, '');
}

/** Вопрос технологу, который касается операции (по номеру позиции или коду). */
function questionFor(op: RouteOp, questions: readonly Question[]): Question | undefined {
  return questions.find((q) => (q.affected_ops || []).some((a) => a === op.seq || (op.op_code != null && a === op.op_code)));
}

/** Почему этот станок: пояснение A3; у заблокированной — что уточнить; единственный допустимый — словами. */
function whyText(op: RouteOp, shown: readonly Candidate[], questions: readonly Question[]): string {
  if (op.status === 'blocked') {
    const q = questionFor(op, questions);
    const ask = ruText(q?.what_to_clarify || q?.text);
    if (ask) return ask;
  }
  // «Замены нет: M01 …» у A3 значит «других допустимых станков нет» — оператору это читается как «M01 не замена»
  const why = ruText(op.risk_effect).replace(/^Замены нет:\s*/, 'Единственный допустимый станок: ');
  if (why) return why;
  if (op.status !== 'blocked' && shown.length === 1 && shown[0].verdict === 'chosen') {
    return `Единственный станок, допущенный A05 для ${opLabel(op)}`;
  }
  return '';
}

/** Карточка станка-кандидата: вердикт и риск с уровнем; у исключённого — только причина одним словом. */
function CandidateCard({ c }: { c: Candidate }) {
  const sub = c.verdict === 'rejected' ? rejectText(c) : c.risk != null ? `риск ${risk(c.risk)}, ${levelRu(c.level)}` : '';
  return (
    <div className={`cand ${c.verdict}`}>
      <div className="cand-id"><span>{c.machine}</span><span className="cand-v">{VERDICT_RU[c.verdict] || c.verdict}</span></div>
      {sub && <p className="cand-d">{sub}</p>}
    </div>
  );
}

export function OpDetail({ op, questions = [] }: OpDetailProps) {
  if (!op) return <div className="op-detail" id="op-detail" data-testid="op-detail" />;
  const [statusText, statusTone] = labeled(OP_STATUS_RU, op.status);
  const cands = sortCandidates(op.candidates || []);
  const shown = cands.filter((c) => !notAllowed(c));
  // Станки, которых справочник A05 вообще не допускает к операции, — одной строкой под карточками
  const skipped = cands.filter(notAllowed);
  // Причина словами; если A3 уже вписал её в название позиции — не повторяем
  const reasonWord = reasonRu(op.reason_code) ?? undefined;
  const reason = reasonWord && !op.name.includes(reasonWord) ? reasonWord : undefined;
  const why = whyText(op, shown, questions);
  return (
    <div className="op-detail" id="op-detail" data-testid="op-detail">
      <div>
        <p className="od-code">{opLabel(op)}</p>
        <p className="od-name">{op.name || (op.status === 'blocked' ? 'Операция не назначена' : '')}</p>
        <p className="od-meta">
          <b>{op.machine_id || 'Нет станка'}</b>
          {op.t_batch != null && `, ${num(op.t_batch, 1)} мин на партию`}
          {/* «назначена» видно по узлу маршрута; словом — только условная и заблокированная */}
          {op.status !== 'planned' && <>, <span className={toneClass(statusTone)}>{statusText}</span></>}
          {reason && `: ${reason}`}
        </p>
      </div>
      <div>
        {why && <p className="od-why" data-testid="risk-effect">{why}</p>}
        {shown.length > 0 && (
          <div className="cands" data-testid="candidates">
            {shown.map((c, i) => <CandidateCard key={`${c.machine}-${i}`} c={c} />)}
          </div>
        )}
        {skipped.length > 0 && (
          <p className="cands-skip">{`Не предусмотрены для ${opLabel(op)} в A05: ${skipped.map((c) => c.machine).join(', ')}`}</p>
        )}
      </div>
    </div>
  );
}
