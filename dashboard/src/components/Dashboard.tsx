/**
 * QRNE-X Real-Time Dashboard
 * Displays live routing metrics, confidence charts, state vector visualization,
 * and event log from WebSocket stream.
 */

import { useState, useEffect, useMemo } from 'react';
import {
  LineChart, Line, AreaChart, Area, BarChart, Bar,
  XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, Legend,
} from 'recharts';
import { useWebSocket } from '../hooks/useWebSocket';
import type { RoutingDecision, MetricsSummary } from '../types';

const API_URL = import.meta.env.VITE_API_URL || 'http://localhost:3000';

interface DashboardProps {
  token: string;
  onLogout: () => void;
}

export default function Dashboard({ token, onLogout }: DashboardProps) {
  const { decisions, isConnected, latestDecision, pause, resume, isPaused } = useWebSocket(token);
  const [metrics, setMetrics] = useState<MetricsSummary | null>(null);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [simulating, setSimulating] = useState(false);

  // Fetch metrics summary periodically
  useEffect(() => {
    const fetchMetrics = async () => {
      try {
        const res = await fetch(`${API_URL}/metrics/summary`, {
          headers: { Authorization: `Bearer ${token}` },
        });
        if (res.ok) {
          setMetrics(await res.json());
        }
      } catch {
        // Silently fail — dashboard still shows WS data
      }
    };

    fetchMetrics();
    const interval = setInterval(fetchMetrics, 10000);
    return () => clearInterval(interval);
  }, [token]);

  // Create a session for simulation
  const startSession = async () => {
    try {
      const res = await fetch(`${API_URL}/sessions`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ quantum_mode: 'mock' }),
      });

      if (res.ok) {
        const data = await res.json();
        setSessionId(data.session_id);
      }
    } catch (err) {
      console.error('Session creation failed:', err);
    }
  };

  // Simulate routing signals
  const simulateSignals = async () => {
    if (!sessionId) {
      await startSession();
      return;
    }

    setSimulating(true);

    for (let i = 0; i < 50; i++) {
      try {
        await fetch(`${API_URL}/routing/signal`, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            Authorization: `Bearer ${token}`,
          },
          body: JSON.stringify({
            session_id: sessionId,
            signal: {
              frequency_hz: 2.4e9 + Math.random() * 3.6e9,
              phase_rad: (Math.random() - 0.5) * 2 * Math.PI,
              amplitude_dbm: -50 + Math.random() * 60,
              snr_db: 5 + Math.random() * 30,
            },
          }),
        });
        await new Promise((r) => setTimeout(r, 100));
      } catch {
        break;
      }
    }

    setSimulating(false);
  };

  // Prepare chart data from decisions (newest first → reverse for time-series)
  const chartData = useMemo(() => {
    return decisions
      .slice(0, 100)
      .reverse()
      .map((d, i) => ({
        idx: i,
        time: new Date(d.timestamp).toLocaleTimeString('en-US', { hour12: false }),
        confidence: d.confidence,
        isolation_db: d.isolation_db,
        loss_db: d.loss_db,
        latency_ms: d.latency_ms,
        sigma_norm: d.sigma_norm,
        mode: d.mode,
      }));
  }, [decisions]);

  // Mode distribution
  const modeStats = useMemo(() => {
    const total = decisions.length || 1;
    const hybrid = decisions.filter((d) => d.mode === 'hybrid').length;
    const fallback = decisions.filter((d) => d.mode === 'fallback').length;
    return [
      { name: 'Hybrid', count: hybrid, pct: ((hybrid / total) * 100).toFixed(1) },
      { name: 'Fallback', count: fallback, pct: ((fallback / total) * 100).toFixed(1) },
    ];
  }, [decisions]);

  return (
    <div className="app-container">
      {/* ── Header ── */}
      <header className="header">
        <div className="header-brand">
          <h1>QRNE-X</h1>
          <span className="version">v1.0.0</span>
        </div>
        <div className="header-status">
          <div className="status-indicator">
            <div className={`status-dot ${isConnected ? 'connected' : 'disconnected'}`} />
            <span>{isConnected ? 'Live' : 'Disconnected'}</span>
          </div>

          <button
            className="btn-primary"
            style={{ width: 'auto', padding: '8px 20px', fontSize: '0.8rem' }}
            onClick={isPaused ? resume : pause}
          >
            {isPaused ? '▶ Resume' : '⏸ Pause'}
          </button>

          <button
            className="btn-primary"
            style={{
              width: 'auto', padding: '8px 20px', fontSize: '0.8rem',
              background: simulating ? 'var(--accent-amber)' : undefined,
            }}
            onClick={simulateSignals}
            disabled={simulating}
          >
            {simulating ? '⟳ Simulating...' : sessionId ? '⚡ Send Signals' : '⚡ Start Session'}
          </button>

          <button
            style={{
              background: 'transparent', border: '1px solid var(--border-subtle)',
              color: 'var(--text-secondary)', padding: '8px 16px', borderRadius: '8px',
              cursor: 'pointer', fontSize: '0.8rem',
            }}
            onClick={onLogout}
          >
            Logout
          </button>
        </div>
      </header>

      {/* ── Dashboard Grid ── */}
      <main className="dashboard">
        {/* ── Row 1: Metric Cards ── */}
        <div className="card metric-card">
          <div className="card-header"><span className="card-title">Avg Confidence</span></div>
          <div className={`card-value ${(metrics?.avg_confidence ?? 0) >= 0.75 ? 'good' : 'warning'}`}>
            {metrics?.avg_confidence?.toFixed(3) ?? '—'}
          </div>
          <div className="card-subtitle">Threshold: 0.750</div>
        </div>

        <div className="card metric-card">
          <div className="card-header"><span className="card-title">Avg Latency</span></div>
          <div className={`card-value ${(metrics?.avg_latency_ms ?? 0) <= 10 ? 'good' : 'danger'}`}>
            {metrics?.avg_latency_ms?.toFixed(1) ?? '—'}
            <span style={{ fontSize: '1rem', opacity: 0.6 }}> ms</span>
          </div>
          <div className="card-subtitle">SLA: {'<'} 10ms</div>
        </div>

        <div className="card metric-card">
          <div className="card-header"><span className="card-title">Avg Isolation</span></div>
          <div className={`card-value ${(metrics?.avg_isolation_db ?? 0) >= 25 ? 'good' : 'warning'}`}>
            {metrics?.avg_isolation_db?.toFixed(1) ?? '—'}
            <span style={{ fontSize: '1rem', opacity: 0.6 }}> dB</span>
          </div>
          <div className="card-subtitle">Target: ≥ 25 dB</div>
        </div>

        <div className="card metric-card">
          <div className="card-header"><span className="card-title">Fallback Rate</span></div>
          <div className={`card-value ${(metrics?.fallback_rate ?? 0) <= 20 ? 'info' : 'danger'}`}>
            {metrics?.fallback_rate?.toFixed(1) ?? '—'}
            <span style={{ fontSize: '1rem', opacity: 0.6 }}>%</span>
          </div>
          <div className="card-subtitle">{metrics?.active_sessions ?? 0} active sessions</div>
        </div>

        {/* ── Row 2: Confidence & Isolation Charts ── */}
        <div className="card chart-card">
          <div className="card-header">
            <span className="card-title">Confidence Over Time</span>
            <span style={{ fontFamily: 'var(--font-mono)', fontSize: '0.7rem', color: 'var(--text-muted)' }}>
              Last {chartData.length} events
            </span>
          </div>
          <ResponsiveContainer width="100%" height={250}>
            <AreaChart data={chartData}>
              <defs>
                <linearGradient id="confGradient" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="5%" stopColor="#06d6a0" stopOpacity={0.3} />
                  <stop offset="95%" stopColor="#06d6a0" stopOpacity={0} />
                </linearGradient>
              </defs>
              <CartesianGrid strokeDasharray="3 3" />
              <XAxis dataKey="time" tick={{ fontSize: 10 }} />
              <YAxis domain={[0, 1]} tick={{ fontSize: 10 }} />
              <Tooltip
                contentStyle={{ background: '#111827', border: '1px solid rgba(148,163,184,0.2)', borderRadius: '8px' }}
                labelStyle={{ color: '#94a3b8' }}
              />
              <Area type="monotone" dataKey="confidence" stroke="#06d6a0" fill="url(#confGradient)" strokeWidth={2} dot={false} />
              {/* Threshold line */}
              <Line type="monotone" dataKey={() => 0.75} stroke="#f59e0b" strokeDasharray="5 5" strokeWidth={1} dot={false} name="Threshold" />
            </AreaChart>
          </ResponsiveContainer>
        </div>

        <div className="card chart-card">
          <div className="card-header">
            <span className="card-title">Isolation & Loss (dB)</span>
          </div>
          <ResponsiveContainer width="100%" height={250}>
            <LineChart data={chartData}>
              <CartesianGrid strokeDasharray="3 3" />
              <XAxis dataKey="time" tick={{ fontSize: 10 }} />
              <YAxis tick={{ fontSize: 10 }} />
              <Tooltip
                contentStyle={{ background: '#111827', border: '1px solid rgba(148,163,184,0.2)', borderRadius: '8px' }}
                labelStyle={{ color: '#94a3b8' }}
              />
              <Legend />
              <Line type="monotone" dataKey="isolation_db" stroke="#3b82f6" strokeWidth={2} dot={false} name="Isolation (dB)" />
              <Line type="monotone" dataKey="loss_db" stroke="#ec4899" strokeWidth={2} dot={false} name="Loss (dB)" />
            </LineChart>
          </ResponsiveContainer>
        </div>

        {/* ── Row 3: Latency & Mode Distribution ── */}
        <div className="card chart-card">
          <div className="card-header">
            <span className="card-title">Routing Latency (ms)</span>
          </div>
          <ResponsiveContainer width="100%" height={250}>
            <AreaChart data={chartData}>
              <defs>
                <linearGradient id="latGradient" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="5%" stopColor="#8b5cf6" stopOpacity={0.3} />
                  <stop offset="95%" stopColor="#8b5cf6" stopOpacity={0} />
                </linearGradient>
              </defs>
              <CartesianGrid strokeDasharray="3 3" />
              <XAxis dataKey="time" tick={{ fontSize: 10 }} />
              <YAxis tick={{ fontSize: 10 }} />
              <Tooltip
                contentStyle={{ background: '#111827', border: '1px solid rgba(148,163,184,0.2)', borderRadius: '8px' }}
                labelStyle={{ color: '#94a3b8' }}
              />
              <Area type="monotone" dataKey="latency_ms" stroke="#8b5cf6" fill="url(#latGradient)" strokeWidth={2} dot={false} />
              {/* 10ms SLA line */}
              <Line type="monotone" dataKey={() => 10} stroke="#ef4444" strokeDasharray="5 5" strokeWidth={1} dot={false} name="SLA (10ms)" />
            </AreaChart>
          </ResponsiveContainer>
        </div>

        <div className="card chart-card">
          <div className="card-header">
            <span className="card-title">Mode Distribution</span>
            <span style={{ fontFamily: 'var(--font-mono)', fontSize: '0.7rem', color: 'var(--text-muted)' }}>
              {decisions.length} total decisions
            </span>
          </div>
          <ResponsiveContainer width="100%" height={250}>
            <BarChart data={modeStats} layout="vertical">
              <CartesianGrid strokeDasharray="3 3" />
              <XAxis type="number" tick={{ fontSize: 10 }} />
              <YAxis dataKey="name" type="category" tick={{ fontSize: 11 }} width={70} />
              <Tooltip
                contentStyle={{ background: '#111827', border: '1px solid rgba(148,163,184,0.2)', borderRadius: '8px' }}
                formatter={(value: number, name: string) => [value, name]}
              />
              <Bar dataKey="count" fill="#06d6a0" radius={[0, 6, 6, 0]} barSize={24} />
            </BarChart>
          </ResponsiveContainer>
        </div>

        {/* ── Row 4: State Vector & Event Log ── */}
        <div className="card chart-card">
          <div className="card-header">
            <span className="card-title">Sigma Norm (σ Magnitude)</span>
          </div>
          <ResponsiveContainer width="100%" height={250}>
            <AreaChart data={chartData}>
              <defs>
                <linearGradient id="sigmaGradient" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="5%" stopColor="#f59e0b" stopOpacity={0.3} />
                  <stop offset="95%" stopColor="#f59e0b" stopOpacity={0} />
                </linearGradient>
              </defs>
              <CartesianGrid strokeDasharray="3 3" />
              <XAxis dataKey="time" tick={{ fontSize: 10 }} />
              <YAxis domain={[0, 'auto']} tick={{ fontSize: 10 }} />
              <Tooltip
                contentStyle={{ background: '#111827', border: '1px solid rgba(148,163,184,0.2)', borderRadius: '8px' }}
                labelStyle={{ color: '#94a3b8' }}
              />
              <Area type="monotone" dataKey="sigma_norm" stroke="#f59e0b" fill="url(#sigmaGradient)" strokeWidth={2} dot={false} />
            </AreaChart>
          </ResponsiveContainer>
        </div>

        <div className="card event-log-card">
          <div className="card-header">
            <span className="card-title">Live Event Log</span>
            <span style={{ fontFamily: 'var(--font-mono)', fontSize: '0.7rem', color: 'var(--text-muted)' }}>
              {isPaused ? '⏸ Paused' : '● Recording'}
            </span>
          </div>
          <div className="event-log">
            <div className="event-entry" style={{ fontWeight: 600, color: 'var(--text-muted)', borderBottom: '2px solid var(--border-subtle)' }}>
              <span>Time</span>
              <span>In</span>
              <span>Out</span>
              <span>Confidence</span>
              <span>Latency</span>
              <span>Mode</span>
            </div>
            {decisions.slice(0, 50).map((d) => (
              <div key={d.event_id} className="event-entry">
                <span>{new Date(d.timestamp).toLocaleTimeString('en-US', { hour12: false })}</span>
                <span>P{d.input_port}</span>
                <span>P{d.output_port}</span>
                <span style={{ color: d.confidence >= 0.75 ? 'var(--accent-cyan)' : 'var(--accent-amber)' }}>
                  {d.confidence.toFixed(3)}
                </span>
                <span style={{ color: d.latency_ms <= 10 ? 'var(--accent-cyan)' : 'var(--accent-red)' }}>
                  {d.latency_ms.toFixed(1)}ms
                </span>
                <span className={`mode-badge ${d.mode}`}>{d.mode}</span>
              </div>
            ))}
            {decisions.length === 0 && (
              <div style={{ textAlign: 'center', padding: '40px 0', color: 'var(--text-muted)' }}>
                Awaiting routing events...
                <br />
                <span style={{ fontSize: '0.7rem' }}>Create a session and send signals to see live data</span>
              </div>
            )}
          </div>
        </div>
      </main>
    </div>
  );
}
