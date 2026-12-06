// Раздел «Отказ станка» вкладки «Станки»: массовый пересчёт всех деталей цеха без выбранного станка.
// Сервер по очереди перезапускает базовый прогон каждой детали с A05_01.<станок>.available=no (fleet.py)
// и говорит, какие детали под угрозой: их операции без станка не выполнить. Строка детали открывает её пересчёт.
// data-testid: fleet-machine, fleet-start, fleet-progress, fleet-row-<kit>.

import { useCallback, useEffect, useRef, useState } from 'react';
import type { Api } from '../../api';
import { DASH, num } from '../../format';
import { Icon } from '../../icons';
import type { FleetItem, FleetState, FleetVerdict } from '../../types';
import { Mark } from '../kit';
import './FleetPanel.css';

/** Как часто спрашивать сервер о ходе пересчёта, мс. */
const FLEET_POLL_MS = 1000;

const VERDICT: Record<FleetVerdict, { text: string; tone: 'ok' | 'warn' | 'bad' | 'off' }> = {
  threat: { text: 'под угрозой', tone: 'bad' },
  moved: { text: 'перенесена', tone: 'warn' },
  unaffected: { text: 'не затронута', tone: 'ok' },
  no_machine: { text: 'нет станка', tone: 'off' },
  error: { text: 'ошибка расчёта', tone: 'bad' },
};

/** Детали под угрозой первыми, затем перенесённые, остальные — в порядке списка. */
const ORDER: Record<string, number> = { threat: 0, error: 1, moved: 2, unaffected: 3, no_machine: 4 };
/** Детали в порядке ORDER; при равном итоге — как прислал сервер. */
export const sortItems = (items: readonly FleetItem[]): FleetItem[] => [...items].sort(
  (a, b) => (ORDER[a.verdict ?? ''] ?? 5) - (ORDER[b.verdict ?? ''] ?? 5),
);

/** Подробности итога детали: какие операции заблокированы или куда перенесены. */
export function details(item: FleetItem): string {
  if (item.verdict === 'threat' && item.blocked?.length) return item.blocked.map((b) => b.op).join('; ');
  if (item.verdict === 'moved' && item.moved?.length) return item.moved.map((m) => `${m.op.split(' ')[0]} → ${m.to ?? DASH}`).join(', ');
  return item.reason;
}

/** Сколько неудачных опросов подряд терпим, прежде чем показать ошибку (сервер занят пересчётом). */
const FLEET_MISSES = 5;

/** Раздел «Отказ станка»: выбор станка, запуск пересчёта всех деталей и его итог. */
export function FleetPanel({ api, machines, initial, onOpenRun, onProgress }: {
  api: Api; machines: string[]; initial: string; onOpenRun: (id: string) => void;
  /** Посчитана ещё одна деталь или пересчёт закончился: окно обновляет историю прогонов и список деталей. */
  onProgress?: () => void;
}) {
  const [machine, setMachine] = useState(initial || machines[0] || '');
  const [state, setState] = useState<FleetState | null>(null);
  const [error, setError] = useState('');
  const timer = useRef<number | undefined>(undefined);
  const alive = useRef(true);
  const done = useRef(-1);
  const progress = useRef(onProgress);
  progress.current = onProgress;

  useEffect(() => { if (initial) setMachine(initial); }, [initial]);

  /** Новое состояние: посчитанных деталей стало больше или пересчёт закончился — окно обновляет списки. */
  const accept = useCallback((next: FleetState | null) => {
    setState(next);
    const count = next ? next.items.filter((i) => i.state === 'done').length + (next.state === 'running' ? 0 : 1000) : -1;
    if (done.current >= 0 && count > done.current) progress.current?.();
    done.current = count;
  }, []);

  // Опрос не обрывается из-за одного неудачного запроса (сервер занят расчётами): ошибка — только после
  // FLEET_MISSES промахов подряд; после закрытия раздела опрос останавливается
  const poll = useCallback((id: string, misses = 0) => {
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => {
      api.getFleet(id).then((next) => {
        if (!alive.current) return;
        setError('');
        accept(next);
        if (next?.state === 'running') poll(id);
      }, (e: unknown) => {
        if (!alive.current) return;
        if (misses + 1 >= FLEET_MISSES) setError(`Нет ответа о ходе пересчёта: ${e instanceof Error ? e.message : String(e)}`);
        poll(id, misses + 1);
      });
    }, FLEET_POLL_MS);
  }, [api, accept]);

  // Последний пересчёт виден и после перезагрузки страницы; идущий — продолжаем опрашивать
  useEffect(() => {
    alive.current = true;
    api.getFleet().then((last) => {
      if (!alive.current || !last) return;
      accept(last);
      if (last.state === 'running') poll(last.id);
    }, () => {});
    return () => { alive.current = false; window.clearTimeout(timer.current); };
  }, [api, poll, accept]);

  const start = async () => {
    setError('');
    try {
      const started = await api.startFleet(machine);
      done.current = 0;
      accept(started);
      poll(started.id);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const running = state?.state === 'running';
  const finished = state?.items.filter((i) => i.state === 'done').length ?? 0;
  const threat = state?.items.filter((i) => i.verdict === 'threat').length ?? 0;
  return (
    <div className="fleet" data-testid="fleet">
      <div className="fleet-bar">
        <label htmlFor="fleet-machine">Отказал станок</label>
        <select id="fleet-machine" data-testid="fleet-machine" value={machine} disabled={running} onChange={(e) => setMachine(e.target.value)}>
          {machines.map((id) => <option key={id} value={id}>{id}</option>)}
        </select>
        <button type="button" className="btn primary" data-testid="fleet-start" disabled={running || !machine} onClick={() => { void start(); }}>
          <Icon name="rerun" />{running ? 'Идёт пересчёт' : 'Пересчитать все детали'}
        </button>
        {state && (
          <span className="fleet-progress" data-testid="fleet-progress">
            Без {state.machine}: {finished} из {state.items.length}
            {threat > 0 && <b> · под угрозой {threat}</b>}
            {state.state === 'stopped' && ' · прерван перезапуском сервера'}
          </span>
        )}
      </div>
      {error && <p className="fleet-error">{error}</p>}
      {!state && !error && (
        <p className="empty">Выберите станок: все детали будут пересчитаны без него, детали под угрозой окажутся сверху.</p>
      )}
      {state && (
        <table className="grid">
          <thead>
            <tr>
              <th className="fit">Деталь</th><th className="fit">Итог</th><th>Операции на станке</th><th>Без станка</th>
              <th className="n fit">Время партии, мин</th><th className="fit" />
            </tr>
          </thead>
          <tbody>
            {sortItems(state.items).map((item) => {
              const verdict = item.verdict ? VERDICT[item.verdict] : null;
              return (
                <tr key={item.kit} data-testid={`fleet-row-${item.kit}`} className={item.verdict === 'threat' ? 'blocked' : ''}>
                  <td className="c fit">{item.part ?? item.label}</td>
                  <td className="fit">
                    {verdict ? <Mark tone={verdict.tone}>{verdict.text}</Mark> : <span className="dim">{item.state === 'running' ? 'считается…' : 'в очереди'}</span>}
                  </td>
                  <td title={item.used_ops?.join('\n')}>{item.used_ops?.length ? item.used_ops.map((op) => op.split(' ')[0]).join(', ') : DASH}</td>
                  <td title={item.reason}>{item.verdict ? details(item) : DASH}</td>
                  <td className="n fit">
                    {item.minutes_before != null ? `${num(item.minutes_before, 1)} → ${item.minutes_after != null ? num(item.minutes_after, 1) : DASH}` : DASH}
                  </td>
                  <td className="fit">
                    {item.run && (
                      <button type="button" className="btn" onClick={() => onOpenRun(item.run as string)} title="Открыть пересчёт детали без станка">
                        Открыть
                      </button>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </div>
  );
}
