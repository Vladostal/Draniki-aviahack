// Вкладка «Варианты»: разбор открытого прогона пробными пересчётами (сервер: orchestrator/trials.py).
// - «Как снять блокировку» — для заблокированных операций: какие изменения условий их снимают. Каждое
//   предложение проверено настоящим пересчётом всех агентов; «Применить» запускает обычный пересчёт с ним.
//   Действия в цехе, которые пересчётом не проверить (активный отказ станка), показаны отдельно.
// - «Другие маршруты» — до трёх выполнимых вариантов (переходы и контроль проверены A4): станки, переносы,
//   время партии и первое отличие от выбранного маршрута с причиной выбора по U03.
// Разбор идёт на сервере в фоне; вкладка его запускает при первом открытии раздела и опрашивает до итога.
// data-testid: options-tab, unblock-start, unblock-option-<n>, unblock-apply-<n>, variants-table, variant-<n>.

import { useCallback, useEffect, useRef, useState } from 'react';
import type { Api } from '../../api';
import { DASH, num } from '../../format';
import { Icon } from '../../icons';
import type {
  AlternativesResult, Analysis, AnalysisKind, RerunRequest, RunSummary, UnblockOption, UnblockResult,
} from '../../types';
import { Mark, PartSwitch, usePart } from '../kit';

/** Как часто спрашивать сервер о ходе разбора, мс. */
const ANALYSIS_POLL_MS = 1000;

/** Изменения предложения в теле POST /api/rerun; null — так не передать (добавление строки, пробел в значении). */
export function toRerun(option: UnblockOption): RerunRequest | null {
  const set: string[] = [];
  const drop: string[] = [];
  for (const c of option.changes) {
    if (c.op === 'drop') { drop.push(`${c.table}.${c.key}`); continue; }
    if (c.op !== 'set' || !c.field) return null;
    const value = String(c.value ?? '');
    if (/\s/.test(value)) return null;
    set.push(c.table === 'order' ? `order.${c.field}=${value}` : `${c.table}.${c.key}.${c.field}=${value}`);
  }
  if (!set.length && !drop.length) return null;
  return { base: option.base, set, drop, as_of: null };
}

/** Разбор прогона: состояние, запуск и опрос до итога. */
function useAnalysis<T extends UnblockResult | AlternativesResult>(api: Api, runId: string, kind: AnalysisKind, enabled: boolean) {
  const [state, setState] = useState<Analysis<T> | null>(null);
  const [error, setError] = useState('');
  const timer = useRef<number | undefined>(undefined);
  const alive = useRef(true);

  const poll = useCallback(() => {
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => {
      api.getAnalysis<T>(runId, kind).then((next) => {
        if (!alive.current) return;
        setState(next);
        if (next.state === 'running') poll();
      }, () => { if (alive.current) poll(); });
    }, ANALYSIS_POLL_MS);
  }, [api, runId, kind]);

  const start = useCallback(async () => {
    setError('');
    try {
      const next = await api.startAnalysis<T>(runId, kind);
      if (!alive.current) return;
      setState(next);
      if (next.state === 'running') poll();
    } catch (e) {
      if (alive.current) setError(e instanceof Error ? e.message : String(e));
    }
  }, [api, runId, kind, poll]);

  // Готовый разбор отдаётся с диска; ещё не было — запускаем сразу, как только раздел открыт
  useEffect(() => {
    alive.current = true;
    setState(null);
    setError('');
    if (!enabled) return () => { alive.current = false; };
    api.getAnalysis<T>(runId, kind).then((current) => {
      if (!alive.current) return;
      setState(current);
      if (current.state === 'running') poll();
      else if (current.state === 'none') void start();
    }, (e: unknown) => { if (alive.current) setError(e instanceof Error ? e.message : String(e)); });
    return () => { alive.current = false; window.clearTimeout(timer.current); };
  }, [api, runId, kind, enabled, poll, start]);

  return { state, error, start };
}

const minutes = (value: number | null | undefined) => (value == null ? DASH : num(value, 1));

/** Строка «идёт разбор». */
function Working({ text }: { text: string }) {
  return <p className="empty" data-testid="analysis-running"><i className="spin" /> {text}</p>;
}

/** Раздел «Как снять блокировку». */
function Unblock({ api, run, busy, onRerun }: { api: Api; run: RunSummary; busy: boolean; onRerun: (body: RerunRequest) => void }) {
  const blocked = run.route?.ops.filter((o) => o.status === 'blocked') ?? [];
  const { state, error, start } = useAnalysis<UnblockResult>(api, run.id, 'unblock', blocked.length > 0);
  if (!blocked.length) return <p className="empty">Заблокированных операций нет: снимать нечего.</p>;
  const result = state?.state === 'done' ? state.result : undefined;
  return (
    <div className="options-body">
      <div className="sub-head">
        Заблокировано: {blocked.map((o) => `${o.seq} ${o.name}`).join('; ')}
      </div>
      {error && <p className="fleet-error">{error}</p>}
      {state?.state === 'failed' && (
        <p className="fleet-error">
          Разбор не выполнен: {state.error}{' '}
          <button type="button" className="link" data-testid="unblock-start" onClick={() => { void start(); }}>Повторить</button>
        </p>
      )}
      {(!state || state.state === 'running') && !error && <Working text="Проверяю каждое решение пересчётом всех агентов…" />}
      {result && (
        <>
          {!result.options.length && !result.actions.length && <p className="empty">Изменения справочников, которое сняло бы блокировку, не нашлось: ответ — в вопросах технологу.</p>}
          {result.options.length > 0 && (
            <table className="grid">
              <thead>
                <tr><th>Решение</th><th className="fit">Итог пересчёта</th><th>Снимает</th><th className="n fit">Время партии, мин</th><th className="fit" /></tr>
              </thead>
              <tbody>
                {result.options.map((option, i) => {
                  const body = toRerun(option);
                  return (
                    <tr key={option.text} data-testid={`unblock-option-${i}`} title={option.why}>
                      <td>
                        {option.text}
                        {option.change_texts.length > 1 && <div className="dim">{option.change_texts.join('; ')}</div>}
                      </td>
                      <td className="fit">
                        {!option.verified ? <Mark tone="bad">не проверено</Mark>
                          : option.solves ? <Mark tone="ok">снимает всё</Mark>
                          : option.unblocked.length ? <Mark tone="warn">частично</Mark> : <Mark tone="off">не помогает</Mark>}
                      </td>
                      <td title={option.still_blocked.length ? `Остаются: ${option.still_blocked.join('; ')}` : undefined}>
                        {option.verified ? (option.unblocked.map((u) => u.split(' ')[0]).join(', ') || DASH) : option.error}
                      </td>
                      <td className="n fit">{minutes(option.minutes_after)}</td>
                      <td className="fit">
                        {option.verified && option.unblocked.length > 0 && body && (
                          <button
                            type="button" className="btn" data-testid={`unblock-apply-${i}`} disabled={busy}
                            title={`Пересчитать от прогона ${option.base}: ${option.change_texts.join('; ') || 'без изменений'}`}
                            onClick={() => onRerun(body)}
                          >
                            Применить
                          </button>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
          {result.actions.length > 0 && (
            <>
              <div className="sub-head">Действия в цехе (пересчётом не проверить)</div>
              <ul className="options-actions">{result.actions.map((a) => <li key={a.text} title={a.why}>{a.text}</li>)}</ul>
            </>
          )}
        </>
      )}
    </div>
  );
}

/** Раздел «Другие маршруты». */
function Variants({ api, run, enabled }: { api: Api; run: RunSummary; enabled: boolean }) {
  const { state, error, start } = useAnalysis<AlternativesResult>(api, run.id, 'alternatives', enabled);
  const result = state?.state === 'done' ? state.result : undefined;
  return (
    <div className="options-body">
      {error && <p className="fleet-error">{error}</p>}
      {state?.state === 'failed' && (
        <p className="fleet-error">
          Разбор не выполнен: {state.error}{' '}
          <button type="button" className="link" onClick={() => { void start(); }}>Повторить</button>
        </p>
      )}
      {(!state || state.state === 'running') && !error && <Working text="Пересчитываю маршрут на других станках…" />}
      {result?.note && <p className="empty">{result.note}</p>}
      {result && !result.note && (
        <table className="grid" data-testid="variants-table">
          <thead>
            <tr>
              <th className="fit">Вариант</th><th className="fit">Станки</th><th className="n fit">Переносы</th>
              <th className="n fit">Время партии, мин</th><th>Первое отличие и почему выбран текущий</th>
            </tr>
          </thead>
          <tbody>
            <tr className="rel">
              <td className="fit">Текущий маршрут</td>
              <td className="fit">{result.current.machines.join(', ')}</td>
              <td className="n fit">{result.current.transfers}</td>
              <td className="n fit">{minutes(result.current.minutes)}</td>
              <td className="dim">выбран A3 по правилу U03</td>
            </tr>
            {result.variants.map((v, i) => (
              <tr key={v.title} data-testid={`variant-${i}`} title={v.condition.join('; ')}>
                <td className="fit">{v.title}</td>
                <td className="fit">{v.machines.join(', ')}</td>
                <td className="n fit">{v.transfers}</td>
                <td className="n fit">{minutes(v.minutes)}</td>
                <td>
                  {v.first_difference
                    ? <>{v.first_difference.op}: {v.first_difference.current} → {v.first_difference.variant}. <span className="dim">{v.first_difference.why_current}</span></>
                    : DASH}
                </td>
              </tr>
            ))}
            {!result.variants.length && (
              <tr><td colSpan={5} className="dim">Других выполнимых маршрутов нет: без станков текущего маршрута операции блокируются.</td></tr>
            )}
          </tbody>
        </table>
      )}
    </div>
  );
}

/** Вкладка «Варианты»: как снять блокировку и другие выполнимые маршруты. */
export function OptionsTab({ api, run, busy, onRerun }: { api: Api; run: RunSummary; busy: boolean; onRerun: (body: RerunRequest) => void }) {
  const blocked = run.route?.ops.filter((o) => o.status === 'blocked').length ?? 0;
  const [part, setPart] = usePart<'unblock' | 'variants'>('options', blocked ? 'unblock' : 'variants');
  return (
    <div className="parts" data-testid="options-tab">
      <PartSwitch
        label="Раздел вариантов" value={part} onChange={setPart}
        items={[
          { id: 'unblock', label: 'Как снять блокировку', note: blocked || undefined, tone: blocked ? 'bad' : undefined },
          { id: 'variants', label: 'Другие маршруты' },
        ]}
      >
        <span className="dim options-hint"><Icon name="checks" /> каждое предложение проверено пересчётом</span>
      </PartSwitch>
      <div className="cols one">
        <section data-on={part === 'unblock'}>
          {part === 'unblock' && <Unblock key={run.id} api={api} run={run} busy={busy} onRerun={onRerun} />}
        </section>
        <section data-on={part === 'variants'}>
          {part === 'variants' && <Variants key={run.id} api={api} run={run} enabled />}
        </section>
      </div>
    </div>
  );
}
