// Документ в окне: из HTML-копии комплекта показывается одна карта (без оглавления и соседних карт) или весь комплект с оглавлением.

import { describe, expect, it } from 'vitest';
import { cardNodes } from './DocPane';

const KIT = `
  <h1>Комплект</h1><p class="banner">Прогон 1</p>
  <nav><a href="#МК">МК</a><a href="#ОК-010">ОК-010</a></nav>
  <h2 id="МК">Маршрутная карта</h2><table><tr><td><a href="#ОК-010">ОК-010</a></td></tr></table>
  <h2 id="ОК-010">Операционная карта ОК-010</h2><p id="note">Переходы</p><table></table>
  <h2 id="ОК-020">Операционная карта ОК-020</h2><p>Конец</p>`;

function kit(): HTMLElement {
  return new DOMParser().parseFromString(KIT, 'text/html').body;
}

const text = (nodes: Element[]): string => nodes.map((n) => n.textContent).join('|');

describe('cardNodes: одна карта из комплекта', () => {
  it('карта — от своего заголовка до следующего; оглавления и строки о прогоне нет', () => {
    const nodes = cardNodes(kit(), 'ОК-010');
    expect(text(nodes)).toBe('Операционная карта ОК-010|Переходы|');
    expect(nodes.some((n) => n.tagName === 'NAV' || n.tagName === 'H1')).toBe(false);
  });

  it('последняя карта идёт до конца; ссылка МК на свою ОК остаётся в карте', () => {
    expect(text(cardNodes(kit(), 'ОК-020'))).toBe('Операционная карта ОК-020|Конец');
    const mk = cardNodes(kit(), 'МК');
    expect(mk.some((n) => n.querySelector('a[href="#ОК-010"]'))).toBe(true);
    expect(text(mk)).not.toContain('Операционная карта');
  });

  it('без карты или с неизвестной — весь комплект с оглавлением, без строки о прогоне', () => {
    for (const anchor of [null, 'ОК-999']) {
      const nodes = cardNodes(kit(), anchor);
      expect(nodes.some((n) => n.tagName === 'NAV')).toBe(true);
      expect(text(nodes)).not.toContain('Прогон 1');
      expect(text(nodes)).toContain('Операционная карта ОК-020');
    }
  });
});
