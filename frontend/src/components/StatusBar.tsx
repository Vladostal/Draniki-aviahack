// Строка состояния: что сейчас происходит и главное об открытом прогоне, словами.
// Слева состояние расчёта и агенты, дальше деталь, момент прогноза, проверки и вопросы; справа пометка данных и прогон.
// Щелчок по пункту открывает подробности в этом же окне: «Журнал», «Вопросы», свойства детали.

import { agentName, moment, runTime, STATUS_RU, type StageState } from '../format';
import { Icon } from '../icons';
import type { JobEvent } from '../types';
import { useWorkspace } from './ctx';
import { AGENT_ORDER, agentLive } from './dock/LogTab';

/** Свойства строки состояния: стадия расчёта, живые события, ошибка и очередь заказа. */
export interface StatusBarProps {
  stage: StageState;
  /** Живые события идущего расчёта: по ним видно, какой агент считает. */
  events: JobEvent[];
  failure: string | null;
  /** Заказ цеха, который считается или остановлен: сколько деталей посчитано; щелчок открывает панель «Детали». */
  queue?: { name: string; finished: number; total: number; running: boolean } | null;
  onQueue?: () => void;
}

/** Строка состояния окна. */
export function StatusBar({ stage, events, failure, queue, onQueue }: StatusBarProps) {
  const { run, eng, select, openTab } = useWorkspace();
  const order = eng?.order ?? null;
  const failed = run?.invariants.filter((c) => c.ok === false).length ?? 0;
  const checks = run?.invariants.length ?? 0;
  const batch = order?.batch_size ?? run?.route?.batch_size ?? null;

  // Агенты: во время расчёта — по событиям (кто считает, сколько готово), после — по прогону
  const live = stage === 'running' || stage === 'failed' ? agentLive(events) : null;
  const total = AGENT_ORDER.length;
  const working = live ? AGENT_ORDER.filter((id) => live[id].state === 'run') : [];
  const finished = live ? AGENT_ORDER.filter((id) => live[id].state === 'done').length : new Set(run?.agents.map((a) => a.agent)).size;
  const broken = live ? AGENT_ORDER.filter((id) => live[id].state === 'fail') : [];

  let state = <span className="state"><i className="dot off" />Готов к расчёту</span>;
  if (stage === 'loading') state = <span className="state"><i className="spin" />Загрузка</span>;
  if (stage === 'running') {
    state = (
      <button type="button" className="state" onClick={() => openTab('log')} data-testid="status-state">
        <i className="spin" />{working.length ? `Считает: ${working.map((id) => agentName(id)).join(', ')}` : 'Идёт расчёт'}
      </button>
    );
  }
  if (stage === 'failed') {
    state = (
      <button type="button" className="state bad" onClick={() => openTab('log')} title={failure ?? undefined} data-testid="status-state">
        <i className="dot bad" />Расчёт остановлен{broken.length ? `: ${broken.map((id) => agentName(id)).join(', ')}` : ''}
      </button>
    );
  }
  if (stage === 'done' && run) {
    const [text, tone] = STATUS_RU[run.status ?? 'complete'] ?? [run.status ?? '', ''];
    const mark = tone === 'bad' ? 'bad' : tone === 'warn' ? 'warn' : 'ok';
    state = (
      <span className={`state${mark === 'ok' ? '' : ` ${mark}`}`} data-testid="status-state">
        <Icon name={mark === 'ok' ? 'okc' : mark === 'warn' ? 'alert' : 'ban'} className={mark} />Расчёт: {text}
      </span>
    );
  }

  return (
    <footer className="status" data-testid="statusbar">
      {state}
      {queue && (
        <button type="button" data-testid="status-order" onClick={onQueue} title={`Заказ «${queue.name}»: детали считаются по очереди. Список — в панели «Детали»`}>
          {queue.running ? <i className="spin" /> : <Icon name="folder" />}Заказ: <b>{queue.finished} из {queue.total}</b>
        </button>
      )}
      {(live || run) && (
        <button
          type="button" data-testid="agent-chain" onClick={() => openTab('log')}
          title="Нормативы, Геометрия и Риск считают параллельно, затем Маршрут и Переходы, в конце Документы. Результат каждого в «Журнале»"
        >
          <Icon name="cpu" />Агенты: готово <b>{finished} из {total}</b>
        </button>
      )}
      {run && (
        <>
          <button type="button" className="shrink" onClick={() => select({ t: 'part' })} title="Открыть свойства детали">
            <Icon name="box" />Деталь <b>{order?.part_id ?? run.part}</b>
            <span>{order?.material ?? ''}{batch != null ? `${order?.material ? ', ' : ''}партия ${batch} шт` : ''}</span>
          </button>
          <span title="Риск отказа станков считается на 24 часа от этого момента"><Icon name="clock" />Прогноз на <b>{moment(run.as_of)}</b></span>
          {checks > 0 && (
            <button type="button" onClick={() => openTab('log')} className={failed ? 'bad' : ''} title="Пройдено проверок согласованности прогона; подробности в «Журнале»">
              <Icon name="shield" className={failed ? 'bad' : 'ok'} />Проверки: <b>{checks - failed} из {checks}</b>
            </button>
          )}
          <button type="button" onClick={() => openTab('questions')} className={run.questions.length ? 'warn' : ''} title="Вопросы технологу на вкладке «Вопросы»">
            <Icon name="help" className={run.questions.length ? 'warn' : undefined} />Вопросы технологу: <b>{run.questions.length || 'нет'}</b>
          </button>
          <span className="grow" />
          <span title={`Прогон ${run.id}${eng?.code_sha256 ? `, версия кода ${eng.code_sha256.slice(0, 8)}` : ''}; языковая модель: ${run.llm && run.llm !== 'none' ? run.llm : 'выключена'}`}>
            <Icon name="history" />Прогон от <b>{runTime({ id: run.id, created: null })}</b>
          </span>
        </>
      )}
    </footer>
  );
}
