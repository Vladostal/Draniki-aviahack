// Правая часть экрана «Расчёт»: только главное для оператора. Заголовок с деталью («Техпроцесс NP-03»),
// строка фактов о прогоне отдельными элементами («Перезапуск», «M02 выключен», «Есть блокировки»),
// у перезапуска — итог («8 операций перенесено M02 → M01») и крупные числа: операции, заблокированные,
// минуты на партию, вопросы технологу и принятые допущения (если есть). Проверки — строкой под числами и только если есть замечания.
// Во время расчёта чисел нет: прежний прогон не выдаётся за текущий. Знаков-разделителей «,», «;», «—» в строках нет.

import type { ReactNode } from 'react';
import type { Diff, JobKind, Kit, RunSummary } from '../types';
import { DASH, STATUS_RU, batchMinutes, cap, labeled, moment, num, plural, type StageState } from '../format';
import { Facts, changeRu, cssVars, toneClass } from './ui';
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
  id: 'ops' | 'blocked' | 'minutes' | 'questions' | 'assumptions';
  n: string;
  l: string;
  unit?: string;
  cls?: '' | 'ok' | 'bad';
}

const OPS = ['операция', 'операции', 'операций'] as const;

/** Числа прогона: операции, заблокированные (отдельным красным числом, если есть), минуты на партию, вопросы технологу и принятые допущения. */
function runMetrics(run: RunSummary): MetricSpec[] {
  const ops = run.route?.ops || [];
  const blockedN = ops.filter((o) => o.status === 'blocked').length;
  const batch = run.route?.batch_size;
  // Справки (severity info) — принятые допущения, а не вопросы: считаем так же, как экран «Документы»
  const asked = (run.questions || []).filter((q) => q.severity !== 'info').length;
  // Допущения показываем отдельным числом: в «Вопросы_технологу.docx» они стоят строками «к сведению»,
  // и «0 вопросов» без них расходится с документом
  const assumed = (run.questions || []).length - asked;
  const metrics: MetricSpec[] = [{ id: 'ops', n: num(ops.length, 0), l: plural(ops.length, OPS) }];
  if (blockedN) {
    metrics.push({
      id: 'blocked', n: num(blockedN, 0), cls: 'bad',
      l: plural(blockedN, ['операция заблокирована', 'операции заблокированы', 'операций заблокировано']),
    });
  }
  metrics.push(
    // При заблокированной операции партия не будет изготовлена: сумма назначенных операций — не время партии
    batchMinutes(run.route) === null && blockedN
      ? { id: 'minutes', n: DASH, l: batch != null ? `время на партию ${num(batch, 0)} шт не определено` : 'время на партию не определено' }
      : { id: 'minutes', n: num(run.route?.total_planned_minutes, 1), unit: 'мин', l: batch != null ? `на партию ${num(batch, 0)} шт` : 'на партию' },
    { id: 'questions', n: num(asked, 0), l: `${plural(asked, ['вопрос', 'вопроса', 'вопросов'])} технологу` },
  );
  if (assumed) {
    metrics.push({
      id: 'assumptions', n: num(assumed, 0),
      l: plural(assumed, ['принятое допущение', 'принятых допущения', 'принятых допущений']),
    });
  }
  return metrics;
}

/** Изменение условия коротко (тот же текст, что на «Изменениях» и в «Истории»). */
export const changeShort = changeRu;

/**
 * Итог перезапуска короткими фразами: куда переехали операции (и сколько ушло на другие станки — отдельной фразой);
 * иначе — как изменилось время; иначе — «Маршрут не изменился». Пустой список — сказать нечего.
 */
export function diffLine(diff: Diff): string[] {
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
    const main = `${num(n, 0)} ${plural(n, OPS)} ${moved} ${pair}`;
    return more ? [main, `Ещё ${num(more, 0)} на другие станки`] : [main];
  }
  const t = diff.total_minutes;
  if (t && t.before !== null && t.after !== null && t.before !== t.after) {
    return [`Время на партию ${num(t.before, 1)} → ${num(t.after, 1)} мин`];
  }
  const same = !(diff.changed || []).length && !(diff.added || []).length && !(diff.removed || []).length;
  return same ? ['Маршрут не изменился'] : [];
}

export function Hero({ stage, run, mock, job, failure }: HeroProps) {
  let title: ReactNode = '';
  let line: ReactNode = '';
  let result: string[] = [];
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
    // Каждый факт — отдельным элементом: «Перезапуск», «M02 выключен», «Есть блокировки», «Данные образца»
    const head = shown.base
      ? ['Перезапуск', ...(shown.changes || []).map((c) => cap(changeShort(c)))]
      : [`Прогноз на ${moment(shown.as_of)}`];
    line = [
      ...head,
      problem && <span className={toneClass(tone)}>{cap(problem)}</span>,
      mock && 'Данные образца',
    ];
    if (shown.base && shown.diff) result = diffLine(shown.diff);
  } else if (stage === 'empty') {
    title = 'Выберите деталь';
    line = 'Шесть агентов соберут техпроцесс по кнопке «Рассчитать»';
  }

  const metrics = shown ? runMetrics(shown) : [];
  const inv = shown?.invariants || [];
  const okCount = inv.filter((x) => x.ok).length;

  return (
    <div className="hero-copy">
      <h1 className="hero-title" id="hero-title">{title}</h1>
      {Array.isArray(line)
        ? <Facts className="hero-line" id="hero-line" items={line} />
        : line && <p className="hero-line" id="hero-line">{line}</p>}
      {result.length > 0 && <Facts className="hero-line hero-result" testId="hero-result" items={result} />}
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
          Пройдено проверок {okCount} из {inv.length}
        </p>
      )}
    </div>
  );
}
