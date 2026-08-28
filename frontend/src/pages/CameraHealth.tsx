/* CameraHealth.tsx — Camera Management with Add/Delete + Health Monitoring */

import { useState, useEffect } from 'react';
import {
    VideoCamera, WifiHigh, WifiSlash, HardDrives, ArrowsClockwise,
    Plus, Trash, X, Door, PencilSimple, Eye, EyeSlash, DotsThreeVertical
} from '@phosphor-icons/react';
import { camerasApi, roomsApi } from '../api/client';
import { confirmDialog } from '../components/ui/ConfirmDialog';
import { toast } from '../components/ui/Toast';
import type { HealthResponse, CameraConfig, Room } from '../api/types';

export default function CameraHealthPage() {
    const [health, setHealth] = useState<HealthResponse | null>(null);
    const [cameras, setCameras] = useState<CameraConfig[]>([]);
    const [rooms, setRooms] = useState<Room[]>([]);
    const [lastRefresh, setLastRefresh] = useState<Date | null>(null);
    const [showAddModal, setShowAddModal] = useState(false);
    const [showNvrModal, setShowNvrModal] = useState(false);
    const [showNvrPassword, setShowNvrPassword] = useState(false);
    const [editCam, setEditCam] = useState<CameraConfig | null>(null);
    const [detailCam, setDetailCam] = useState<CameraConfig | null>(null);
    const [menuOpen, setMenuOpen] = useState<string | null>(null);
    const [editForm, setEditForm] = useState({ name: '', ip: '', room_id: '' });
    const [newCam, setNewCam] = useState({ name: '', type: 'webcam' as 'ip' | 'webcam', ip: '', room_id: '' });

    // NVR Scan State
    const [nvrForm, setNvrForm] = useState({
        host: '',
        port: 554,
        username: 'admin',
        password: '',
        brand: 'hikvision',
        channels: 4,
        subtype: 0,
    });
    const [nvrScanning, setNvrScanning] = useState(false);
    const [nvrChannels, setNvrChannels] = useState<{
        channel_number: number;
        name: string;
        rtsp_url: string;
        display_url: string;
        is_online: boolean;
        selected: boolean;
        room_id: string;
    }[]>([]);
    const [nvrImporting, setNvrImporting] = useState(false);

    const load = () => {
        camerasApi.health().then(h => { setHealth(h); setLastRefresh(new Date()); }).catch(() => { });
        camerasApi.list().then(setCameras).catch(() => { });
        roomsApi.list().then(setRooms).catch(() => { });
    };

    useEffect(() => {
        load();
        const interval = setInterval(load, 30000);
        return () => clearInterval(interval);
    }, []);

    // Close the card action menu on any outside click
    useEffect(() => {
        const close = () => setMenuOpen(null);
        window.addEventListener('click', close);
        return () => window.removeEventListener('click', close);
    }, []);

    const getCameraHealth = (camId: string) =>
        health?.cameras?.find(c => c.camera_id === camId);

    const getNetworkHealth = (camId: string) =>
        health?.network?.[camId];

    const handleAddCamera = async () => {
        try {
            await camerasApi.create({
                name: newCam.name,
                type: newCam.type,
                ip: newCam.type === 'ip' ? newCam.ip : undefined,
                room_id: newCam.room_id || undefined,
            });
            setShowAddModal(false);
            setNewCam({ name: '', type: 'webcam', ip: '', room_id: '' });
            load();
            toast.success('Camera added');
        } catch (err) {
            console.error('Failed to add camera:', err);
            toast.error('Failed to add camera');
        }
    };

    const handleDeleteCamera = async (id: string) => {
        const ok = await confirmDialog({
            title: 'Delete camera?',
            message: 'This camera will be removed from monitoring. This action cannot be undone.',
            confirmLabel: 'Delete',
        });
        if (ok) {
            await camerasApi.delete(id);
            load();
            toast.success('Camera deleted');
        }
    };

    const openEditCamera = (cam: CameraConfig) => {
        setEditCam(cam);
        setEditForm({ name: cam.name, ip: cam.ip || '', room_id: cam.room_id || '' });
    };

    const handleEditCamera = async () => {
        if (!editCam) return;
        await camerasApi.update(editCam.id, {
            name: editForm.name,
            ip: editCam.type === 'ip' ? editForm.ip : undefined,
            room_id: editForm.room_id || undefined,
        } as any);
        setEditCam(null);
        load();
        toast.success('Camera updated');
    };

    const handleProbeNvr = async () => {
        if (!nvrForm.host.trim()) {
            toast.error('Please enter the NVR IP / Hostname');
            return;
        }
        setNvrScanning(true);
        try {
            const res = await camerasApi.nvrProbe(nvrForm);
            setNvrChannels(res.channels.map(c => ({
                ...c,
                selected: true,
                room_id: '',
            })));
            toast.success(`Scanned ${res.total_scanned} channels (${res.online_count} online)`);
        } catch (err: any) {
            toast.error(err?.response?.data?.detail || 'Failed to scan NVR channels');
        } finally {
            setNvrScanning(false);
        }
    };

    const handleImportNvr = async () => {
        const toImport = nvrChannels.filter(c => c.selected);
        if (toImport.length === 0) {
            toast.error('Please select at least one channel to import');
            return;
        }
        setNvrImporting(true);
        try {
            await camerasApi.nvrImport({
                channels: toImport.map(c => ({
                    channel_number: c.channel_number,
                    name: c.name,
                    rtsp_url: c.rtsp_url,
                    room_id: c.room_id || undefined,
                    enabled: true,
                })),
            });
            setShowNvrModal(false);
            setNvrChannels([]);
            load();
            toast.success(`Imported ${toImport.length} NVR camera channels`);
        } catch (err: any) {
            toast.error(err?.response?.data?.detail || 'Failed to import NVR channels');
        } finally {
            setNvrImporting(false);
        }
    };

    return (
        <div>
            {/* Header */}
            <div className="page-toolbar">
                <div className="flex items-center gap-3">
                    <HardDrives size={22} weight="duotone" style={{ color: 'var(--text-accent)' }} />
                    <span style={{ fontSize: 13, color: 'var(--text-secondary)' }}>
                        Auto-refresh every 30s
                        {lastRefresh && <span> • Last: {lastRefresh.toLocaleTimeString()}</span>}
                    </span>
                </div>
                <div className="flex gap-2">
                    <button className="btn btn-secondary btn-sm" onClick={load}>
                        <ArrowsClockwise size={14} weight="bold" /> Refresh
                    </button>
                    <button className="btn btn-secondary btn-sm" onClick={() => setShowNvrModal(true)}>
                        <HardDrives size={14} weight="duotone" /> Connect NVR / DVR
                    </button>
                    <button className="btn btn-primary btn-sm" onClick={() => setShowAddModal(true)}>
                        <Plus size={14} weight="bold" /> Add Camera
                    </button>
                </div>
            </div>

            {/* No cameras message */}
            {cameras.length === 0 && (
                <div className="card" style={{ textAlign: 'center', padding: '60px 20px' }}>
                    <VideoCamera size={48} weight="duotone" style={{ color: 'var(--text-tertiary)', margin: '0 auto 16px' }} />
                    <div style={{ color: 'var(--text-secondary)', marginBottom: 8, fontWeight: 600 }}>
                        No cameras configured
                    </div>
                    <div style={{ color: 'var(--text-tertiary)', fontSize: 13, marginBottom: 20 }}>
                        Add a webcam or IP camera to start monitoring
                    </div>
                    <button className="btn btn-primary" onClick={() => setShowAddModal(true)}>
                        <Plus size={16} weight="bold" /> Add Camera
                    </button>
                </div>
            )}

            {/* Camera Cards */}
            <div className="health-grid">
                {cameras.map(cam => {
                    const camHealth = getCameraHealth(cam.id);
                    const netHealth = getNetworkHealth(cam.id);
                    const connected = camHealth?.connected || false;

                    return (
                        <div
                            key={cam.id}
                            className="health-card"
                            onClick={() => setDetailCam(cam)}
                            style={{ cursor: 'pointer', overflow: 'visible' }}
                            title="View details"
                        >
                            <div className="health-card-header" style={{ overflow: 'visible' }}>
                                <div className="flex items-center gap-3" style={{ flex: 1, minWidth: 0 }}>
                                    <div style={{
                                        width: 40, height: 40, borderRadius: 'var(--radius-md)',
                                        background: connected ? 'var(--color-success-bg)' : 'var(--color-danger-bg)',
                                        display: 'flex', alignItems: 'center', justifyContent: 'center',
                                        flexShrink: 0,
                                    }}>
                                        {connected ? <WifiHigh size={22} weight="duotone" style={{ color: 'var(--color-success)' }} /> :
                                            <WifiSlash size={22} weight="duotone" style={{ color: 'var(--color-danger)' }} />}
                                    </div>
                                    <div style={{ minWidth: 0 }}>
                                        <div className="health-device-name" style={{ overflow: 'visible', textOverflow: 'clip', whiteSpace: 'normal', wordBreak: 'break-word' }}>{cam.name}</div>
                                        <div style={{ fontSize: 11, color: 'var(--text-tertiary)', wordBreak: 'break-all' }}>
                                            {cam.type === 'webcam' ? 'Local Device' : cam.ip || 'IP Camera'}
                                        </div>
                                        {cam.room_id && (() => {
                                            const room = rooms.find(r => r.id === cam.room_id);
                                            return room ? (
                                                <div style={{ fontSize: 11, color: 'var(--text-tertiary)', marginTop: 2, display: 'flex', alignItems: 'center', gap: 4 }}>
                                                    <Door size={12} weight="duotone" style={{ flexShrink: 0 }} /> {room.name}
                                                </div>
                                            ) : null;
                                        })()}
                                    </div>
                                </div>
                                <div style={{ position: 'relative', flexShrink: 0 }}>
                                    <button
                                        className="btn btn-ghost btn-sm"
                                        onClick={(e) => { e.stopPropagation(); setMenuOpen(menuOpen === cam.id ? null : cam.id); }}
                                        title="Actions"
                                        aria-haspopup="menu"
                                        aria-expanded={menuOpen === cam.id}
                                    >
                                        <DotsThreeVertical size={18} weight="bold" />
                                    </button>
                                    {menuOpen === cam.id && (
                                        <div className="card-menu" role="menu" onClick={(e) => e.stopPropagation()}>
                                            <button className="card-menu-item" role="menuitem"
                                                onClick={() => { setMenuOpen(null); setDetailCam(cam); }}>
                                                <Eye size={14} weight="duotone" /> View details
                                            </button>
                                            <button className="card-menu-item" role="menuitem"
                                                onClick={() => { setMenuOpen(null); openEditCamera(cam); }}>
                                                <PencilSimple size={14} weight="duotone" /> Edit
                                            </button>
                                            <button className="card-menu-item danger" role="menuitem"
                                                onClick={() => { setMenuOpen(null); handleDeleteCamera(cam.id); }}>
                                                <Trash size={14} weight="duotone" /> Delete
                                            </button>
                                        </div>
                                    )}
                                </div>
                            </div>

                            <div className="health-metrics">
                                <div className="health-metric">
                                    <div className="health-metric-label">FPS</div>
                                    <div className="health-metric-value" style={{
                                        color: (camHealth?.fps || 0) > 15 ? 'var(--color-success)' :
                                            (camHealth?.fps || 0) > 5 ? 'var(--color-warning)' : 'var(--color-danger)',
                                    }}>
                                        {camHealth?.fps || 0}
                                    </div>
                                </div>
                                <div className="health-metric">
                                    <div className="health-metric-label">Network Latency</div>
                                    <div className="health-metric-value">
                                        {netHealth?.latency_ms != null ? `${netHealth.latency_ms.toFixed(1)}ms` : '—'}
                                    </div>
                                </div>
                                <div className="health-metric">
                                    <div className="health-metric-label">Type</div>
                                    <div className="health-metric-value" style={{ fontSize: 13 }}>
                                        {cam.type === 'webcam' ? 'Webcam' : 'IP Camera'}
                                    </div>
                                </div>
                                <div className="health-metric">
                                    <div className="health-metric-label">Network</div>
                                    <div className="health-metric-value">
                                        {netHealth ? (
                                            <span className={`badge ${netHealth.reachable ? 'badge-success' : 'badge-danger'}`}>
                                                {netHealth.reachable ? 'Reachable' : 'Down'}
                                            </span>
                                        ) : (
                                            <span className="badge badge-neutral">N/A</span>
                                        )}
                                    </div>
                                </div>
                            </div>
                        </div>
                    );
                })}
            </div>

            {/* Camera Detail Modal */}
            {detailCam && (() => {
                const camHealth = getCameraHealth(detailCam.id);
                const netHealth = getNetworkHealth(detailCam.id);
                const connected = camHealth?.connected || false;
                const room = detailCam.room_id ? rooms.find(r => r.id === detailCam.room_id) : null;
                const fmtTime = (v?: string | number) => {
                    if (v == null) return '—';
                    const ms = typeof v === 'number' ? (v < 1e12 ? v * 1000 : v) : Date.parse(v);
                    return isNaN(ms) ? String(v) : new Date(ms).toLocaleString();
                };
                const rows: { label: string; value: React.ReactNode }[] = [
                    { label: 'Camera ID', value: <span style={{ fontFamily: 'var(--font-mono, monospace)' }}>{detailCam.id}</span> },
                    { label: 'Type', value: detailCam.type === 'webcam' ? 'Webcam (Local Device)' : 'IP Camera (RTSP/Network)' },
                    { label: 'Source', value: detailCam.type === 'webcam' ? 'Local Device' : (detailCam.ip || '—') },
                    { label: 'Room', value: room ? `${room.name}${room.floor ? ` · ${room.floor}` : ''}` : 'No room assigned' },
                    { label: 'Enabled', value: detailCam.enabled ? 'Yes' : 'No' },
                    { label: 'FPS', value: camHealth?.fps != null ? String(camHealth.fps) : '—' },
                    { label: 'Last Frame', value: fmtTime(camHealth?.last_frame_time) },
                    { label: 'Network IP', value: netHealth?.ip || '—' },
                    {
                        label: 'Network Latency',
                        value: netHealth?.latency_ms != null ? `${netHealth.latency_ms.toFixed(2)}ms` : '—',
                    },
                    { label: 'Last Network Check', value: fmtTime(netHealth?.last_check) },
                ];
                return (
                    <div className="modal-overlay" onClick={() => setDetailCam(null)}>
                        <div className="modal" onClick={e => e.stopPropagation()} style={{ maxWidth: 520 }}>
                            <div className="modal-header">
                                <div className="flex items-center gap-3" style={{ minWidth: 0 }}>
                                    <div style={{
                                        width: 36, height: 36, borderRadius: 'var(--radius-md)',
                                        background: connected ? 'var(--color-success-bg)' : 'var(--color-danger-bg)',
                                        display: 'flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0,
                                    }}>
                                        {connected ? <WifiHigh size={20} weight="duotone" style={{ color: 'var(--color-success)' }} /> :
                                            <WifiSlash size={20} weight="duotone" style={{ color: 'var(--color-danger)' }} />}
                                    </div>
                                    <h2 className="modal-title" style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>
                                        {detailCam.name}
                                    </h2>
                                </div>
                                <button className="btn btn-ghost" onClick={() => setDetailCam(null)}><X size={18} /></button>
                            </div>
                            <div className="modal-body">
                                <div className="flex items-center gap-2 mb-4">
                                    <span className={`badge ${connected ? 'badge-success' : 'badge-danger'}`}>
                                        <span className={`status-dot ${connected ? 'online' : 'offline'}`} />
                                        {connected ? 'Online' : 'Offline'}
                                    </span>
                                    {netHealth ? (
                                        <span className={`badge ${netHealth.reachable ? 'badge-success' : 'badge-danger'}`}>
                                            Network: {netHealth.reachable ? 'Reachable' : 'Unreachable'}
                                        </span>
                                    ) : null}
                                </div>
                                <div className="health-details-grid">
                                    {rows.map((r, i) => (
                                        <div key={i} className="health-detail-item">
                                            <div className="health-detail-label">{r.label}</div>
                                            <div className="health-detail-value">{r.value}</div>
                                        </div>
                                    ))}
                                </div>
                            </div>
                            <div className="modal-footer">
                                <button className="btn btn-secondary" onClick={() => setDetailCam(null)}>Close</button>
                            </div>
                        </div>
                    </div>
                );
            })()}

            {/* Add Camera Modal */}
            {showAddModal && (
                <div className="modal-overlay" onClick={() => setShowAddModal(false)}>
                    <div className="modal" onClick={e => e.stopPropagation()} style={{ maxWidth: 480 }}>
                        <div className="modal-header">
                            <h2 className="modal-title">Add Camera</h2>
                            <button className="btn btn-ghost" onClick={() => setShowAddModal(false)}><X size={18} /></button>
                        </div>
                        <div className="modal-body">
                            <div className="form-group">
                                <label className="form-label">Camera Name</label>
                                <input className="form-input" value={newCam.name}
                                    onChange={e => setNewCam({ ...newCam, name: e.target.value })} placeholder="e.g. Front Door Camera" />
                            </div>
                            <div className="form-group">
                                <label className="form-label">Camera Type</label>
                                <select className="form-select" value={newCam.type}
                                    onChange={e => setNewCam({ ...newCam, type: e.target.value as 'ip' | 'webcam' })}>
                                    <option value="webcam">Local Webcam</option>
                                    <option value="ip">IP Camera (RTSP)</option>
                                </select>
                            </div>
                            {newCam.type === 'ip' && (
                                <div className="form-group">
                                    <label className="form-label">RTSP URL or IP Address</label>
                                    <input className="form-input" value={newCam.ip}
                                        onChange={e => setNewCam({ ...newCam, ip: e.target.value })}
                                        placeholder="rtsp://admin:pass@192.168.1.100:554/stream1" />
                                </div>
                            )}
                            <div className="form-group">
                                <label className="form-label">Assign to Room</label>
                                <select className="form-select" value={newCam.room_id}
                                    onChange={e => setNewCam({ ...newCam, room_id: e.target.value })}>
                                    <option value="">No Room (Unassigned)</option>
                                    {rooms.map(r => (
                                        <option key={r.id} value={r.id}>{r.name} {r.floor ? `(Floor ${r.floor})` : ''}</option>
                                    ))}
                                </select>
                            </div>
                        </div>
                        <div className="modal-footer">
                            <button className="btn btn-secondary" onClick={() => setShowAddModal(false)}>Cancel</button>
                            <button className="btn btn-primary" onClick={handleAddCamera}>
                                <Plus size={16} weight="bold" /> Add Camera
                            </button>
                        </div>
                    </div>
                </div>
            )}

            {/* Edit Camera Modal */}
            {editCam && (
                <div className="modal-overlay" onClick={() => setEditCam(null)}>
                    <div className="modal" onClick={e => e.stopPropagation()} style={{ maxWidth: 480 }}>
                        <div className="modal-header">
                            <h2 className="modal-title">Edit Camera</h2>
                            <button className="btn btn-ghost" onClick={() => setEditCam(null)}><X size={18} /></button>
                        </div>
                        <div className="modal-body">
                            <div className="form-group">
                                <label className="form-label">Camera Name</label>
                                <input className="form-input" value={editForm.name}
                                    onChange={e => setEditForm({ ...editForm, name: e.target.value })}
                                    placeholder="e.g. Lab Entrance Camera" />
                            </div>
                            {editCam.type === 'ip' && (
                                <div className="form-group">
                                    <label className="form-label">RTSP URL</label>
                                    <input className="form-input" value={editForm.ip}
                                        onChange={e => setEditForm({ ...editForm, ip: e.target.value })}
                                        placeholder="rtsp://user:pass@192.168.1.101:554/stream1" />
                                    <div style={{ fontSize: 11, color: 'var(--text-tertiary)', marginTop: 4 }}>
                                        Full RTSP URL with credentials. A bare IP (e.g. 192.168.1.101) will use port 554/stream1.
                                    </div>
                                </div>
                            )}
                            <div className="form-group">
                                <label className="form-label">Room</label>
                                <select className="form-select" value={editForm.room_id}
                                    onChange={e => setEditForm({ ...editForm, room_id: e.target.value })}>
                                    <option value="">No room assigned</option>
                                    {rooms.map(r => <option key={r.id} value={r.id}>{r.name}{r.floor ? ` (${r.floor})` : ''}</option>)}
                                </select>
                            </div>
                        </div>
                        <div className="modal-footer">
                            <button className="btn btn-secondary" onClick={() => setEditCam(null)}>Cancel</button>
                            <button className="btn btn-primary" onClick={handleEditCamera}
                                disabled={!editForm.name.trim()}>
                                Save Changes
                            </button>
                        </div>
                    </div>
                </div>
            )}

            {/* Connect NVR / DVR Modal */}
            {showNvrModal && (
                <div className="modal-overlay" onClick={() => setShowNvrModal(false)}>
                    <div className="modal" onClick={e => e.stopPropagation()} style={{ maxWidth: 720 }}>
                        <div className="modal-header">
                            <div className="flex items-center gap-2">
                                <HardDrives size={22} weight="duotone" style={{ color: 'var(--text-accent)' }} />
                                <h2 className="modal-title">Connect NVR / DVR System</h2>
                            </div>
                            <button className="btn btn-ghost" onClick={() => setShowNvrModal(false)}><X size={18} /></button>
                        </div>
                        <div className="modal-body" style={{ maxHeight: '70vh', overflowY: 'auto' }}>
                            <div style={{ fontSize: 13, color: 'var(--text-secondary)', marginBottom: 16 }}>
                                Scan and batch-import channels directly from your Network Video Recorder (Hikvision, Dahua, Uniview, Axis, Reolink, etc.).
                            </div>

                            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: 12, marginBottom: 16 }}>
                                <div className="form-group">
                                    <label className="form-label">NVR Manufacturer Preset</label>
                                    <select className="form-select" value={nvrForm.brand}
                                        onChange={e => setNvrForm({ ...nvrForm, brand: e.target.value })}>
                                        <option value="hikvision">Hikvision (DS-7600 / DS-7700 / iDS)</option>
                                        <option value="dahua">Dahua (NVR4xxx / NVR5xxx)</option>
                                        <option value="amcrest">Amcrest (NV Series)</option>
                                        <option value="uniview">Uniview / UNV (NVR301 / NVR302)</option>
                                        <option value="reolink">Reolink (RLN8 / RLN16 / RLN36)</option>
                                        <option value="axis">Axis Communications</option>
                                        <option value="hanwha">Hanwha / Wisenet (Samsung)</option>
                                        <option value="generic">Generic ONVIF / RTSP NVR</option>
                                    </select>
                                </div>
                                <div className="form-group">
                                    <label className="form-label">NVR Host / IP Address</label>
                                    <input className="form-input" value={nvrForm.host}
                                        onChange={e => setNvrForm({ ...nvrForm, host: e.target.value })}
                                        placeholder="e.g. 192.168.1.100" />
                                </div>
                            </div>

                            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(130px, 1fr))', gap: 12, marginBottom: 16 }}>
                                <div className="form-group">
                                    <label className="form-label">RTSP Port</label>
                                    <input className="form-input" type="number" value={nvrForm.port}
                                        onChange={e => setNvrForm({ ...nvrForm, port: parseInt(e.target.value) || 554 })} />
                                </div>
                                <div className="form-group">
                                    <label className="form-label">NVR Username</label>
                                    <input className="form-input" value={nvrForm.username}
                                        onChange={e => setNvrForm({ ...nvrForm, username: e.target.value })}
                                        placeholder="admin" />
                                </div>
                                <div className="form-group">
                                    <label className="form-label">NVR Password</label>
                                    <div style={{ position: 'relative', display: 'flex', alignItems: 'center' }}>
                                        <input
                                            className="form-input"
                                            type={showNvrPassword ? 'text' : 'password'}
                                            style={{ paddingRight: 40 }}
                                            value={nvrForm.password}
                                            onChange={e => setNvrForm({ ...nvrForm, password: e.target.value })}
                                            placeholder="••••••••"
                                        />
                                        <button
                                            type="button"
                                            onClick={() => setShowNvrPassword(prev => !prev)}
                                            title={showNvrPassword ? 'Hide password' : 'Show password'}
                                            aria-label={showNvrPassword ? 'Hide password' : 'Show password'}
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
                                            {showNvrPassword ? <EyeSlash size={18} weight="duotone" /> : <Eye size={18} weight="duotone" />}
                                        </button>
                                    </div>
                                </div>
                                <div className="form-group">
                                    <label className="form-label">Channels to Scan</label>
                                    <select className="form-select" value={nvrForm.channels}
                                        onChange={e => setNvrForm({ ...nvrForm, channels: parseInt(e.target.value) || 4 })}>
                                        <option value={4}>4 Channels</option>
                                        <option value={8}>8 Channels</option>
                                        <option value={16}>16 Channels</option>
                                        <option value={32}>32 Channels</option>
                                        <option value={64}>64 Channels</option>
                                    </select>
                                </div>
                                <div className="form-group">
                                    <label className="form-label">Stream Profile</label>
                                    <select className="form-select" value={nvrForm.subtype}
                                        onChange={e => setNvrForm({ ...nvrForm, subtype: parseInt(e.target.value) || 0 })}>
                                        <option value={0}>Mainstream (Full HD)</option>
                                        <option value={1}>Substream (AI Optimized)</option>
                                    </select>
                                </div>
                            </div>

                            <button className="btn btn-secondary" onClick={handleProbeNvr} disabled={nvrScanning} style={{ width: '100%', marginBottom: 16 }}>
                                {nvrScanning ? <ArrowsClockwise size={16} weight="bold" className="spin" /> : <ArrowsClockwise size={16} weight="bold" />}
                                {nvrScanning ? 'Scanning NVR Channels...' : 'Scan & Probe NVR Channels'}
                            </button>

                            {/* Scanned Channels Result Table */}
                            {nvrChannels.length > 0 && (
                                <div>
                                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
                                        <strong style={{ fontSize: 14 }}>Discovered Channels ({nvrChannels.length})</strong>
                                        <span style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>Select channels to import</span>
                                    </div>
                                    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                                        {nvrChannels.map((ch, idx) => (
                                            <div key={ch.channel_number} style={{
                                                display: 'flex', alignItems: 'center', gap: 12, padding: '10px 14px',
                                                borderRadius: 'var(--radius-md)', background: 'var(--color-bg-secondary)',
                                                border: ch.selected ? '1px solid var(--color-primary)' : '1px solid var(--color-border)',
                                            }}>
                                                <input type="checkbox" checked={ch.selected}
                                                    onChange={e => {
                                                        const updated = [...nvrChannels];
                                                        updated[idx].selected = e.target.checked;
                                                        setNvrChannels(updated);
                                                    }} />
                                                <div style={{ width: 32, textAlign: 'center', fontWeight: 700, fontSize: 12, color: 'var(--text-accent)' }}>
                                                    Ch {ch.channel_number}
                                                </div>
                                                <input className="form-input" value={ch.name} style={{ flex: 2, minWidth: 140 }}
                                                    onChange={e => {
                                                        const updated = [...nvrChannels];
                                                        updated[idx].name = e.target.value;
                                                        setNvrChannels(updated);
                                                    }}
                                                    placeholder={`NVR Ch ${ch.channel_number}`} />
                                                <select className="form-select" value={ch.room_id} style={{ flex: 2, minWidth: 140 }}
                                                    onChange={e => {
                                                        const updated = [...nvrChannels];
                                                        updated[idx].room_id = e.target.value;
                                                        setNvrChannels(updated);
                                                    }}>
                                                    <option value="">No Room</option>
                                                    {rooms.map(r => <option key={r.id} value={r.id}>{r.name}</option>)}
                                                </select>
                                                <span className={`badge ${ch.is_online ? 'badge-success' : 'badge-neutral'}`} style={{ width: 70, textAlign: 'center' }}>
                                                    {ch.is_online ? 'ONLINE' : 'OFFLINE'}
                                                </span>
                                            </div>
                                        ))}
                                    </div>
                                </div>
                            )}
                        </div>
                        <div className="modal-footer">
                            <button className="btn btn-secondary" onClick={() => setShowNvrModal(false)}>Cancel</button>
                            <button className="btn btn-primary" onClick={handleImportNvr}
                                disabled={nvrImporting || nvrChannels.filter(c => c.selected).length === 0}>
                                {nvrImporting ? 'Importing Channels...' : `Import Selected Channels (${nvrChannels.filter(c => c.selected).length})`}
                            </button>
                        </div>
                    </div>
                </div>
            )}
        </div>
    );
}
