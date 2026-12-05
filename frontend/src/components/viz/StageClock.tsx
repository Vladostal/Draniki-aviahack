// Реальный таймер сцены — время работы агентов, то же, что duration_s прогона (от первого события
// журнала до последнего). Во время расчёта тикает от timerStart (App ставит его по первому событию;
// пока null — показывает timerSeconds, т. е. 0); как только в журнале появился итог A5 (или ошибка),
// стоит на разнице времён событий. Готовый прогон — его duration_s. Темп показа событий не влияет.

import { useLayoutEffect, useState } from 'react';
import { seconds } from '../../format';
import type { JobEvent } from '../../types';
import type { StageProps } from './StageProps';

export type StageClockProps = Pick<StageProps, 'stage' | 'events' | 'run' | 'timerStart' | 'timerSeconds'> & { className?: string };

/** Итог журнала: результат A5 или остановка — дальше время расчёта не идёт. */
const isFinal = (e: JobEvent) =>
  (e.agent === 'A5' && (e.kind === 'output' || e.kind === 'recomputed' || e.kind === 'cache_hit'))
  || e.kind === 'failed' || e.kind === 'replan_limit';

/** Секунды между первым и последним событием журнала по их ts; null — не разобрать. */
export function journalSeconds(events: readonly JobEvent[]): number | null {
  if (!events.length) return null;
  const a = Date.parse(events[0].ts);
  const b = Date.parse(events[events.length - 1].ts);
  return Number.isFinite(a) && Number.isFinite(b) && b >= a ? (b - a) / 1000 : null;
}

/** Секунды с десятичной запятой («1,6»); пока нет числа — «—». */
export function StageClock({ stage, events, run, timerStart, timerSeconds, className }: StageClockProps) {
  const running = stage === 'running' && timerStart !== null;
  const final = running && events.length > 0 && isFinal(events[events.length - 1]);
  const frozen = final ? journalSeconds(events) : null;
  const ticking = running && frozen === null;
  const [elapsed, setElapsed] = useState(0);

  // До отрисовки: первый кадр расчёта не показывает число прошлого прогона
  useLayoutEffect(() => {
    if (!ticking || timerStart === null) return undefined;
    const t0 = timerStart;
    let raf = 0;
    const tick = () => {
      setElapsed((performance.now() - t0) / 1000);
      raf = requestAnimationFrame(tick);
    };
    tick();
    return () => cancelAnimationFrame(raf);
  }, [ticking, timerStart]);

  let value: number | null;
  if (running) value = frozen ?? elapsed;
  // Готовый прогон: его собственная длительность — та же, что при открытии из истории
  else if (stage === 'done') value = run?.duration_s ?? timerSeconds;
  // Остановка: время агентов по журналу, если он есть
  else if (stage === 'failed') value = journalSeconds(events) ?? timerSeconds;
  else value = timerSeconds;

  return <span className={className} data-testid="timer">{seconds(value)}</span>;
}
