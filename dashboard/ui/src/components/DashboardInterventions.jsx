import React, { useEffect, useMemo, useState } from 'react';
import { analyticsAPI } from '../services/api';
import PlotlyChart from './PlotlyChart';
import '../styles/DashboardInterventions.css';

const UGX = (n) => `UGX ${Number(n || 0).toLocaleString()}`;
const pct = (n) => `${Number(n || 0).toFixed(1)}%`;

const URGENCY_COLOR = { immediate: '#6B3C00', this_week: '#8A4F08', this_month: '#B57A3B' };
const SCOPE_COLOR   = { district: '#6B3C00', farm: '#8A4F08', system: '#A36826' };
const GRADE_BADGE   = { excellent: '#A36826', good: '#8A4F08', fair: '#B57A3B', poor: '#6B3C00' };

export default function DashboardInterventions() {
  const [data, setData]     = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError]   = useState(null);

  // Decision queue filter state
  const [scopeFilter, setScopeFilter]   = useState('all');
  const [typeFilter, setTypeFilter]     = useState('all');

  useEffect(() => { fetchData(); }, []);

  const fetchData = async () => {
    try {
      setLoading(true);
      setError(null);
      const [outcomesRes, hotspotRes, reliabilityRes, codRes, queueRes] = await Promise.all([
        analyticsAPI.interventionOutcomes(),
        analyticsAPI.hotspotDistricts(),
        analyticsAPI.reliabilityWorkflows(),
        analyticsAPI.costOfDelaySummary(),
        analyticsAPI.decisionQueue(),
      ]);
      setData({
        outcomes:     outcomesRes.data  || {},
        hotspot:      hotspotRes.data   || {},
        reliability:  reliabilityRes.data || {},
        cod:          codRes.data       || {},
        queue:        queueRes.data     || {},
      });
    } catch (err) {
      setError(err.message || 'Failed to load intervention intelligence data');
    } finally {
      setLoading(false);
    }
  };

  const downloadCsv = async (type, filename) => {
    try {
      const res = await analyticsAPI.exportReport(type);
      const url = window.URL.createObjectURL(new Blob([res.data], { type: 'text/csv' }));
      const a = document.createElement('a');
      a.href = url;
      a.download = filename;
      a.click();
      window.URL.revokeObjectURL(url);
    } catch (err) {
      setError(`Export failed: ${err.message}`);
    }
  };

  // ── Derived data ──────────────────────────────────────────────────────────

  const outcomeSummary  = data?.outcomes?.summary || {};
  const topDeclines     = data?.outcomes?.top_declines || [];
  const systemOutcomes  = data?.outcomes?.system_outcomes || {};

  const hotspotSummary  = data?.hotspot?.summary || {};
  const districts       = data?.hotspot?.district_hotspots || [];

  const workflowCards   = data?.reliability?.workflow_scorecards || [];

  const codSummary      = data?.cod?.summary || {};
  const farmCosts       = data?.cod?.farm_delay_costs || [];

  const queueSummary    = data?.queue?.summary || {};
  const allActions      = data?.queue?.actions || [];

  const actions = useMemo(() => {
    return allActions.filter((a) => {
      const scopeOk = scopeFilter === 'all' || a.scope === scopeFilter;
      const typeOk  = typeFilter  === 'all' || a.action_type === typeFilter;
      return scopeOk && typeOk;
    });
  }, [allActions, scopeFilter, typeFilter]);

  const actionTypes = useMemo(() => {
    const types = new Set(allActions.map((a) => a.action_type));
    return Array.from(types).sort();
  }, [allActions]);

  // Hotspot bar chart data
  const topDistricts = useMemo(
    () => [...districts].sort((a, b) => b.hotspot_score - a.hotspot_score).slice(0, 15),
    [districts]
  );

  // Workflow reliability chart
  const wfSorted = useMemo(
    () => [...workflowCards].sort((a, b) => b.error_rate_pct - a.error_rate_pct).slice(0, 12),
    [workflowCards]
  );

  // Cost-at-risk donut
  const catBreakdown = useMemo(() => {
    const bd = codSummary.category_breakdown || {};
    return { labels: Object.keys(bd), values: Object.values(bd) };
  }, [codSummary]);

  if (loading) return <div className="interv-loader">Loading intervention intelligence…</div>;
  if (error)   return <div className="interv-error">Error: {error} <button onClick={fetchData}>Retry</button></div>;

  return (
    <div className="dashboard-interventions">

      {/* ── Header ── */}
      <div className="interv-header">
        <div>
          <h2>Intervention Intelligence</h2>
          <p className="interv-sub">Outcomes · Hotspots · Field Reliability · Cost-at-Risk · Decision Queue</p>
        </div>
        <div className="interv-export-row">
          <button onClick={() => downloadCsv('decisions',    'decision_queue.csv')}>Export Queue</button>
          <button onClick={() => downloadCsv('cost-of-delay','cost_of_delay.csv')}>Export Cost</button>
          <button onClick={() => downloadCsv('interventions','interventions.csv')}>Export Outcomes</button>
        </div>
      </div>

      {/* ── KPI Strip ── */}
      <div className="interv-kpis">
        <div className="ikpi">
          <div className="ikpi-label">Farms Monitored</div>
          <div className="ikpi-value">{outcomeSummary.farms_with_outcomes ?? '—'}</div>
        </div>
        <div className="ikpi red">
          <div className="ikpi-label">Cost At Risk (UGX)</div>
          <div className="ikpi-value">{UGX(codSummary.total_cost_at_risk_ugx)}</div>
        </div>
        <div className="ikpi orange">
          <div className="ikpi-label">Immediate Signals</div>
          <div className="ikpi-value">{codSummary.immediate_action_signals ?? 0}</div>
        </div>
        <div className="ikpi purple">
          <div className="ikpi-label">District Hotspots</div>
          <div className="ikpi-value">{hotspotSummary.high_risk_districts ?? 0} high-risk</div>
        </div>
        <div className="ikpi">
          <div className="ikpi-label">Decision Queue</div>
          <div className="ikpi-value">{queueSummary.total_actions ?? 0} actions</div>
        </div>
        <div className="ikpi orange">
          <div className="ikpi-label">This-Week Actions</div>
          <div className="ikpi-value">{queueSummary.this_week_count ?? 0}</div>
        </div>
      </div>

      {/* ── Row 1: Hotspot bar + Cost donut ── */}
      <div className="interv-row">
        <div className="chart-box">
          <h3>District Hotspot Scores (Top 15)</h3>
          <PlotlyChart
            data={[{
              type: 'bar',
              orientation: 'h',
              x: topDistricts.map((d) => d.hotspot_score),
              y: topDistricts.map((d) => String(d.district_id || d.name || 'D?')),
              marker: {
                color: topDistricts.map((d) =>
                  d.hotspot_level === 'critical' ? '#6B3C00'
                    : d.hotspot_level === 'high'   ? '#8A4F08'
                    : d.hotspot_level === 'medium' ? '#B57A3B'
                    : '#C49A6C'
                ),
              },
            }]}
            layout={{
              height: 360,
              margin: { l: 100, r: 20, t: 10, b: 40 },
              xaxis: { title: 'Hotspot Score' },
              yaxis: { autorange: 'reversed' },
            }}
          />
        </div>

        <div className="chart-box">
          <h3>Cost At Risk by Category</h3>
          <PlotlyChart
            data={[{
              type: 'pie',
              hole: 0.45,
              labels: catBreakdown.labels,
              values: catBreakdown.values,
              textinfo: 'label+percent',
              marker: { colors: ['#6B3C00', '#8A4F08', '#A36826', '#B57A3B', '#C49A6C'] },
            }]}
            layout={{ height: 320, margin: { t: 10, b: 10, l: 10, r: 10 }, showlegend: true }}
          />
          <div className="cod-total">Total: {UGX(codSummary.total_cost_at_risk_ugx)}</div>
        </div>
      </div>

      {/* ── Row 2: Workflow reliability horizontal bar ── */}
      <div className="interv-row single">
        <div className="chart-box full-width">
          <h3>Workflow Error Rates (Top 12 Riskiest)</h3>
          <PlotlyChart
            data={[
              {
                type: 'bar',
                orientation: 'h',
                name: 'Error Rate %',
                x: wfSorted.map((w) => w.error_rate_pct),
                y: wfSorted.map((w) => w.event_type),
                marker: {
                  color: wfSorted.map((w) =>
                    w.reliability_grade === 'poor'      ? '#6B3C00'
                      : w.reliability_grade === 'fair'  ? '#8A4F08'
                      : '#B57A3B'
                  ),
                },
              },
            ]}
            layout={{
              height: 340,
              margin: { l: 200, r: 40, t: 10, b: 40 },
              xaxis: { title: 'Error Rate %', range: [0, 100] },
              yaxis: { autorange: 'reversed' },
            }}
          />
        </div>
      </div>

      {/* ── Row 3: Intervention outcome declines ── */}
      <div className="interv-row single">
        <div className="chart-box full-width">
          <h3>Farms With Outcome Decline Post-Intervention</h3>
          {topDeclines.length === 0 ? (
            <p className="interv-empty">No intervention decline data available.</p>
          ) : (
            <table className="interv-table">
              <thead>
                <tr>
                  <th>Farm ID</th>
                  <th>Outcome Score</th>
                  <th>Alerts Issued</th>
                  <th>Pre Events</th>
                  <th>Post Events</th>
                  <th>Trend</th>
                </tr>
              </thead>
              <tbody>
                {topDeclines.slice(0, 15).map((f, i) => (
                  <tr key={i}>
                    <td>{f.farm_id}</td>
                    <td>
                      <span
                        className="score-badge"
                        style={{ background: f.outcome_score < 35 ? '#6B3C00' : '#8A4F08' }}
                      >
                        {Number(f.outcome_score || 0).toFixed(1)}
                      </span>
                    </td>
                    <td>{f.intervention_alerts ?? 0}</td>
                    <td>{f.pre_events ?? '—'}</td>
                    <td>{f.post_events ?? '—'}</td>
                    <td>{f.trend ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>

      {/* ── Row 4: Farm cost rankings ── */}
      <div className="interv-row single">
        <div className="chart-box full-width">
          <h3>Top Farms by Estimated Cost At Risk</h3>
          {farmCosts.length === 0 ? (
            <p className="interv-empty">No farm cost data available.</p>
          ) : (
            <table className="interv-table">
              <thead>
                <tr>
                  <th>Farm ID</th>
                  <th>Signals</th>
                  <th>Immediate Signals</th>
                  <th>Total Cost (UGX)</th>
                  <th>Highest Urgency</th>
                </tr>
              </thead>
              <tbody>
                {farmCosts.slice(0, 15).map((f, i) => (
                  <tr key={i}>
                    <td>{f.farm_id}</td>
                    <td>{f.signal_count}</td>
                    <td>{f.immediate_signals ?? 0}</td>
                    <td>{UGX(f.total_cost_ugx)}</td>
                    <td>
                      <span
                        className="urgency-tag"
                        style={{ background: URGENCY_COLOR[f.highest_urgency] || '#95a5a6' }}
                      >
                        {f.highest_urgency || '—'}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>

      {/* ── Row 5: Decision Queue ── */}
      <div className="interv-row single">
        <div className="chart-box full-width">
          <div className="queue-header">
            <h3>Decision Queue — Ranked Next-Best Actions</h3>
            <div className="queue-filters">
              <select value={scopeFilter} onChange={(e) => setScopeFilter(e.target.value)}>
                <option value="all">All Scopes</option>
                <option value="farm">Farm</option>
                <option value="district">District</option>
                <option value="system">System</option>
              </select>
              <select value={typeFilter} onChange={(e) => setTypeFilter(e.target.value)}>
                <option value="all">All Types</option>
                {actionTypes.map((t) => (
                  <option key={t} value={t}>{t.replace(/_/g, ' ')}</option>
                ))}
              </select>
            </div>
          </div>

          <div className="queue-summary-strip">
            <span>
              <strong>{queueSummary.total_actions ?? 0}</strong> total actions
            </span>
            <span className="dot immediate">●</span>
            <span><strong>{queueSummary.immediate_count ?? 0}</strong> immediate</span>
            <span className="dot week">●</span>
            <span><strong>{queueSummary.this_week_count ?? 0}</strong> this week</span>
          </div>

          {actions.length === 0 ? (
            <p className="interv-empty">No actions match the selected filters.</p>
          ) : (
            <table className="interv-table queue-table">
              <thead>
                <tr>
                  <th>#</th>
                  <th>Scope</th>
                  <th>Entity</th>
                  <th>Action Type</th>
                  <th>Priority</th>
                  <th>Urgency</th>
                  <th>Cost (UGX)</th>
                  <th>Source</th>
                  <th>Recommended Action</th>
                </tr>
              </thead>
              <tbody>
                {actions.slice(0, 50).map((a) => (
                  <tr key={a.rank}>
                    <td className="rank-cell">{a.rank}</td>
                    <td>
                      <span className="scope-tag" style={{ background: SCOPE_COLOR[a.scope] || '#6A5A49' }}>
                        {a.scope}
                      </span>
                    </td>
                    <td>{a.entity_id ?? '—'}</td>
                    <td>{(a.action_type || '').replace(/_/g, ' ')}</td>
                    <td>
                      <div className="priority-bar-wrap">
                        <div className="priority-bar" style={{ width: `${a.priority_score}%` }} />
                        <span className="priority-label">{a.priority_score}</span>
                      </div>
                    </td>
                    <td>
                      <span
                        className="urgency-tag"
                        style={{ background: URGENCY_COLOR[a.urgency] || '#6A5A49' }}
                      >
                        {(a.urgency || '').replace(/_/g, ' ')}
                      </span>
                    </td>
                    <td>{a.estimated_cost_ugx ? UGX(a.estimated_cost_ugx) : '—'}</td>
                    <td>
                      <span className="source-tag">{a.source || '—'}</span>
                    </td>
                    <td className="recommended-cell">{a.recommended_action || a.reason || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>

    </div>
  );
}
