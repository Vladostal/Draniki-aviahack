// Баннер ошибки под шапкой: текст и, если есть, хвост stderr под «Подробности».
// Стили .banner — в styles/global.css.

import { Icon } from '../icons';

/** Ошибка для баннера. */
export interface BannerError {
  text: string;
  /** Хвост stderr процесса CLI; пустая строка — без подробностей. */
  tail: string;
}

export interface BannerProps {
  error: BannerError | null;
}

export function Banner({ error }: BannerProps) {
  return (
    <div className="banner" id="banner" role="alert" hidden={!error} data-testid="banner">
      {error && (
        <>
          <Icon name="alert" />
          <div>
            <div>{error.text}</div>
            {error.tail && (
              <details>
                <summary>Подробности</summary>
                <pre>{error.tail}</pre>
              </details>
            )}
          </div>
        </>
      )}
    </div>
  );
}
