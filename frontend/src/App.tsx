/* App.tsx — Root Application with Router, Layout, and Role-Based Access */

import { BrowserRouter, Routes, Route, NavLink, useLocation, Navigate, useNavigate } from 'react-router-dom';
import { useState, useEffect, useCallback, Component } from 'react';
import type { ErrorInfo, ReactNode } from 'react';
import {
    SquaresFour, VideoCamera, LockSimpleOpen, Scroll, Pulse,
    Door, UsersThree, CalendarCheck, Key, UserPlus,
    WarningOctagon, UserGear, List, LockKey, X
} from '@phosphor-icons/react';
import { IconContext } from '@phosphor-icons/react';
import { authApi, emergencyApi } from './api/client';
import { MOCK_ENABLED } from './api/mock';
import { ConfirmHost, confirmDialog } from './components/ui/ConfirmDialog';
import { ToastHost } from './components/ui/Toast';
import { bootstrapSession, clearSession, getStoredRole, isSessionValid } from './api/authSession';
import type { SystemState } from './api/types';
import { ThemeToggle } from './components/ThemeToggle';

import {
    Dashboard, InsightsDashboard, UsersPage, SchedulePage, PermissionsPage,
    EventsPage, GuestsPage, CameraHealthPage, EmergencyPage, RoomsPage,
    LoginPage, AdminsPage, DoorSimulationPage, DoorRoomPage,
} from './pages';

type UserRole = 'admin' | 'teacher';

function useIsNarrow() {
    const [narrow, setNarrow] = useState(() =>
        typeof window !== 'undefined' && window.matchMedia('(max-width: 520px)').matches
    );
    useEffect(() => {
        const mq = window.matchMedia('(max-width: 520px)');
        const handler = () => setNarrow(mq.matches);
        mq.addEventListener('change', handler);
        return () => mq.removeEventListener('change', handler);
    }, []);
    return narrow;
}

// Pages teachers can access
const TEACHER_ALLOWED_PATHS = ['/schedule'];

const navItems = [
    {
        section: 'Monitoring', items: [
            { path: '/', label: 'Dashboard', icon: SquaresFour },
            { path: '/feed', label: 'Camera Feed', icon: VideoCamera },
            { path: '/doors', label: 'Door Simulation', icon: LockSimpleOpen },
            { path: '/events', label: 'Event Log', icon: Scroll },
            { path: '/cameras', label: 'Camera Health', icon: Pulse },
        ]
    },
    {
        section: 'Management', items: [
            { path: '/rooms', label: 'Rooms', icon: Door },
            { path: '/users', label: 'Users', icon: UsersThree },
            { path: '/schedule', label: 'Schedules', icon: CalendarCheck },
            { path: '/permissions', label: 'Permissions', icon: Key },
            { path: '/guests', label: 'Guest Access', icon: UserPlus },
        ]
    },
    {
        section: 'System', items: [
            { path: '/emergency', label: 'Emergency Control', icon: WarningOctagon },
            { path: '/admins', label: 'Admin Accounts', icon: UserGear },
        ]
    },
];

function AccessRestricted() {
    return (
        <div style={{
            display: 'flex', flexDirection: 'column', alignItems: 'center',
            justifyContent: 'center', padding: '80px 20px', textAlign: 'center',
        }}>
            <div style={{
                width: 80, height: 80, borderRadius: '50%',
                background: 'var(--color-danger-bg)', color: 'var(--color-danger)',
                display: 'flex', alignItems: 'center', justifyContent: 'center',
                marginBottom: 24,
            }}>
                <LockKey size={36} />
            </div>
            <h2 style={{ margin: '0 0 8px', color: 'var(--text-main)', fontSize: 22 }}>
                Access Restricted
            </h2>
            <p style={{ color: 'var(--text-secondary)', fontSize: 14, maxWidth: 400, margin: 0, lineHeight: 1.5 }}>
                You don't have permission to view this section.
                Please contact an administrator if you need access.
            </p>
        </div>
    );
}

function Sidebar({ role, isOpen, onClose }: { role: UserRole; isOpen: boolean; onClose: () => void }) {
    return (
        <aside className={`sidebar ${isOpen ? 'open' : ''}`}>
            <div className="sidebar-header">
                <div className="sidebar-logo">LS</div>
                <div style={{ flex: 1 }}>
                    <div className="sidebar-title">LabSecure AI</div>
                </div>
                <button
                    className="menu-close-btn"
                    onClick={onClose}
                    aria-label="Close menu"
                >
                    <X size={20} />
                </button>
            </div>
            <nav className="sidebar-nav">
                {navItems.map(section => {
                    const items = section.items.filter(
                        item => role !== 'teacher' || TEACHER_ALLOWED_PATHS.includes(item.path)
                    );
                    if (items.length === 0) return null;
                    return (
                        <div key={section.section}>
                            <div className="nav-section-label">{section.section}</div>
                            {items.map(item => (
                                <NavLink
                                    key={item.path}
                                    to={item.path}
                                    end={item.path === '/'}
                                    className={({ isActive }) => `nav-item ${isActive ? 'active' : ''}`}
                                    onClick={onClose}
                                >
                                    <item.icon size={20} />
                                    {item.label}
                                </NavLink>
                            ))}
                        </div>
                    );
                })}
            </nav>
        </aside>
    );
}

function PageTitle({ compact }: { compact?: boolean }) {
    const location = useLocation();
    const doorRoomMatch = location.pathname.match(/^\/doors\/([^/]+)$/);
    const titles: Record<string, string> = {
        '/': compact ? 'Dashboard' : 'Security Dashboard',
        '/feed': 'Camera Feed',
        '/events': compact ? 'Events' : 'Event Log Center',
        '/cameras': compact ? 'Cameras' : 'Camera & Network Health',
        '/rooms': compact ? 'Rooms' : 'Room Management',
        '/doors': 'Door Simulation',
        '/users': compact ? 'Users' : 'User Management',
        '/schedule': compact ? 'Schedules' : 'Access Schedules',
        '/permissions': compact ? 'Permissions' : 'Permission Matrix',
        '/guests': 'Guest Access',
        '/emergency': compact ? 'Emergency' : 'Emergency Control',
        '/admins': compact ? 'Admins' : 'Admin Accounts',
    };
    if (doorRoomMatch) {
        return <>Room Door</>;
    }
    return <>{titles[location.pathname] || 'LabSecure AI v2'}</>;
}

/** Wraps a page with access check — if teacher, show restricted */
function Guarded({ children, role }: { children: React.ReactNode; role: UserRole }) {
    if (role === 'teacher') return <AccessRestricted />;
    return <>{children}</>;
}

/** Redirect teachers away from pages they cannot access */
function TeacherRouteGuard({ role, children }: { role: UserRole; children: React.ReactNode }) {
    const location = useLocation();
    if (role === 'teacher' && !TEACHER_ALLOWED_PATHS.includes(location.pathname)) {
        return <Navigate to="/schedule" replace />;
    }
    return <>{children}</>;
}

// ── Global Error Boundary ──────────────────────────────────
interface ErrorBoundaryState { hasError: boolean; error: Error | null; }

class AppErrorBoundary extends Component<{ children: ReactNode }, ErrorBoundaryState> {
    constructor(props: { children: ReactNode }) {
        super(props);
        this.state = { hasError: false, error: null };
    }

    static getDerivedStateFromError(error: Error): ErrorBoundaryState {
        return { hasError: true, error };
    }

    componentDidCatch(error: Error, info: ErrorInfo) {
        console.error('[LabSecure] Unhandled render error:', error, info);
    }

    render() {
        if (this.state.hasError) {
            return (
                <div style={{
                    display: 'flex', flexDirection: 'column', alignItems: 'center',
                    justifyContent: 'center', minHeight: '100vh', padding: '40px 20px',
                    textAlign: 'center', background: 'var(--bg-main, #0f1117)',
                    color: 'var(--text-main, #f0f0f0)',
                }}>
                    <div style={{
                        width: 72, height: 72, borderRadius: '50%', marginBottom: 24,
                        background: 'rgba(239,68,68,0.15)', display: 'flex',
                        alignItems: 'center', justifyContent: 'center', fontSize: 32,
                    }}>⚠️</div>
                    <h2 style={{ margin: '0 0 8px', fontSize: 22 }}>Something went wrong</h2>
                    <p style={{ color: 'var(--text-secondary, #999)', maxWidth: 420, marginBottom: 28, lineHeight: 1.5 }}>
                        {this.state.error?.message || 'An unexpected error occurred in the UI.'}
                    </p>
                    <button
                        onClick={() => window.location.reload()}
                        style={{
                            padding: '10px 28px', borderRadius: 8, border: 'none',
                            background: 'var(--color-primary, #6366f1)', color: '#fff',
                            fontSize: 14, fontWeight: 600, cursor: 'pointer',
                        }}
                    >
                        Reload page
                    </button>
                </div>
            );
        }
        return this.props.children;
    }
}

function AppContent() {
    const navigate = useNavigate();
    const [isAuthenticated, setIsAuthenticated] = useState(isSessionValid);
    // The access token lives in memory, so a reload starts with no session and
    // we exchange the httpOnly refresh cookie for one before deciding to show
    // the login screen.
    const [isBooting, setIsBooting] = useState(!isSessionValid());
    const [role, setRole] = useState<UserRole>(getStoredRole);
    const [emergency, setEmergency] = useState<SystemState | null>(null);
    const [isSidebarOpen, setIsSidebarOpen] = useState(false);
    const isNarrow = useIsNarrow();

    useEffect(() => {
        let cancelled = false;
        if (!isBooting) return;

        bootstrapSession()
            .then((restored) => {
                if (cancelled) return;
                if (restored) {
                    setRole(getStoredRole());
                    setIsAuthenticated(true);
                }
            })
            .finally(() => {
                if (!cancelled) setIsBooting(false);
            });

        return () => { cancelled = true; };
    }, [isBooting]);

    useEffect(() => {
        if (!isAuthenticated) return;
        const check = () => emergencyApi.status().then(setEmergency).catch(() => { });
        check();
        const interval = setInterval(check, 60000);
        return () => clearInterval(interval);
    }, [isAuthenticated]);

    const handleLogout = async () => {
        const confirmed = await confirmDialog({
            title: 'Log out?',
            message: 'Are you sure you want to end your session?',
            confirmLabel: 'Log out',
            cancelLabel: 'Stay signed in',
            danger: true,
        });
        if (!confirmed) return;
        // Tell the server first so the refresh token is actually revoked —
        // clearing local state alone would leave it usable for 7 days.
        try {
            await authApi.logout();
        } catch {
            /* Already invalid server-side; clear locally regardless. */
        }
        clearSession();
        setIsAuthenticated(false);
    };

    if (isBooting) {
        return (
            <div className="app-booting" role="status" aria-live="polite">
                Restoring session…
            </div>
        );
    }

    if (!isAuthenticated) {
        return <LoginPage onLoginSuccess={(_token, loginRole) => {
            setRole(loginRole as UserRole);
            setIsAuthenticated(true);
            if (loginRole === 'teacher') {
                navigate('/schedule', { replace: true });
            }
        }} />;
    }

    return (
        <div className="app-layout">
            {isSidebarOpen && (
                <div className="sidebar-overlay" onClick={() => setIsSidebarOpen(false)} />
            )}
            <Sidebar role={role} isOpen={isSidebarOpen} onClose={() => setIsSidebarOpen(false)} />
            <main className="main-content">
                {emergency?.emergency_lock && (
                    <div className="emergency-banner">
                        <WarningOctagon size={18} weight="duotone" />
                        EMERGENCY LOCKDOWN ACTIVE — All access revoked
                    </div>
                )}
                <header className="top-bar">
                    <div className="top-bar-left" style={{ display: 'flex', alignItems: 'center' }}>
                        <button className="menu-toggle-btn" onClick={() => setIsSidebarOpen(true)} aria-label="Open menu">
                            <List size={22} weight="bold" />
                        </button>
                        <h1 className="top-bar-title"><PageTitle compact={isNarrow} /></h1>
                    </div>
                    <div className="top-bar-right" style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
                        <ThemeToggle compact={isNarrow} />
                        {MOCK_ENABLED && (
                            <select
                                value={role}
                                onChange={(e) => {
                                    const next = e.target.value as UserRole;
                                    localStorage.setItem('admin_role', next);
                                    setRole(next);
                                }}
                                title="Mock mode: switch role"
                                style={{
                                    padding: '4px 8px', borderRadius: 6, fontSize: 13,
                                    border: '1px dashed var(--color-primary)', background: 'var(--bg-card)',
                                    color: 'var(--text-main)', cursor: 'pointer',
                                }}
                            >
                                <option value="admin">🔑 Admin (mock)</option>
                                <option value="teacher">👩‍🏫 Teacher (mock)</option>
                            </select>
                        )}
                        <span className={`badge top-bar-role-badge ${role === 'teacher' ? 'badge-warning' : 'badge-success'}`}>
                            {role === 'teacher' ? '👩‍🏫 Teacher' : '🔑 Admin'}
                        </span>
                        <span className="badge badge-success top-bar-status-badge">
                            <span className="status-dot online" />
                            System Online
                        </span>
                        <button className="btn btn-ghost btn-sm top-bar-logout" onClick={handleLogout} style={{ color: 'var(--color-danger)' }}>
                            Logout
                        </button>
                    </div>
                </header>
                <div className="page-content">
                    <TeacherRouteGuard role={role}>
                    <Routes>
                        <Route path="/" element={
                            role === 'teacher'
                                ? <Navigate to="/schedule" replace />
                                : <Guarded role={role}><InsightsDashboard /></Guarded>
                        } />
                        <Route path="/feed" element={<Guarded role={role}><Dashboard /></Guarded>} />
                        <Route path="/rooms" element={<Guarded role={role}><RoomsPage /></Guarded>} />
                        <Route path="/users" element={<Guarded role={role}><UsersPage /></Guarded>} />
                        <Route path="/schedule" element={<SchedulePage role={role} />} />
                        <Route path="/permissions" element={<Guarded role={role}><PermissionsPage /></Guarded>} />
                        <Route path="/events" element={<Guarded role={role}><EventsPage /></Guarded>} />
                        <Route path="/guests" element={<Guarded role={role}><GuestsPage /></Guarded>} />
                        <Route path="/cameras" element={<Guarded role={role}><CameraHealthPage /></Guarded>} />
                        <Route path="/emergency" element={<Guarded role={role}><EmergencyPage /></Guarded>} />
                        <Route path="/admins" element={<Guarded role={role}><AdminsPage /></Guarded>} />
                        <Route path="/doors" element={<Guarded role={role}><DoorSimulationPage /></Guarded>} />
                        <Route path="/doors/:roomId" element={<Guarded role={role}><DoorRoomPage /></Guarded>} />
                    </Routes>
                    </TeacherRouteGuard>
                </div>
            </main>
        </div>
    );
}

export default function App() {
    return (
        <AppErrorBoundary>
            <IconContext.Provider value={{ weight: 'duotone', size: 20 }}>
                <BrowserRouter>
                    <AppContent />
                    <ConfirmHost />
                    <ToastHost />
                </BrowserRouter>
            </IconContext.Provider>
        </AppErrorBoundary>
    );
}
