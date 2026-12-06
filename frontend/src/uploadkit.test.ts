// Свой комплект: вид файла по содержимому (как на сервере), замена файла того же вида, чего не хватает.

import { describe, expect, it } from 'vitest';
import { classifyPicked, csvColumns, kindOf, mergePicked, missingKinds, profileColumns, type Picked } from './uploadkit';

const file = (name: string) => ({ name }) as File;

describe('вид файла', () => {
  it('STEP — по расширению или заголовку ISO-10303-21', () => {
    expect(kindOf('деталь.stp', '')).toBe('step');
    expect(kindOf('model.bin', 'ISO-10303-21;\nHEADER;')).toBe('step');
  });

  it('CSV — по столбцам первой строки, имя файла не важно', () => {
    expect(kindOf('x.csv', '﻿requirement_id,part_id,element_id,parameter\n')).toBe('A02');
    expect(kindOf('x.csv', 'Параметр,Значение\nДеталь,NP-05\n')).toBe('order');
    expect(kindOf('x.csv', 'machine_id,model,equipment_type,available\n')).toBe('A05_01');
    expect(kindOf('x.csv', 'machine_id,timestamp,state\n')).toBe('A08');
    expect(kindOf('x.csv', 'event_id,machine_id,started_at,event_type\n')).toBe('A09');
    expect(kindOf('x.csv', 'a,b,c\n')).toBeNull();
    expect(kindOf('задание.docx', '')).toBe('order');
    expect(kindOf('table.xlsx', '')).toBeNull();
  });

  it('столбцы: BOM и кавычки убраны', () => {
    expect(csvColumns('﻿"requirement_id","part_id"\r\n1,2')).toEqual(['requirement_id', 'part_id']);
  });
});

describe('выбранные файлы', () => {
  it('файл того же вида заменяет прежний; не хватает — обязательных', () => {
    let picked: Picked[] = [{ file: file('a.step'), kind: 'step' }];
    expect(missingKinds(picked)).toEqual(['A02', 'order']);
    picked = mergePicked(picked, [{ file: file('b.step'), kind: 'step' }, { file: file('r.csv'), kind: 'A02' }]);
    expect(picked.map((p) => p.file.name)).toEqual(['b.step', 'r.csv']);
    picked = mergePicked(picked, [{ file: file('o.csv'), kind: 'order' }]);
    expect(missingKinds(picked)).toEqual([]);
  });
});

describe('профиль импорта', () => {
  const profile = '﻿что,было,стало\nстолбец,Обозначение,requirement_id\nстолбец,Элемент,element_id\nстолбец,Параметр,parameter\nвид,Отв.,Сквозное отверстие\n';
  const factory = 'Обозначение;Деталь;Элемент;Вид;Параметр;Номинал\nRQ-01;NP-03;A;Отв.;Диам.;10\n';

  it('профиль узнаётся по первой строке, его переименования столбцов читаются', () => {
    expect(kindOf('профиль.csv', profile)).toBe('profile');
    expect(profileColumns(profile).get('обозначение')).toBe('requirement_id');
  });

  it('заводская таблица («;», русские столбцы) узнаётся только с профилем', () => {
    expect(kindOf('треб.csv', factory)).toBeNull();
    const file = (name: string) => new File([''], name);
    const picked = classifyPicked([
      { file: file('треб.csv'), head: factory, kind: null },
      { file: file('профиль.csv'), head: profile, kind: 'profile' },
    ]);
    expect(picked[0].kind).toBe('A02');
  });
});
