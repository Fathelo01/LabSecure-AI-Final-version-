/* FaceCapture.tsx — Lightweight face enrollment (camera preview + manual capture)
 *
 * Face-api.js models removed — they took 10+ seconds to load on CPU and the
 * client-side detection was unreliable, locking the capture button.
 * The backend (InsightFace) handles all real face validation on submit.
 */

import { useState, useEffect, useRef, useCallback } from 'react';
import { Camera, Check, CircleNotch, ArrowCounterClockwise } from '@phosphor-icons/react';
import { camerasApi, createFeedSocket } from '../api/client';

interface FaceCaptureProps {
    onCapture: (photo: Blob, descriptor: Float32Array) => void;
    onCancel: () => void;
    multiAngle?: boolean;
}

interface AngleCapture {
    label: string;
    instruction: string;
    emoji: string;
    captured: boolean;
    photo: Blob | null;
}

const ANGLES: Omit<AngleCapture, 'captured' | 'photo'>[] = [
    { label: 'Center', instruction: 'Look straight at the camera', emoji: '•' },
    { label: 'Left',   instruction: 'Slightly glance to your left', emoji: '←' },
    { label: 'Right',  instruction: 'Slightly glance to your right', emoji: '→' },
    { label: 'Up',     instruction: 'Raise your chin a little', emoji: '↑' },
    { label: 'Down',   instruction: 'Lower your chin a little', emoji: '↓' },
];

export default function FaceCapture({ onCapture, onCancel, multiAngle = true }: FaceCaptureProps) {
    const videoRef  = useRef<HTMLVideoElement | null>(null);
    const imgRef    = useRef<HTMLImageElement | null>(null);
    const streamRef = useRef<MediaStream | null>(null);

    const [cameraReady, setCameraReady]     = useState(false);
    const [capturing, setCapturing]         = useState(false);
    const [flashActive, setFlashActive]     = useState(false);
    const [error, setError]                 = useState<string | null>(null);
    const [enrollmentComplete, setEnrollmentComplete] = useState(false);

    const [backendCameras, setBackendCameras] = useState<any[]>([]);
    const [selectedCamera, setSelectedCamera] = useState<string>('local');
    const [backendFrameUrl, setBackendFrameUrl] = useState<string | null>(null);
    // True when getUserMedia failed because the device is busy (typically the
    // backend vision pipeline holds the webcam) — triggers backend-feed fallback.
    const [localUnavailable, setLocalUnavailable] = useState(false);

    const [angles, setAngles] = useState<AngleCapture[]>(
        ANGLES.map(a => ({ ...a, captured: false, photo: null }))
    );
    const [currentAngleIdx, setCurrentAngleIdx] = useState(0);

    const capturedCount = angles.filter(a => a.captured).length;
    const allCaptured   = capturedCount === angles.length;
    const progress      = capturedCount / angles.length;
    const currentAngle  = angles[currentAngleIdx];

    // 1. Fetch backend cameras list on mount
    useEffect(() => {
        camerasApi.list().then(list => {
            // Filter or just include all
            setBackendCameras(list);
        }).catch(() => { });
    }, []);

    // 2. Start local webcam (only if selectedCamera === 'local')
    useEffect(() => {
        if (selectedCamera !== 'local') {
            setCameraReady(false);
            return;
        }
        let cancelled = false;
        (async () => {
            try {
                const stream = await navigator.mediaDevices.getUserMedia({
                    video: { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: 'user' },
                    audio: false,
                });
                if (cancelled) { stream.getTracks().forEach(t => t.stop()); return; }
                streamRef.current = stream;
                if (videoRef.current) {
                    videoRef.current.srcObject = stream;
                    // Safari and some Chrome versions will not start a stream
                    // from the autoPlay attribute alone once srcObject is set
                    // after mount, so start it explicitly.
                    try {
                        await videoRef.current.play();
                    } catch (playErr) {
                        console.warn('Video play() was blocked:', playErr);
                    }
                }
                setCameraReady(true);
                setLocalUnavailable(false);
            } catch (err: any) {
                if (cancelled) return;
                // NotReadableError = another process (the backend recognition
                // pipeline) has locked the webcam. Fall back to backend stream.
                if (err.name === 'NotReadableError' || err.name === 'AbortError' || err.name === 'NotFoundError') {
                    setLocalUnavailable(true);
                } else {
                    setError(`Camera error: ${err.message}`);
                }
            }
        })();
        return () => {
            cancelled = true;
            streamRef.current?.getTracks().forEach(t => t.stop());
        };
    }, [selectedCamera]);

    // 2b. If the local webcam is locked by another process, auto-switch to a
    // backend camera feed (prefer webcam-type cameras — same physical device).
    useEffect(() => {
        if (!localUnavailable || selectedCamera !== 'local') return;
        if (backendCameras.length === 0) {
            setError(
                'Local webcam is unavailable (likely in use by the recognition pipeline), ' +
                'and no backend cameras were found to fall back to.'
            );
            return;
        }
        const fallback = backendCameras.find(c => c.type === 'webcam' && c.enabled) || backendCameras[0];
        setSelectedCamera(fallback.id);
    }, [localUnavailable, backendCameras, selectedCamera]);

    // 3. Start backend stream (only if selectedCamera !== 'local')
    useEffect(() => {
        if (selectedCamera === 'local') {
            setBackendFrameUrl(null);
            return;
        }
        setCameraReady(false);
        const ws = createFeedSocket(selectedCamera);
        
        ws.onopen = () => setCameraReady(true);
        ws.onmessage = (event) => {
            // Skip JSON text messages from the auth handshake (auth_ok / auth_fail)
            if (typeof event.data === 'string') return;

            const blob = new Blob([event.data], { type: 'image/jpeg' });
            const url = URL.createObjectURL(blob);
            setBackendFrameUrl(prev => {
                if (prev) URL.revokeObjectURL(prev);
                return url;
            });
        };
        ws.onerror = () => setError('Failed to connect to backend camera feed');
        ws.onclose = () => setCameraReady(false);

        return () => {
            ws.close();
            setBackendFrameUrl(prev => { if (prev) URL.revokeObjectURL(prev); return null; });
        };
    }, [selectedCamera]);

    const triggerFlash = () => {
        setFlashActive(true);
        setTimeout(() => setFlashActive(false), 180);
    };

    // Capture a JPEG snapshot from the live video frame
    const capturePhoto = useCallback(async (): Promise<Blob | null> => {
        if (selectedCamera !== 'local') {
            // Backend camera: fetch the raw frame from the server. The WebSocket
            // preview frames have recognition overlays drawn on them and are
            // downscaled — unsuitable for enrollment.
            try {
                return await camerasApi.rawSnapshot(selectedCamera);
            } catch {
                return null;
            }
        }

        const video = videoRef.current;
        if (!video || video.readyState < 2) return null;
        const canvas = document.createElement('canvas');
        const ctx = canvas.getContext('2d')!;
        canvas.width  = video.videoWidth;
        canvas.height = video.videoHeight;
        // Mirror horizontally to match display
        ctx.translate(canvas.width, 0);
        ctx.scale(-1, 1);
        ctx.drawImage(video, 0, 0);

        return new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', 0.92));
    }, [selectedCamera]);

    // Multi-angle: capture current angle and advance
    const handleAngleCapture = useCallback(async () => {
        setCapturing(true);
        try {
            const photo = await capturePhoto();
            if (!photo) { setError('Could not grab frame. Try again.'); setCapturing(false); return; }
            triggerFlash();
            const newAngles = [...angles];
            newAngles[currentAngleIdx] = { ...newAngles[currentAngleIdx], captured: true, photo };
            setAngles(newAngles);
            if (currentAngleIdx < angles.length - 1) setCurrentAngleIdx(currentAngleIdx + 1);
        } catch { setError('Capture failed. Please try again.'); }
        setCapturing(false);
    }, [angles, currentAngleIdx, capturePhoto]);

    // Single-angle capture
    const handleSingleCapture = useCallback(async () => {
        setCapturing(true);
        try {
            const photo = await capturePhoto();
            if (!photo) { setError('Could not grab frame. Try again.'); setCapturing(false); return; }
            triggerFlash();
            // Descriptor is a dummy zero array — backend extracts the real 512-dim embedding from the photo
            onCapture(photo, new Float32Array(128));
        } catch { setError('Capture failed. Please try again.'); }
        setCapturing(false);
    }, [capturePhoto, onCapture]);

    // Finish multi-angle: send the center (first captured) photo to backend
    const handleFinishMultiAngle = useCallback(() => {
        // Use the first captured photo as the primary enrollment image.
        // The backend InsightFace engine extracts the 512-dim embedding.
        const firstCapture = angles.find(a => a.captured && a.photo);
        if (!firstCapture?.photo) return;
        setEnrollmentComplete(true);
        setTimeout(() => onCapture(firstCapture.photo!, new Float32Array(128)), 500);
    }, [angles, onCapture]);

    const handleRecaptureAngle = useCallback((idx: number) => {
        const newAngles = [...angles];
        newAngles[idx] = { ...newAngles[idx], captured: false, photo: null };
        setAngles(newAngles);
        setCurrentAngleIdx(idx);
    }, [angles]);

    // ── Render ────────────────────────────────────────────────
    if (error) {
        return (
            <div style={{ textAlign: 'center', padding: '40px 20px' }}>
                <div style={{ color: 'var(--color-danger)', marginBottom: 16 }}>{error}</div>
                <button className="btn btn-secondary" onClick={() => setError(null)} style={{ marginRight: 8 }}>
                    <ArrowCounterClockwise size={16} weight="bold" /> Retry
                </button>
                <button className="btn btn-secondary" onClick={onCancel}>Cancel</button>
            </div>
        );
    }

    if (enrollmentComplete) {
        return (
            <div style={{ textAlign: 'center', padding: '60px 20px' }}>
                <div style={{
                    width: 80, height: 80, borderRadius: '50%',
                    background: 'var(--color-success-bg)', color: 'var(--color-success)',
                    display: 'flex', alignItems: 'center', justifyContent: 'center',
                    margin: '0 auto 20px',
                }}>
                    <Check size={40} weight="bold" />
                </div>
                <h3 style={{ margin: '0 0 8px', color: 'var(--text-main)' }}>Enrollment Complete!</h3>
                <p style={{ color: 'var(--text-secondary)', fontSize: 14 }}>
                    {capturedCount} angle{capturedCount !== 1 ? 's' : ''} captured. Processing on server…
                </p>
            </div>
        );
    }

    return (
        <div>
            {/* Multi-angle step indicator */}
            {multiAngle && (
                <div style={{ marginBottom: 16 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 12 }}>
                        <span style={{ fontSize: 12, color: 'var(--text-tertiary)', whiteSpace: 'nowrap' }}>
                            {capturedCount}/{angles.length}
                        </span>
                        <div style={{ flex: 1, height: 6, borderRadius: 3, background: 'var(--bg-tertiary)', overflow: 'hidden' }}>
                            <div style={{
                                width: `${progress * 100}%`, height: '100%', borderRadius: 3,
                                background: allCaptured
                                    ? 'var(--color-success)'
                                    : 'linear-gradient(90deg, var(--color-primary), #8b5cf6)',
                                transition: 'width 0.4s ease',
                            }} />
                        </div>
                    </div>

                    {/* Angle pills */}
                    <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', justifyContent: 'center' }}>
                        {angles.map((angle, i) => (
                            <button
                                key={angle.label}
                                onClick={() => angle.captured ? handleRecaptureAngle(i) : setCurrentAngleIdx(i)}
                                style={{
                                    display: 'flex', alignItems: 'center', gap: 4,
                                    padding: '5px 12px', borderRadius: 20, fontSize: 12, fontWeight: 600,
                                    border: i === currentAngleIdx && !angle.captured
                                        ? '2px solid var(--color-primary)' : '2px solid transparent',
                                    background: angle.captured
                                        ? 'var(--color-success-bg)' : i === currentAngleIdx
                                            ? 'var(--color-primary-bg)' : 'var(--bg-tertiary)',
                                    color: angle.captured
                                        ? 'var(--color-success)' : i === currentAngleIdx
                                            ? 'var(--color-primary)' : 'var(--text-tertiary)',
                                    cursor: 'pointer', transition: 'all 0.2s ease',
                                }}
                            >
                                {angle.captured ? <Check size={12} weight="bold" /> : <span>{angle.emoji}</span>}
                                {angle.label}
                                {angle.captured && <ArrowCounterClockwise size={10} weight="bold" style={{ marginLeft: 2, opacity: 0.6 }} />}
                            </button>
                        ))}
                    </div>
                </div>
            )}

            {/* Instruction banner */}
            {multiAngle && !allCaptured && (
                <div style={{
                    textAlign: 'center', marginBottom: 10, padding: '10px 16px',
                    background: 'var(--color-primary-bg)', borderRadius: 10,
                    color: 'var(--color-primary)', fontSize: 14, fontWeight: 600,
                    letterSpacing: '0.01em',
                }}>
                    <span style={{ fontSize: 18, marginRight: 6 }}>{currentAngle?.emoji}</span>
                    {currentAngle?.instruction}
                </div>
            )}

            {/* Viewfinder container */}
            <div className="face-viewfinder-container" style={{ position: 'relative', borderRadius: 12, overflow: 'hidden', background: '#000', aspectRatio: '4/3', maxHeight: 360 }}>
                {/* Local webcam video */}
                <video
                    ref={videoRef}
                    autoPlay
                    playsInline
                    muted
                    style={{
                        width: '100%',
                        height: '100%',
                        objectFit: 'cover',
                        display: (selectedCamera === 'local' && !localUnavailable) ? 'block' : 'none',
                        transform: 'scaleX(-1)',
                    }}
                />

                {/* Backend camera MJPEG frame stream fallback */}
                <img
                    ref={imgRef}
                    alt="Camera feed"
                    src={backendFrameUrl || undefined}
                    style={{
                        width: '100%',
                        height: '100%',
                        objectFit: 'cover',
                        display: (selectedCamera !== 'local' || localUnavailable) && backendFrameUrl ? 'block' : 'none',
                    }}
                />

                {/* Oval guide overlay */}
                <div style={{
                    position: 'absolute', inset: 0,
                    display: 'flex', alignItems: 'center', justifyContent: 'center',
                    pointerEvents: 'none',
                }}>
                    <div style={{
                        width: '56%', height: '74%',
                        borderRadius: '50%',
                        border: `3px dashed ${allCaptured ? 'var(--color-success)' : 'rgba(59, 130, 246, 0.7)'}`,
                        boxShadow: '0 0 0 9999px rgba(10, 15, 29, 0.45)',
                        transition: 'border-color 0.3s ease',
                    }} />
                </div>

                {/* Flash effect on capture */}
                {flashActive && (
                    <div style={{
                        position: 'absolute', inset: 0,
                        background: 'white', opacity: 0.8,
                        animation: 'fade-out 0.25s forwards',
                        pointerEvents: 'none',
                    }} />
                )}

                {/* Camera selector pills (top-left) */}
                {(backendCameras.length > 0) && (
                    <div style={{
                        position: 'absolute', top: 10, left: 10,
                        display: 'flex', gap: 4, zIndex: 10,
                    }}>
                        {!localUnavailable && (
                            <button
                                type="button"
                                onClick={() => setSelectedCamera('local')}
                                style={{
                                    padding: '3px 8px', borderRadius: 6, fontSize: 11, fontWeight: 600,
                                    background: selectedCamera === 'local' ? 'var(--color-primary)' : 'rgba(0,0,0,0.6)',
                                    color: 'white', border: 'none', cursor: 'pointer', backdropFilter: 'blur(4px)',
                                }}
                            >
                                Local Cam
                            </button>
                        )}
                        {backendCameras.map(c => (
                            <button
                                key={c.id}
                                type="button"
                                onClick={() => setSelectedCamera(c.id)}
                                style={{
                                    padding: '3px 8px', borderRadius: 6, fontSize: 11, fontWeight: 600,
                                    background: selectedCamera === c.id ? 'var(--color-primary)' : 'rgba(0,0,0,0.6)',
                                    color: 'white', border: 'none', cursor: 'pointer', backdropFilter: 'blur(4px)',
                                }}
                            >
                                {c.name}
                            </button>
                        ))}
                    </div>
                )}

                {/* Camera loading state */}
                {!cameraReady && (
                    <div style={{
                        position: 'absolute', inset: 0,
                        display: 'flex', alignItems: 'center', justifyContent: 'center',
                        color: 'var(--text-secondary)', gap: 8,
                    }}>
                        <CircleNotch size={24} className="spin" />
                        <span>Starting camera…</span>
                    </div>
                )}

                {/* Hint label */}
                {cameraReady && (
                    <div style={{
                        position: 'absolute', bottom: 0, left: 0, right: 0,
                        padding: '8px 12px', background: 'rgba(0,0,0,0.55)',
                        color: '#cbd5e1', fontSize: 12, textAlign: 'center',
                    }}>
                        Center your face in the oval, then capture
                    </div>
                )}
            </div>

            {/* Action buttons */}
            <div className="face-capture-actions">
                <button className="btn btn-secondary" onClick={onCancel}>Cancel</button>

                {multiAngle ? (
                    allCaptured ? (
                        <button className="btn btn-primary" onClick={handleFinishMultiAngle}>
                            <Check size={16} weight="bold" /> Complete Enrollment ({capturedCount} angles)
                        </button>
                    ) : (
                        <button
                            className="btn btn-primary"
                            onClick={handleAngleCapture}
                            disabled={!cameraReady || capturing}
                        >
                            {capturing
                                ? <><CircleNotch size={16} className="spin" /> Capturing…</>
                                : <><Camera size={16} weight="duotone" /> Capture {currentAngle?.label} ({capturedCount + 1}/{angles.length})</>
                            }
                        </button>
                    )
                ) : (
                    <button
                        className="btn btn-primary"
                        onClick={handleSingleCapture}
                        disabled={!cameraReady || capturing}
                    >
                        {capturing
                            ? <><CircleNotch size={16} className="spin" /> Capturing…</>
                            : <><Camera size={16} weight="duotone" /> Capture Face</>
                        }
                    </button>
                )}
            </div>
        </div>
    );
}
