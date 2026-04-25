import React, { useMemo } from 'react';
import { Link } from 'react-router-dom';
import { useMonitoringWorkspace } from './monitoring/useMonitoringWorkspace';
import '../styles/DashboardMonitoring.css';

function formatDateTime(value) {
  if (!value) return '-';
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value;
  return parsed.toLocaleString();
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

  const activeProfiles = useMemo(
    () => profiles.filter((row) => row.is_active),
    [profiles],
  );

  const enabledKpis = useMemo(
    () => (form.kpi_settings || []).filter((row) => row.is_enabled),
    [form.kpi_settings],
  );

  return (
    <div className="dashboard-monitoring">
      <div className="monitoring-hero monitoring-hero--resolution">
        <div>
          <div className="monitoring-eyebrow">Monitoring workspace</div>
          <h2>Issue Resolutions & Tracking Pauses</h2>
          <p>
            Record why a KPI alert was handled, when tracking should resume, and keep the recent
            resolution ledger separate from farm configuration work.
          </p>
        </div>
        <div className="monitoring-hero-actions">
          <Link className="monitoring-link-chip" to="/monitoring">Go to setup</Link>
          <button type="button" className="monitoring-link-chip monitoring-link-chip--button" onClick={() => fetchResolutions(selectedFarmId || null)}>
            Refresh ledger
          </button>
        </div>
      </div>

      <div className="monitoring-kpis monitoring-kpis--three">
        <div className="mkpi">
          <div className="mkpi-label">Active Farms</div>
          <div className="mkpi-value">{activeProfiles.length}</div>
        </div>
        <div className="mkpi">
          <div className="mkpi-label">Enabled KPIs On Selected Farm</div>
          <div className="mkpi-value">{enabledKpis.length}</div>
        </div>
        <div className="mkpi">
          <div className="mkpi-label">Logged Resolutions</div>
          <div className="mkpi-value">{resolutions.length}</div>
        </div>
      </div>

      {error && <div className="monitoring-alert monitoring-alert-error">{error}</div>}
      {success && <div className="monitoring-alert monitoring-alert-success">{success}</div>}

      <div className="monitoring-grid monitoring-grid--resolutions">
        <section className="monitoring-card monitoring-card--stacked">
          <div className="monitoring-card-title-row">
            <h3>Select Farm</h3>
            <span className="monitoring-subtle-copy">Pick a farm before logging a resolution.</span>
          </div>

          {loading ? (
            <div className="monitoring-loading">Loading farm profiles...</div>
          ) : activeProfiles.length === 0 ? (
            <div className="monitoring-empty">No active monitoring profiles yet. Create one from the setup page first.</div>
          ) : (
            <div className="monitoring-farm-picker">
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

          <div className="monitoring-card-title-row monitoring-card-title-row--spaced">
            <h3>Resolution Form</h3>
            <span className="monitoring-subtle-copy">Applies to Farm {form.farm_id || '—'}</span>
          </div>

          <form onSubmit={onSaveResolution} className="monitoring-form">
            <div className="monitoring-form-grid monitoring-form-grid--profile">
              <label>
                Selected Farm
                <input type="text" value={form.farm_id || ''} readOnly placeholder="Pick a farm from the list" />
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
                rows="5"
                value={resolutionForm.resolution_note}
                onChange={(e) => setResolutionForm((prev) => ({ ...prev, resolution_note: e.target.value }))}
                placeholder="What was fixed, who handled it, and why should monitoring pause or resume on the chosen date?"
              />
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
              Leave the next tracking date empty if the KPI should resume immediately after resolution logging.
            </div>

            <div className="monitoring-actions">
              <button type="submit" className="btn btn-primary" disabled={savingResolution}>
                {savingResolution ? 'Saving...' : 'Save Resolution'}
              </button>
            </div>
          </form>
        </section>

        <section className="monitoring-card">
          <div className="monitoring-card-title-row">
            <h3>Recent Resolutions</h3>
            <span className="monitoring-subtle-copy">Newest first</span>
          </div>

          {resolutions.length === 0 ? (
            <div className="monitoring-empty">No issue resolutions recorded yet.</div>
          ) : (
            <div className="monitoring-table-wrap">
              <table className="monitoring-table">
                <thead>
                  <tr>
                    <th>Farm</th>
                    <th>KPI</th>
                    <th>Resolved</th>
                    <th>Next Track</th>
                    <th>Note</th>
                  </tr>
                </thead>
                <tbody>
                  {resolutions.map((row) => (
                    <tr key={row.id}>
                      <td>{row.farm_id}</td>
                      <td>{row.kpi_code}</td>
                      <td>{formatDateTime(row.resolved_at)}</td>
                      <td>{formatDateTime(row.next_tracking_start_at)}</td>
                      <td className="monitoring-table-note">{row.resolution_note || '-'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}