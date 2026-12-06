// Комплект ТД одним файлом в выбранном формате: сервер собирает .docx из карт прогона по запросу
// (GET <комплект>.docx, адрес HTML-копии комплекта с другим расширением) и при нужде переводит его в PDF,
// Markdown, текст, таблицы CSV или JSON (GET <комплект>.pdf и т. д.). Выбор формата и кнопка — в «Свойствах».
// data-testid: doc-main, doc-error.

import { useState } from 'react';
import { uniqueDocs } from '../format';
import { Icon } from '../icons';
import type { RunSummary } from '../types';

/** Имя файла комплекта при сохранении (Word); в другом формате — с его расширением. */
export const KIT_FILE = 'Комплект_ТД.docx';

/** Форматы комплекта: расширение и подпись в списке. */
const KIT_FORMATS = [
  ['docx', 'Word (.docx)'], ['pdf', 'PDF'], ['md', 'Markdown (.md)'], ['txt', 'Текст (.txt)'],
  ['csv', 'Таблицы CSV'], ['json', 'JSON'],
] as const;
export type KitFormat = (typeof KIT_FORMATS)[number][0];
const FORMAT_KEY = 'cncplan-kit-format';

/** Комплект одним .docx; ошибка — с текстом для технолога. */
export async function fetchKit(url: string, fmt: KitFormat = 'docx'): Promise<Blob> {
  let res: Response;
  try {
    res = await fetch(url, { headers: { Accept: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' } });
  } catch {
    throw new Error('Сервер не отвечает');
  }
  if (res.status === 404) throw new Error('Сервер не умеет собирать комплект: перезапустите его');
  if (!res.ok) throw new Error(`Комплект не собрался: ошибка сервера ${res.status}`);
  const blob = await res.blob();
  // Страница ошибки вместо файла сохраняться не должна: .docx — zip-архив («PK»), PDF начинается с «%PDF»,
  // текстовые форматы — не HTML
  const head = await blob.slice(0, 4).text().catch(() => '');
  if (fmt === 'docx' && !head.startsWith('PK')) throw new Error('Сервер вернул не .docx');
  if (fmt === 'pdf' && head !== '%PDF') throw new Error('Сервер вернул не PDF');
  if (fmt !== 'docx' && fmt !== 'pdf' && head.trimStart().startsWith('<')) throw new Error(`Сервер вернул не ${fmt}`);
  return blob;
}

/** Сохранить файл из памяти под заданным именем. */
function saveBlob(blob: Blob, name: string): void {
  const href = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = href;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(href);
}

/** Сохранённый формат комплекта ТД; нет его или он неизвестен — docx. */
function savedFormat(): KitFormat {
  try {
    const value = localStorage.getItem(FORMAT_KEY);
    return KIT_FORMATS.some(([f]) => f === value) ? (value as KitFormat) : 'docx';
  } catch { return 'docx'; }
}

/** Выбор формата и кнопка «Скачать комплект ТД»; без HTML-копии комплекта в прогоне их нет. Ошибка — строкой рядом. */
export function KitButton({ run }: { run: RunSummary }) {
  const [state, setState] = useState<{ busy: boolean; error: string | null }>({ busy: false, error: null });
  const [fmt, setFmt] = useState<KitFormat>(savedFormat);
  const main = uniqueDocs(run).find((d) => /\.html?$/i.test(d.name)) ?? null;
  if (!main) return null;
  const pick = (next: KitFormat) => {
    setFmt(next);
    try { localStorage.setItem(FORMAT_KEY, next); } catch { /* хранилище недоступно */ }
  };
  const onKit = () => {
    if (state.busy) return;
    setState({ busy: true, error: null });
    fetchKit(main.url.replace(/\.html?$/i, `.${fmt}`), fmt)
      .then((blob) => { saveBlob(blob, KIT_FILE.replace(/\.docx$/, `.${fmt}`)); setState({ busy: false, error: null }); })
      .catch((err: unknown) => setState({ busy: false, error: err instanceof Error ? err.message : String(err) }));
  };
  return (
    <>
      <select className="kit-format" data-testid="doc-format" aria-label="Формат комплекта ТД" value={fmt}
        disabled={state.busy} onChange={(e) => pick(e.target.value as KitFormat)}>
        {KIT_FORMATS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </select>
      <button type="button" className="btn" data-testid="doc-main" disabled={state.busy} aria-busy={state.busy} onClick={onKit}>
        <Icon name="download" />{state.busy ? 'Собираю комплект' : 'Скачать комплект ТД'}
      </button>
      {state.error && <span className="bad" role="alert" data-testid="doc-error">{state.error}</span>}
    </>
  );
}
