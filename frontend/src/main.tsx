// Точка входа: шрифты офлайн (@fontsource), токены Pitch Kit, общие стили и приложение.

import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';

import '@fontsource/onest/400.css';
import '@fontsource/onest/600.css';
import '@fontsource/onest/700.css';

import './styles/pitchkit/colors.css';
import './styles/pitchkit/palettes.css';
import './styles/theme-dark.css';
import './styles/pitchkit/typography.css';
import './styles/pitchkit/spacing.css';
import './styles/pitchkit/motion.css';
import './styles/pitchkit/bundle.css';
import './styles/global.css';

import App from './App';

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
