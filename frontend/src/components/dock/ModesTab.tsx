// Вкладка «Переходы»: все переходы техпроцесса с оснасткой и режимами в одной таблице, по операциям.
// У числа режима в подсказке — правило выбора и строки справочников; подробно — в «Свойствах» перехода.

import { DASH } from '../../format';
import { useWorkspace } from '../ctx';
import { Ref, Val, rowState, useReveal } from '../kit';

export function ModesTab() {
  const { eng, sel, focus, select } = useWorkspace();
  const ref = useReveal<HTMLDivElement>(JSON.stringify(sel));
  if (!eng) return <p className="empty">Переходы появятся после расчёта.</p>;
  const ops = eng.ops.filter((op) => op.transitions.length > 0);
  if (!ops.length) return <p className="empty">В маршруте нет операций с переходами.</p>;
  return (
    <div ref={ref} className="sub-body" data-testid="modes-tab">
      <table className="grid">
        <thead>
          <tr>
            <th className="fit">№</th><th className="main">Переход</th><th className="fit">Инструмент</th><th className="fit extra">Державка</th>
            <th className="fit extra">Приспособление</th><th className="fit">Режим</th><th className="n fit">n, об/мин</th>
            <th className="n fit">F, мм/мин</th><th className="n fit">ap, мм</th><th className="n fit extra">Проходы</th>
            <th className="n fit extra">vc, м/мин</th><th className="n fit extra">f, мм/об</th>
          </tr>
        </thead>
        {ops.map((op) => (
          <tbody key={op.seq}>
            <tr
              className={`grp pick${focus.seqs.has(op.seq) ? ' rel' : ''}`} aria-selected={sel.t === 'op' && sel.id === op.seq}
              onClick={() => select({ t: 'op', id: op.seq })}
            >
              <td colSpan={12}>
                <span className="c">{op.seq}</span> {op.name}
                <span className="dim">{op.machine_id ?? 'станок не назначен'}{op.card_id ? ` · ${op.card_id}` : ''}</span>
              </td>
            </tr>
            {op.transitions.map((tr) => {
              const m = tr.mode;
              const selected = sel.t === 'tr' && sel.op === op.seq && sel.id === tr.tr_no;
              return (
                <tr key={tr.tr_no} {...rowState(selected, false)} data-testid={`tr-row-${op.seq}-${tr.tr_no}`}
                  onClick={() => select({ t: 'tr', op: op.seq, id: tr.tr_no })}>
                  <td className="c fit">{Number(tr.tr_no) || tr.tr_no}</td>
                  <td title={tr.text}>{tr.text}</td>
                  <td className="fit">{tr.tool_id ? <Ref to={{ t: 'tool', id: tr.tool_id }}>{tr.tool_id}</Ref> : DASH}</td>
                  <td className="fit extra">{tr.holder_id ? <Ref to={{ t: 'tool', id: tr.holder_id }}>{tr.holder_id}</Ref> : DASH}</td>
                  <td className="fit extra">{tr.fixture_ids.map((id) => <Ref key={id} to={{ t: 'tool', id }}>{id}</Ref>)}</td>
                  <td className="c fit">{m?.cutting_resource_id ?? DASH}</td>
                  <td className="n fit"><Val q={m?.n} digits={0} /></td>
                  <td className="n fit"><Val q={m?.F} digits={0} /></td>
                  <td className="n fit"><Val q={m?.ap} digits={3} /></td>
                  <td className="n fit extra">{m?.passes ?? DASH}</td>
                  <td className="n fit extra"><Val q={m?.derived.vc} digits={1} /></td>
                  <td className="n fit extra"><Val q={m?.derived.f_rev} digits={3} /></td>
                </tr>
              );
            })}
          </tbody>
        ))}
      </table>
    </div>
  );
}
