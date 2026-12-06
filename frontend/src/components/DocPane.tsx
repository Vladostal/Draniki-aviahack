// Документ прогона в окне: содержание берётся из HTML-копии комплекта и показывается в изолированной области (shadow DOM),
// поэтому стили карт не смешиваются со стилями окна, а скрипты из документа не выполняются.
// anchor — карта внутри комплекта («ОК-040»): показана только она, без оглавления комплекта, строки о прогоне и соседних карт.
// Весь комплект (без anchor) — с оглавлением: ссылки на МК, ОК, ОК ТК, прогноз, вопросы и сводку, оно закреплено сверху.
// Ссылка внутри карты на другую карту (МК → ОК) открывает ту карту через onOpen.
// data-testid: doc-pane (data-state: loading | ready | failed).

import { useEffect, useRef, useState } from 'react';

/** Свойства области документа: адрес, карта внутри комплекта, заголовок и вид файла. */
export interface DocPaneProps {
  url: string;
  anchor: string | null;
  title: string;
  kind?: 'html' | 'pdf';
  /** Щелчок по ссылке на другую карту комплекта: её раздел («ОК-040», «A07_02»). */
  onOpen?: (anchor: string) => void;
}

/**
 * Что показать из комплекта: одну карту — от её заголовка до заголовка следующей, без оглавления (карты выбирают
 * в дереве). Без anchor или если карты нет — весь комплект с оглавлением: по нему переходят к разделам.
 * Строка о прогоне не показывается: прогон назван в строке состояния.
 */
export function cardNodes(body: HTMLElement, anchor: string | null): Element[] {
  const all = [...body.children].filter((el) => !el.classList.contains('banner'));
  const cards = all.filter((el) => el.tagName !== 'NAV');
  const start = anchor ? cards.findIndex((el) => el.id === anchor) : -1;
  if (start < 0) return all;
  return sliceCard(cards, start);
}

/** Одна карта: от её заголовка до следующего заголовка того же уровня. */
function sliceCard(all: Element[], start: number): Element[] {
  const level = all[start].tagName;
  const next = all.findIndex((el, i) => i > start && el.tagName === level && Boolean(el.id));
  return all.slice(start, next < 0 ? all.length : next);
}

/** Элемент документа по id: имена карт содержат кириллицу и дефисы, поэтому поиск без CSS-селектора. */
function byId(root: ShadowRoot, id: string): HTMLElement | null {
  return [...root.querySelectorAll<HTMLElement>('[id]')].find((el) => el.id === id) ?? null;
}

/** Документ в окне: PDF (карта эскизов) — средством просмотра браузера, HTML — текстом в изолированной области. */
export function DocPane({ url, anchor, title, kind = 'html', onOpen }: DocPaneProps) {
  return kind === 'pdf' ? <PdfPane url={url} title={title} /> : <HtmlPane url={url} anchor={anchor} title={title} onOpen={onOpen} />;
}

/** Карта эскизов: PDF показывает сам браузер; если встроенного просмотра нет — ссылка на файл. */
function PdfPane({ url, title }: { url: string; title: string }) {
  return (
    <div className="doc-frame pdf" data-testid="doc-pane" data-state="ready" data-kind="pdf" aria-label={title}>
      <object data={url} type="application/pdf" aria-label={title}>
        <p className="empty">
          Браузер не показывает PDF внутри окна. <a className="link" href={url} target="_blank" rel="noreferrer">Открыть «{title}» в новой вкладке</a>
        </p>
      </object>
    </div>
  );
}

/** Пауза перед повторной попыткой загрузки, мс. */
const RETRY_MS = 1000;

/** Карта или весь комплект из HTML-копии комплекта в shadow DOM. */
function HtmlPane({ url, anchor, title, onOpen }: Omit<DocPaneProps, 'kind'>) {
  const hostRef = useRef<HTMLDivElement>(null);
  /** Разобранный комплект: из него берётся показанная карта. */
  const kitRef = useRef<HTMLElement | null>(null);
  const openRef = useRef(onOpen);
  openRef.current = onOpen;
  const [state, setState] = useState<'loading' | 'ready' | 'failed'>('loading');
  /** Номер попытки: кнопка «Повторить» запускает загрузку заново. */
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return undefined;
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    setState('loading');
    // Сервер мог перезапускаться в момент щелчка: одна повторная попытка через секунду, затем кнопка «Повторить»
    const load = (left: number): void => { fetch(url).then((res) => (res.ok ? res.text() : Promise.reject(new Error(String(res.status))))).then(
      (text) => {
        if (!alive) return;
        const parsed = new DOMParser().parseFromString(text, 'text/html');
        parsed.querySelectorAll('script, iframe, object, embed, link').forEach((el) => el.remove());
        const root = host.shadowRoot ?? host.attachShadow({ mode: 'open' });
        const styles = [...parsed.querySelectorAll('style')].map((s) => s.textContent ?? '').join('\n');
        // Стили документа написаны для страницы: body → корень области
        // Оглавление всего комплекта закреплено сверху: к разделам можно перейти из любого места
        const toc = 'nav{position:sticky;top:0;z-index:1;background:#fff;padding:8px 0;border-bottom:1px solid #d0d4da;line-height:1.9}h1,h2,h3{scroll-margin-top:56px}';
        root.innerHTML = `<style>:host{display:block;background:#fff;color:#1d1d1f}${styles.replace(/\bbody\b/g, '.doc-body')}${toc}</style><div class="doc-body"></div>`;
        kitRef.current = parsed.body;
        // Ссылка внутри карты: на место в ней же — прокрутка, на другую карту — открыть её; адрес окна не меняется
        root.addEventListener('click', (e) => {
          const link = (e.target as HTMLElement | null)?.closest?.('a');
          const href = link?.getAttribute('href') ?? '';
          if (!link) return;
          e.preventDefault();
          if (!href.startsWith('#')) return;
          const id = decodeURIComponent(href.slice(1));
          const here = byId(root, id);
          if (here) here.scrollIntoView?.({ block: 'start' });
          else openRef.current?.(id);
        });
        setState('ready');
      },
      () => {
        if (!alive) return;
        if (left > 0) timer = setTimeout(() => load(left - 1), RETRY_MS);
        else setState('failed');
      },
    ); };
    load(1);
    return () => { alive = false; clearTimeout(timer); };
  }, [url, attempt]);

  // Показанная карта: после загрузки и при смене карты — только её раздел, с начала
  useEffect(() => {
    const host = hostRef.current;
    const body = host?.shadowRoot?.querySelector('.doc-body');
    if (state !== 'ready' || !host || !body || !kitRef.current) return;
    body.replaceChildren(...cardNodes(kitRef.current, anchor).map((n) => document.importNode(n, true)));
    host.parentElement?.scrollTo?.({ top: 0 });
  }, [state, anchor]);

  return (
    <div className="doc-frame" data-testid="doc-pane" data-state={state} aria-label={title}>
      {state === 'loading' && <p className="empty">Загружаю документ…</p>}
      {state === 'failed' && (
        <p className="empty doc-failed">
          Сервер не отдал документ.
          <button type="button" className="btn" data-testid="doc-retry" onClick={() => setAttempt((n) => n + 1)}>Повторить</button>
        </p>
      )}
      <div ref={hostRef} hidden={state !== 'ready'} />
    </div>
  );
}
