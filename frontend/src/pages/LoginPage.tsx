/* LoginPage.tsx — Admin login screen */

import { useState } from 'react';
import { LockKey, User, SignIn, CircleNotch, Eye, EyeSlash } from '@phosphor-icons/react';
import { authApi } from '../api/client';
import { establishSession } from '../api/authSession';

interface LoginPageProps {
    onLoginSuccess: (token: string, role: string) => void;
}

export default function LoginPage({ onLoginSuccess }: LoginPageProps) {
    const [username, setUsername] = useState('');
    const [password, setPassword] = useState('');
    const [showPassword, setShowPassword] = useState(false);
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState<string | null>(null);
    // Step 2 of MFA login: set once the server answers with mfa_required.
    const [mfaToken, setMfaToken] = useState<string | null>(null);
    const [totpCode, setTotpCode] = useState('');

    const handleLogin = async (e: React.FormEvent) => {
        e.preventDefault();
        setError(null);
        setLoading(true);

        try {
            if (mfaToken) {
                const res = await authApi.validateMfa(mfaToken, totpCode);
                establishSession(res.access_token, res.role, username, res.expires_in);
                onLoginSuccess(res.access_token, res.role);
                return;
            }

            const res = await authApi.login(username, password);
            if (res.mfa_required && res.mfa_token) {
                setMfaToken(res.mfa_token);
                setTotpCode('');
                return;
            }
            establishSession(res.access_token, res.role, username, res.expires_in);
            onLoginSuccess(res.access_token, res.role);
        } catch (err: any) {
            setError(err.response?.data?.detail || 'Invalid credentials');
            // A rejected code sends the user back to the start: the challenge
            // token is single-use, so it cannot be retried.
            if (mfaToken && err.response?.status === 401) {
                setMfaToken(null);
                setPassword('');
            }
        } finally {
            setLoading(false);
        }
    };

    const cancelMfa = () => {
        setMfaToken(null);
        setTotpCode('');
        setError(null);
    };

    return (
        <div style={{
            minHeight: '100vh',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            background: 'var(--bg-main)',
            padding: 20
        }}>
            <div style={{
                background: 'var(--bg-card)',
                padding: '40px',
                borderRadius: '16px',
                width: '100%',
                maxWidth: '400px',
                boxShadow: 'var(--shadow)',
                border: '1px solid var(--border)'
            }}>
                <div style={{ textAlign: 'center', marginBottom: 32 }}>
                    <div style={{
                        width: 64, height: 64, borderRadius: 16,
                        background: 'var(--color-primary-bg)', color: 'var(--color-primary)',
                        display: 'flex', alignItems: 'center', justifyContent: 'center',
                        margin: '0 auto 16px'
                    }}>
                        <LockKey size={32} weight="duotone" />
                    </div>
                    <h1 style={{ fontSize: 24, fontWeight: 700, margin: '0 0 8px', color: 'var(--text-main)' }}>
                        LabSecure AI
                    </h1>
                    <p style={{ color: 'var(--text-secondary)', margin: 0 }}>
                        Sign in to access the admin dashboard
                    </p>
                </div>

                <form onSubmit={handleLogin} style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
                    {error && (
                        <div style={{
                            padding: '12px', background: 'var(--color-danger-bg)',
                            color: 'var(--color-danger)', borderRadius: '8px',
                            fontSize: '14px', textAlign: 'center', border: '1px solid var(--color-danger)'
                        }}>
                            {error}
                        </div>
                    )}

                    {mfaToken ? (
                        <div className="form-group">
                            <label className="form-label">Authentication code</label>
                            <p style={{ color: 'var(--text-secondary)', fontSize: 13, margin: '0 0 8px' }}>
                                Enter the 6-digit code from your authenticator app.
                            </p>
                            <input
                                type="text"
                                className="form-input"
                                inputMode="numeric"
                                autoComplete="one-time-code"
                                pattern="[0-9]{6}"
                                maxLength={6}
                                placeholder="000000"
                                style={{ letterSpacing: '0.4em', textAlign: 'center', fontSize: 20 }}
                                value={totpCode}
                                onChange={e => setTotpCode(e.target.value.replace(/\D/g, ''))}
                                autoFocus
                                required
                            />
                            <button
                                type="button"
                                onClick={cancelMfa}
                                style={{
                                    background: 'transparent', border: 'none', padding: '8px 0 0',
                                    color: 'var(--text-tertiary)', cursor: 'pointer', fontSize: 13,
                                }}
                            >
                                Back to sign in
                            </button>
                        </div>
                    ) : (
                    <>
                    <div className="form-group">
                        <label className="form-label">Username</label>
                        <div style={{ position: 'relative' }}>
                            <User size={18} weight="duotone" style={{ position: 'absolute', left: 12, top: 11, color: 'var(--text-tertiary)' }} />
                            <input
                                type="text"
                                className="form-input"
                                style={{ paddingLeft: 40 }}
                                placeholder="Enter username"
                                value={username}
                                onChange={e => setUsername(e.target.value)}
                                required
                            />
                        </div>
                    </div>

                    <div className="form-group">
                        <label className="form-label">Password</label>
                        <div style={{ position: 'relative', display: 'flex', alignItems: 'center' }}>
                            <LockKey size={18} weight="duotone" style={{ position: 'absolute', left: 12, top: 11, color: 'var(--text-tertiary)', pointerEvents: 'none' }} />
                            <input
                                type={showPassword ? 'text' : 'password'}
                                className="form-input"
                                style={{ paddingLeft: 40, paddingRight: 40 }}
                                placeholder="Enter password"
                                value={password}
                                onChange={e => setPassword(e.target.value)}
                                required
                            />
                            <button
                                type="button"
                                onClick={() => setShowPassword(prev => !prev)}
                                title={showPassword ? 'Hide password' : 'Show password'}
                                aria-label={showPassword ? 'Hide password' : 'Show password'}
                                style={{
                                    position: 'absolute',
                                    right: 10,
                                    top: '50%',
                                    transform: 'translateY(-50%)',
                                    background: 'transparent',
                                    border: 'none',
                                    color: 'var(--text-tertiary)',
                                    cursor: 'pointer',
                                    display: 'flex',
                                    alignItems: 'center',
                                    justifyContent: 'center',
                                    padding: 4,
                                }}
                            >
                                {showPassword ? <EyeSlash size={18} weight="duotone" /> : <Eye size={18} weight="duotone" />}
                            </button>
                        </div>
                    </div>
                    </>
                    )}

                    <button
                        type="submit"
                        className="btn btn-primary"
                        style={{ width: '100%', marginTop: 8, height: 44 }}
                        disabled={loading || (Boolean(mfaToken) && totpCode.length !== 6)}
                    >
                        {loading ? <CircleNotch size={18} className="spin" /> : <SignIn size={18} weight="bold" />}
                        {loading ? 'Signing in...' : mfaToken ? 'Verify code' : 'Sign In'}
                    </button>
                </form>
            </div>
        </div>
    );
}
