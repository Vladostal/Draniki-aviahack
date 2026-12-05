// 3D-вид маршрута: ответ сервера проверяется по форме; без модели (?mock, старый сервер) блока нет.

import { cleanup, render, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Api } from '../../api';
import rerunSample from '../../mock/mock-rerun.json';
import type { RunSummary } from '../../types';
import { isModel, PartStage } from './PartStage';

const run = rerunSample as unknown as RunSummary;

describe('PartStage', () => {
  afterEach(cleanup);

  it('модель узнаётся по сетке, элементам и шагам', () => {
    const mesh = { positions: [0, 0, 0], indices: [0, 0, 0] };
    expect(isModel({ sha256: 'a', bbox: { x: 1, y: 1, z: 1 }, part: mesh, features: [], steps: [] })).toBe(true);
    expect(isModel({ id: 'run', status: 'complete' })).toBe(false);
    expect(isModel(null)).toBe(false);
  });

  it('сервер без модели — вместо 3D подробная карточка (fallback), запрос по прогону', async () => {
    const getModel = vi.fn().mockResolvedValue(null);
    const api = { getModel } as unknown as Api;
    const { container } = render(
      <PartStage api={api} run={run} selectedSeq={null} aside={<p>коротко</p>} fallback={<p data-testid="full">подробно</p>} />,
    );
    await waitFor(() => expect(getModel).toHaveBeenCalledWith('runs', run.id));
    expect(container.querySelector('[data-testid="part-stage"]')).toBeNull();
    expect(container.querySelector('[data-testid="full"]')).not.toBeNull();
    expect(container.textContent).not.toContain('коротко');
  });
});
