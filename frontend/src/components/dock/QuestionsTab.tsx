// Вкладка дока «Вопросы»: вопросы технологу таблицей — важность словом с цветом, операции — ссылки на маршрут.
// Сами документы прогона здесь не перечислены: они в дереве навигатора («Документы») и открываются вкладками в центре окна.
// data-testid: questions-tab, questions, question-<qid>.

import { DASH, SEVERITY_RU, agentName, cap, labeled, questionParts } from '../../format';
import type { Question, RunSummary } from '../../types';
import { Ref } from '../kit';
import { toneWord } from './text';
import './QuestionsTab.css';

/** Свойства вкладки «Вопросы». */
export interface QuestionsTabProps {
  run: RunSummary;
}

/** Номер операции вопроса: affected_ops хранит номер («060») или код («OP50») — ссылка идёт по номеру. */
function opSeq(code: string, run: RunSummary): string | null {
  const ops = run.route?.ops || [];
  return ops.find((o) => o.seq === code)?.seq ?? ops.find((o) => o.op_code === code)?.seq ?? null;
}

/** Суть и подробности вопроса; номер операции в начале снят, если он уже в столбце «Операции». */
function questionText(q: Question): string {
  const { head, rest } = questionParts(q.text);
  const lead = /^(\S+)\s+/.exec(head);
  const ops = q.affected_ops || [];
  const own = lead && ops.includes(lead[1]) ? cap(head.slice(lead[0].length)) : head;
  return rest ? `${own}. ${rest}` : own;
}

/** Таблица вопросов технологу. */
function QuestionsTable({ run }: { run: RunSummary }) {
  const questions = run.questions || [];
  if (!questions.length) return <p className="empty">Вопросов к технологу нет</p>;
  return (
    <table className="grid docs-questions" data-testid="questions">
      <thead>
        <tr>
          <th className="fit">Важность</th><th>Вопрос</th><th className="fit">Операции</th>
          <th>Что уточнить</th><th>Принято по умолчанию</th>
        </tr>
      </thead>
      <tbody>
        {questions.map((q) => {
          const [word, tone] = labeled(SEVERITY_RU, q.severity || 'вопрос', '');
          const ops = q.affected_ops || [];
          return (
            <tr key={q.qid} data-testid={`question-${q.qid}`} title={[q.qid, agentName(q.origin_agent)].filter(Boolean).join(' · ')}>
              <td className={`fit ${toneWord(tone) ?? ''}`}>{word}</td>
              <td className="wrap">{questionText(q)}</td>
              <td className="fit">
                {ops.length ? (
                  <span className="chips">
                    {ops.map((code) => {
                      const seq = opSeq(code, run);
                      return seq
                        ? <Ref key={code} to={{ t: 'op', id: seq }}>{seq}</Ref>
                        : <span key={code} className="c">{code}</span>;
                    })}
                  </span>
                ) : <span className="dim">{DASH}</span>}
              </td>
              <td className="wrap">{q.what_to_clarify || DASH}</td>
              <td className="wrap">{q.default_assumed || DASH}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

/** Вкладка «Вопросы»: вопросы технологу открытого прогона. */
export function QuestionsTab({ run }: QuestionsTabProps) {
  return (
    <div className="cols" style={{ gridTemplateColumns: 'minmax(0, 1fr)' }} data-testid="questions-tab">
      <section>
        <div className="sub-body">
          <QuestionsTable run={run} />
        </div>
      </section>
    </div>
  );
}
