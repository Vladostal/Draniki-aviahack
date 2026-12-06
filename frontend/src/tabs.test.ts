// Адрес окна: прогон и вкладка таблиц; старые ссылки с экраном открывают ту же вкладку.

import { describe, expect, it } from 'vitest';
import { DOCK_TABS, hashOf, runFromHash, tabFromHash } from './tabs';

describe('tabs: адрес окна', () => {
  it('прогон и вкладка читаются из адреса', () => {
    expect(runFromHash('#run=20261205T055420-3cde13fc&tab=reqs')).toBe('20261205T055420-3cde13fc');
    expect(tabFromHash('#run=x&tab=reqs')).toBe('reqs');
    // Вкладки «Переходы» больше нет: старая ссылка на неё открывает вкладку по умолчанию
    expect(tabFromHash('#run=x&tab=modes')).toBeNull();
    expect(tabFromHash('#tab=log')).toBe('log');
  });

  it('старая ссылка с экраном открывает вкладку с тем же именем', () => {
    expect(tabFromHash('#run=x&screen=changes')).toBe('changes');
    // Вкладки «Документы» больше нет (документы — в дереве): старая ссылка открывает вкладку по умолчанию
    expect(tabFromHash('#run=x&screen=docs')).toBeNull();
  });

  it('незнакомая вкладка и битый код в адресе не роняют окно', () => {
    expect(tabFromHash('#run=x&tab=nope')).toBeNull();
    expect(tabFromHash('')).toBeNull();
    expect(runFromHash('#run=%E0%A4%A')).toBeUndefined();
    expect(runFromHash('#tab=route')).toBeUndefined();
  });

  it('адрес собирается обратно; вкладок восемь — под клавиши 1–8', () => {
    expect(hashOf('a b', 'reqs')).toBe('#run=a%20b&tab=reqs');
    expect(tabFromHash(hashOf('x', 'control'))).toBe('control');
    expect(DOCK_TABS).toHaveLength(9);
  });
});
