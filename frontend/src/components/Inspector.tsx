// «Свойства»: всё о выбранном объекте окна и откуда взято каждое число.
// Вид панели зависит от объекта: деталь, база, элемент STEP, операция, переход, станок, требование A02,
// ячейка выполнимости, оснастка, правило A04, документ. Коды внутри — ссылки на другие объекты окна.

import { useState, type ReactNode } from 'react';
import {
  DIM_RU, STATE_RU, cardSel, checkRu, coverageCount, devText, dimsText, docTarget, kindRu, machineRisk, modelRu, nominalText,
  paramText, setupText, unitRu, xyz,
} from '../eng';
import {
  DASH, OP_STATUS_RU, SEVERITY_RU, VERDICT_RU, cap, docLabel, factorValue, labeled, moment, num, questionParts, reasonRu,
  risk, ruText, sortCandidates, uniqueDocs,
} from '../format';
import { Icon, featureIcon, type IconName } from '../icons';
import type { Sel } from '../selection';
import type {
  EngMode, EngOp, EngTransition, Engineering, ForecastFactor, Quantity, RunSummary, Telemetry, TelemetryEvent, TelemetryPoint,
} from '../types';
import { useWorkspace } from './ctx';
import { KitButton } from './KitDownload';
import { Code, Level, Mark, Props, RangeBar, Ref, Refs, Section, Sources, Val, type PropRow } from './kit';
import { toneWord } from './dock/text';

/** Длина с единицей «мм»; нет значения — null (строка свойств пропускается). */
const mm = (v: number | null | undefined, digits = 3): ReactNode => (v == null ? null : <>{num(v, digits)}<span className="u">мм</span></>);
/** Число с единицей u; нет значения — null. */
const unit = (v: number | null | undefined, u: string, digits = 1): ReactNode => (v == null ? null : <>{num(v, digits)}<span className="u">{u}</span></>);
/** Габарит «X × Y × Z мм»; нет габарита — null. */
const size3 = (b: Partial<Record<'x' | 'y' | 'z', number | null>> | null | undefined): ReactNode =>
  (b ? <>{num(b.x, 3)} × {num(b.y, 3)} × {num(b.z, 3)}<span className="u">мм</span></> : null);

/** Метод сопоставления элемента с A02 по-русски. */
function methodRu(method: string | null): string | null {
  if (!method) return null;
  const words: Record<string, string> = { type: 'тип', coordinates: 'координаты', dimensions: 'размеры', order: 'порядок' };
  return method.split('+').map((w) => words[w] ?? w).join(' + ');
}

/** Заголовок свойств: знак вида объекта в его цвете, вид словами, код и название. */
function Title({ kind, code, icon, tone = 'k-geo', children }: {
  kind: string; code?: string | null; icon: IconName; tone?: 'k-geo' | 'k-proc' | 'k-mach' | 'k-doc' | 'bad'; children: ReactNode;
}) {
  return (
    <header className="insp-title">
      <i className={`insp-ico ${tone}`}><Icon name={icon} /></i>
      <div>
        <div className="kind">{kind}</div>
        <h2>{code && <span className="c">{code}</span>}{children}</h2>
      </div>
    </header>
  );
}

/** Пояснение бэкенда абзацем; пустое — ничего. */
function Note({ text }: { text: string | null | undefined }) {
  return text ? <p className="note">{ruText(text)}</p> : null;
}

/** Свойства панели «Свойства»: показания A08 и события A09 для вида станка. */
export interface InspectorProps {
  telemetry: Telemetry | null;
}

/** Панель «Свойства» выбранного объекта окна. */
export function Inspector({ telemetry }: InspectorProps) {
  const { run, eng, sel } = useWorkspace();
  if (!run) return <p className="empty">Нет прогона.</p>;
  return (
    <div className="insp" data-testid="inspector" data-kind={sel.t}>
      <Body run={run} eng={eng} sel={sel} telemetry={telemetry} />
    </div>
  );
}

/** Вид свойств по типу выбранного объекта. */
function Body({ run, eng, sel, telemetry }: { run: RunSummary; eng: Engineering | null; sel: Sel; telemetry: Telemetry | null }) {
  if (!eng) return <SummaryOnly run={run} sel={sel} />;
  switch (sel.t) {
    case 'part': return <PartView run={run} eng={eng} />;
    case 'datum': return <DatumView eng={eng} id={sel.id} />;
    case 'feature': return <FeatureView eng={eng} id={sel.id} />;
    case 'op': return <OpView run={run} eng={eng} seq={sel.id} />;
    case 'tr': return <TransitionView eng={eng} seq={sel.op} no={sel.id} />;
    case 'machine': return <MachineView run={run} eng={eng} id={sel.id} telemetry={telemetry} />;
    case 'req': return <RequirementView eng={eng} id={sel.id} />;
    case 'feas': return <FeasibilityView eng={eng} seq={sel.op} machine={sel.machine} />;
    case 'tool': return <ToolView eng={eng} id={sel.id} />;
    case 'rule': return <RuleView eng={eng} id={sel.id} />;
    case 'doc': return <DocView run={run} url={sel.url} />;
  }
}

/** Без инженерных данных (старый сервер): что есть в сводке прогона. */
function SummaryOnly({ run, sel }: { run: RunSummary; sel: Sel }) {
  if (sel.t === 'doc') return <DocView run={run} url={sel.url} />;
  const op = sel.t === 'op' ? run.route?.ops.find((o) => o.seq === sel.id) : null;
  if (op) {
    return (
      <>
        <Title kind="Операция" code={op.seq} icon={op.status === 'blocked' ? 'ban' : 'op'} tone={op.status === 'blocked' ? 'bad' : 'k-proc'}>{op.name}</Title>
        <Props rows={[['Код', op.op_code && <Code>{op.op_code}</Code>], ['Станок', op.machine_id && <Code>{op.machine_id}</Code>],
          ['Т на партию', unit(op.t_batch, 'мин')]]} />
        <Note text={op.risk_effect} />
      </>
    );
  }
  return (
    <>
      <Title kind="Деталь" icon="box">{run.part ?? DASH}</Title>
      <Props rows={[['Партия', run.route?.batch_size != null && `${run.route.batch_size} шт`],
        ['Время партии', unit(run.route?.total_planned_minutes, 'мин')], ['Момент прогноза', moment(run.as_of)]]} />
      <p className="note">Подробные данные прогона недоступны: сервер не отдал инженерную сводку.</p>
    </>
  );
}

/* ---------- Деталь ---------- */

function PartView({ run, eng }: { run: RunSummary; eng: Engineering }) {
  const { openTab } = useWorkspace();
  const g = eng.geometry;
  const cover = coverageCount(eng);
  const blocked = eng.ops.filter((o) => o.status === 'blocked');
  const checks = run.invariants;
  const failed = checks.filter((c) => c.ok === false).length;
  return (
    <>
      <Title kind="Деталь" icon="box">{eng.order?.part_id ?? run.part ?? DASH}</Title>
      <Props rows={[
        ['Материал', eng.order?.material],
        ['Заготовка', size3(eng.order?.blank)],
        ['Партия', eng.order?.batch_size != null && <>{eng.order.batch_size}<span className="u">шт</span></>],
        ['Габарит', size3(g?.bbox)],
        ['Объём', g?.volume_mm3 != null && unit(g.volume_mm3 / 1000, 'см³', 1)],
      ]} />
      {g?.datum && (
        <Section title="Система баз" fold>
          <Props rows={(['A', 'B', 'C'] as const).map((id) => [`База ${id}`, g.datum?.[id] && <Ref to={{ t: 'datum', id }}>{g.datum[id]}</Ref>] as PropRow)} />
        </Section>
      )}
      <Section title="Техпроцесс">
        <Props rows={[
          ['Операций', eng.ops.length],
          ['Время партии', unit(run.route?.total_planned_minutes, 'мин')],
          ['Заблокировано', blocked.length > 0 && <span className="bad"><Refs ids={blocked.map((o) => o.seq)} to={(id) => ({ t: 'op', id })} /></span>],
          ['Вопросы технологу', run.questions.length > 0 && <button type="button" className="link" onClick={() => openTab('questions')}>{run.questions.length}</button>],
          ['Проверки прогона', checks.length > 0 && (
            <button type="button" className={`link ${failed ? 'bad' : 'ok'}`} onClick={() => openTab('log')}>
              {checks.length - failed} из {checks.length}
            </button>
          )],
        ]} />
      </Section>
      <Section title="Требования A02">
        <Props rows={[
          ['Всего', <button type="button" className="link" onClick={() => openTab('reqs')}>{cover.total}</button>],
          ['Закрыто картами', <span className={cover.covered === cover.total ? 'ok' : 'bad'}>{cover.covered} из {cover.total}</span>],
          ['Элементов STEP', g?.features.length],
          ['Не связаны с A02', g && g.unmatched_features.length > 0 && <span className="bad"><Refs ids={g.unmatched_features} to={(id) => ({ t: 'feature', id })} /></span>],
          ['Без элемента STEP', g && g.unmatched_requirements.length > 0 && <span className="bad"><Refs ids={g.unmatched_requirements} to={(id) => ({ t: 'req', id })} /></span>],
        ]} />
      </Section>
      {eng.assumptions.length > 0 && (
        <Section title="Допущения расчёта" fold>
          {eng.assumptions.map((a) => <p className="note" key={a}>{ruText(a)}</p>)}
        </Section>
      )}
    </>
  );
}

/** Свойства базы A/B/C: плоскость и требования, которые на неё опираются. */
function DatumView({ eng, id }: { eng: Engineering; id: string }) {
  const plane = eng.geometry?.datum?.[id as 'A' | 'B' | 'C'] ?? null;
  const own = eng.requirements.filter((r) => r.element_id === id).map((r) => r.requirement_id);
  const from = eng.requirements.filter((r) => r.bases.includes(id)).map((r) => r.requirement_id);
  return (
    <>
      <Title kind="База" code={id} icon="datum">{plane ?? ''}</Title>
      <Props rows={[
        ['Плоскость', plane],
        ['Способ', eng.geometry?.datum?.method === 'bbox_min' ? 'нижний угол габарита' : eng.geometry?.datum?.method],
        ['Строка A02', <Refs ids={own} to={(rid) => ({ t: 'req', id: rid })} />],
      ]} />
      <Section title={`Требования от базы ${id}`}>
        <div className="note"><Refs ids={from} to={(rid) => ({ t: 'req', id: rid })} /></div>
      </Section>
    </>
  );
}

/* ---------- Элемент STEP ---------- */

function FeatureView({ eng, id }: { eng: Engineering; id: string }) {
  const f = eng.geometry?.features.find((x) => x.fid === id);
  if (!f) return <p className="empty">Элемент {id} не найден.</p>;
  const reqs = eng.requirements.filter((r) => f.requirement_ids.includes(r.requirement_id));
  return (
    <>
      <Title kind="Элемент STEP" code={f.fid} icon={featureIcon(f.kind)}>{kindRu(f.kind)} {dimsText(f)}</Title>
      <Props rows={[
        ...Object.entries(f.dims).map(([key, value]) => [DIM_RU[key] ?? key, mm(value)] as PropRow),
        ['Элемент A02', f.element_id && <Code>{f.element_id}</Code>],
      ]} />
      <Section title="Требования">
        {reqs.length ? (
          <table className="grid">
            <tbody>
              {reqs.map((r) => (
                <tr key={r.requirement_id}>
                  <td className="fit"><Ref to={{ t: 'req', id: r.requirement_id }}>{r.requirement_id}</Ref></td>
                  <td>{paramText(r.parameter)}</td>
                  <td className="n">{nominalText(r)} {devText(r)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : <p className="note bad">Элемент не связан с требованиями A02.</p>}
      </Section>
      <Section title="Операции">
        <OpList eng={eng} seqs={f.ops} />
      </Section>
      <Section title="Положение и сопоставление с A02" fold>
        <Props rows={[
          ['Положение X; Y; Z', <>{xyz(f.position)}<span className="u">мм</span></>],
          ['Доступ инструмента', f.access_dirs.join(', ')],
          ['Сопоставление', methodRu(f.method)],
          ['Невязка', mm(f.residual_mm)],
        ]} />
      </Section>
    </>
  );
}

/** Таблица операций по номерам позиций. */
function OpList({ eng, seqs }: { eng: Engineering; seqs: readonly string[] }) {
  const ops = eng.ops.filter((o) => seqs.includes(o.seq));
  if (!ops.length) return <p className="note dim">Нет.</p>;
  return (
    <table className="grid">
      <tbody>
        {ops.map((o) => (
          <tr key={o.seq}>
            <td className="fit"><Ref to={{ t: 'op', id: o.seq }}>{o.seq}</Ref></td>
            <td>{o.name}</td>
            <td className="fit">{o.machine_id && <Ref to={{ t: 'machine', id: o.machine_id }}>{o.machine_id}</Ref>}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/* ---------- Операция ---------- */

function OpView({ run, eng, seq }: { run: RunSummary; eng: Engineering; seq: string }) {
  const op = eng.ops.find((o) => o.seq === seq);
  if (!op) return <p className="empty">Операция {seq} не найдена.</p>;
  const [statusText, statusTone] = labeled(OP_STATUS_RU, op.status);
  const machine = eng.machines.find((m) => m.id === op.machine_id);
  const forecast = machineRisk(run, op.machine_id);
  const questions = run.questions.filter((q) => (q.affected_ops ?? []).includes(op.seq));
  const blockText = op.block_reason || reasonRu(op.reason_code);
  // Станки, которых справочник A05 к операции не относит, в таблицу выбора не идут: они названы одной строкой
  const isForeign = (c: { verdict: string; reason_code?: string | null }) => c.verdict === 'rejected' && /^(NOT_ALLOWED_A05|NOT_IN_A05_01)/.test(c.reason_code ?? '');
  const sorted = sortCandidates(op.candidates);
  const rivals = sorted.filter((c) => !isForeign(c));
  const foreign = sorted.filter(isForeign);
  return (
    <>
      <Title kind={op.op_code ? `Операция · ${op.op_code}` : 'Операция'} code={op.seq} icon={op.status === 'blocked' ? 'ban' : 'op'} tone={op.status === 'blocked' ? 'bad' : 'k-proc'}>{op.name}</Title>
      {op.status === 'blocked' && blockText && <p className="note bad">{ruText(blockText)}</p>}
      <Props rows={[
        ['Карта', op.card_id && (cardSel(run, op.card_id) ? <Ref to={cardSel(run, op.card_id) as Sel} title="Открыть карту в окне">{op.card_id}</Ref> : <Code>{op.card_id}</Code>)],
        ['Станок', op.machine_id ? <><Ref to={{ t: 'machine', id: op.machine_id }}>{op.machine_id}</Ref> {machine?.model}</> : <span className="bad">не назначен</span>],
        ['Статус', <Mark tone={statusTone === 'ok' || statusTone === 'warn' ? statusTone : 'bad'}>{statusText}</Mark>],
        ['Тпз · Тшт', (op.t_pz || op.t_sht) && <><Val q={op.t_pz} unit /> · <Val q={op.t_sht} unit /></>],
        ['Т на партию', unit(op.t_batch, 'мин')],
        ['Риск станка, 24 ч', forecast && <>{risk(forecast.risk)} <Level level={forecast.level} /></>],
        ['Элементы', op.features.length > 0 && <Refs ids={op.features} to={(id) => ({ t: 'feature', id })} />],
        ['Требования', op.requirement_ids.length > 0 && <Refs ids={op.requirement_ids} to={(id) => ({ t: 'req', id })} />],
      ]} />
      {op.transitions.length > 0 && (
        <Section title={`Переходы · ${op.transitions.length}`} fold>
          <table className="grid">
            <tbody>
              {op.transitions.map((tr) => (
                <tr key={tr.tr_no}>
                  <td className="fit"><Ref to={{ t: 'tr', op: op.seq, id: tr.tr_no }}>{Number(tr.tr_no) || tr.tr_no}</Ref></td>
                  <td title={tr.text}>{tr.text}</td>
                  <td className="fit">{tr.tool_id && <Ref to={{ t: 'tool', id: tr.tool_id }}>{tr.tool_id}</Ref>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Section>
      )}
      {(op.candidates.length > 0 || op.risk_effect) && (
        <Section title="Выбор станка">
          <Note text={op.risk_effect} />
          {rivals.length > 0 && (
            <table className="grid">
              <thead><tr><th className="fit">Станок</th><th className="fit">Решение</th><th className="n fit">Риск</th><th>Причина</th></tr></thead>
              <tbody>
                {rivals.map((c) => (
                  <tr key={c.machine} title={ruText(c.detail)}>
                    <td className="fit"><Ref to={{ t: 'machine', id: c.machine }}>{c.machine}</Ref></td>
                    <td className={`fit ${c.verdict === 'chosen' ? 'ok' : c.verdict === 'rejected' ? 'dim' : ''}`}>{VERDICT_RU[c.verdict] ?? c.verdict}</td>
                    <td className="n fit">{risk(c.risk)}</td>
                    <td>{reasonRu(c.reason_code) ?? (c.verdict === 'rejected' ? ruText(c.detail) : '')}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {foreign.length > 0 && (
            <div className="note">Не для этой операции по A05: <Refs ids={foreign.map((c) => c.machine)} to={(id) => ({ t: 'machine', id })} /></div>
          )}
          {op.feasibility_text && op.machine_id && (
            <p className="note">
              <Ref to={{ t: 'feas', op: op.seq, machine: op.machine_id }}>{ruText(op.feasibility_text)}</Ref>
            </p>
          )}
        </Section>
      )}
      {questions.length > 0 && (
        <Section title="Вопросы технологу">
          {questions.map((q) => {
            const parts = questionParts(q.text);
            const [word, tone] = labeled(SEVERITY_RU, q.severity ?? parts.severity ?? 'info');
            return <p className="note" key={q.qid}><span className={toneWord(tone) ?? ''}>{word}</span>. {parts.head} {parts.rest}</p>;
          })}
        </Section>
      )}
      {(op.setup_text || op.setup_id) && (
        <Section title="Базирование и установ" fold>
          <Props rows={[['Установ', op.setup_id && <Code>{setupText(op.setup_id)}</Code>]]} />
          <Note text={op.setup_text} />
        </Section>
      )}
      {op.op_control && <Section title="Операционный контроль" fold><Note text={op.op_control.replace(/^Операционный контроль:\s*/, '')} /></Section>}
      {op.rules.length > 0 && (
        <Section title={`Правила A04 · ${op.rules.length}`} fold>
          <div className="note"><Refs ids={op.rules} to={(id) => ({ t: 'rule', id })} /></div>
        </Section>
      )}
      <Section title="Источники" fold>
        <Sources list={[...(op.t_pz?.sources ?? []), ...(op.t_sht?.sources ?? []), ...op.sources]} />
      </Section>
    </>
  );
}

/* ---------- Переход и режимы ---------- */

function ModeLine({ name, q, range, limit, digits }: {
  name: string; q: Quantity | null; range: [number, number] | null; limit?: number | null; digits: number;
}) {
  if (!q || q.value == null) return null;
  return (
    <div className="mode" data-testid={`mode-${name}`}>
      <div className="mode-top">
        <span className="name">{name}</span>
        <span className="val">{num(q.value, digits)}</span>
        <span className="u">{q.unit}</span>
      </div>
      {range && (
        <>
          <RangeBar min={range[0]} max={range[1]} value={q.value} limit={limit} />
          <div className="range-legend">
            <span>A06_02: {num(range[0], 3)} … {num(range[1], 3)}</span>
            {limit != null && <span>станок: {num(limit, 0)}</span>}
          </div>
        </>
      )}
    </div>
  );
}

/** Источники всех чисел режима перехода одним списком. */
function modeSources(mode: EngMode): Quantity['sources'] {
  return [mode.n, mode.F, mode.ap, mode.derived.vc, mode.derived.f_rev].flatMap((q) => q?.sources ?? []);
}

/** Свойства перехода: инструмент, оснастка, режим и источники чисел. */
function TransitionView({ eng, seq, no }: { eng: Engineering; seq: string; no: string }) {
  const op: EngOp | undefined = eng.ops.find((o) => o.seq === seq);
  const tr: EngTransition | undefined = op?.transitions.find((x) => x.tr_no === no);
  if (!op || !tr) return <p className="empty">Переход {seq}.{no} не найден.</p>;
  const desc = (id: string | null) => eng.tooling.find((t) => t.id === id)?.description ?? null;
  const tool = (id: string | null) => (id ? <><Ref to={{ t: 'tool', id }}>{id}</Ref> {desc(id)}</> : null);
  const mode = tr.mode;
  // Правила получения n, F и ap — одним свёрнутым блоком под режимом, а не абзацем под каждой шкалой
  const derivations: [string, string][] = mode
    ? ([['n', mode.n], ['F', mode.F], ['ap', mode.ap]] as const).flatMap(([name, q]) => (q?.derivation ? [[name, q.derivation] as [string, string]] : []))
    : [];
  return (
    <>
      <Title kind={`Переход ${op.seq}.${Number(tr.tr_no) || tr.tr_no}${tr.tid ? ` · ${tr.tid}` : ''}`} icon="tr" tone="k-proc">{tr.text}</Title>
      <Props rows={[
        ['Операция', <><Ref to={{ t: 'op', id: op.seq }}>{op.seq}</Ref> {op.name}</>],
        ['Станок', op.machine_id && <Ref to={{ t: 'machine', id: op.machine_id }}>{op.machine_id}</Ref>],
        ['Инструмент', tool(tr.tool_id)],
        ['Державка', tool(tr.holder_id)],
        ['Приспособление', tr.fixture_ids.length > 0 && tr.fixture_ids.map((id) => <div key={id}>{tool(id)}</div>)],
        ['Проходов', mode?.passes],
        ['Требования', tr.requirement_refs.length > 0 && <Refs ids={tr.requirement_refs} to={(id) => ({ t: 'req', id })} />],
      ]} />
      {mode ? (
        <Section title={`Режим резания ${mode.cutting_resource_id}`}>
          <ModeLine name="n" q={mode.n} range={mode.range.n} limit={mode.range.n_limit} digits={0} />
          <ModeLine name="F" q={mode.F} range={mode.range.F} limit={mode.range.F_limit} digits={0} />
          <ModeLine name="ap" q={mode.ap} range={mode.range.ap} digits={3} />
          {(mode.derived.vc || mode.derived.f_rev) && (
            <Props rows={[
              ['vc, расчёт', mode.derived.vc && <Val q={mode.derived.vc} digits={1} unit />],
              ['f на оборот, расчёт', mode.derived.f_rev && <Val q={mode.derived.f_rev} digits={3} unit />],
            ]} />
          )}
          {derivations.length > 0 && (
            <details className="note">
              <summary>Как получены значения</summary>
              {derivations.map(([name, text]) => <p key={name}><b>{name}</b>: {ruText(text)}</p>)}
            </details>
          )}
        </Section>
      ) : tr.mode_note && <Section title="Режим резания"><Note text={tr.mode_note} /></Section>}
      {tr.control_text && <Section title="Контроль на переходе"><Note text={tr.control_text} /></Section>}
      {tr.compat_line && <Section title="Совместимость" fold><Note text={tr.compat_line} /></Section>}
      <Section title="Источники" fold>
        <Sources list={[...(mode ? modeSources(mode) : []), ...tr.sources]} />
      </Section>
    </>
  );
}

/* ---------- Станок ---------- */

/** График показания за период: линия, отказы заливкой, минимум и максимум подписью. */
function Spark({ name, points, field, unitText, events }: {
  name: string; points: TelemetryPoint[]; field: 'vib' | 'temp' | 'load'; unitText: string; events: TelemetryEvent[];
}) {
  const data = points.filter((p) => p[field] != null);
  if (data.length < 2) return null;
  const t0 = Date.parse(data[0].t);
  const t1 = Date.parse(data[data.length - 1].t);
  const values = data.map((p) => p[field] as number);
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const span = hi - lo || 1;
  const x = (t: number) => ((t - t0) / (t1 - t0 || 1)) * 100;
  const y = (v: number) => 38 - ((v - lo) / span) * 34;
  const path = data.map((p, i) => `${i ? 'L' : 'M'}${x(Date.parse(p.t)).toFixed(2)} ${y(p[field] as number).toFixed(2)}`).join(' ');
  const fails = events.filter((e) => e.type === 'FAILURE');
  return (
    <div className="spark">
      <div className="spark-top">
        <span className="name">{name}</span>
        <span className="val">{num(values[values.length - 1], 2)}</span>
        <span className="u">{unitText}</span>
      </div>
      <svg viewBox="0 0 100 40" preserveAspectRatio="none" role="img" aria-label={`${name}: от ${num(lo, 2)} до ${num(hi, 2)} ${unitText}`}>
        {fails.map((e) => {
          const a = Math.max(0, x(Date.parse(e.start)));
          const b = Math.min(100, x(e.end ? Date.parse(e.end) : t1));
          return b > a ? <rect key={e.id} className="fail" x={a} y={0} width={Math.max(b - a, 0.6)} height={40} /> : null;
        })}
        <line className="base" x1="0" y1="39.5" x2="100" y2="39.5" />
        <path className="line" d={path} />
      </svg>
      <div className="spark-legend"><span>мин {num(lo, 2)}</span><span>макс {num(hi, 2)}</span></div>
    </div>
  );
}

/** Лента состояний станка A08 по времени. */
function StateStrip({ points }: { points: TelemetryPoint[] }) {
  if (points.length < 2) return null;
  const counts = new Map<string, number>();
  points.forEach((p) => counts.set(p.state, (counts.get(p.state) ?? 0) + 1));
  return (
    <div className="spark">
      <div className="spark-top"><span className="name">Состояние</span></div>
      <div className="states" role="img" aria-label="Лента состояний станка">
        {points.map((p) => <i key={p.t} className={p.state} style={{ flex: 1 }} title={`${moment(p.t)} ${STATE_RU[p.state] ?? p.state}`} />)}
      </div>
      <div className="spark-legend">
        <span>{moment(points[0].t)}</span>
        <span>{[...counts].map(([s, n]) => `${STATE_RU[s] ?? s} ${Math.round((n / points.length) * 100)} %`).join(' · ')}</span>
        <span>{moment(points[points.length - 1].t)}</span>
      </div>
    </div>
  );
}

/** Период события коротко: «08.11 12:00–17:00»; концы в разные дни — обе даты; событие не закончилось — «идёт». */
function period(start: string, end: string | null | undefined): string {
  const [d1, t1] = moment(start).split(' ');
  if (!end) return `${d1.slice(0, 5)} ${t1 ?? ''}, идёт`;
  const [d2, t2] = moment(end).split(' ');
  return d1 === d2 ? `${d1.slice(0, 5)} ${t1}–${t2}` : `${d1.slice(0, 5)} ${t1} – ${d2.slice(0, 5)} ${t2}`;
}

/** Признаки прогноза и их вклад в риск отказа. */
function Factors({ factors }: { factors: ForecastFactor[] }) {
  const top = Math.max(...factors.map((f) => Math.abs(f.contribution ?? 0)), 1e-9);
  return (
    <table className="grid">
      <thead><tr><th>Признак</th><th className="n">Значение</th><th>Вклад в риск</th></tr></thead>
      <tbody>
        {factors.map((f) => {
          const c = f.contribution ?? 0;
          const width = `${(Math.abs(c) / top) * 50}%`;
          return (
            <tr key={f.feature ?? f.label_ru}>
              <td className="wrap">{f.label_ru ?? f.feature}</td>
              <td className="n">{factorValue(f.value, f.feature)}</td>
              <td style={{ width: '30%' }} title={`${c > 0 ? 'повышает' : 'снижает'} риск: ${num(c, 3)}`}>
                <div className="contrib"><i className={c > 0 ? 'up' : 'down'} style={{ width }} /></div>
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

const METRIC_ROWS: readonly (readonly [key: string, label: string, digits: number])[] = [
  ['pr_auc', 'PR-AUC на проверке', 3], ['pr_auc_prior', 'PR-AUC случайного прогноза', 3], ['roc_auc', 'ROC-AUC', 3],
  ['brier', 'Оценка Бриера', 4], ['event_recall_high', 'Отказов найдено заранее', 0],
  ['lead_time_h_median_high', 'Упреждение, медиана, ч', 1], ['false_high_per_machine_week', 'Ложных тревог на станок в неделю', 2],
];

/** Свойства станка: паспорт A05_01, риск отказа, показания A08 и события A09. */
function MachineView({ run, eng, id, telemetry }: { run: RunSummary; eng: Engineering; id: string; telemetry: Telemetry | null }) {
  const [all, setAll] = useState(false);
  const m = eng.machines.find((x) => x.id === id);
  if (!m) return <p className="empty">Станок {id} не найден в A05_01.</p>;
  const forecast = machineRisk(run, id);
  const series = telemetry?.machines[id] ?? null;
  const ops = eng.ops.filter((o) => o.machine_id === id);
  const factors = all ? forecast?.factors ?? forecast?.top_factors ?? [] : forecast?.top_factors ?? [];
  const fc = eng.forecast;
  return (
    <>
      <Title kind="Станок" code={m.id} icon={m.available ? 'machine' : 'ban'} tone={m.available ? 'k-mach' : 'bad'}>{m.model ?? ''}</Title>
      <Props rows={[
        ['Тип', m.equipment_type],
        ['В работе', <Mark tone={m.available ? 'ok' : 'bad'}>{m.available ? 'да' : 'выключен'}</Mark>],
      ]} />
      {forecast && (
        <Section title="Риск отказа на 24 ч">
          <Props rows={[
            ['Оценка риска', <><span data-testid="machine-risk">{risk(forecast.risk)}</span> <Level level={forecast.level} /></>],
            ['Состояние', forecast.in_failure_at_as_of ? <span className="bad">в отказе</span> : forecast.status === 'insufficient_data' ? <span className="warn">мало данных</span> : 'исправен'],
          ]} />
          {factors.length > 0 && <Factors factors={factors} />}
          {(forecast.factors?.length ?? 0) > (forecast.top_factors?.length ?? 0) && (
            <p className="note">
              <button type="button" className="link" onClick={() => setAll(!all)}>
                {all ? 'Только главные признаки' : `Все признаки модели: ${forecast.factors?.length}`}
              </button>
            </p>
          )}
          {fc?.levels_summary && (
            <details className="note">
              <summary>Как заданы уровни риска</summary>
              <p>{ruText(fc.levels_summary)}</p>
            </details>
          )}
        </Section>
      )}
      <Section title="Операции на станке">
        <OpList eng={eng} seqs={ops.map((o) => o.seq)} />
      </Section>
      <Section title="Паспорт станка A05_01" fold>
        <Props rows={[
          ['ЧПУ', m.cnc_type],
          ['Рабочая зона X × Y × Z', size3(m.capacity)],
          ['n макс', unit(m.max_spindle_rpm, 'об/мин', 0)],
          ['F макс', unit(m.max_feed_mm_min, 'мм/мин', 0)],
          ['Гнёзд в магазине', m.tool_slots],
          ['Точность позиционирования', mm(m.positioning_limit_mm)],
          ['Ограничения', m.constraints],
          ['Допущен к операциям', m.operation_ids.length > 0 && m.operation_ids.join(' ')],
        ]} />
      </Section>
      {series && series.points.length > 1 && (
        <Section title="Показания A08 и события A09" fold>
          <StateStrip points={series.points} />
          <Spark name="Вибрация" points={series.points} field="vib" unitText="мм/с" events={series.events} />
          <Spark name="Температура шпинделя" points={series.points} field="temp" unitText="°C" events={series.events} />
          <Spark name="Нагрузка шпинделя" points={series.points} field="load" unitText="%" events={series.events} />
          {series.events.length > 0 && (
            <table className="grid">
              <thead><tr><th className="fit">Событие A09</th><th>Период</th><th>Причина</th></tr></thead>
              <tbody>
                {series.events.slice(-6).map((e) => (
                  <tr key={e.id} className={e.type === 'FAILURE' ? 'blocked' : ''}>
                    <td className="fit"><Code>{e.id}</Code> {STATE_RU[e.type] ?? e.type}</td>
                    <td className="wrap" title={`${moment(e.start)} – ${e.end ? moment(e.end) : 'идёт'}`}>{period(e.start, e.end)}</td>
                    <td title={e.cause ?? undefined}>{e.cause}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Section>
      )}
      {fc && forecast && (
        <Section title="Модель прогноза" fold>
          <Props rows={[
            ['Окно прогноза до', moment(forecast.horizon_end)],
            ['Модель', cap(modelRu(fc.model.name))],
            ['Признаков', fc.model.n_features],
            ['Точек обучения', fc.model.n_train != null && `${fc.model.n_train}, из них с отказом ${fc.model.n_pos_train ?? DASH}`],
            ['Граница проверки', moment(fc.split)],
            ...METRIC_ROWS.map(([key, label, digits]) => {
              const v = fc.metrics[key];
              return [label, v == null ? null : typeof v === 'number' ? num(v, digits) : v] as PropRow;
            }),
            ...Object.entries(fc.baselines).filter(([, b]) => b.average_precision != null).map(([key, b]) => [
              key === 'prior' ? 'PR-AUC: постоянный риск' : key === 'warning_rule' ? 'PR-AUC: правило по предупреждениям' : key === 'vibration_rule' ? 'PR-AUC: правило по вибрации' : key,
              num(b.average_precision as number, 3),
            ] as PropRow),
          ]} />
        </Section>
      )}
    </>
  );
}

/* ---------- Требование ---------- */

function RequirementView({ eng, id }: { eng: Engineering; id: string }) {
  const r = eng.requirements.find((x) => x.requirement_id === id);
  if (!r) return <p className="empty">Требование {id} не найдено.</p>;
  const line = eng.inspection?.lines.find((l) => l.requirement_id === id) ?? null;
  return (
    <>
      <Title kind="Требование A02" code={r.requirement_id} icon="ruler">{paramText(r.parameter)}</Title>
      <Props rows={[
        ['Элемент', <><Code>{r.element_id}</Code> {r.feature_type}</>],
        ['Номинал', <>{nominalText(r)}{r.unit && <span className="u">{unitRu(r.unit)}</span>} {devText(r)}</>],
        ['Базы', r.bases.length > 0 && <Refs ids={r.bases} to={(b) => ({ t: 'datum', id: b })} />],
        ['Средство измерений', r.measurement_id && <Ref to={{ t: 'tool', id: r.measurement_id }}>{r.measurement_id}</Ref>],
        ['Элемент STEP', r.fid ? <Ref to={{ t: 'feature', id: r.fid }}>{r.fid}</Ref> : null],
        ['Операции', r.ops.length > 0 && <Refs ids={r.ops} to={(s) => ({ t: 'op', id: s })} />],
        ['Закрыто', r.coverage.length > 0 ? r.coverage.join(', ') : <span className="bad">не закрыто картами</span>],
        ['Примечание', r.note],
      ]} />
      {line && (
        <Section title={`Контроль: ${eng.inspection?.card_id ?? 'ОК ТК'}, п. ${line.line_no}`}>
          <Props rows={[
            ['Допуск', ruText(line.criterion_text)],
            ['Метод', ruText(line.method)],
            ['Пригодность СИ', line.instrument_ok === null ? null : line.instrument_ok ? <span className="ok">пригодно</span> : <span className="bad">не пригодно</span>],
            ['Результат', line.result],
          ]} />
        </Section>
      )}
      {(r.locator || (r.x_mm ?? r.y_mm ?? r.z_mm) != null) && (
        <Section title="Привязка по чертежу" fold>
          <Props rows={[
            ['Привязка', r.locator],
            ['Координаты X; Y; Z', (r.x_mm ?? r.y_mm ?? r.z_mm) != null && xyz({ x: r.x_mm, y: r.y_mm, z: r.z_mm })],
          ]} />
        </Section>
      )}
      {line && (
        <Section title="Обоснование и источники" fold>
          <Props rows={[['Пригодность СИ', ruText(line.instrument_note)]]} />
          <Sources list={line.sources} />
        </Section>
      )}
    </>
  );
}

/* ---------- Выполнимость ---------- */

function FeasibilityView({ eng, seq, machine }: { eng: Engineering; seq: string; machine: string }) {
  const cell = eng.feasibility.find((c) => c.seq === seq && c.machine_id === machine);
  const op = eng.ops.find((o) => o.seq === seq);
  if (!cell) return <p className="empty">Проверок операции {seq} на {machine} нет: станок не допущен к ней справочником A05.</p>;
  const passed = cell.checks.filter((c) => c.ok).length;
  return (
    <>
      <Title kind="Выполнимость" code={`${seq} · ${machine}`} icon="shield" tone="k-mach">{op?.name}</Title>
      <Props rows={[
        ['Операция', <Ref to={{ t: 'op', id: seq }}>{seq}</Ref>],
        ['Станок', <Ref to={{ t: 'machine', id: machine }}>{machine}</Ref>],
        ['Вывод', <span className={passed === cell.checks.length ? 'ok' : 'bad'}>{cell.verdict}</span>],
        ['Проверок пройдено', `${passed} из ${cell.checks.length}`],
        ['Выбран для операции', cell.chosen ? 'да' : 'нет'],
        ['Причины отказа', cell.reason_codes.length > 0 && cell.reason_codes.map((c) => reasonRu(c) ?? c).join('; ')],
      ]} />
      <Section title="Проверки">
        <table className="grid" data-testid="checks">
          <tbody>
            {cell.checks.map((c, i) => (
              <tr key={`${c.check}-${i}`}>
                <td className="fit"><span className={`dot ${c.ok ? 'ok' : 'bad'}`} />{checkRu(c.check)}</td>
                <td className="wrap">{ruText(c.text)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Section>
    </>
  );
}

/* ---------- Оснастка, правило, документ ---------- */

function ToolView({ eng, id }: { eng: Engineering; id: string }) {
  const t = eng.tooling.find((x) => x.id === id);
  if (!t) return <p className="empty">{id} нет в A06_01.</p>;
  const modes = eng.modes.filter((m) => m.tool_id === id);
  const used = eng.ops.filter((o) => o.transitions.some((tr) => tr.tool_id === id || tr.holder_id === id || tr.fixture_ids.includes(id)));
  const measured = eng.requirements.filter((r) => r.measurement_id === id).map((r) => r.requirement_id);
  return (
    <>
      <Title kind={t.category ?? 'Оснастка'} code={t.id} icon="wrench" tone="k-proc">{t.description}</Title>
      <Props rows={[
        ['Диаметр', mm(t.diameter_mm)],
        ['Рабочая длина', mm(t.work_length_mm)],
        ['Станки', t.machine_ids.length > 0 && <Refs ids={t.machine_ids} to={(m) => ({ t: 'machine', id: m })} />],
        ['Примечание', t.note],
        ['Измеряет требования', measured.length > 0 && <Refs ids={measured} to={(r) => ({ t: 'req', id: r })} />],
      ]} />
      {modes.length > 0 && (
        <Section title="Режимы A06_02">
          <table className="grid">
            <thead><tr><th>Строка</th><th className="n">n, об/мин</th><th className="n">F, мм/мин</th><th className="n">ap, мм</th></tr></thead>
            <tbody>
              {modes.map((m) => (
                <tr key={m.id} title={[m.material, m.note].filter(Boolean).join(' · ')}>
                  <td><Code>{m.id}</Code></td>
                  <td className="n">{num(m.n_min, 0)}…{num(m.n_max, 0)}</td>
                  <td className="n">{num(m.feed_min, 0)}…{num(m.feed_max, 0)}</td>
                  <td className="n">{m.ap_min != null ? `${num(m.ap_min, 3)}…${num(m.ap_max, 3)}` : DASH}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Section>
      )}
      <Section title="Применяется в операциях">
        <OpList eng={eng} seqs={used.map((o) => o.seq)} />
      </Section>
      <Section title="Источник" fold><Sources list={[{ table: 'A06_01', file: '', row: t.id, column: null }]} /></Section>
    </>
  );
}

/** Свойства правила A04. */
function RuleView({ eng, id }: { eng: Engineering; id: string }) {
  const r = eng.rules.find((x) => x.rule_id === id);
  if (!r) return <p className="empty">Правило {id} не найдено в A04.</p>;
  return (
    <>
      <Title kind="Правило A04" code={r.rule_id} icon="book" tone="k-doc">{r.status === 'applicable' ? 'применяется' : r.status}</Title>
      <p className="note">{r.text_excerpt}</p>
      <Props rows={[
        ['Относится к', r.applies_to.join(', ')],
        ['Почему применено', ruText(r.reason)],
      ]} />
      <Section title="Операции">
        <OpList eng={eng} seqs={r.ops} />
      </Section>
      <Section title="Источник" fold>
        <Props rows={[['Проверка в коде', r.check_id && <Code>{r.check_id}</Code>]]} />
        <Sources list={[{ table: 'A04', file: '', row: r.rule_id, column: null }]} />
      </Section>
    </>
  );
}

/** Свойства документа прогона. */
function DocView({ run, url }: { run: RunSummary; url: string }) {
  const d = uniqueDocs(run).find((x) => x.url === url);
  if (!d) return <p className="empty">Документ не найден в прогоне.</p>;
  const html = /\.html?$/i.test(d.name);
  return (
    <>
      <Title kind="Документ" icon="file" tone="k-doc">{docLabel(d)}</Title>
      <Props rows={[['Вид', d.kind], ['Файл', d.name], ['Карта', d.card_id && <Code>{d.card_id}</Code>]]} />
      {!docTarget(run, d) && <p className="note">Содержание этого файла в окне не показывается.</p>}
      {/* Скачивается комплект целиком, одним Комплект_ТД.docx: МК, ОК, ОК ТК, сводки и вопросы — его разделы,
          отдельно их скачивать незачем. Отдельным файлом — только то, чего в комплекте нет (КЭ в PDF). */}
      <p className="note doc-actions">
        {!html && /\.pdf$/i.test(d.name) && <a className="btn" href={d.url} download={d.name}><Icon name="download" />Скачать PDF</a>}
        <KitButton run={run} />
      </p>
    </>
  );
}
