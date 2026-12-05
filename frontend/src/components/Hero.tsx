// Правая часть экрана «Расчёт»: только главное для оператора. Заголовок с деталью («Техпроцесс NP-03»),
// одна строка о прогоне (момент прогноза или что изменено при перезапуске), у перезапуска — строка итога
// («8 операций перенесено M02 → M01») и три числа: операции, минуты на партию, вопросы технологу.
// Проверки — строкой под числами и только если есть замечания. Документы, связи и станки — на своих экранах.
// Во время расчёта чисел нет: прежний прогон не выдаётся за текущий. Статус — словом в строке, не пилюлей.

import type { ReactNode } from 'react';
import type { Diff, JobKind, Kit, RunSummary } from '../types';
import { STATUS_RU, labeled, moment, num, plural, type StageState } from '../format';
import { changeRu, cssVars, toneClass } from './ui';
import './Hero.css';

export interface HeroProps {
  /** empty/loading — приглашение «Выберите деталь»; running — «Идёт расчёт» без чисел;
   *  failed — «Расчёт остановлен» без чисел; done — прогон run. */
  stage: StageState;
  /** Показанный прогон (во время расчёта не показывается). */
  run: RunSummary | null;
  /** Комплекты (оставлены в контракте для App; в строке деталь уже в заголовке). */
  kits: Kit[];
  /** Режим образцов ?mock: в строке под заголовком — «данные образца». */
  mock: boolean;
  /** Идущий расчёт (stage === 'running'): вид задачи и деталь для заголовка. */
  job: { kind: JobKind; part: string | null } | null;
  /** Почему расчёт остановлен (stage === 'failed'). */
  failure: string | null;
}

/** Крупное число сводки прогона. */
interface MetricSpec {
  id: 'ops' | 'minutes' | 'questions';
  n: string;
  l: string;
  unit?: string;
  cls?: '' | 'ok' | 'bad';
}

const OPS = ['операция', 'операции', 'операций'] as const;

/** Три числа прогона: операции (красным, если есть заблокированные), минуты на партию, вопросы технологу. */
function runMetrics(run: RunSummary): MetricSpec[] {
  const ops = run.route?.ops || [];
  const blockedN = ops.filter((o) => o.status === 'blocked').length;
  const batch = run.route?.batch_size ?? '—';
  // Справки (severity info) — принятые допущения, а не вопросы: считаем так же, как экран «Документы»
  const asked = (run.questions || []).filter((q) => q.severity !== 'info').length;
  return [
    {
      id: 'ops', n: num(ops.length, 0), cls: blockedN ? 'bad' : '',
      l: `${plural(ops.length, OPS)}${blockedN ? `, заблокировано ${blockedN}` : ''}`,
    },
    { id: 'minutes', n: num(run.route?.total_planned_minutes, 1), unit: 'мин', l: `на партию ${batch} шт` },
    { id: 'questions', n: num(asked, 0), l: `${plural(asked, ['вопрос', 'вопроса', 'вопросов'])} технологу` },
  ];
}

/** Изменение условия коротко (тот же текст, что на «Изменениях» и в «Истории»). */
export const changeShort = changeRu;

/** Итог перезапуска одной строкой: куда переехали операции; иначе — как изменилось время; иначе — «без изменений». */
export function diffLine(diff: Diff): string {
  const moves = new Map<string, number>();
  for (const c of diff.changed || []) {
    const m = c.changes.machine_id;
    if (m && m.before && m.after && m.before !== m.after) {
      const pair = `${m.before} → ${m.after}`;
      moves.set(pair, (moves.get(pair) ?? 0) + 1);
    }
  }
  if (moves.size) {
    const [[pair, n], ...rest] = [...moves.entries()].sort((a, b) => b[1] - a[1]);
    const moved = plural(n, ['перенесена', 'перенесены', 'перенесено']);
    const more = rest.reduce((sum, [, k]) => sum + k, 0);
    return `${n} ${plural(n, OPS)} ${moved} ${pair}${more ? `, ещё ${more} — на другие станки` : ''}`;
  }
  const t = diff.total_minutes;
  if (t && t.before !== null && t.after !== null && t.before !== t.after) {
    return `Время на партию ${num(t.before, 1)} → ${num(t.after, 1)} мин`;
  }
  const same = !(diff.changed || []).length && !(diff.added || []).length && !(diff.removed || []).length;
  return same ? 'Маршрут не изменился' : '';
}

export function Hero({ stage, run, mock, job, failure }: HeroProps) {
  let title: ReactNode = '';
  let line: ReactNode = '';
  let result = '';
  const part = (text: string | null | undefined) => (text ? <> <span className="nw">{text}</span></> : null);
  // Числа — только у показанного готового прогона
  const shown = stage === 'done' ? run : null;

  if (stage === 'running') {
    title = <>{job?.kind === 'rerun' ? 'Идёт перезапуск' : 'Идёт расчёт'}{part(job?.part)}</>;
  } else if (stage === 'failed') {
    title = <>Расчёт{part(run?.part)} остановлен</>;
    line = <span className="tx-bad">{failure || 'Процесс завершился с ошибкой'}</span>;
  } else if (shown) {
    title = <>Техпроцесс{part(shown.part)}</>;
    // Статус словом — только если прогон не «готово»
    const [statusText, tone] = labeled(STATUS_RU, shown.status);
    const problem = shown.status && shown.status !== 'complete' ? statusText : '';
    const what = (shown.changes || []).map(changeShort).join(', ');
    const head = shown.base ? `Перезапуск${what ? `: ${what}` : ''}` : `Прогноз на ${moment(shown.as_of)}`;
    line = (
      <>
        {head}
        {problem && <>, <span className={toneClass(tone)}>{problem}</span></>}
        {mock && ', данные образца'}
      </>
    );
    if (shown.base && shown.diff) result = diffLine(shown.diff);
  } else if (stage === 'empty') {
    title = 'Выберите деталь';
    line = 'и нажмите «Рассчитать»: шесть агентов соберут техпроцесс';
  }

  const metrics = shown ? runMetrics(shown) : [];
  const inv = shown?.invariants || [];
  const okCount = inv.filter((x) => x.ok).length;

  return (
    <div className="hero-copy">
      <h1 className="hero-title" id="hero-title">{title}</h1>
      {line && <p className="hero-line" id="hero-line">{line}</p>}
      {result && <p className="hero-line hero-result" data-testid="hero-result">{result}</p>}
      {/* Ключ по прогону: числа появляются заново при показе нового прогона */}
      {metrics.length > 0 && (
        <div className="metrics-grid" id="metrics" data-testid="metrics" key={shown?.id ?? ''}>
          {metrics.map((m, i) => (
            <div className={`metric ${m.cls || ''}`} style={cssVars({ '--i': i })} data-testid={`metric-${m.id}`} key={m.id}>
              <p className="metric-n">
                <span>{m.n}</span>
                {m.unit && <span className="unit">{m.unit}</span>}
              </p>
              <p className="metric-l">{m.l}</p>
            </div>
          ))}
        </div>
      )}
      {/* Проверки — только замечания; когда всё пройдено, строки нет */}
      {inv.length > 0 && okCount < inv.length && (
        <p className="hero-line hero-note tx-bad" data-testid="hero-checks">
          Проверки: пройдено {okCount} из {inv.length}, есть замечания
        </p>
      )}
    </div>
  );
}
