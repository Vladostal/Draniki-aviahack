// Вопросы технологу: крупно — суть вопроса (первая фраза) и что уточнить; подробности и принятое по умолчанию —
// под «Подробнее». Справки (severity info) — не вопросы: свёрнуты в один блок «Принятые допущения».
// Источник: clay: index.html 123–128; app.js renderQuestions (793–808).

import type { Question } from '../types';
import { SEVERITY_RU, agentName, labeled, plural, questionParts, ruText } from '../format';
import { toneClass } from './ui';
import './Questions.css';

export interface QuestionsProps {
  questions: Question[];
}

/**
 * Суть и подробности вопроса (format.questionParts); номер операции в начале снят, если он уже в строке-метке
 * («060 Элемент H04…» → «Элемент H04…»).
 */
function parts(q: Question): { head: string; rest: string } {
  const { head, rest } = questionParts(q.text);
  const lead = /^(\S+)\s+/.exec(head);
  const ops = q.affected_ops || [];
  return { head: lead && ops.includes(lead[1]) ? head.slice(lead[0].length) : head, rest };
}

/** Справка, а не вопрос: ответа технолога не требует. */
const isInfo = (q: Question): boolean => q.severity === 'info';

/** Строка-метка: «Блокирует, Маршрут, операция 060». */
function metaLine(q: Question): { severity: string; tone: string; rest: string } {
  const [severity, tone] = labeled(SEVERITY_RU, q.severity || 'вопрос', '');
  const ops = q.affected_ops || [];
  const bits = [agentName(q.origin_agent)];
  if (ops.length) bits.push(`${plural(ops.length, ['операция', 'операции', 'операций'])} ${ops.join(', ')}`);
  return {
    severity: severity.charAt(0).toUpperCase() + severity.slice(1),
    tone: toneClass(tone),
    rest: bits.filter(Boolean).map((p) => `, ${p}`).join(''),
  };
}

/** Карточка вопроса: метка, суть крупно, что уточнить, подробности под «Подробнее». */
function QuestionItem({ q }: { q: Question }) {
  const meta = metaLine(q);
  const { head, rest } = parts(q);
  return (
    <li className="q" data-testid={`question-${q.qid}`}>
      <p className="q-meta"><span className={meta.tone}>{meta.severity}</span>{meta.rest}</p>
      <p className="q-text">{head}</p>
      {q.what_to_clarify && <p className="q-ask">{ruText(q.what_to_clarify)}</p>}
      {(rest || q.default_assumed) && (
        <details>
          <summary>Подробнее</summary>
          {rest && <p>{rest}</p>}
          {q.default_assumed && <p><b>По умолчанию:</b> {ruText(q.default_assumed)}</p>}
        </details>
      )}
    </li>
  );
}

export function Questions({ questions }: QuestionsProps) {
  const qs = questions || [];
  const asks = qs.filter((q) => !isInfo(q));
  const infos = qs.filter(isInfo);
  return (
    <div>
      <div className="block-head">
        <h2>
          {asks.length
            ? <><span id="q-count">{asks.length}</span> <span>{`${plural(asks.length, ['вопрос', 'вопроса', 'вопросов'])} технологу`}</span></>
            : 'Вопросов технологу нет'}
        </h2>
      </div>
      <ol className="questions" id="questions" data-testid="questions-list">
        {asks.map((q) => <QuestionItem key={q.qid} q={q} />)}
      </ol>
      {infos.length > 0 && (
        <details className="q-infos" data-testid="questions-info">
          <summary>Принятые допущения ({infos.length})</summary>
          <ul>
            {infos.map((q) => (
              <li key={q.qid} data-testid={`question-${q.qid}`}>
                <p className="q-info-head">{questionParts(q.text).head}</p>
                {q.default_assumed && <p>{ruText(q.default_assumed)}</p>}
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
