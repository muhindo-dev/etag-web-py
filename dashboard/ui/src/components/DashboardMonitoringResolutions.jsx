import React, { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { FiAlertCircle, FiCheckCircle, FiClock, FiFileText, FiRefreshCcw, FiShield, FiTarget, FiTrendingUp, FiXCircle } from 'react-icons/fi';
import { useMonitoringWorkspace } from './monitoring/useMonitoringWorkspace';
import '../styles/DashboardMonitoring.css';

function formatDateTime(value) {
  if (!value) return '-';
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value;
  return parsed.toLocaleDateString();
}

function formatDateTimeShort(value) {
  if (!value) return '-';
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value;
  return parsed.toLocaleString([], { year: '2-digit', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
}

function getResolutionStatusColor(status) {
  switch(status?.toLowerCase()) {
    case 'resolved': return '#4ade80';
    case 'pending': return '#facc15';
    case 'escalated': return '#ef4444';
    default: return '#999';
  }
}

function getOverrideStatusBadge(resolution) {
  if (!resolution.is_score_override) return null;
  return {
    dq: resolution.override_dq_status,
    kpi: resolution.override_kpi_status,
    dqPoints: resolution.override_dq_points,
    kpiPoints: resolution.override_kpi_points,
  };
}

export default function DashboardMonitoringResolutions() {
  const {
    error,
    fetchResolutions,
    form,
    loading,
    onPickProfile,
    onSaveResolution,
    profiles,
    resolutionForm,
    resolutions,
    savingResolution,
    selectedFarmId,
    setResolutionForm,
    success,
  } = useMonitoringWorkspace();

  const [statusFilter, setStatusFilter] = useState('all');
  const [sortBy, setSortBy] = useState('recent');

  const activeProfiles = useMemo(
    () => profiles.filter((row) => row.is_active),
    [profiles],
  );

  const enabledKpis = useMemo(
    () => (form.kpi_settings || []).filter((row) => row.is_enabled),
    [form.kpi_settings],
  );

  // Build a map of KPI code -> label for quick lookup
  const kpiLabelMap = useMemo(() => {
    const map = {};
    enabledKpis.forEach(kpi => {
      map[kpi.kpi_code] = kpi.kpi_label || kpi.kpi_code;
    });
    return map;
  }, [enabledKpis]);

  // Filter and sort resolutions
  const filteredResolutions = useMemo(() => {
    let items = [...resolutions];
    
    // Apply status filter
    if (statusFilter !== 'all') {
      items = items.filter(r => r.resolution_status?.toLowerCase() === statusFilter.toLowerCase());
    }

    // Apply sort
    if (sortBy === 'recent') {
      items.sort((a, b) => new Date(b.resolved_at || 0) - new Date(a.resolved_at || 0));
    } else if (sortBy === 'oldest') {
      items.sort((a, b) => new Date(a.resolved_at || 0) - new Date(b.resolved_at || 0));
    } else if (sortBy === 'farm') {
      items.sort((a, b) => a.farm_id - b.farm_id);
    } else if (sortBy === 'overrides') {
      items.sort((a, b) => (b.is_score_override ? 1 : 0) - (a.is_score_override ? 1 : 0));
    }

    return items;
  }, [resolutions, statusFilter, sortBy]);

  // Statistics
  const stats = useMemo(() => {
    const resolved = resolutions.filter(r => r.resolution_status?.toLowerCase() === 'resolved').length;
    const pending = resolutions.filter(r => r.resolution_status?.toLowerCase() === 'pending').length;
    const overrides = resolutions.filter(r => r.is_score_override).length;
    const nextTrackingNeeded = resolutions.filter(r => {
      if (!r.next_tracking_start_at) return false;
      const nextDate = new Date(r.next_tracking_start_at);
      const today = new Date();
      return nextDate > today;
    }).length;
    return { resolved, pending, overrides, nextTrackingNeeded };
  }, [resolutions]);

  const noteTemplates = [
    'Issue reviewed and accepted for this period.',
    'Action taken and KPI baseline restored.',
    'Known seasonal pattern; continue tracking next window.',
    'Manual correction completed and verified.',
  ];

  return (
    <div className="dashboard-monitoring monitoring-resolutions-shell">
      <div className="monitoring-hero monitoring-hero--resolution monitoring-hero--resolution2">
        <div>
          <div className="monitoring-eyebrow">Resolution Workspace</div>
          <h2>KPI Issue Resolution Center</h2>
          <p>
            Log issue closures, define when tracking resumes, and maintain an auditable
            timeline of resolved KPI interruptions per farm.
          </p>
        </div>
        <div className="monitoring-hero-actions monitoring-hero-actions--res2">
          <Link className="monitoring-link-chip" to="/monitoring/snapshots">Open snapshots</Link>
          <Link className="monitoring-link-chip" to="/monitoring/live">Live monitoring</Link>
          <button
            type="button"
            className="monitoring-link-chip monitoring-link-chip--button"
            onClick={() => fetchResolutions(selectedFarmId || null)}
          >
            <FiRefreshCcw /> Refresh ledger
          </button>
        </div>
      </div>

      <div className="monitoring-kpis monitoring-kpis--three monitoring-kpis--res2">
        <div className="mkpi mkpi--iconic">
          <span><FiCheckCircle style={{ color: '#4ade80' }} /></span>
          <div>
            <div className="mkpi-label">Resolved Issues</div>
            <div className="mkpi-value">{stats.resolved}</div>
          </div>
        </div>
        <div className="mkpi mkpi--iconic">
          <span><FiAlertCircle style={{ color: '#facc15' }} /></span>
          <div>
            <div className="mkpi-label">Pending Resolution</div>
            <div className="mkpi-value">{stats.pending}</div>
          </div>
        </div>
        <div className="mkpi mkpi--iconic">
          <span><FiTrendingUp style={{ color: '#3b82f6' }} /></span>
          <div>
            <div className="mkpi-label">Score Overrides</div>
            <div className="mkpi-value">{stats.overrides}</div>
          </div>
        </div>
      </div>

      {error && <div className="monitoring-alert monitoring-alert-error">{error}</div>}
      {success && <div className="monitoring-alert monitoring-alert-success">{success}</div>}

      <div className="monitoring-grid monitoring-grid--resolutions">
        <section className="monitoring-card monitoring-card--stacked monitoring-card--res2">
          <div className="monitoring-card-title-row">
            <h3>Select Farm & Record Resolution</h3>
            <span className="monitoring-subtle-copy">Choose farm, KPI, note, and resume date</span>
          </div>

          {loading ? (
            <div className="monitoring-loading">Loading farm profiles...</div>
          ) : activeProfiles.length === 0 ? (
            <div className="monitoring-empty">No active monitoring profiles yet. Create one from setup first.</div>
          ) : (
            <div className="monitoring-farm-picker monitoring-farm-picker--res2">
              {activeProfiles.map((row) => (
                <button
                  key={row.farm_id}
                  type="button"
                  className={`monitoring-farm-chip ${String(row.farm_id) === String(selectedFarmId) ? 'is-selected' : ''}`}
                  onClick={() => onPickProfile(row.farm_id)}
                >
                  <span>Farm {row.farm_id}</span>
                  <small>{row.enabled_kpis_count ?? 0} enabled KPIs</small>
                </button>
              ))}
            </div>
          )}

          <form onSubmit={onSaveResolution} className="monitoring-form monitoring-form--res2">
            <div className="monitoring-form-grid monitoring-form-grid--profile">
              <label>
                Selected Farm
                <input type="text" value={form.farm_id || ''} readOnly placeholder="Pick a farm" />
              </label>

              <label>
                KPI Issue
                <select
                  value={resolutionForm.kpi_code}
                  onChange={(e) => setResolutionForm((prev) => ({ ...prev, kpi_code: e.target.value }))}
                >
                  <option value="">Select KPI</option>
                  {enabledKpis.map((row) => (
                    <option key={row.kpi_code} value={row.kpi_code}>{row.kpi_label}</option>
                  ))}
                </select>
              </label>
            </div>

            <label>
              Resolution Note
              <textarea
                rows="4"
                value={resolutionForm.resolution_note}
                onChange={(e) => setResolutionForm((prev) => ({ ...prev, resolution_note: e.target.value }))}
                placeholder="Short explanation of what was resolved"
              />
              <div className="monitoring-note-templates">
                {noteTemplates.map((item) => (
                  <button
                    key={item}
                    type="button"
                    className="monitoring-note-chip"
                    onClick={() => setResolutionForm((prev) => ({ ...prev, resolution_note: item }))}
                  >
                    {item}
                  </button>
                ))}
              </div>
            </label>

            <label>
              Next Tracking Start Date
              <input
                type="datetime-local"
                value={resolutionForm.next_tracking_start_at}
                onChange={(e) => setResolutionForm((prev) => ({ ...prev, next_tracking_start_at: e.target.value }))}
              />
            </label>

            <div className="monitoring-inline-hint">
              Leave empty if tracking should continue immediately after saving this resolution.
            </div>

            <div className="monitoring-actions">
              <button type="submit" className="btn btn-primary" disabled={savingResolution}>
                <FiFileText /> {savingResolution ? 'Saving...' : 'Save Resolution'}
              </button>
            </div>
          </form>
        </section>

        <section className="monitoring-card monitoring-card--res2">
          <div className="monitoring-card-title-row">
            <h3>Resolution Ledger</h3>
            <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
              <span className="monitoring-subtle-copy">Total: {filteredResolutions.length}</span>
              <button
                type="button"
                className="monitoring-link-chip monitoring-link-chip--button"
                onClick={() => fetchResolutions(selectedFarmId || null)}
                style={{ fontSize: '12px', padding: '4px 8px' }}
              >
                <FiRefreshCcw /> Refresh
              </button>
            </div>
          </div>

          {/* Filters and Sort Controls */}
          <div style={{ display: 'flex', gap: '16px', marginBottom: '16px', flexWrap: 'wrap', alignItems: 'center' }}>
            <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
              <label style={{ fontSize: '12px', fontWeight: '600', color: '#666' }}>Status:</label>
              <select
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
                style={{
                  padding: '6px 10px',
                  borderRadius: '4px',
                  border: '1px solid #ddd',
                  fontSize: '13px',
                  cursor: 'pointer',
                  background: '#fff',
                }}
              >
                <option value="all">All</option>
                <option value="resolved">Resolved</option>
                <option value="pending">Pending</option>
                <option value="escalated">Escalated</option>
              </select>
            </div>

            <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
              <label style={{ fontSize: '12px', fontWeight: '600', color: '#666' }}>Sort by:</label>
              <select
                value={sortBy}
                onChange={(e) => setSortBy(e.target.value)}
                style={{
                  padding: '6px 10px',
                  borderRadius: '4px',
                  border: '1px solid #ddd',
                  fontSize: '13px',
                  cursor: 'pointer',
                  background: '#fff',
                }}
              >
                <option value="recent">Most Recent</option>
                <option value="oldest">Oldest First</option>
                <option value="farm">By Farm</option>
                <option value="overrides">Overrides First</option>
              </select>
            </div>
          </div>

          {resolutions.length === 0 ? (
            <div className="monitoring-empty">No issue resolutions recorded yet. Record one using the form above.</div>
          ) : (
            <div className="monitoring-table-wrap">
              <table className="monitoring-table monitoring-table--res2">
                <thead>
                  <tr>
                    <th style={{ width: '8%' }}>Status</th>
                    <th style={{ width: '12%' }}>Farm</th>
                    <th style={{ width: '20%' }}>KPI Issue</th>
                    <th style={{ width: '16%' }}>Resolved</th>
                    <th style={{ width: '16%' }}>Next Track</th>
                    <th style={{ width: '12%' }}>Override</th>
                    <th style={{ width: '16%' }}>Note</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredResolutions.map((row) => {
                    const override = getOverrideStatusBadge(row);
                    const kpiLabel = kpiLabelMap[row.kpi_code] || row.kpi_code;
                    const nextTrackDate = row.next_tracking_start_at ? new Date(row.next_tracking_start_at) : null;
                    const isOverdue = nextTrackDate && nextTrackDate < new Date();

                    return (
                      <tr key={row.id} style={{ borderLeft: `4px solid ${getResolutionStatusColor(row.resolution_status)}` }}>
                        <td>
                          <span
                            style={{
                              display: 'inline-flex',
                              alignItems: 'center',
                              gap: '4px',
                              fontSize: '11px',
                              fontWeight: '600',
                              color: getResolutionStatusColor(row.resolution_status),
                              textTransform: 'capitalize',
                            }}
                          >
                            {row.resolution_status?.toLowerCase() === 'resolved' && <FiCheckCircle size={14} />}
                            {row.resolution_status?.toLowerCase() === 'pending' && <FiAlertCircle size={14} />}
                            {row.resolution_status?.toLowerCase() === 'escalated' && <FiXCircle size={14} />}
                            {row.resolution_status || 'Unknown'}
                          </span>
                        </td>
                        <td>
                          <div style={{ fontSize: '13px', fontWeight: '600' }}>
                            Farm {row.farm_id}
                          </div>
                        </td>
                        <td>
                          <div style={{ fontSize: '12px' }}>
                            <div style={{ fontWeight: '600', marginBottom: '4px' }}>{kpiLabel}</div>
                            {row.issue_title && (
                              <div style={{ fontSize: '11px', color: '#666', marginBottom: '2px' }}>{row.issue_title}</div>
                            )}
                          </div>
                        </td>
                        <td>
                          <div style={{ fontSize: '12px' }}>
                            {formatDateTimeShort(row.resolved_at)}
                          </div>
                          {row.resolved_by && (
                            <div style={{ fontSize: '10px', color: '#999' }}>By: {row.resolved_by}</div>
                          )}
                        </td>
                        <td>
                          <div
                            style={{
                              fontSize: '12px',
                              color: isOverdue ? '#ef4444' : '#666',
                              fontWeight: isOverdue ? '600' : 'normal',
                            }}
                          >
                            {formatDateTime(row.next_tracking_start_at)}
                          </div>
                          {isOverdue && (
                            <div style={{ fontSize: '10px', color: '#ef4444', fontWeight: '600' }}>
                              ⚠️ Overdue
                            </div>
                          )}
                        </td>
                        <td>
                          {override ? (
                            <div style={{ fontSize: '11px' }}>
                              <div
                                style={{
                                  display: 'inline-block',
                                  background: '#dbeafe',
                                  color: '#1e40af',
                                  padding: '2px 6px',
                                  borderRadius: '3px',
                                  marginBottom: '2px',
                                  fontWeight: '600',
                                }}
                              >
                                DQ: {override.dq?.toUpperCase() || 'N/A'}
                              </div>
                              <br />
                              <div
                                style={{
                                  display: 'inline-block',
                                  background: '#fce7f3',
                                  color: '#831843',
                                  padding: '2px 6px',
                                  borderRadius: '3px',
                                  fontWeight: '600',
                                }}
                              >
                                KPI: {override.kpi?.toUpperCase() || 'N/A'}
                              </div>
                            </div>
                          ) : (
                            <span style={{ fontSize: '11px', color: '#999' }}>None</span>
                          )}
                        </td>
                        <td>
                          <div style={{ fontSize: '12px', maxHeight: '40px', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                            {row.resolution_note || '-'}
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
