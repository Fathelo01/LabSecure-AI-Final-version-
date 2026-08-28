import React from 'react';
import ReactDOM from 'react-dom/client';
import App from './App';
import './index.css';
import { applyTheme, type ThemeMode } from './components/ThemeToggle';

// Initialize theme synchronously before React renders
const savedTheme = (localStorage.getItem('app_theme') as ThemeMode) || 'system';
applyTheme(savedTheme);

ReactDOM.createRoot(document.getElementById('root')!).render(
    <React.StrictMode>
        <App />
    </React.StrictMode>
);
