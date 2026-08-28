/* ThemeToggle.tsx — Light / Dark / System Mode Controller */

import React, { useEffect, useState } from 'react';
import { SunDim, MoonStars, Desktop } from '@phosphor-icons/react';

export type ThemeMode = 'light' | 'dark' | 'system';

const STORAGE_KEY = 'app_theme';

export function applyTheme(theme: ThemeMode) {
    const isDark =
        theme === 'dark' ||
        (theme === 'system' && window.matchMedia('(prefers-color-scheme: dark)').matches);

    if (isDark) {
        document.documentElement.setAttribute('data-theme', 'dark');
        document.documentElement.style.colorScheme = 'dark';
    } else {
        document.documentElement.setAttribute('data-theme', 'light');
        document.documentElement.style.colorScheme = 'light';
    }
}

export function ThemeToggle({ compact = true }: { compact?: boolean }) {
    const [theme, setTheme] = useState<ThemeMode>(() => {
        if (typeof window !== 'undefined') {
            return (localStorage.getItem(STORAGE_KEY) as ThemeMode) || 'system';
        }
        return 'system';
    });

    useEffect(() => {
        applyTheme(theme);
        localStorage.setItem(STORAGE_KEY, theme);

        if (theme === 'system') {
            const mediaQuery = window.matchMedia('(prefers-color-scheme: dark)');
            const handleChange = () => applyTheme('system');
            mediaQuery.addEventListener('change', handleChange);
            return () => mediaQuery.removeEventListener('change', handleChange);
        }
    }, [theme]);

    return (
        <div
            style={{
                display: 'inline-flex',
                alignItems: 'center',
                background: 'var(--bg-tertiary)',
                border: '1px solid var(--border-primary)',
                borderRadius: 'var(--radius-md)',
                padding: '3px',
                gap: '2px',
                flexShrink: 0,
            }}
            role="radiogroup"
            aria-label="Theme selection"
        >
            <button
                type="button"
                onClick={() => setTheme('light')}
                title="Light mode"
                aria-label="Light mode"
                aria-checked={theme === 'light'}
                style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    padding: '5px 7px',
                    borderRadius: 'var(--radius-sm)',
                    border: 'none',
                    background: theme === 'light' ? 'var(--bg-card)' : 'transparent',
                    color: theme === 'light' ? 'var(--text-primary)' : 'var(--text-tertiary)',
                    boxShadow: theme === 'light' ? 'var(--shadow-sm)' : 'none',
                    cursor: 'pointer',
                    transition: 'all var(--transition-fast)',
                    flexShrink: 0,
                }}
            >
                <SunDim size={16} weight={theme === 'light' ? 'duotone' : 'regular'} />
            </button>

            <button
                type="button"
                onClick={() => setTheme('dark')}
                title="Dark mode"
                aria-label="Dark mode"
                aria-checked={theme === 'dark'}
                style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    padding: '5px 7px',
                    borderRadius: 'var(--radius-sm)',
                    border: 'none',
                    background: theme === 'dark' ? 'var(--bg-card)' : 'transparent',
                    color: theme === 'dark' ? 'var(--text-primary)' : 'var(--text-tertiary)',
                    boxShadow: theme === 'dark' ? 'var(--shadow-sm)' : 'none',
                    cursor: 'pointer',
                    transition: 'all var(--transition-fast)',
                    flexShrink: 0,
                }}
            >
                <MoonStars size={16} weight={theme === 'dark' ? 'duotone' : 'regular'} />
            </button>

            <button
                type="button"
                onClick={() => setTheme('system')}
                title="Auto (matches system theme)"
                aria-label="Auto system mode"
                aria-checked={theme === 'system'}
                style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    padding: '5px 7px',
                    borderRadius: 'var(--radius-sm)',
                    border: 'none',
                    background: theme === 'system' ? 'var(--bg-card)' : 'transparent',
                    color: theme === 'system' ? 'var(--text-primary)' : 'var(--text-tertiary)',
                    boxShadow: theme === 'system' ? 'var(--shadow-sm)' : 'none',
                    cursor: 'pointer',
                    transition: 'all var(--transition-fast)',
                    flexShrink: 0,
                }}
            >
                <Desktop size={16} weight={theme === 'system' ? 'duotone' : 'regular'} />
            </button>
        </div>
    );
}
