// Вкладка «Контроль»: строки ОК технического контроля — что измеряем, допуск, чем и пригодно ли средство измерений.

import { cardSel, paramText } from '../../eng';
import { DASH, ruText } from '../../format';
import { useWorkspace } from '../ctx';
import { Icon } from '../../icons';
import { Ref, Val, rowState, useReveal } from '../kit';

/** Вкладка «Контроль»: пункты ОК технического контроля. */
export function ControlTab() {
  const { run, eng, sel, focus, select } = useWorkspace();
  const ref = useReveal<HTMLDivElement>(JSON.stringify(sel));
  const card = eng?.inspection ?? null;
  if (!card) return <p className="empty">ОК технического контроля в прогоне нет.</p>;
  const cardDoc = cardSel(run, card.card_id);
  const unfit = card.lines.filter((l) => l.instrument_ok === false).length;
  return (
    <div className="cols" style={{ gridTemplateColumns: 'minmax(0, 1fr)' }} data-testid="control-tab">
      <section>
        <div className="sub-head">
          <span><Ref to={{ t: 'op', id: card.seq }}>{card.card_id}</Ref></span>
          {card.machine && <span title="Рабочее место контроля"><Ref to={{ t: 'machine', id: card.machine }}>{card.machine}</Ref></span>}
          <span>Тпз <Val q={card.t_pz} unit /></span>
          <span>Тшт <Val q={card.t_sht} unit /></span>
          {unfit > 0 && <span className="bad">средство измерений не пригодно: {unfit}</span>}
          <span className="grow" />
          {cardDoc && <button type="button" className="btn" data-testid="control-open-card" onClick={() => select(cardDoc)}><Icon name="file" />Открыть карту</button>}
        </div>
        <div ref={ref} className="sub-body">
          <table className="grid">
            <thead>
              <tr>
                <th className="fit">П.</th><th className="fit">Требование</th><th>Элемент</th><th>Параметр</th><th className="fit">Допуск</th>
                <th className="extra">Метод</th><th className="fit">СИ</th><th className="fit extra">Пригодность СИ</th><th className="extra">Результат</th>
              </tr>
            </thead>
            <tbody>
              {card.lines.map((l) => {
                const selected = sel.t === 'req' && sel.id === l.requirement_id;
                return (
                  <tr key={l.line_no} {...rowState(selected, focus.reqs.has(l.requirement_id))}
                    onClick={() => select({ t: 'req', id: l.requirement_id })}>
                    <td className="c fit">{l.line_no}</td>
                    <td className="c fit">{l.requirement_id}</td>
                    <td title={l.element_label ?? undefined}>{l.element_label ?? l.element_id ?? DASH}</td>
                    <td>{paramText(l.parameter)}</td>
                    <td className="n fit">{ruText(l.criterion_text)}</td>
                    <td className="extra" title={ruText(l.method)}>{ruText(l.method)}</td>
                    <td className="fit">{l.instrument_id ? <Ref to={{ t: 'tool', id: l.instrument_id }}>{l.instrument_id}</Ref> : DASH}</td>
                    <td className={`fit extra ${l.instrument_ok === false ? 'bad' : ''}`} title={ruText(l.instrument_note)}>
                      {l.instrument_ok === null ? DASH : l.instrument_ok ? 'пригодно' : 'не пригодно'}
                    </td>
                    <td className="extra">{l.result}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
