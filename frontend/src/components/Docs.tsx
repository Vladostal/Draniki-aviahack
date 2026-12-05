// Документы прогона: большая ссылка на HTML-комплект ТД и список остальных файлов обычными ссылками.
// Карты идут по номеру (ОК-010…, затем ОК ТК), рядом — название операции из маршрута, если App его передал.
// Заблокированная карта (kind «ОК-заглушка») — подпись «ОК-060 заблокирована» цветом danger (format.docLabel).
// Источник: clay: index.html 129–134; app.js renderDocs (816–827); uniqueDocs/sortDocs/docLabel/docKindClass — в format.ts.

import type { DocItem, RouteOp } from '../types';
import { docKindClass, docLabel, isBlockedDoc, ruText, sortDocs, uniqueDocs } from '../format';
import { Icon } from '../icons';
import './Docs.css';

export interface DocsProps {
  /** Документы как в RunSummary.docs (повторы по url убирает format.uniqueDocs). */
  docs: DocItem[];
  /** Операции маршрута (RunSummary.route.ops): подпись карты названием операции по номеру позиции. */
  ops?: readonly Pick<RouteOp, 'seq' | 'name'>[] | null;
}

/** Классы ссылки: оттенок по виду (format.docKindClass) — только ОК ТК и заглушка блокировки. */
function docClass(d: DocItem): string {
  const kind = docKindClass(d);
  return kind ? `doc ${kind}` : 'doc';
}

export function Docs({ docs, ops }: DocsProps) {
  const list = uniqueDocs({ docs });
  // Главная ссылка — HTML-комплект со всеми картами, остальные файлы — списком
  const main = list.find((d) => /\.html?$/i.test(d.name));
  const rest = sortDocs(list.filter((d) => d !== main));
  /** Название операции карты: номер позиции — последние три цифры номера карты («ОК-ТК-090» → «090»). */
  const opName = (d: DocItem): string => {
    const seq = /(\d{3})$/.exec(d.card_id || '')?.[1];
    return seq ? ruText(ops?.find((o) => o.seq === seq)?.name) : '';
  };
  return (
    <div className="docs-col">
      <div className="block-head">
        <h2>Документы</h2>
      </div>
      <div className="docs" id="docs" data-testid="docs-list">
        {main && (
          <a className="doc-main" href={main.url} target="_blank" rel="noopener" data-testid="doc-main">
            <Icon name="open" />
            <b>Комплект ТД</b>
          </a>
        )}
        {/* С названиями операций — одна колонка «номер — операция», без них — номера в две колонки */}
        <ul className={ops?.length ? 'doc-list with-notes' : 'doc-list'}>
          {rest.map((d) => {
            // У заглушки подпись уже «ОК-060 заблокирована» (format.docLabel), название операции не нужно
            const note = isBlockedDoc(d) ? '' : opName(d);
            return (
              <li key={d.url}>
                <a className={docClass(d)} href={d.url} title={d.name} data-testid={`doc-${d.name}`}>
                  {docLabel(d)}
                </a>
                {/* Пустая подпись тоже нужна: в сетке «номер — операция» она держит место второй колонки */}
                <span className="doc-note">{note}</span>
              </li>
            );
          })}
        </ul>
      </div>
    </div>
  );
}
