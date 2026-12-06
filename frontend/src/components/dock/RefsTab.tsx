// Вкладка «Справочники»: оснастка A06_01, режимы A06_02 и правила A04 этого прогона.
// Строки, занятые в техпроцессе или связанные с выбранным объектом, подсвечены.

import { useState } from 'react';
import { DASH, num, ruText } from '../../format';
import { useWorkspace } from '../ctx';
import { Ref, Refs, rowState } from '../kit';

type View = 'tooling' | 'modes' | 'rules';

/** Вкладка «Справочники»: оснастка, режимы и правила прогона. */
export function RefsTab() {
  const { eng, sel, focus, select } = useWorkspace();
  const [view, setView] = useState<View>('tooling');
  if (!eng) return <p className="empty">Справочники появятся после расчёта.</p>;
  const seg = (id: View, label: string) => <button type="button" aria-pressed={view === id} onClick={() => setView(id)}>{label}</button>;
  const usedModes = new Set(eng.ops.flatMap((op) => op.transitions.map((tr) => tr.mode?.cutting_resource_id)).filter(Boolean));
  const usedTools = new Set(eng.ops.flatMap((op) => op.transitions.flatMap((tr) => [tr.tool_id, tr.holder_id, ...tr.fixture_ids])).filter(Boolean));
  return (
    <div className="cols" style={{ gridTemplateColumns: 'minmax(0, 1fr)' }} data-testid="refs-tab">
      <section>
        <div className="sub-head">
          <div className="seg">
            {seg('tooling', `Оснастка A06_01 · ${eng.tooling.length}`)}
            {seg('modes', `Режимы A06_02 · ${eng.modes.length}`)}
            {seg('rules', `Правила A04 · ${eng.rules.length}`)}
          </div>
        </div>
        <div className="sub-body">
          {view === 'tooling' && (
            <table className="grid">
              <thead>
                <tr><th className="fit">Код</th><th className="fit extra">Категория</th><th>Описание</th><th className="n fit">⌀, мм</th>
                  <th className="n fit extra">Раб. длина, мм</th><th className="fit">Станки</th><th className="fit">В техпроцессе</th><th className="extra">Примечание</th></tr>
              </thead>
              <tbody>
                {eng.tooling.map((t) => (
                  <tr key={t.id} {...rowState(sel.t === 'tool' && sel.id === t.id, focus.tools.has(t.id))} onClick={() => select({ t: 'tool', id: t.id })}>
                    <td className="c fit">{t.id}</td><td className="fit extra">{t.category}</td><td title={t.description ?? undefined}>{t.description}</td>
                    <td className="n fit">{num(t.diameter_mm, 3)}</td><td className="n fit extra">{num(t.work_length_mm, 3)}</td>
                    <td className="fit"><Refs ids={t.machine_ids} to={(id) => ({ t: 'machine', id })} /></td>
                    <td className="fit">{usedTools.has(t.id) ? 'да' : ''}</td><td className="extra" title={t.note ?? undefined}>{t.note}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {view === 'modes' && (
            <table className="grid">
              <thead>
                <tr><th className="fit">Строка</th><th className="fit extra">Материал</th><th className="fit">Инструмент</th><th className="fit extra2">Станки</th>
                  <th className="n fit">n, об/мин</th><th className="n fit">F, мм/мин</th><th className="n fit">ap, мм</th>
                  <th className="fit">В техпроцессе</th><th className="extra">Примечание</th></tr>
              </thead>
              <tbody>
                {eng.modes.map((m) => (
                  <tr key={m.id} className={m.tool_id && focus.tools.has(m.tool_id) ? 'rel' : ''}>
                    <td className="c fit">{m.id}</td><td className="fit extra">{m.material}</td>
                    <td className="fit">{m.tool_id ? <Ref to={{ t: 'tool', id: m.tool_id }}>{m.tool_id}</Ref> : DASH}</td>
                    <td className="fit extra2"><Refs ids={m.machine_ids} to={(id) => ({ t: 'machine', id })} /></td>
                    <td className="n fit">{num(m.n_min, 0)} … {num(m.n_max, 0)}</td>
                    <td className="n fit">{num(m.feed_min, 0)} … {num(m.feed_max, 0)}</td>
                    <td className="n fit">{m.ap_min != null ? `${num(m.ap_min, 3)} … ${num(m.ap_max, 3)}` : DASH}</td>
                    <td className="fit">{usedModes.has(m.id) ? 'да' : ''}</td><td className="extra" title={m.note ?? undefined}>{m.note}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {view === 'rules' && (
            <table className="grid">
              <thead><tr><th className="fit">Правило</th><th>Выдержка</th><th>Почему применено</th><th className="fit">Операции</th></tr></thead>
              <tbody>
                {eng.rules.map((r) => (
                  <tr key={r.rule_id} {...rowState(sel.t === 'rule' && sel.id === r.rule_id, false)} onClick={() => select({ t: 'rule', id: r.rule_id })}>
                    <td className="c fit">{r.rule_id}</td><td className="wrap">{r.text_excerpt}</td><td className="wrap">{ruText(r.reason)}</td>
                    <td className="fit"><Refs ids={r.ops} to={(id) => ({ t: 'op', id })} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </section>
    </div>
  );
}
