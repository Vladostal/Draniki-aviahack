// Значок проверки данных выбранного комплекта в шапке окна.
// Сервер сверяет CSV требований с моделью STEP и формат файлов сразу при выборе или загрузке комплекта
// (GET /api/kits/<id>/check), ничего не рассчитывая. Расхождений нет — значка нет; есть — красный значок
// с числом ошибок (или жёлтый, если только замечания), щелчок открывает список: что, где и какие значения.
// data-testid: kit-check-open, kit-check, kit-check-item.

import { useEffect, useRef, useState } from 'react';
import type { Api } from '../api';
import { Icon } from '../icons';
import type { KitCheck as Check, KitCheckFinding } from '../types';
import './KitCheck.css';

/** Где искать находку: файл · строка · столбец (пустые части пропускаются). */
export const findingPlace = (item: KitCheckFinding): string => [item.file, item.row, item.column].filter(Boolean).join(' · ');

/** Значок и список расхождений данных выбранного комплекта. */
export function KitCheck({ api, kitId }: { api: Api; kitId: string }) {
  const [check, setCheck] = useState<Check | null>(null);
  const [failed, setFailed] = useState('');
  const [open, setOpen] = useState(false);
  const boxRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setCheck(null);
    setFailed('');
    setOpen(false);
    if (!kitId) return undefined;
    let alive = true;
    api.getKitCheck(kitId).then(
      (result) => { if (alive) setCheck(result); },
      (e: unknown) => { if (alive) setFailed(e instanceof Error ? e.message : String(e)); },
    );
    return () => { alive = false; };
  }, [api, kitId]);

  // Список закрывается щелчком мимо и клавишей Esc
  useEffect(() => {
    if (!open) return undefined;
    const onDown = (e: PointerEvent) => { if (!boxRef.current?.contains(e.target as Node)) setOpen(false); };
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.stopPropagation(); setOpen(false); } };
    document.addEventListener('pointerdown', onDown);
    document.addEventListener('keydown', onKey, true);
    return () => {
      document.removeEventListener('pointerdown', onDown);
      document.removeEventListener('keydown', onKey, true);
    };
  }, [open]);

  if (!failed && (!check || check.findings.length === 0)) return null;
  const errors = failed ? 1 : check?.errors ?? 0;
  const tone = errors ? 'bad' : 'warn';
  const count = failed ? '!' : errors || check?.warnings || 0;
  const title = failed
    ? 'Проверка данных не выполнена'
    : errors ? `Ошибки в данных комплекта: ${errors}` : `Замечания к данным комплекта: ${check?.warnings}`;
  return (
    <div className="menu-box kit-check" ref={boxRef}>
      <button
        type="button" className={`tbtn kc-open ${tone}`} data-testid="kit-check-open" aria-haspopup="dialog" aria-expanded={open}
        title={title} aria-label={title} onClick={() => setOpen(!open)}
      >
        <Icon name="alert" /><b>{count}</b>
      </button>
      {open && (
        <div className="menu kc-list" role="dialog" aria-label="Проверка данных комплекта" data-testid="kit-check">
          <div className="kc-head">
            {failed ? 'Проверка данных не выполнена' : 'Данные комплекта до расчёта'}
            {check && <span>{check.errors} ош. · {check.warnings} замеч.</span>}
          </div>
          {failed && <p className="kc-item bad">{failed}</p>}
          {check?.findings.map((item, i) => (
            <div key={i} className={`kc-item ${item.level === 'error' ? 'bad' : 'warn'}`} data-testid="kit-check-item">
              <Icon name={item.level === 'error' ? 'ban' : 'alert'} />
              <div>
                <p>{item.text}</p>
                {findingPlace(item) && <small>{findingPlace(item)}</small>}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
