// Вкладка «Станки»: паспорта A05_01 с риском отказа и загрузкой по маршруту, рядом — матрица «операция × станок».
// Ячейка матрицы: сколько проверок выполнимости пройдено; щелчок показывает их в «Свойствах».
// Раздел «Отказ станка» пересчитывает все детали цеха без выбранного станка (FleetPanel).

import type { Api } from '../../api';
import { machineRisk } from '../../eng';
import { DASH, num, risk } from '../../format';
import { useWorkspace } from '../ctx';
import { Level, Mark, PartSwitch, rowState, usePart, useReveal, vars } from '../kit';
import { useEffect } from 'react';
import { FleetPanel } from './FleetPanel';

/** Вкладка «Станки»: паспорта, матрица выполнимости и раздел «Отказ станка». */
export function MachinesTab({ api, onOpenRun, onFleetProgress }: {
  api?: Api; onOpenRun?: (id: string) => void; onFleetProgress?: () => void;
}) {
  const { run, eng, sel, focus, select } = useWorkspace();
  const ref = useReveal<HTMLDivElement>(JSON.stringify(sel));
  // На экране один раздел; выбор ячейки выполнимости (например, из «Свойств» операции) открывает матрицу, выбор станка — паспорта
  const [part, setPartId] = usePart<'equip' | 'matrix' | 'fleet'>('machines', 'equip');
  useEffect(() => {
    if (sel.t === 'feas') setPartId('matrix');
    if (sel.t === 'machine') setPartId('equip');
  }, [sel.t, setPartId]);
  if (!eng) return <p className="empty">Станки появятся после расчёта.</p>;
  // Столбцы матрицы — станки, для которых A4 делал проверки (в порядке A05_01)
  const checked = new Set(eng.feasibility.map((c) => c.machine_id));
  const columns = eng.machines.filter((m) => checked.has(m.id));
  const rows = eng.ops.filter((op) => eng.feasibility.some((c) => c.seq === op.seq));
  const busiest = Math.max(0, ...eng.machines.map((m) => eng.ops.filter((op) => op.machine_id === m.id).reduce((sum, op) => sum + (op.t_batch ?? 0), 0)));
  const cellOf = (seq: string, machine: string) => eng.feasibility.find((c) => c.seq === seq && c.machine_id === machine);
  return (
    <div className="parts" data-testid="machines-tab">
      <PartSwitch
        label="Раздел станков" value={part} onChange={setPartId}
        items={[
          { id: 'equip', label: 'Оборудование A05_01' }, { id: 'matrix', label: 'Выполнимость операций' },
          ...(api ? [{ id: 'fleet' as const, label: 'Отказ станка: все детали' }] : []),
        ]}
      />
      <div className="cols one">
      <section data-on={part === 'equip'}>
        <div className="sub-head name">Оборудование A05_01</div>
        <div ref={ref} className="sub-body">
          <table className="grid">
            <thead>
              <tr>
                <th className="fit">Станок</th><th>Модель</th><th className="fit">В работе</th><th className="n fit extra">Зона X × Y × Z, мм</th>
                <th className="n fit extra">n макс</th><th className="n fit extra">F макс</th><th className="n fit">Риск, 24 ч</th><th className="fit">Уровень</th>
                <th className="n fit">Операций</th><th className="n fit">Загрузка, мин</th>
              </tr>
            </thead>
            <tbody>
              {eng.machines.map((m) => {
                const forecast = machineRisk(run, m.id);
                const own = eng.ops.filter((op) => op.machine_id === m.id);
                const load = own.reduce((sum, op) => sum + (op.t_batch ?? 0), 0);
                const state = rowState(sel.t === 'machine' && sel.id === m.id, focus.machines.has(m.id));
                return (
                  <tr key={m.id} {...state} className={`${state.className}${m.available ? '' : ' blocked'}`}
                    data-testid={`machine-row-${m.id}`} onClick={() => select({ t: 'machine', id: m.id })}>
                    <td className="c fit">{m.id}</td>
                    <td title={m.equipment_type ?? undefined}>{m.model}</td>
                    <td className="fit"><Mark tone={m.available ? 'ok' : 'bad'}>{m.available ? 'да' : 'выключен'}</Mark></td>
                    <td className="n fit extra">{num(m.capacity.x, 0)} × {num(m.capacity.y, 0)} × {num(m.capacity.z, 0)}</td>
                    <td className="n fit extra">{num(m.max_spindle_rpm, 0)}</td>
                    <td className="n fit extra">{num(m.max_feed_mm_min, 0)}</td>
                    <td className="n fit">{forecast ? risk(forecast.risk) : DASH}</td>
                    <td className="fit">{forecast ? <Level level={forecast.level} /> : DASH}</td>
                    <td className="n fit">{own.length || DASH}</td>
                    <td className="n fit bar" style={vars({ '--p': busiest ? `${Math.round((load / busiest) * 100)}%` : '0%' })}>{own.length ? num(load, 1) : DASH}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>
      <section data-on={part === 'matrix'}>
        <div className="sub-body">
          <table className="grid matrix" data-testid="matrix">
            <thead>
              <tr><th className="fit">№</th><th>Операция</th>{columns.map((m) => <th key={m.id} className="fit">{m.id}</th>)}</tr>
            </thead>
            <tbody>
              {rows.map((op) => (
                <tr key={op.seq} className={focus.seqs.has(op.seq) ? 'rel' : ''}>
                  <td className="c fit">{op.seq}</td>
                  <td title={op.name}>{op.name}</td>
                  {columns.map((m) => {
                    const cell = cellOf(op.seq, m.id);
                    if (!cell) return <td key={m.id} className="cell na fit" title="Станок не допущен к операции справочником A05">{DASH}</td>;
                    const passed = cell.checks.filter((c) => c.ok).length;
                    const ok = passed === cell.checks.length;
                    const selected = sel.t === 'feas' && sel.op === op.seq && sel.machine === m.id;
                    return (
                      <td
                        key={m.id} className={`cell fit ${cell.chosen ? 'chosen' : ok ? 'yes' : 'no'}`} aria-selected={selected}
                        title={cell.chosen ? 'выбран для операции' : cell.verdict} data-testid={`cell-${op.seq}-${m.id}`}
                        onClick={() => select({ t: 'feas', op: op.seq, machine: m.id })}
                      >
                        {passed}/{cell.checks.length}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      {api && (
        <section data-on={part === 'fleet'}>
          {part === 'fleet' && (
            <FleetPanel
              api={api} machines={eng.machines.map((m) => m.id)} initial={sel.t === 'machine' ? sel.id : ''}
              onOpenRun={(id) => onOpenRun?.(id)} onProgress={onFleetProgress}
            />
          )}
        </section>
      )}
      </div>
    </div>
  );
}
