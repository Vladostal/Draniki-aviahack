// История прогонов: выбор двух для сравнения (кружки 1 и 2, 1 — раньше), открыть прогон, «Сравнить два».
// У перезапуска — из какого прогона он сделан; у прогона с блокировками — «Есть блокировки». Изменения — отдельными
// элементами строки (зазор задаёт .h-what), без склейки через запятую.
// Группа C (port:change). Источник: clay: index.html 137–146; app.js renderHistory (831–855), compareRuns (857–868).
// Выбор двух прогонов хранится здесь; сам запрос сравнения и показ diff делает App (onCompare).
// data-testid: history-list, history-<id>, compare-button.

import { useState } from 'react';
import type { RunListItem } from '../types';
import { DASH, cap, runTime, seconds } from '../format';
import { Icon } from '../icons';
import { changeRu } from './ui';
import './History.css';

export interface HistoryProps {
  /** Прогоны по убыванию id (как /api/runs); App не показывает блок, если список пуст. */
  runs: RunListItem[];
  /** Открытый прогон: строка выделена, кнопка «открыт». */
  currentId: string | null;
  /** Идёт расчёт: выбор, открытие и сравнение заблокированы. */
  busy: boolean;
  onOpen: (id: string) => void;
  /** Сравнить два выбранных прогона: before < after по id (раньше → позже). Выбор хранит сам компонент. */
  onCompare: (before: string, after: string) => void;
}

/** Выбор после нажатия на кружок: повторное нажатие снимает, третий выбранный вытесняет самый ранний. */
function nextPicks(picks: readonly string[], id: string): string[] {
  return picks.includes(id) ? picks.filter((x) => x !== id) : [...picks, id].slice(-2);
}

/** Время базового прогона для подписи перезапуска: только часы, если день тот же («10:19:14»). */
function baseTime(run: RunListItem, runs: readonly RunListItem[]): string | null {
  if (!run.base) return null;
  const base = runs.find((r) => r.id === run.base);
  if (!base) return null;
  const [baseDay, baseClock] = runTime(base).split(' ');
  const [day] = runTime(run).split(' ');
  return baseClock && baseDay === day ? baseClock : runTime(base);
}

export function History({ runs, currentId, busy, onOpen, onCompare }: HistoryProps) {
  const [picks, setPicks] = useState<string[]>([]);
  // Имена папок прогонов начинаются со времени, поэтому сортировка строк даёт «раньше → позже»
  const ordered = [...picks].sort();
  const parts = new Set(ordered.map((id) => runs.find((r) => r.id === id)?.part ?? ''));
  /** Прогоны разных деталей не сравниваем: diff по операциям у них бессмыслен. */
  const mixed = picks.length === 2 && parts.size > 1;

  const compare = () => {
    if (busy || picks.length !== 2 || mixed) return;
    const [a, b] = ordered;
    onCompare(a, b);
  };

  return (
    <>
      <div className="block-head head-row">
        <h2>История</h2>
        <button
          type="button" className="btn-mid" id="compare-button" data-testid="compare-button"
          disabled={picks.length !== 2 || busy || mixed} onClick={compare}
          title={mixed ? 'Прогоны разных деталей' : undefined}
        >
          <Icon name="compare" />
          <span>Сравнить два</span>
        </button>
      </div>
      <ol className="history" id="history" data-testid="history-list">
        {runs.map((r) => {
          const picked = picks.includes(r.id);
          const current = currentId === r.id;
          const changes = r.changes || [];
          const what = changes.length ? changes.map((c) => cap(changeRu(c))) : ['Базовый прогон'];
          const from = baseTime(r, runs);
          const time = runTime(r);
          return (
            <li key={r.id} className={`h-row ${current ? 'current' : ''}`} data-testid={`history-${r.id}`}>
              <button
                type="button" className="h-pick" aria-pressed={picked} disabled={busy}
                aria-label={`Выбрать для сравнения: ${time} ${r.part || ''}`.trim()}
                onClick={() => { if (!busy) setPicks((p) => nextPicks(p, r.id)); }}
              >
                {picked ? ordered.indexOf(r.id) + 1 : ''}
              </button>
              <span className="h-time">{time}</span>
              <span className="h-part">{r.part || DASH}</span>
              <span className="h-what" title={changes.join('\n') || r.id}>
                {what.map((w) => <span key={w} className={`h-ch ${changes.length ? '' : 'base'}`}>{w}</span>)}
                {from && <span className="h-from">Из прогона {from}</span>}
                {r.status === 'blocked' && <span className="h-flag tx-bad">Есть блокировки</span>}
              </span>
              <span className="h-dur">{r.duration_s != null ? `${seconds(r.duration_s)} с` : DASH}</span>
              <button
                type="button" className="h-open" disabled={current || busy}
                onClick={() => { if (!busy && !current) onOpen(r.id); }}
              >
                {current ? 'Открыт' : 'Открыть'}
              </button>
            </li>
          );
        })}
      </ol>
    </>
  );
}
