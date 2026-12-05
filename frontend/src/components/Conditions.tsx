// Условия перезапуска: станки-капли-тумблеры, партия, момент прогноза, удаление строк, строка изменений и «Пересчитать».
// Группа C (port:change). Источник: clay: index.html 92–120; app.js resetPending/renderDrops/setInvalid/collectChanges/
// renderPending (613–699), submit в init (1044–1050), блокировка в setBusy (915–925).
// Черновик хранит App (сбрасывает через format.pendingFromRun при показе прогона); здесь только разметка и события.
// data-testid: machines, machine-toggle-<id>, batch-input, asof-input, drop-input, pending-changes, rerun-button.

import type { ChangeEvent, FormEvent } from 'react';
import type { Machine, RerunRequest, RunSummary } from '../types';
import { cap, collectChanges, machineOn, shortType, toggleMachine, type PendingChanges } from '../format';
import { Icon } from '../icons';
import { Facts } from './ui';
import './Conditions.css';

export interface ConditionsProps {
  /** Базовый прогон: станки A05_01, партия и момент прогноза. */
  run: RunSummary;
  /** Черновик изменений (App сбрасывает его через format.pendingFromRun при показе прогона). */
  pending: PendingChanges;
  onPendingChange: (next: PendingChanges) => void;
  /** Идёт расчёт: тумблеры, поля и кнопка заблокированы. */
  busy: boolean;
  /** «Пересчитать»: тело POST /api/rerun (base = run.id, set/drop/as_of из format.collectChanges). */
  onRerun: (body: RerunRequest) => void;
}

/** Атрибут aria-invalid: только у неверного поля, у верного его нет (как setInvalid в clay). */
const invalidAttr = (bad: boolean): 'true' | undefined => (bad ? 'true' : undefined);

/** Капля станка: нажатие переключает «в работе» / «выключен»; отличие от прогона — обводкой самой капли. */
function Drop({ machine, pending, busy, onToggle }: {
  machine: Machine; pending: PendingChanges; busy: boolean; onToggle: (m: Machine) => void;
}) {
  const on = machineOn(machine, pending);
  const changed = on !== (machine.available !== false);
  const title = `${machine.model || ''} ${machine.equipment_type || ''}`.trim();
  return (
    <button
      type="button" className="drop" data-testid={`machine-toggle-${machine.id}`}
      aria-pressed={on} disabled={busy} data-changed={changed ? 1 : 0} title={title || undefined}
      onClick={() => { if (!busy) onToggle(machine); }}
    >
      <span className="drop-in">
        <span className="drop-id">{machine.id}</span>
        <span className="drop-type">{shortType(machine.equipment_type)}</span>
        <span className="drop-sw"><i />{on ? 'в работе' : 'выключен'}</span>
      </span>
    </button>
  );
}

export function Conditions({ run, pending, onPendingChange, busy, onRerun }: ConditionsProps) {
  const machines = run.machines || [];
  const { set, drop, asOf, labels, errors, invalid } = collectChanges(run, pending);
  const canRerun = !busy && labels.length > 0 && errors.length === 0;

  /** Поле формы → черновик (renderPending в clay вызывался на каждый input). */
  const field = (name: 'batch' | 'asOf' | 'drop') => (e: ChangeEvent<HTMLInputElement>) => {
    onPendingChange({ ...pending, [name]: e.target.value });
  };

  const onSubmit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!canRerun) return;
    onRerun({ base: run.id, set, drop, as_of: asOf });
  };

  return (
    <>
      <div className="block-head">
        <h2>Условия</h2>
        <p className="block-line">Выключите станок или поменяйте задание и пересчитайте</p>
      </div>
      <div className="drops" id="drops" data-testid="machines">
        {machines.map((m) => (
          <Drop key={m.id} machine={m} pending={pending} busy={busy}
            onToggle={(x) => onPendingChange(toggleMachine(x, pending))} />
        ))}
      </div>
      <form className="cond-form" id="cond-form" autoComplete="off" onSubmit={onSubmit}>
        <label className="fld">
          <span>Партия в штуках</span>
          <input
            className="inp" type="number" min={1} step={1} id="batch-input" data-testid="batch-input"
            aria-describedby="cond-error" aria-invalid={invalidAttr(invalid.batch)} disabled={busy}
            value={pending.batch} onChange={field('batch')}
          />
        </label>
        <label className="fld">
          <span>Момент прогноза по Москве</span>
          <input
            className="inp" type="text" inputMode="numeric" id="asof-input" data-testid="asof-input"
            aria-describedby="cond-error" aria-invalid={invalidAttr(invalid.asOf)} disabled={busy}
            placeholder="28.11.2026 09:00" spellCheck={false} value={pending.asOf} onChange={field('asOf')}
          />
        </label>
        <label className="fld fld-wide">
          <span>Удалить строку справочника</span>
          <input
            className="inp" type="text" id="drop-input" data-testid="drop-input"
            aria-describedby="cond-error" aria-invalid={invalidAttr(invalid.drop)} disabled={busy}
            placeholder="A06_01.T05" spellCheck={false} value={pending.drop} onChange={field('drop')}
          />
        </label>
        <div className="cond-go">
          {/* Что изменится — отдельными короткими элементами рядом с кнопкой */}
          <Facts
            className={`cond-pending ${labels.length ? 'has' : ''}`} testId="pending-changes" live
            items={labels.length ? labels.map(cap) : ['Изменений пока нет']}
          />
          <button type="submit" className="btn-big" id="rerun-button" data-testid="rerun-button" disabled={!canRerun}>
            <Icon name="rerun" />
            <span>Пересчитать</span>
          </button>
        </div>
        <p className="fld-error" id="cond-error" role="alert" hidden={!errors.length}>
          <Facts as="span" items={errors} />
        </p>
      </form>
    </>
  );
}
