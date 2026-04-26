import React, { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  FiActivity,
  FiAlertTriangle,
  FiBarChart2,
  FiClock,
  FiDatabase,
  FiDroplet,
  FiPackage,
  FiRefreshCcw,
  FiShield,
  FiTarget,
  FiTrendingUp,
} from 'react-icons/fi';
import { analyticsAPI, monitoringAPI } from '../services/api';

const formatCount = (value) => Number(value || 0).toLocaleString();
const formatNumber = (value, digits = 1) => Number(value || 0).toFixed(digits);

function formatDateTime(value) {
  if (!value) return '—';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return String(value);
  return d.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

function statusClass(status) {
  const s = String(status || '').toLowerCase();
  if (s === 'critical' || s === 'failed' || s === 'high') return 'home-chip--critical';
  if (s === 'warning' || s === 'medium' || s === 'running') return 'home-chip--warning';
  if (s === 'healthy' || s === 'completed' || s === 'pass' || s === 'low') return 'home-chip--ok';
  return 'home-chip--neutral';
}

export default function DashboardHome() {
  const [bundle, setBundle] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const load = async () => {
    setLoading(true);
    setError(null);

    const jobs = {
      health: analyticsAPI.health(),
      farms: analyticsAPI.farmsSummary(),
      districts: analyticsAPI.districtsSummary(),
      dailyMilk: analyticsAPI.dailyMilk({ days: 90 }),
      anomalies: analyticsAPI.anomalies({ days: 90 }),
      advancedAnomalies: analyticsAPI.advancedAnomalies(),
      quality: analyticsAPI.quality(),
      weekly: analyticsAPI.weeklyReport(),
      forecast: analyticsAPI.milkForecast(),
      mortality: analyticsAPI.mortalityRisk(),
      warnings: analyticsAPI.earlyWarnings(),
      butchery: analyticsAPI.butcherySummary(),
      monitoringOverview: monitoringAPI.liveOverview(12),
      monitoringRuns: monitoringAPI.listRuns(20),
    };

    try {
      const entries = Object.entries(jobs);
      const settled = await Promise.allSettled(entries.map(([, promise]) => promise));

      const data = {};
      entries.forEach(([key], idx) => {
        const result = settled[idx];
        data[key] = result.status === 'fulfilled' ? result.value?.data : null;
      });

      const runs = Array.isArray(data.monitoringRuns?.data) ? data.monitoringRuns.data : [];
      const latestRun = runs[0] || null;

      let latestRunDetail = null;
      if (latestRun?.id) {
        try {
          const detailRes = await monitoringAPI.getRunSnapshots(latestRun.id);
          latestRunDetail = detailRes?.data?.data || null;
        } catch {
          latestRunDetail = null;
        }
      }

      if (!Object.values(data).some(Boolean)) {
        throw new Error('All dashboard data endpoints returned empty responses.');
      }

      setBundle({ ...data, latestRunDetail });
    } catch (err) {
      setError(err?.response?.data?.error || err?.message || 'Unable to load command dashboard data');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { load(); }, []);

  const model = useMemo(() => {
    if (!bundle) return null;

    const warnings = Array.isArray(bundle?.warnings?.warnings) ? bundle.warnings.warnings : [];
    const mortality = Array.isArray(bundle?.mortality?.top_risks) ? bundle.mortality.top_risks : [];
    const anomalies = Array.isArray(bundle?.anomalies?.signals) ? bundle.anomalies.signals : [];
    const qualityRows = Array.isArray(bundle?.quality?.table_scores) ? bundle.quality.table_scores : [];
    const forecastRows = Array.isArray(bundle?.forecast?.forecasts) ? bundle.forecast.forecasts : [];
    const milkRows = Array.isArray(bundle?.dailyMilk?.data) ? bundle.dailyMilk.data : [];

    const monitoringRuns = Array.isArray(bundle?.monitoringRuns?.data) ? bundle.monitoringRuns.data : [];
    const latestRun = monitoringRuns[0] || null;

    const snapshots = Array.isArray(bundle?.latestRunDetail?.snapshots)
      ? bundle.latestRunDetail.snapshots
      : [];

    const worstSnapshots = [...snapshots]
      .sort((a, b) => Number(a.points_percent ?? 0) - Number(b.points_percent ?? 0))
      .slice(0, 5);

    const farm186 = snapshots.find((s) => Number(s.farm_id) === 186) || null;

    return {
      warnings,
      mortality,
      anomalies,
      qualityRows,
      forecastRows,
      milkRows,
      monitoringRuns,
      latestRun,
      snapshots,
      worstSnapshots,
      farm186,
    };
  }, [bundle]);

  if (loading) return <div className="page-loader">Loading operations command dashboard…</div>;
  if (error || !model) {
    return (
      <div className="page-loader">
        <span>{error || 'Dashboard data unavailable'}</span>
        <button className="btn btn-sm" onClick={load} style={{ marginLeft: 8 }}>Retry</button>
      </div>
    );
  }

  const cards = [
    {
      label: 'Farms Tracked',
      value: formatCount(bundle?.farms?.farm_count),
      icon: FiDatabase,
      tone: 'accent',
    },
    {
      label: 'Snapshot Runs (20)',
      value: formatCount(model.monitoringRuns.length),
      icon: FiClock,
      tone: 'info',
    },
    {
      label: 'Critical Farms (Latest Run)',
      value: formatCount(model.latestRun?.farms_critical),
      icon: FiAlertTriangle,
      tone: 'error',
    },
    {
      label: 'Average Snapshot Score',
      value: `${formatNumber(model.latestRun?.average_score, 1)}%`,
      icon: FiTarget,
      tone: 'warning',
    },
    {
      label: 'Early Warnings',
      value: formatCount(bundle?.warnings?.total_warnings),
      icon: FiShield,
      tone: 'warning',
    },
    {
      label: 'High Mortality Risk',
      value: formatCount(bundle?.mortality?.high_risk_farms),
      icon: FiActivity,
      tone: 'error',
    },
  ];

  const recentMilkRows = [...model.milkRows].slice(-6).reverse();

  return (
    <div className="home-command">
      <section className="home-hero">
        <div>
          <p className="home-kicker">Unified Operations Command</p>
          <h2>Farm Intelligence Dashboard</h2>
          <p>
            Built on live U-LITS telemetry and monitoring snapshots. This board blends data quality,
            KPI outcomes, risk pressure, and historical snapshot scoring into one execution view.
          </p>
        </div>
        <div className="home-hero-actions">
          <button type="button" className="btn btn-secondary btn-sm" onClick={load}>
            <FiRefreshCcw /> Refresh Data
          </button>
          <Link to="/monitoring/snapshots" className="btn btn-primary btn-sm">Open Snapshot Console</Link>
          <Link to="/monitoring/live" className="btn btn-ghost btn-sm">Live Monitoring</Link>
        </div>
      </section>

      <section className="home-card-grid">
        {cards.map((card) => (
          <article key={card.label} className={`home-card home-card--${card.tone}`}>
            <span className="home-card-icon"><card.icon /></span>
            <div>
              <p>{card.label}</p>
              <strong>{card.value}</strong>
            </div>
          </article>
        ))}
      </section>

      <section className="home-main-grid">
        <article className="home-panel home-panel--wide">
          <header className="home-panel-head">
            <h3><FiBarChart2 /> Latest Snapshot Reality</h3>
            <span className={`home-chip ${statusClass(model.latestRun?.status)}`}>{model.latestRun?.status || 'n/a'}</span>
          </header>

          <div className="home-run-meta">
            <div>
              <span>Last run</span>
              <strong>{formatDateTime(model.latestRun?.completed_at || model.latestRun?.started_at)}</strong>
            </div>
            <div>
              <span>Mode</span>
              <strong>{model.latestRun?.run_mode || '—'}</strong>
            </div>
            <div>
              <span>Farms evaluated</span>
              <strong>{formatCount(model.latestRun?.farms_evaluated ?? model.latestRun?.total_farms)}</strong>
            </div>
            <div>
              <span>Farm 186 snapshot</span>
              <strong>
                {model.farm186
                  ? `${formatNumber(model.farm186.points_percent, 1)}% · ${String(model.farm186.overall_status || '').toUpperCase()}`
                  : 'Not in latest run'}
              </strong>
            </div>
          </div>

          {model.worstSnapshots.length ? (
            <table className="data-table home-table">
              <thead>
                <tr>
                  <th>Farm</th>
                  <th>Status</th>
                  <th>Score</th>
                  <th>DQ Pts</th>
                  <th>KPI Pts</th>
                </tr>
              </thead>
              <tbody>
                {model.worstSnapshots.map((row) => (
                  <tr key={`worst-${row.id}`}>
                    <td>{row.farm_name || `Farm #${row.farm_id}`}</td>
                    <td><span className={`home-chip ${statusClass(row.overall_status)}`}>{row.overall_status || 'n/a'}</span></td>
                    <td>{formatNumber(row.points_percent, 1)}%</td>
                    <td>{Number(row.total_data_quality_points ?? 0) > 0 ? '+' : ''}{row.total_data_quality_points ?? 0}</td>
                    <td>{Number(row.total_kpi_points ?? 0) > 0 ? '+' : ''}{row.total_kpi_points ?? 0}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p className="empty-state">No snapshot detail available yet for latest run.</p>
          )}
        </article>

        <article className="home-panel">
          <header className="home-panel-head">
            <h3><FiAlertTriangle /> Priority Watchlist</h3>
          </header>
          <div className="home-list">
            {model.warnings.slice(0, 5).map((w, idx) => (
              <div className="home-list-item" key={`warn-${w.farm_id || idx}`}>
                <div>
                  <strong>Farm {w.farm_id || '—'}</strong>
                  <p>{(w.trigger_reasons || []).slice(0, 2).join(' • ') || w.recommended_action || 'Review risk drivers'}</p>
                </div>
                <span className={`home-chip ${statusClass(w.warning_level)}`}>{w.warning_level || 'n/a'}</span>
              </div>
            ))}
            {!model.warnings.length && <p className="empty-state">No warning rows currently.</p>}
          </div>
        </article>
      </section>

      <section className="home-main-grid home-main-grid--bottom">
        <article className="home-panel">
          <header className="home-panel-head">
            <h3><FiDroplet /> Milk Pulse (Recent)</h3>
          </header>
          {recentMilkRows.length ? (
            <table className="data-table home-table">
              <thead><tr><th>Date</th><th>Farm</th><th>Milk</th></tr></thead>
              <tbody>
                {recentMilkRows.map((row, idx) => (
                  <tr key={`milk-${row.farm_id || 'f'}-${row.date || idx}`}>
                    <td>{String(row.date || row.event_date || '—').slice(0, 10)}</td>
                    <td>{row.farm_id ?? '—'}</td>
                    <td>{formatNumber(row.daily_milk ?? row.total_milk ?? 0, 2)} L</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p className="empty-state">No milk activity records loaded.</p>
          )}
        </article>

        <article className="home-panel">
          <header className="home-panel-head">
            <h3><FiTrendingUp /> Forecast Snapshot</h3>
          </header>
          <div className="home-list">
            {model.forecastRows.slice(0, 5).map((row, idx) => (
              <div className="home-list-item" key={`fc-${row.farm_id || idx}`}>
                <div>
                  <strong>Farm {row.farm_id || '—'}</strong>
                  <p>
                    Next 3 days: {(row.forecast_values || []).slice(0, 3).map((v) => `${formatNumber(v, 1)}L`).join(', ') || 'n/a'}
                  </p>
                </div>
                <span className={`home-chip ${statusClass(row.confidence)}`}>{row.confidence || 'n/a'}</span>
              </div>
            ))}
            {!model.forecastRows.length && <p className="empty-state">No forecast artifact found.</p>}
          </div>
        </article>

        <article className="home-panel">
          <header className="home-panel-head">
            <h3><FiPackage /> Data Quality Tables</h3>
          </header>
          <div className="home-list">
            {model.qualityRows.slice(0, 6).map((row, idx) => (
              <div className="home-list-item" key={`quality-${row.table_name || idx}`}>
                <div>
                  <strong>{row.table_name || 'Unknown table'}</strong>
                  <p>Overall score: {formatNumber(row.overall_score, 2)}</p>
                </div>
                <span className={`home-chip ${statusClass(row.quality_level)}`}>{row.quality_level || 'n/a'}</span>
              </div>
            ))}
            {!model.qualityRows.length && <p className="empty-state">No quality scorecard found.</p>}
          </div>
        </article>
      </section>
    </div>
  );
}
