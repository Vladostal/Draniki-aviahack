// Выбранная операция коротко — рядом с 3D-моделью на «Маршруте».
// Раскладка постоянная у любой операции: код, название в одну строку, станок и минуты, пояснение
// в две строки (место оставлено, даже если пояснения нет), станки одной строкой. Поэтому при смене
// операции (щелчок по схеме или анимация всего маршрута) ничего не прыгает. Подробная карточка
// (OpDetail) остаётся для случая без модели.

import type { Candidate, Question, RouteOp } from '../../types';
import { OP_STATUS_RU, VERDICT_RU, cap, labeled, notAllowed, num, opLabel, reasonRu, sortCandidates, textLines } from '../../format';
import { rejectText, whyLines } from '../OpDetail';
import { toneClass } from '../ui';
import './OpBrief.css';

export interface OpBriefProps {
  op: RouteOp | null;
  questions?: readonly Question[];
}

/** Строка пояснения повторяет станки ниже: уровни и оценки риска видны по выбранному станку. */
const repeatsCards = (line: string) => /^Уровни равны/i.test(line) || /\sпротив\s/.test(line);

/** Одна строка «почему»: первое пояснение A3, которое не повторяет станки; у заблокированной — что уточнить. */
export function briefReason(op: RouteOp, shown: readonly Candidate[], questions: readonly Question[]): string {
  const lines = whyLines(op, shown, questions);
  const useful = lines.filter((line) => !repeatsCards(line));
  return useful[0] ?? lines[0] ?? (op.status === 'blocked' ? cap(reasonRu(op.reason_code) ?? 'Станок не назначен') : '');
}

export function OpBrief({ op, questions = [] }: OpBriefProps) {
  if (!op) return <div className="op-brief" data-testid="op-brief" />;
  const [statusText, statusTone] = labeled(OP_STATUS_RU, op.status);
  const shown = sortCandidates(op.candidates || []).filter((c) => !notAllowed(c));
  const [name = ''] = textLines(op.name);
  const reason = briefReason(op, shown, questions);
  return (
    <div className="op-brief" data-testid="op-brief">
      <p className="ob-code">{opLabel(op)}</p>
      <p className="ob-name" title={op.name}>{name || 'Операция не назначена'}</p>
      <p className="ob-meta">
        <b>{op.machine_id || 'Нет станка'}</b>
        {op.t_batch != null && <span>{num(op.t_batch, 1)} мин на партию</span>}
        {op.status !== 'planned' && <span className={toneClass(statusTone)}>{cap(statusText)}</span>}
      </p>
      <p className={`ob-why${op.status === 'blocked' ? ' tx-bad' : ''}`} data-testid="op-brief-why" title={reason}>{reason}</p>
      <div className="ob-cands" data-testid="op-brief-cands">
        {shown.map((c, i) => (
          <span className={`ob-cand ${c.verdict}`} key={`${c.machine}-${i}`}>
            <b>{c.machine}</b>
            {c.verdict === 'rejected' ? rejectText(c) : VERDICT_RU[c.verdict] || c.verdict}
          </span>
        ))}
      </div>
    </div>
  );
}
