// Документы: комплект ТД отдельно, карты по номеру с названием операции, заглушка помечена «заблокирована».

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import rerunSample from '../mock/mock-rerun.json';
import type { DocItem, RunSummary } from '../types';
import { Docs } from './Docs';

const run = rerunSample as unknown as RunSummary;
const doc = (kind: string, name: string, card_id: string | null = null): DocItem => ({ kind, name, card_id, url: `/runs/x/out/${name}` });

describe('Docs', () => {
  afterEach(cleanup);

  it('комплект ТД отдельной ссылкой, повторы по адресу убраны', () => {
    const { container } = render(<Docs docs={run.docs} />);
    expect(screen.getByTestId('doc-main').getAttribute('target')).toBe('_blank');
    expect(container.querySelectorAll('.doc-list li .doc')).toHaveLength(13);
    expect(container.querySelector('.doc.k-ok-tk')?.textContent).toBe('ОК-ТК-100');
    // Сводка A07_02 отдельным цветом не выделяется
    expect(container.querySelector('.doc.k-a07')).toBeNull();
    expect(container.querySelector('.doc-list')?.className).toBe('doc-list');
  });

  it('заблокированная карта помечена, карты по номеру, у карт — название операции', () => {
    const docs = [
      doc('HTML', 'Комплект_ТД.html'), doc('МК', 'МК.docx'),
      doc('ОК', 'ОК-010_OP10.docx', 'ОК-010'), doc('ОК', 'ОК-070_OP75.docx', 'ОК-070'),
      doc('ОК-заглушка', 'ОК-060_ЗАБЛОКИРОВАНО.docx', 'ОК-060'), doc('ОК ТК', 'ОК-ТК-090_OP80.docx', 'ОК-ТК-090'),
      doc('A07_02', 'Сводка_прогноза_A07_02.docx'),
    ];
    const ops = [{ seq: '010', name: 'Подготовка базовых плоскостей' }, { seq: '070', name: 'Снятие заусенцев' }];
    const { container } = render(<Docs docs={docs} ops={ops} />);
    const items = [...container.querySelectorAll('.doc-list li')].map((li) => li.textContent);
    expect(items).toEqual([
      'МК', 'ОК-010Подготовка базовых плоскостей', 'ОК-060 заблокирована', 'ОК-070Снятие заусенцев', 'ОК-ТК-090',
      'Прогноз A07_02',
    ]);
    expect(container.querySelector('.doc.k-blocked')?.textContent).toBe('ОК-060 заблокирована');
    expect(container.querySelector('.doc-list')?.className).toBe('doc-list with-notes');
  });
});
