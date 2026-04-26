import React from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useMonitoringWorkspace } from './monitoring/useMonitoringWorkspace';
import '../styles/DashboardMonitoring.css';

function fmtDate(value, withTime = false) {
  if (!value) return '—';
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return String(value);
  if (withTime) {
    return parsed.toLocaleString(undefined, {
      year: 'numeric',
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    });
  }
  return parsed.toLocaleDateString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
  });
}

export default function DashboardMonitoring() {
  const {
    error,
    fetchProfiles,
    loading,
    onDeactivate,
    profiles,
    success,
  } = useMonitoringWorkspace();

  const navigate = useNavigate();

  return (
    <div className="dashboard-monitoring dashboard-monitoring--list">
      <div className="mon-topbar">
        <div className="mon-topbar-left">
          <h2 className="mon-title">Farm KPI Profiles</h2>
        </div>
        <div className="mon-topbar-right">
          <button type="button" className="btn btn-ghost btn-xs" onClick={fetchProfiles} title="Refresh">↺</button>
          <Link to="/monitoring/setup" className="btn btn-primary btn-sm">+ New Profile</Link>
        </div>
      </div>

      {error && <div className="monitoring-alert monitoring-alert-error">{error}</div>}
      {success && <div className="monitoring-alert monitoring-alert-success">{success}</div>}

      {loading ? (
        <div className="monitoring-loading">Loading...</div>
      ) : profiles.length === 0 ? (
        <div className="mon-empty">
          <span>No profiles yet.</span>
          <Link to="/monitoring/setup" className="btn btn-primary btn-sm">Create first</Link>
        </div>
      ) : (
        <div className="monitoring-table-wrap monitoring-table-wrap--full">
          <table className="monitoring-table mon-table--compact">
            <thead>
              <tr>
                <th>Farm</th>
                <th>Status</th>
                <th>KPIs</th>
                <th>Tracking Start</th>
                <th>Last Updated</th>
                <th>Notes</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {profiles.map((row) => (
                <tr key={row.farm_id}>
                  <td>
                    <strong>#{row.farm_id}</strong>
                    <div className="mon-cell-sub">Enrolled: {fmtDate(row.created_at)}</div>
                  </td>
                  <td>
                    <span className={`status-badge ${row.is_active ? 'active' : 'inactive'}`}>
                      {row.is_active ? 'Active' : 'Off'}
                    </span>
                  </td>
                  <td>
                    {row.enabled_kpis_count ?? 0}
                    <span className="mon-of">/{row.total_kpis_count ?? 0}</span>
                    <div className="mon-cell-sub">
                      Coverage: {Math.round(((row.enabled_kpis_count ?? 0) / Math.max(1, (row.total_kpis_count ?? 0))) * 100)}%
                    </div>
                  </td>
                  <td>{fmtDate(row.tracking_start_date)}</td>
                  <td>{fmtDate(row.updated_at, true)}</td>
                  <td className="monitoring-table-note">{row.notes || <span className="monitoring-subtle-copy">—</span>}</td>
                  <td>
                    <div className="row-actions">
                      <button type="button" className="btn btn-secondary btn-xs" onClick={() => navigate(`/monitoring/setup/${row.farm_id}`)}>Edit</button>
                      {row.is_active && (
                        <button type="button" className="btn btn-danger btn-xs" onClick={() => onDeactivate(row.farm_id)}>Deactivate</button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
