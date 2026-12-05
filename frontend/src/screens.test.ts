import { describe, expect, it } from 'vitest';
import { SCREENS, screenFromHash } from './screens';

describe('screenFromHash', () => {
  it('четыре экрана в порядке вкладок', () => {
    expect(SCREENS.map((s) => s.id)).toEqual(['run', 'route', 'changes', 'docs']);
  });

  it('читает экран из адреса', () => {
    expect(screenFromHash('#run=x&screen=docs')).toBe('docs');
    expect(screenFromHash('#screen=route')).toBe('route');
  });

  it('старые вкладки ведут на экран, где лежит их блок', () => {
    expect(screenFromHash('#run=x&screen=forecast')).toBe('route');
    expect(screenFromHash('#run=x&screen=history')).toBe('changes');
  });

  it('неизвестный экран и служебные имена дают null', () => {
    expect(screenFromHash('#run=x&screen=nope')).toBeNull();
    expect(screenFromHash('#run=x&screen=constructor')).toBeNull();
    expect(screenFromHash('')).toBeNull();
  });
});
