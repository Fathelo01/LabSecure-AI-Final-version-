/*
 * authSession.ts — Client-side session state.
 *
 * The access token is held in memory only. It is deliberately NOT written to
 * localStorage: anything in localStorage is readable by any script that gets
 * injected into the page, so a single XSS would hand an attacker a bearer
 * token for the whole access-control system.
 *
 * Durability instead comes from the refresh token, which the server sets as an
 * httpOnly SameSite=Strict cookie that JavaScript cannot read. On a page
 * reload the in-memory token is gone, so `bootstrapSession()` exchanges that
 * cookie for a fresh access token.
 *
 * Role and username are mirrored in localStorage purely to render the UI
 * before the first request completes. They are display hints, never
 * authorization — the server re-checks the role on every call.
 */

const ROLE_KEY = 'admin_role';
const USERNAME_KEY = 'admin_username';

let accessToken: string | null = null;
let expiresAt = 0;

/** Access tokens live 15 minutes server-side; refresh a little early. */
const REFRESH_SKEW_MS = 60 * 1000;

export function establishSession(token: string, role: string, username?: string, expiresInSec = 15 * 60) {
    accessToken = token;
    expiresAt = Date.now() + expiresInSec * 1000;
    localStorage.setItem(ROLE_KEY, role);
    if (username) localStorage.setItem(USERNAME_KEY, username);
}

export function clearSession() {
    accessToken = null;
    expiresAt = 0;
    localStorage.removeItem(ROLE_KEY);
    localStorage.removeItem(USERNAME_KEY);
}

export function getAccessToken(): string | null {
    return accessToken;
}

export function isSessionValid(): boolean {
    return Boolean(accessToken) && Date.now() < expiresAt;
}

export function shouldRefresh(): boolean {
    return Boolean(accessToken) && Date.now() >= expiresAt - REFRESH_SKEW_MS;
}

export function getStoredRole(): 'admin' | 'teacher' {
    return (localStorage.getItem(ROLE_KEY) as 'admin' | 'teacher') || 'admin';
}

export function getStoredUsername(): string | null {
    return localStorage.getItem(USERNAME_KEY);
}

export function getSessionRemainingMs(): number {
    return Math.max(0, expiresAt - Date.now());
}

/**
 * Exchange the httpOnly refresh cookie for a new access token.
 *
 * Concurrent callers share one in-flight request so a burst of 401s on page
 * load produces a single refresh rather than a stampede.
 */
let refreshInFlight: Promise<boolean> | null = null;

export function refreshAccessToken(): Promise<boolean> {
    if (refreshInFlight) return refreshInFlight;

    refreshInFlight = (async () => {
        try {
            const base = import.meta.env.VITE_API_BASE || '';
            const res = await fetch(`${base}/api/auth/refresh`, {
                method: 'POST',
                credentials: 'include', // send the httpOnly refresh cookie
                headers: { 'ngrok-skip-browser-warning': 'true' },
            });
            if (!res.ok) return false;

            const data = await res.json();
            if (!data?.access_token) return false;

            establishSession(data.access_token, data.role, undefined, data.expires_in);
            return true;
        } catch {
            return false;
        } finally {
            refreshInFlight = null;
        }
    })();

    return refreshInFlight;
}

/** Restore a session on app start. Resolves false when the user must log in. */
export function bootstrapSession(): Promise<boolean> {
    if (isSessionValid()) return Promise.resolve(true);
    return refreshAccessToken();
}
