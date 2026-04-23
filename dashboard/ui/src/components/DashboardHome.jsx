import React, { useEffect, useState } from 'react';
import { analyticsAPI } from '../services/api';
import { FiActivity, FiAlertTriangle, FiBarChart2, FiDatabase, FiDroplet, FiPackage, FiShield, FiTrendingUp } from 'react-icons/fi';

const formatCount = (value) => Number(value || 0).toLocaleString();
const formatNumber = (value, digits = 1) => Number(value || 0).toFixed(digits);

export default function DashboardHome() {
  const [bundle, setBundle] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      const [
        healthRes,
        farmsRes,
        districtsRes,
        dailyMilkRes,
        anomaliesRes,
        advancedAnomaliesRes,
        qualityRes,
        weeklyRes,
        forecastRes,
        mortalityRes,
        warningsRes,
        butcheryRes,
      ] = await Promise.all([
        analyticsAPI.health(),
        analyticsAPI.farmsSummary(),
        analyticsAPI.districtsSummary(),
        analyticsAPI.dailyMilk({ days: 90 }),
        analyticsAPI.anomalies({ days: 90 }),
        analyticsAPI.advancedAnomalies(),
        analyticsAPI.quality(),
        analyticsAPI.weeklyReport(),
        analyticsAPI.milkForecast(),
        analyticsAPI.mortalityRisk(),
        analyticsAPI.earlyWarnings(),
        analyticsAPI.butcherySummary(),
      ]);

      setBundle({
        health: healthRes.data,
        farms: farmsRes.data,
        districts: districtsRes.data,
        dailyMilk: dailyMilkRes.data,
        anomalies: anomaliesRes.data,
        advancedAnomalies: advancedAnomaliesRes.data,
        quality: qualityRes.data,
        weekly: weeklyRes.data,
        forecast: forecastRes.data,
        mortality: mortalityRes.data,
        warnings: warningsRes.data,
        butchery: butcheryRes.data,
      });
    } catch (err) {
      setError(err?.response?.data?.error || err?.message || 'Unable to load analytics dashboard data');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { load(); }, []);

  if (loading) return <div className="page-loader">Loading U-LITS analytics…</div>;
  if (error) return <div className="page-loader"><span>{error}</span> <button className="btn btn-sm" onClick={load} style={{marginLeft:8}}>Retry</button></div>;

  const qualityRows = Array.isArray(bundle?.quality?.table_scores) ? bundle.quality.table_scores : [];
  const anomalySignals = Array.isArray(bundle?.anomalies?.signals) ? bundle.anomalies.signals : [];
  const weeklyKpis = Array.isArray(bundle?.weekly?.kpis) ? bundle.weekly.kpis : [];
  const forecastRows = Array.isArray(bundle?.forecast?.forecasts) ? bundle.forecast.forecasts : [];
  const warningRows = Array.isArray(bundle?.warnings?.warnings) ? bundle.warnings.warnings : [];
  const mortalityRows = Array.isArray(bundle?.mortality?.top_risks) ? bundle.mortality.top_risks : [];
  const advancedSignals = Array.isArray(bundle?.advancedAnomalies?.signals) ? bundle.advancedAnomalies.signals : [];

  const dailyRows = Array.isArray(bundle?.dailyMilk?.data) ? bundle.dailyMilk.data : [];
  const recentDaily = [...dailyRows].slice(-8).reverse();
  const priorityWarnings = warningRows.slice(0, 5);
  const topMortality = mortalityRows.slice(0, 4);
  const butcherySignals = advancedSignals.filter((signal) => signal?.anomaly_type === 'butchery');
  const reproductionSignals = advancedSignals.filter((signal) => signal?.anomaly_type === 'reproduction');
  const butcheryRows = bundle?.butchery?.row_counts || {};

  const cards = [
    {
      label: 'Farms Tracked',
      value: formatCount(bundle?.farms?.farm_count),
      icon: FiDatabase,
      iconClass: 'stat-icon--accent',
    },
    {
      label: 'Districts Covered',
      value: formatCount(bundle?.districts?.district_count),
      icon: FiBarChart2,
      iconClass: 'stat-icon--info',
    },
    {
      label: 'Active Warnings',
      value: formatCount(bundle?.warnings?.total_warnings),
      icon: FiAlertTriangle,
      iconClass: 'stat-icon--warning',
    },
    {
      label: 'High Mortality Risk',
      value: formatCount(bundle?.mortality?.high_risk_farms),
      icon: FiActivity,
      iconClass: 'stat-icon--error',
    },
    {
      label: 'Advanced Signals',
      value: formatCount(bundle?.advancedAnomalies?.total_signals ?? advancedSignals.length),
      icon: FiShield,
      iconClass: 'stat-icon--info',
    },
    {
      label: 'Forecasted Farms',
      value: formatCount(bundle?.forecast?.farms_modeled ?? forecastRows.length),
      icon: FiTrendingUp,
      iconClass: 'stat-icon--success',
    },
  ];


  return (
    <div className="dashboard-home">
      <div className="analytics-hero">
        <div>
          <h2>U-LITS Intelligence Pulse</h2>
          <p>Live signal layer blending data quality, anomaly detection, forecasting, and regional farm coverage.</p>
        </div>
        <div className="analytics-hero-meta">
          <span className="badge badge-active">API: {bundle?.health?.status || 'unknown'}</span>
          <span className="badge">Generated: {(bundle?.weekly?.generated_at || '').slice(0, 19).replace('T', ' ') || 'n/a'}</span>
        </div>
      </div>

      <div className="stat-cards">
        {cards.map((c) => (
          <div key={c.label} className="stat-card">
            <div className={`stat-icon ${c.iconClass}`}><c.icon /></div>
            <div className="stat-info">
              <span className="stat-value">{c.value}</span>
              <span className="stat-label">{c.label}</span>
            </div>
          </div>
        ))}
      </div>

      <div className="ops-strip">
        <div className="ops-card ops-card--warning">
          <div className="ops-card-head">
            <span>Early warning posture</span>
            <strong>{formatCount(bundle?.warnings?.high_count)} high</strong>
          </div>
          <p>{formatCount(bundle?.warnings?.total_warnings)} farms are in the latest watchlist. Farm 186 remains the top priority based on anomaly pressure and disease baseline risk.</p>
        </div>
        <div className="ops-card ops-card--danger">
          <div className="ops-card-head">
            <span>Mortality pressure</span>
            <strong>{formatCount(bundle?.mortality?.medium_risk_farms)} medium</strong>
          </div>
          <p>The current proxy baseline scored {formatCount(bundle?.mortality?.farms_scored)} farms using slaughter, abortion, treatment, age, inactivity, and disease pressure signals.</p>
        </div>
        <div className="ops-card ops-card--dark">
          <div className="ops-card-head">
            <span>Butchery controls</span>
            <strong>{formatCount(butcherySignals.length)} flagged ops</strong>
          </div>
          <p>{formatCount(butcheryRows.distribution_cut_mix)} cut-mix rows and {formatCount(butcheryRows.packaging_throughput)} packaging slices are available for downstream drilldown.</p>
        </div>
      </div>

      <div className="dashboard-sections">
        <div className="section-card">
          <h3><FiDroplet style={{ marginRight: 8 }} />Daily Milk Trend (Recent)</h3>
          {recentDaily.length ? (
            <table className="data-table">
              <thead><tr><th>Date</th><th>Farm</th><th>Milk (L)</th></tr></thead>
              <tbody>
                {recentDaily.map((row, idx) => (
                  <tr key={`${row.date || row.event_date || 'd'}-${row.farm_id || idx}`}>
                    <td>{String(row.date || row.event_date || '—').slice(0, 10)}</td>
                    <td>{row.farm_id ?? '—'}</td>
                    <td>{Number(row.daily_milk ?? row.total_milk ?? 0).toFixed(2)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p className="empty-state">No daily milk dataset loaded</p>
          )}
        </div>

        <div className="section-card">
          <h3><FiShield style={{ marginRight: 8 }} />Weekly Insight</h3>
          <div className="quick-stats">
            <div className="qs-row"><span>Status</span><span>{bundle?.weekly?.status_level || 'n/a'}</span></div>
            {weeklyKpis.slice(0, 4).map((kpi, idx) => (
              <div className="qs-row" key={`${kpi?.name || 'kpi'}-${idx}`}>
                <span>{kpi?.name || `KPI ${idx + 1}`}</span>
                <span>{kpi?.value ?? '—'}</span>
              </div>
            ))}
          </div>
        </div>
      </div>

      <div className="dashboard-sections" style={{ marginTop: 16 }}>
        <div className="section-card">
          <h3><FiAlertTriangle style={{ marginRight: 8 }} />Early Warning Watchlist</h3>
          {priorityWarnings.length ? (
            <div className="watchlist">
              {priorityWarnings.map((warning) => (
                <div className="watchlist-item" key={`warning-${warning.farm_id}`}>
                  <div className="watchlist-meta">
                    <div>
                      <strong>Farm {warning.farm_id}</strong>
                      <p>{(warning.trigger_reasons || []).slice(0, 2).join(' • ') || warning.recommended_action}</p>
                    </div>
                    <div className="watchlist-score">
                      <span className={`badge badge-${warning.warning_level || 'pending'}`}>{warning.warning_level || 'n/a'}</span>
                      <strong>{formatNumber(warning.warning_score, 2)}</strong>
                    </div>
                  </div>
                  <div className="watchlist-detail-row">
                    <span>Disease risk {formatNumber((warning.disease_risk_probability || 0) * 100, 1)}%</span>
                    <span>{warning.anomaly_signal_count || 0} anomaly signal(s)</span>
                    <span>{warning.inactivity_days || 0} inactivity days</span>
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <p className="empty-state">No early warning artifact found</p>
          )}
        </div>

        <div className="section-card">
          <h3>Quality Scorecard</h3>
          {qualityRows.length ? (
            <table className="data-table">
              <thead><tr><th>Table</th><th>Overall</th><th>Level</th></tr></thead>
              <tbody>
                {qualityRows.map((row, idx) => (
                  <tr key={`${row.table_name || 'table'}-${idx}`}>
                    <td>{row.table_name}</td>
                    <td>{Number(row.overall_score || 0).toFixed(2)}</td>
                    <td><span className={`badge badge-${(row.quality_level || '').toLowerCase()}`}>{row.quality_level || 'n/a'}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p className="empty-state">Quality scorecard not found</p>
          )}
        </div>

        <div className="section-card">
          <h3>Top Anomaly Alerts</h3>
          {anomalySignals.length ? (
            <div className="quick-stats">
              {anomalySignals.slice(0, 5).map((signal, idx) => (
                <div className="qs-row" key={`${signal.entity_id || 'signal'}-${idx}`}>
                  <span>{signal.reason || signal.anomaly_type || 'Anomaly'}</span>
                  <span className={`badge badge-${signal.severity || 'pending'}`}>{signal.severity || 'medium'}</span>
                </div>
              ))}
            </div>
          ) : (
            <p className="empty-state">No active anomaly signals</p>
          )}
        </div>
      </div>

      <div className="dashboard-sections dashboard-sections--balanced" style={{ marginTop: 16 }}>
        <div className="section-card">
          <h3><FiActivity style={{ marginRight: 8 }} />Mortality Risk Watch</h3>
          {topMortality.length ? (
            <table className="data-table">
              <thead><tr><th>Farm</th><th>Risk</th><th>Probability</th><th>Primary Pressure</th></tr></thead>
              <tbody>
                {topMortality.map((row) => (
                  <tr key={`mortality-${row.farm_id}`}>
                    <td>{row.farm_id}</td>
                    <td><span className={`badge badge-${row.risk_level || 'pending'}`}>{row.risk_level || 'n/a'}</span></td>
                    <td>{formatNumber((row.risk_probability || 0) * 100, 1)}%</td>
                    <td>{row.notes || 'Proxy baseline signal mix'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p className="empty-state">No mortality risk artifact found</p>
          )}
        </div>

        <div className="section-card section-card--contrast">
          <h3><FiPackage style={{ marginRight: 8 }} />Butchery Operations Pulse</h3>
          <div className="pulse-grid">
            <div className="pulse-metric">
              <span>Slaughter overview rows</span>
              <strong>{formatCount(butcheryRows.slaughter_overview)}</strong>
            </div>
            <div className="pulse-metric">
              <span>Packaging throughput rows</span>
              <strong>{formatCount(butcheryRows.packaging_throughput)}</strong>
            </div>
            <div className="pulse-metric">
              <span>Butchery anomaly signals</span>
              <strong>{formatCount(butcherySignals.length)}</strong>
            </div>
            <div className="pulse-metric">
              <span>Reproduction anomaly signals</span>
              <strong>{formatCount(reproductionSignals.length)}</strong>
            </div>
          </div>

          {butcherySignals.length ? (
            <div className="signal-list">
              {butcherySignals.slice(0, 4).map((signal, idx) => (
                <div className="signal-item" key={`butchery-signal-${signal.entity_id || idx}`}>
                  <span className={`badge badge-${signal.severity || 'pending'}`}>{signal.severity || 'medium'}</span>
                  <div>
                    <strong>{signal.reason || 'Butchery control exception'}</strong>
                    <p>Operation {signal.entity_id} · {signal.recommended_action || 'Review downstream reconciliation.'}</p>
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <p className="empty-state">No butchery control exceptions in the latest advanced anomaly run</p>
          )}
        </div>
      </div>

      <div className="section-card" style={{ marginTop: 16 }}>
        <h3>7-Day Milk Forecast Snapshot</h3>
        {forecastRows.length ? (
          <table className="data-table">
            <thead><tr><th>Farm</th><th>Confidence</th><th>Last Known</th><th>Forecast (next 3 days)</th></tr></thead>
            <tbody>
              {forecastRows.slice(0, 5).map((row) => (
                <tr key={`forecast-${row.farm_id}`}>
                  <td>{row.farm_id}</td>
                  <td><span className={`badge badge-${row.confidence || 'pending'}`}>{row.confidence || 'n/a'}</span></td>
                  <td>{Number(row.last_known_value || 0).toFixed(2)} L</td>
                  <td>
                    {(row.forecast_values || [])
                      .slice(0, 3)
                      .map((v) => `${Number(v || 0).toFixed(1)}L`)
                      .join(', ')}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p className="empty-state">No forecast artifact found</p>
        )}
      </div>
    </div>
  );
}
