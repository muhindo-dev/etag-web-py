import React, { useEffect, useMemo, useState } from 'react';
import { analyticsAPI } from '../services/api';
import PlotlyChart from './PlotlyChart';
import '../styles/DashboardOfflineOps.css';

export default function DashboardOfflineOps() {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  useEffect(() => {
    fetchData();
  }, []);

  const fetchData = async () => {
    try {
      setLoading(true);
      setError(null);
      const [summaryRes, failuresRes, anomaliesRes, alertsRes] = await Promise.all([
        analyticsAPI.offlineSyncSummary(),
        analyticsAPI.offlineSyncFailures(),
        analyticsAPI.preventiveOpsAnomalies(),
        analyticsAPI.operationalAlerts(),
      ]);

      setData({
        summary: summaryRes.data || {},
        failures: failuresRes.data || {},
        anomalies: anomaliesRes.data || {},
        alerts: alertsRes.data || {},
      });
    } catch (err) {
      setError(err.message || 'Failed to load offline operations dashboard');
    } finally {
      setLoading(false);
    }
  };

  const downloadCsv = async () => {
    try {
      const res = await analyticsAPI.exportReport('offline-sync');
      const url = window.URL.createObjectURL(new Blob([res.data], { type: 'text/csv' }));
      const a = document.createElement('a');
      a.href = url;
      a.download = 'offline_sync_export.csv';
      a.click();
      window.URL.revokeObjectURL(url);
    } catch (err) {
      setError(err.message || 'Export failed');
    }
  };

  const summary = data?.summary?.summary || {};
  const statusBreakdown = data?.summary?.status_breakdown || {};
  const byType = data?.summary?.change_type_breakdown || [];
  const trends = data?.failures?.trends || [];
  const recentFailures = data?.failures?.failures?.recent_failures || [];
  const anomalies = data?.anomalies?.signals || [];
  const opAlerts = data?.alerts?.alerts || [];

  const statusPie = useMemo(
    () => ({ labels: Object.keys(statusBreakdown), values: Object.values(statusBreakdown) }),
    [statusBreakdown]
  );

  if (loading) return <div className="offline-loader">Loading offline operations data...</div>;
  if (error) return <div className="offline-error">Error: {error}</div>;

  return (
    <div className="dashboard-offline">
      <div className="offline-header">
        <h2>Offline Operations and Sync Reliability</h2>
      </div>

      <div className="offline-cards">
        <div className="kpi-card success-card">
          <div className="card-label">Sync Success Rate</div>
          <div className="card-value">{Number(summary.success_rate_pct || 0).toFixed(2)}%</div>
        </div>
        <div className="kpi-card failed-card">
          <div className="card-label">Failed Changes</div>
          <div className="card-value">{Number(summary.failed_changes || 0).toLocaleString()}</div>
        </div>
        <div className="kpi-card pending-card">
          <div className="card-label">Pending Queue</div>
          <div className="card-value">{Number(summary.pending_changes || 0).toLocaleString()}</div>
        </div>
        <div className="kpi-card stale-card">
          <div className="card-label">Stale Queue (&gt;24h)</div>
          <div className="card-value">{Number(summary.stale_queue_count || 0).toLocaleString()}</div>
        </div>
      </div>

      <div className="offline-charts">
        <div className="chart-box">
          <h3>Queue Status Mix</h3>
          <PlotlyChart
            className="plotly-chart"
            data={[
              {
                type: 'pie',
                labels: statusPie.labels,
                values: statusPie.values,
                hole: 0.45,
              },
            ]}
            layout={{ height: 300 }}
          />
        </div>

        <div className="chart-box">
          <h3>Failures by Change Type</h3>
          <PlotlyChart
            className="plotly-chart"
            data={[
              {
                type: 'bar',
                x: byType.map((r) => r.change_type),
                y: byType.map((r) => Number(r.failed || 0)),
                marker: { color: '#6B3C00' },
              },
            ]}
            layout={{ height: 300, xaxis: { title: 'Change Type' }, yaxis: { title: 'Failures' } }}
          />
        </div>

        <div className="chart-box full-width">
          <h3>Daily Sync Trend</h3>
          <PlotlyChart
            className="plotly-chart"
            data={[
              {
                type: 'scatter',
                mode: 'lines+markers',
                name: 'Synced',
                x: trends.map((r) => r.date),
                y: trends.map((r) => Number(r.synced || 0)),
              },
              {
                type: 'scatter',
                mode: 'lines+markers',
                name: 'Failed',
                x: trends.map((r) => r.date),
                y: trends.map((r) => Number(r.failed || 0)),
              },
              {
                type: 'scatter',
                mode: 'lines+markers',
                name: 'Pending',
                x: trends.map((r) => r.date),
                y: trends.map((r) => Number(r.pending || 0)),
              },
            ]}
            layout={{ height: 320, xaxis: { title: 'Date' }, yaxis: { title: 'Changes' } }}
          />
        </div>

        <div className="chart-box full-width">
          <h3>Recent Sync Failures</h3>
          <table className="offline-table">
            <thead>
              <tr>
                <th>ID</th>
                <th>Created</th>
                <th>Change Type</th>
                <th>Animals</th>
                <th>Error</th>
              </tr>
            </thead>
            <tbody>
              {recentFailures.slice(0, 15).map((row) => (
                <tr key={row.id}>
                  <td>{row.id}</td>
                  <td>{row.created_at}</td>
                  <td>{row.change_type}</td>
                  <td>{row.animals_affected}</td>
                  <td>{row.error_message || 'N/A'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <div className="chart-box">
          <h3>Preventive Ops Anomaly Mix</h3>
          <PlotlyChart
            className="plotly-chart"
            data={[
              {
                type: 'histogram',
                x: anomalies.map((s) => s.severity),
                marker: { color: '#A36826' },
              },
            ]}
            layout={{ height: 280, xaxis: { title: 'Severity' }, yaxis: { title: 'Signals' } }}
          />
        </div>

        <div className="chart-box">
          <h3>Operational Alerts</h3>
          <div className="alerts-list">
            {opAlerts.slice(0, 8).map((row, idx) => (
              <div key={`${row.source}-${idx}`} className={`alert-item alert-${row.severity}`}>
                <div className="alert-meta">{String(row.severity || '').toUpperCase()} | {row.source}</div>
                <div className="alert-reason">{row.reason}</div>
              </div>
            ))}
            {!opAlerts.length && <div className="no-alerts">No operational alerts available.</div>}
          </div>
        </div>
      </div>

      <div className="offline-actions">
        <button className="btn-export" onClick={downloadCsv}>Export CSV</button>
        <button className="btn-refresh" onClick={fetchData}>Refresh Data</button>
      </div>
    </div>
  );
}