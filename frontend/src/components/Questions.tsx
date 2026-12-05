// Вопросы технологу: крупно — суть вопроса (первая фраза) и что уточнить; подробности и принятое по умолчанию —
// под «Подробнее». Справки (severity info) — не вопросы: свёрнуты в один блок «2 принятых допущения».
// Текст бэкенда режется на короткие строки (format.textLines) по «; » и «: », метка — отдельными элементами.
// Источник: clay: index.html 123–128; app.js renderQuestions (793–808).

import type { ReactNode } from 'react';
import type { Question } from '../types';
import { SEVERITY_RU, agentName, cap, labeled, plural, questionParts } from '../format';
import { Facts, Lines, toneClass } from './ui';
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

/** Метка вопроса отдельными элементами: «Блокирует», «Маршрут», «Операция 060». */
function metaItems(q: Question): ReactNode[] {
  const [severity, tone] = labeled(SEVERITY_RU, q.severity || 'вопрос', '');
  const ops = q.affected_ops || [];
  return [
    <span className={toneClass(tone) || undefined}>{cap(severity)}</span>,
    agentName(q.origin_agent),
    ops.length > 0 && `${cap(plural(ops.length, ['операция', 'операции', 'операции']))} ${ops.join(' ')}`,
  ];
}

/** Карточка вопроса: метка, суть крупно («Элемент H04» и «Нет строки справочника» — строками), что уточнить, подробности. */
function QuestionItem({ q }: { q: Question }) {
  const { head, rest } = parts(q);
  return (
    <li className="q" data-testid={`question-${q.qid}`}>
      <Facts className="q-meta" items={metaItems(q)} />
      <Lines className="q-text" text={head} />
      <Lines className="q-ask" text={q.what_to_clarify} />
      {(rest || q.default_assumed) && (
        <details>
          <summary>Подробнее</summary>
          <Lines text={rest} />
          {q.default_assumed && (
            <>
              <p><b>По умолчанию</b></p>
              <Lines text={q.default_assumed} />
            </>
          )}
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
          <summary>{`${infos.length} ${plural(infos.length, ['принятое допущение', 'принятых допущения', 'принятых допущений'])}`}</summary>
          <ul>
            {infos.map((q) => (
              <li key={q.qid} data-testid={`question-${q.qid}`}>
                <Lines className="q-info-head" text={questionParts(q.text).head} />
                <Lines text={q.default_assumed} />
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
