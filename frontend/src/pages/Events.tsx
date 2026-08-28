/* Events.tsx — Event Log Center with filtering */

import { useState, useEffect, useRef } from 'react';
import {
    Scroll, Funnel, DownloadSimple, ArrowsClockwise,
    ShieldCheck, ShieldSlash, UserMinus, WarningOctagon, Broadcast, LockKey,
    UserPlus, Clock, VideoCamera, CalendarCheck, PencilSimple, Trash, User, Door
} from '@phosphor-icons/react';
import { eventsApi } from '../api/client';
import type { SystemEvent, EventStats } from '../api/types';

const eventIcons: Record<string, any> = {
    access_granted: ShieldCheck, access_denied: ShieldSlash, unknown_face: UserMinus,
    anomaly_alert: WarningOctagon, camera_heartbeat: Broadcast,
    emergency_lock: LockKey, emergency_unlock: LockKey,
    guest_registered: UserPlus, guest_expired: Clock, guest_revoked: Trash,
    role_change: ShieldCheck,
    user_created: UserPlus, user_updated: PencilSimple, user_deleted: UserMinus,
    camera_added: VideoCamera, camera_updated: PencilSimple, camera_deleted: Trash,
    permission_granted: ShieldCheck, permission_updated: PencilSimple, permission_revoked: ShieldSlash,
    schedule_created: CalendarCheck, schedule_updated: PencilSimple, schedule_deleted: Trash,
    room_created: Door, room_updated: PencilSimple, room_deleted: Trash,
    admin_created: UserPlus, admin_deleted: UserMinus,
    admin_login: User, admin_login_failed: ShieldSlash,
    face_enrolled: UserPlus,
    door_locked: LockKey, door_unlocked: Door,
    sim_clock_set: Clock, sim_clock_reset: Clock,
};

const severityClass: Record<string, string> = {
    info: 'info', warning: 'warning', critical: 'critical',
};

/** Build a human-readable description from event type + details */
function describeEvent(event: SystemEvent): string {
    const d = event.details || {};
    switch (event.type) {
        case 'user_created':
            return `User "${d.name || '?'}" created with role ${d.role || '?'}`;
        case 'user_updated':
            return `User "${d.name || '?'}" updated` +
                (d.active !== undefined ? ` (active: ${d.active})` : '');
        case 'user_deleted':
            return `User "${d.name || '?'}" deleted` + (d.role ? ` (role: ${d.role})` : '');
        case 'role_change':
            return `User "${d.name || '?'}" role changed to ${d.new_role || '?'}`;
        case 'camera_added':
            return `Camera "${d.name || '?'}" added (${d.type || '?'})`;
        case 'camera_updated':
            return `Camera "${d.name || '?'}" updated`;
        case 'camera_deleted':
            return `Camera "${d.name || '?'}" removed`;
        case 'admin_created':
            return `Admin/Teacher account "${d.username || '?'}" created by ${d.created_by || '?'}`;
        case 'admin_deleted':
            return `Admin/Teacher account "${d.username || '?'}" deleted by ${d.deleted_by || '?'}`;
        case 'admin_login':
            return `Login successful for "${d.username || '?'}"` + (d.role ? ` (${d.role})` : '');
        case 'admin_login_failed':
            return `Login failed for "${d.username || '?'}"`;
        case 'face_enrolled':
            return `Face enrolled for ${d.subject || 'user'} "${d.name || '?'}"` +
                (d.embedding_dim ? ` (${d.embedding_dim}-dim)` : '');
        case 'door_locked':
            return `Door locked` + (d.room_name ? ` — ${d.room_name}` : '') +
                (d.reason ? ` (${d.reason})` : '');
        case 'door_unlocked':
            return `Door unlocked` + (d.room_name ? ` — ${d.room_name}` : '') +
                (d.reason ? ` (${d.reason})` : '');
        case 'sim_clock_set':
            return `Simulation clock set to ${d.date || '?'} ${String(d.hour ?? 0).padStart(2, '0')}:${String(d.minute ?? 0).padStart(2, '0')}`;
        case 'sim_clock_reset':
            return `Simulation clock reset to real time`;
        case 'permission_granted':
            return `Permission granted` +
                (d.role ? ` for role "${d.role}"` : '') +
                (d.granted_by ? ` by ${d.granted_by}` : '');
        case 'permission_updated':
            return `Permission updated` +
                (d.can_access_outside_schedule !== undefined
                    ? ` (outside-schedule: ${d.can_access_outside_schedule})`
                    : '');
        case 'permission_revoked':
            return `Permission revoked`;
        case 'schedule_created':
            return `Schedule "${d.name || '?'}" created (${d.start_time || '?'} - ${d.end_time || '?'})`;
        case 'schedule_updated':
            return `Schedule "${d.name || '?'}" updated`;
        case 'schedule_deleted':
            return `Schedule "${d.name || '?'}" removed`;
        case 'room_created':
            return `Room "${d.name || '?'}" created` + (d.floor ? ` (${d.floor})` : '');
        case 'room_updated':
            return `Room "${d.name || '?'}" updated`;
        case 'room_deleted':
            return `Room "${d.name || '?'}" removed`;
        case 'guest_registered':
            return `Guest "${d.guest_name || '?'}" registered`;
        case 'guest_revoked':
            return `Guest access revoked`;
        case 'guest_expired':
            return `Guest access expired`;
        case 'emergency_lock':
            return `Emergency lockdown activated by ${d.activated_by || '?'}`;
        case 'emergency_unlock':
            return `Emergency lockdown deactivated by ${d.deactivated_by || '?'}`;
        case 'access_granted':
            return `Access granted` + (d.name ? ` to ${d.name}` : '') +
                (d.confidence ? ` (${((d.confidence as number) * 100).toFixed(0)}% confidence)` : '');
        case 'access_denied':
            return `Access denied` + (d.reason ? `: ${d.reason}` : '');
        case 'unknown_face':
            return `Unknown face detected` +
                (d.confidence ? ` (${((d.confidence as number) * 100).toFixed(0)}% match)` : '');
        case 'anomaly_alert':
            return `Anomaly detected` + (d.reason ? `: ${d.reason}` : '');
        default:
            return event.type.replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase());
    }
}

export default function EventsPage() {
    const [events, setEvents] = useState<SystemEvent[]>([]);
    const [stats, setStats] = useState<EventStats | null>(null);
    const [filters, setFilters] = useState({ type: '', severity: '', limit: 100 });
    const [autoRefresh, setAutoRefresh] = useState(true);
    const intervalRef = useRef<ReturnType<typeof setInterval>>();

    const load = () => {
        if (typeof document !== 'undefined' && document.hidden) return;
        const params: Record<string, string | number> = { limit: filters.limit };
        if (filters.type) params.type = filters.type;
        if (filters.severity) params.severity = filters.severity;
        eventsApi.list(params).then(setEvents).catch(() => { });
        eventsApi.stats().then(setStats).catch(() => { });
    };

    useEffect(() => { load(); }, [filters]);

    useEffect(() => {
        if (autoRefresh) {
            intervalRef.current = setInterval(load, 6000);
        }
        return () => clearInterval(intervalRef.current);
    }, [autoRefresh, filters]);

    const exportData = (format: 'csv' | 'json') => {
        const API_BASE = import.meta.env.VITE_API_BASE || '';
        const params = new URLSearchParams({ format });
        if (filters.type) params.append('type', filters.type);
        if (filters.severity) params.append('severity', filters.severity);
        window.open(`${API_BASE}/api/events/export?${params.toString()}`, '_blank');
    };

    const formatTime = (ts?: string) => {
        if (!ts) return '—';
        const d = new Date(ts);
        return d.toLocaleString();
    };

    return (
        <div>
            {/* Stats */}
            <div className="stats-grid">
                <div className="stat-card">
                    <div className="stat-label">Total Events</div>
                    <div className="stat-value">{stats?.total || 0}</div>
                </div>
                <div className="stat-card">
                    <div className="stat-label">Access Granted</div>
                    <div className="stat-value" style={{ color: 'var(--color-success)' }}>
                        {stats?.by_type?.access_granted || 0}
                    </div>
                </div>
                <div className="stat-card">
                    <div className="stat-label">Access Denied</div>
                    <div className="stat-value" style={{ color: 'var(--color-danger)' }}>
                        {stats?.by_type?.access_denied || 0}
                    </div>
                </div>
                <div className="stat-card">
                    <div className="stat-label">Unknown Faces</div>
                    <div className="stat-value" style={{ color: 'var(--color-warning)' }}>
                        {stats?.by_type?.unknown_face || 0}
                    </div>
                </div>
            </div>

            {/* Filters */}
            <div className="page-toolbar">
                <div className="page-toolbar-filters">
                    <Funnel size={16} weight="duotone" style={{ color: 'var(--text-tertiary)' }} />
                    <select className="form-select" value={filters.type}
                        onChange={e => setFilters({ ...filters, type: e.target.value })}>
                        <option value="">All Types</option>
                        <optgroup label="Access">
                            <option value="access_granted">Access Granted</option>
                            <option value="access_denied">Access Denied</option>
                            <option value="unknown_face">Unknown Face</option>
                        </optgroup>
                        <optgroup label="Users">
                            <option value="user_created">User Created</option>
                            <option value="user_updated">User Updated</option>
                            <option value="user_deleted">User Deleted</option>
                            <option value="role_change">Role Change</option>
                        </optgroup>
                        <optgroup label="Cameras">
                            <option value="camera_added">Camera Added</option>
                            <option value="camera_updated">Camera Updated</option>
                            <option value="camera_deleted">Camera Deleted</option>
                            <option value="face_enrolled">Face Enrolled</option>
                        </optgroup>
                        <optgroup label="Permissions">
                            <option value="permission_granted">Permission Granted</option>
                            <option value="permission_updated">Permission Updated</option>
                            <option value="permission_revoked">Permission Revoked</option>
                        </optgroup>
                        <optgroup label="Schedules">
                            <option value="schedule_created">Schedule Created</option>
                            <option value="schedule_updated">Schedule Updated</option>
                            <option value="schedule_deleted">Schedule Deleted</option>
                        </optgroup>
                        <optgroup label="Rooms">
                            <option value="room_created">Room Created</option>
                            <option value="room_updated">Room Updated</option>
                            <option value="room_deleted">Room Deleted</option>
                        </optgroup>
                        <optgroup label="Guests">
                            <option value="guest_registered">Guest Registered</option>
                            <option value="guest_revoked">Guest Revoked</option>
                            <option value="guest_expired">Guest Expired</option>
                        </optgroup>
                        <optgroup label="System">
                            <option value="emergency_lock">Emergency Lock</option>
                            <option value="emergency_unlock">Emergency Unlock</option>
                            <option value="anomaly_alert">Anomaly Alert</option>
                            <option value="admin_created">Admin Created</option>
                            <option value="admin_deleted">Admin Deleted</option>
                            <option value="admin_login">Admin Login</option>
                            <option value="admin_login_failed">Admin Login Failed</option>
                            <option value="door_locked">Door Locked</option>
                            <option value="door_unlocked">Door Unlocked</option>
                            <option value="sim_clock_set">Sim Clock Set</option>
                            <option value="sim_clock_reset">Sim Clock Reset</option>
                        </optgroup>
                    </select>
                    <select className="form-select" value={filters.severity}
                        onChange={e => setFilters({ ...filters, severity: e.target.value })}>
                        <option value="">All Severities</option>
                        <option value="info">Info</option>
                        <option value="warning">Warning</option>
                        <option value="critical">Critical</option>
                    </select>
                </div>
                <div className="page-toolbar-actions">
                    <button className={`btn ${autoRefresh ? 'btn-primary' : 'btn-secondary'} btn-sm`}
                        onClick={() => setAutoRefresh(!autoRefresh)}>
                        <ArrowsClockwise size={16} weight="bold" className={autoRefresh ? 'spin' : ''} />
                        {autoRefresh ? 'Live' : 'Paused'}
                    </button>
                    <button className="btn btn-secondary btn-sm" onClick={() => exportData('csv')}>
                        <DownloadSimple size={16} weight="duotone" /> Export CSV
                    </button>
                    <button className="btn btn-secondary btn-sm" onClick={() => exportData('json')}>
                        <DownloadSimple size={16} weight="duotone" /> JSON
                    </button>
                </div>
            </div>

            {/* Event List */}
            <div className="card">
                <div className="card-body" style={{ padding: '8px 20px' }}>
                    {events.map(event => {
                        const Icon = eventIcons[event.type] || Scroll;
                        return (
                            <div key={event.id} className="event-row">
                                <div className={`event-icon ${severityClass[event.severity]}`}>
                                    <Icon size={18} weight="duotone" />
                                </div>
                                <div className="event-content">
                                    <div className="event-type">
                                        {event.type.replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase())}
                                        <span className={`badge badge-${event.severity === 'critical' ? 'danger' : event.severity === 'warning' ? 'warning' : 'info'}`}
                                            style={{ marginLeft: 8, fontSize: 10 }}>
                                            {event.severity}
                                        </span>
                                    </div>
                                    <div className="event-details">
                                        {describeEvent(event)}
                                        {event.camera_id && <span> • Camera: {event.camera_id}</span>}
                                    </div>
                                </div>
                                <div className="event-time">{formatTime(event.timestamp)}</div>
                            </div>
                        );
                    })}
                    {events.length === 0 && (
                        <div className="text-center" style={{ padding: 60, color: 'var(--text-tertiary)' }}>
                            <Scroll size={44} weight="duotone" style={{ opacity: 0.3, marginBottom: 12 }} />
                            <div>No events recorded yet</div>
                        </div>
                    )}
                </div>
            </div>
        </div>
    );
}
