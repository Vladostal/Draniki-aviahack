// Сообщение об ошибке над строкой состояния: текст и, если есть, хвост stderr под «Подробности».
// Стили .banner — в styles/app.css.

import { Icon } from '../icons';

/** Ошибка для баннера. */
export interface BannerError {
  text: string;
  /** Хвост stderr процесса CLI; пустая строка — без подробностей. */
  tail: string;
}

/** Свойства баннера: ошибка (null — скрыт) и закрытие. */
export interface BannerProps {
  error: BannerError | null;
  onClose?: () => void;
}

/** Баннер ошибки над строкой состояния. */
export function Banner({ error, onClose }: BannerProps) {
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
          {onClose && (
            <button type="button" className="btn flat ibtn" aria-label="Скрыть сообщение" title="Скрыть сообщение" onClick={onClose}>
              <Icon name="close" />
            </button>
          )}
        </>
      )}
    </div>
  );
}
