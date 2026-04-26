import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  FiActivity,
  FiAlertTriangle,
  FiClock,
  FiLayers,
  FiPlay,
  FiRefreshCcw,
  FiShield,
  FiTarget,
} from 'react-icons/fi';
import { monitoringAPI } from '../services/api';
import '../styles/DashboardMonitoringLive.css';

function statusClass(status) {
  if (status === 'healthy' || status === 'pass' || status === 'active') return 'ok';
  if (status === 'warning') return 'warn';
  if (status === 'critical' || status === 'breach') return 'crit';
  return 'neutral';
}

function fmtDate(iso) {
  if (!iso) return '-';
  try {
    return new Date(iso).toLocaleString(undefined, {
      month: 'short', day: 'numeric', year: 'numeric',
      hour: '2-digit', minute: '2-digit',
    });
  } catch {
    return iso;
  }
}

export default function DashboardMonitoringLive() {
  const [overview, setOverview] = useState(null);
  const [selectedFarmId, setSelectedFarmId] = useState('');
  const [latest, setLatest] = useState(null);
  const [timeline, setTimeline] = useState([]);
  const [alerts, setAlerts] = useState([]);
  const [loading, setLoading] = useState(true);
  const [farmLoading, setFarmLoading] = useState(false);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');
  const [autoRefresh, setAutoRefresh] = useState(false);
  const autoRefreshRef = useRef(null);
  const successTimer = useRef(null);
  const errorTimer = useRef(null);

  function flashSuccess(msg) {
    setSuccess(msg);
    clearTimeout(successTimer.current);
    successTimer.current = setTimeout(() => setSuccess(''), 5000);
  }

  function flashError(msg) {
    setError(msg);
    clearTimeout(errorTimer.current);
    errorTimer.current = setTimeout(() => setError(''), 8000);
  }

  const activeFarms = overview?.active_farms || [];

  const warningCount = useMemo(() => {
    if (!latest?.kpis) return 0;
    return latest.kpis.filter((k) => k.status === 'warning').length;
  }, [latest]);

  const breachCount = useMemo(() => {
    if (!latest?.kpis) return 0;
    return latest.kpis.filter((k) => k.status === 'breach').length;
  }, [latest]);

  function scoreClass(score) {
    if (score == null) return 'neutral';
    if (score >= 80) return 'ok';
    if (score >= 50) return 'warn';
    return 'crit';
  }

  useEffect(() => {
    initialize();
  }, []);

  useEffect(() => {
    if (!selectedFarmId) return;
    loadFarmData(selectedFarmId);
  }, [selectedFarmId]);

  useEffect(() => {
    if (autoRefresh) {
      autoRefreshRef.current = setInterval(() => {
        refreshAll();
      }, 60_000);
    } else {
      clearInterval(autoRefreshRef.current);
    }
    return () => clearInterval(autoRefreshRef.current);
  }, [autoRefresh, selectedFarmId]);

  async function refreshAll() {
    try {
      const res = await monitoringAPI.liveOverview(10);
      const payload = res?.data?.data || {};
      setOverview(payload);
      if (selectedFarmId) {
        await loadFarmData(selectedFarmId);
      }
    } catch {
      // Silent refresh failure — don't overwrite user-facing error
    }
  }

  async function initialize() {
    try {
      setLoading(true);
      setError('');
      const res = await monitoringAPI.liveOverview(10);
      const payload = res?.data?.data || {};
      setOverview(payload);

      const preferred = payload?.latest_snapshots?.[0]?.farm_id || payload?.active_farms?.[0]?.farm_id;
      if (preferred) {
        const prefStr = String(preferred);
        setSelectedFarmId((prev) => {
          if (prev === prefStr) {
            loadFarmData(prefStr);
          }
          return prefStr;
        });
      }
    } catch (err) {
      flashError(err?.response?.data?.error || err.message || 'Failed to load live monitoring overview.');
    } finally {
      setLoading(false);
    }
  }

  async function loadFarmData(farmId) {
    try {
      setFarmLoading(true);
      setError('');
      const [latestRes, timelineRes, alertsRes] = await Promise.all([
        monitoringAPI.liveFarmLatest(farmId),
        monitoringAPI.liveFarmTimeline(farmId, 20),
        monitoringAPI.liveAlerts({ farm_id: farmId, active_only: true, limit: 20 }),
      ]);

      setLatest(latestRes?.data?.data || null);
      setTimeline(timelineRes?.data?.data || []);
      setAlerts(alertsRes?.data?.data || []);
    } catch (err) {
      if (err?.response?.status === 404) {
        setLatest(null);
        setTimeline([]);
        setAlerts([]);
      } else {
        flashError(err?.response?.data?.error || err.message || 'Failed to load selected farm monitoring data.');
      }
    } finally {
      setFarmLoading(false);
    }
  }

  async function runNow() {
    try {
      setRunning(true);
      setError('');
      await monitoringAPI.runLive();
      const overviewRes = await monitoringAPI.liveOverview(10);
      const payload = overviewRes?.data?.data || {};
      setOverview(payload);
      if (selectedFarmId) {
        await loadFarmData(selectedFarmId);
      }
      flashSuccess('Monitoring run completed. Results updated.');
    } catch (err) {
      flashError(err?.response?.data?.error || err.message || 'Failed to run live monitoring.');
    } finally {
      setRunning(false);
    }
  }

  async function ackAlert(alertId) {
    try {
      await monitoringAPI.acknowledgeAlert(alertId);
      setAlerts((prev) => prev.filter((a) => a.id !== alertId));
      monitoringAPI.liveOverview(10).then((res) => {
        setOverview(res?.data?.data || {});
      }).catch(() => {});
    } catch (err) {
      flashError(err?.response?.data?.error || err.message || 'Failed to acknowledge alert.');
    }
  }

  return (
    <div className="monitoring-live ml-shell">
      {loading && (
        <div className="ml-loading-overlay">
          <div className="ml-spinner" />
          <span>Loading live monitoring...</span>
        </div>
      )}

      <section className="ml-hero">
        <div>
          <p className="ml-kicker">Monitoring Command Center</p>
          <h2>Live Farm Monitoring</h2>
          <p>
            Real-time status for active farms, current KPI breaches, open alerts, and recent run timeline.
            Run monitoring instantly or track farm health with auto-refresh.
          </p>
        </div>

        <div className="ml-hero-actions">
          <Link to="/monitoring/snapshots" className="btn btn-ghost btn-sm">Snapshot Console</Link>
          <Link to="/monitoring/resolutions" className="btn btn-ghost btn-sm">Issue Resolutions</Link>
          <button className="btn btn-secondary btn-sm" onClick={refreshAll} disabled={loading || running}>
            <FiRefreshCcw /> Refresh
          </button>
          <button className="btn btn-primary btn-sm" onClick={runNow} disabled={running || loading}>
            <FiPlay /> {running ? 'Running...' : 'Run Monitoring'}
          </button>
        </div>
      </section>

      <div className="ml-toolbar ml-toolbar--panel">
        <div className="ml-controls ml-controls--farm">
          <label>
            Active Farm
            <select
              value={selectedFarmId}
              onChange={(e) => setSelectedFarmId(e.target.value)}
              disabled={loading}
            >
              <option value="">Select farm</option>
              {activeFarms.map((f) => (
                <option key={f.farm_id} value={String(f.farm_id)}>
                  Farm {f.farm_id}
                </option>
              ))}
            </select>
          </label>
        </div>

        <div className="ml-actions">
          <label className="ml-auto-refresh-label">
            <input
              type="checkbox"
              checked={autoRefresh}
              onChange={(e) => setAutoRefresh(e.target.checked)}
            />
            Auto-refresh (60s)
          </label>
        </div>
      </div>

      {error && <div className="monitoring-alert monitoring-alert-error">{error}</div>}
      {success && <div className="monitoring-alert monitoring-alert-success">{success}</div>}

      <div className="ml-kpis ml-kpis--cards">
        <div className="ml-kpi">
          <span className="ml-kpi-icon"><FiClock /></span>
          <span>Last Run</span>
          <strong className={`status-pill ${statusClass(overview?.latest_run?.status)}`}>
            {overview?.latest_run?.status || 'never'}
          </strong>
        </div>
        <div className="ml-kpi">
          <span className="ml-kpi-icon"><FiShield /></span>
          <span>Farm Status</span>
          <strong className={`status-pill ${statusClass(latest?.overall_status)}`}>
            {latest?.overall_status || 'no data'}
          </strong>
        </div>
        <div className="ml-kpi">
          <span className="ml-kpi-icon"><FiTarget /></span>
          <span>Score</span>
          <strong className={`score-value score-${scoreClass(latest?.score)}`}>
            {latest?.score != null ? `${latest.score}%` : '-'}
          </strong>
        </div>
        <div className="ml-kpi">
          <span className="ml-kpi-icon"><FiAlertTriangle /></span>
          <span>Breaches</span>
          <strong className={breachCount > 0 ? 'text-crit' : ''}>{breachCount}</strong>
        </div>
        <div className="ml-kpi">
          <span className="ml-kpi-icon"><FiActivity /></span>
          <span>Warnings</span>
          <strong className={warningCount > 0 ? 'text-warn' : ''}>{warningCount}</strong>
        </div>
        <div className="ml-kpi">
          <span className="ml-kpi-icon"><FiLayers /></span>
          <span>Open Alerts</span>
          <strong className={overview?.open_alerts > 0 ? 'text-crit' : ''}>{overview?.open_alerts ?? '-'}</strong>
        </div>
      </div>

      {farmLoading && (
        <div className="ml-farm-loading">
          <div className="ml-spinner ml-spinner-sm" /> Loading farm data...
        </div>
      )}

      <div className="ml-grid">
        <section className="ml-card">
          <div className="ml-card-head">
            <h3>KPI Results</h3>
            <span className="ml-card-sub">Current snapshot for selected farm</span>
          </div>
          {!latest?.kpis?.length ? (
            <div className="ml-empty">No KPI snapshot yet for selected farm.</div>
          ) : (
            <div className="ml-table-wrap">
              <table className="monitoring-table">
                <thead>
                  <tr>
                    <th>KPI</th>
                    <th>Status</th>
                    <th>Actual</th>
                    <th>Threshold</th>
                    <th>Points</th>
                  </tr>
                </thead>
                <tbody>
                  {latest.kpis.map((k) => (
                    <tr key={`${k.kpi_name || k.name}-${k.id || k.kpi_label}`}>
                      <td>{k.kpi_label || k.label}</td>
                      <td>
                        <span className={`status-pill ${statusClass(k.status)}`}>
                          {k.status}
                        </span>
                      </td>
                      <td>{k.actual_text ?? k.actual ?? '-'}</td>
                      <td>{k.threshold_text ?? k.threshold ?? '-'}</td>
                      <td>
                        {Number.isFinite(Number(k.combined_points))
                          ? `${Number(k.combined_points) > 0 ? '+' : ''}${Number(k.combined_points)}`
                          : '0'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <section className="ml-card">
          <div className="ml-card-head">
            <h3>Open Alerts</h3>
            <span className="ml-card-sub">Acknowledge to clear active alert queue</span>
          </div>
          {!alerts.length ? (
            <div className="ml-empty">No open alerts for this farm.</div>
          ) : (
            <div className="ml-alert-list">
              {alerts.map((a) => (
                <div className="ml-alert" key={a.id}>
                  <div>
                    <div className="ml-alert-title">{a.title}</div>
                    <div className="ml-alert-msg">{a.message}</div>
                  </div>
                  <div className="ml-alert-actions">
                    <span className={`status-pill ${statusClass(a.severity)}`}>{a.severity}</span>
                    <button className="btn btn-secondary btn-xs" onClick={() => ackAlert(a.id)}>
                      Ack
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      </div>

      <section className="ml-card">
        <div className="ml-card-head">
          <h3>Farm Timeline (Recent Runs)</h3>
          <span className="ml-card-sub">Execution history and trend baseline</span>
        </div>
        {!timeline.length ? (
          <div className="ml-empty">No run history for this farm yet.</div>
        ) : (
          <div className="ml-table-wrap">
            <table className="monitoring-table">
              <thead>
                <tr>
                  <th>Run</th>
                  <th>Status</th>
                  <th>Score</th>
                  <th>Breaches</th>
                  <th>Warnings</th>
                  <th>Time</th>
                </tr>
              </thead>
              <tbody>
                {timeline.map((row) => (
                  <tr key={row.id}>
                    <td>{row.run_id}</td>
                    <td>
                      <span className={`status-pill ${statusClass(row.overall_status)}`}>
                        {row.overall_status}
                      </span>
                    </td>
                    <td>
                      <span className={`score-value score-${scoreClass(row.score)}`}>
                        {row.score != null ? `${row.score}%` : '-'}
                      </span>
                    </td>
                    <td>{row.breaches_count}</td>
                    <td>{row.warnings_count}</td>
                    <td>{fmtDate(row.evaluated_at || row.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
