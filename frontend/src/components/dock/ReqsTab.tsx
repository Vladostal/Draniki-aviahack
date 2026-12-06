// Вкладка «Требования»: строки A02 и чем каждая закрыта — элемент STEP, операции, пункт контроля.
// Фильтр: все, не закрытые, связанные с выбранным объектом.

import { useState } from 'react';
import { devText, nominalText, paramText, unitRu } from '../../eng';
import { DASH } from '../../format';
import { useWorkspace } from '../ctx';
import { Ref, Refs, rowState, useReveal } from '../kit';

type Filter = 'all' | 'open' | 'related';

/** Вкладка «Требования»: строки A02 и их покрытие техпроцессом. */
export function ReqsTab() {
  const { eng, sel, focus, select } = useWorkspace();
  const [filter, setFilter] = useState<Filter>('all');
  const ref = useReveal<HTMLDivElement>(JSON.stringify(sel));
  if (!eng) return <p className="empty">Требования появятся после расчёта.</p>;
  const open = eng.requirements.filter((r) => !r.coverage.length);
  const rows = eng.requirements.filter((r) => (
    filter === 'open' ? !r.coverage.length : filter === 'related' ? focus.reqs.has(r.requirement_id) : true
  ));
  const seg = (id: Filter, label: string) => (
    <button type="button" aria-pressed={filter === id} onClick={() => setFilter(id)}>{label}</button>
  );
  return (
    <div className="cols" style={{ gridTemplateColumns: 'minmax(0, 1fr)' }} data-testid="reqs-tab">
      <section>
        <div className="sub-head">
          <span>Требований {eng.requirements.length}, закрыто картами {eng.requirements.length - open.length}</span>
          <span className="grow" />
          <div className="seg">
            {seg('all', 'Все')}{seg('open', `Не закрыты ${open.length}`)}{seg('related', `К выбранному ${focus.reqs.size}`)}
          </div>
        </div>
        <div ref={ref} className="sub-body">
          <table className="grid">
            <thead>
              <tr>
                <th className="fit">Требование</th><th className="fit">Элемент</th><th className="extra">Вид</th><th>Параметр</th>
                <th className="n fit">Номинал</th><th className="n fit">Отклонения</th><th className="fit">Ед.</th><th className="fit extra">Базы</th>
                <th className="fit extra">STEP</th><th className="fit">Операции</th><th className="extra">Закрыто</th><th className="fit">СИ</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const selected = sel.t === 'req' && sel.id === r.requirement_id;
                const state = rowState(selected, focus.reqs.has(r.requirement_id));
                return (
                  <tr key={r.requirement_id} {...state} className={`${state.className}${r.coverage.length ? '' : ' blocked'}`}
                    data-testid={`req-row-${r.requirement_id}`} onClick={() => select({ t: 'req', id: r.requirement_id })}>
                    <td className="c fit">{r.requirement_id}</td>
                    <td className="c fit">{r.element_id}</td>
                    <td className="extra" title={r.locator}>{r.feature_type}</td>
                    <td title={r.note}>{paramText(r.parameter)}</td>
                    <td className="n fit">{nominalText(r)}</td>
                    <td className="n fit">{devText(r)}</td>
                    <td className="fit">{unitRu(r.unit)}</td>
                    <td className="fit extra"><Refs ids={r.bases} to={(id) => ({ t: 'datum', id })} /></td>
                    <td className="fit extra">{r.fid ? <Ref to={{ t: 'feature', id: r.fid }}>{r.fid}</Ref> : DASH}</td>
                    <td className="fit" title={r.coverage.join(', ') || undefined}>
                      {/* Незакрытое требование видно и без столбца «Закрыто» */}
                      {r.ops.length || r.coverage.length ? <Refs ids={r.ops} to={(id) => ({ t: 'op', id })} /> : <span className="bad">не закрыто</span>}
                    </td>
                    <td className="extra" title={r.coverage.join(', ')}>{r.coverage.length ? r.coverage.join(', ') : 'не закрыто'}</td>
                    <td className="fit">{r.measurement_id ? <Ref to={{ t: 'tool', id: r.measurement_id }}>{r.measurement_id}</Ref> : DASH}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {!rows.length && <p className="empty">{filter === 'open' ? 'Все требования закрыты картами.' : 'С выбранным объектом требования не связаны.'}</p>}
        </div>
      </section>
    </div>
  );
}
