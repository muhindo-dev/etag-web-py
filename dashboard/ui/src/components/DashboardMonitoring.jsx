import React, { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { useMonitoringWorkspace } from './monitoring/useMonitoringWorkspace';
import '../styles/DashboardMonitoring.css';

export default function DashboardMonitoring() {
  const {
    enabledCount,
    error,
    fetchProfiles,
    form,
    groupedKpis,
    loading,
    onDeactivate,
    onKpiChange,
    onPickProfile,
    onProfileChange,
    onResetForm,
    onSubmit,
    profiles,
    saving,
    selectedFarmId,
    success,
  } = useMonitoringWorkspace();
  const [groupFilter, setGroupFilter] = useState('All');
  const [searchTerm, setSearchTerm] = useState('');

  const visibleGroups = useMemo(() => {
    const normalizedSearch = searchTerm.trim().toLowerCase();
    return Object.entries(groupedKpis).filter(([groupName, rows]) => {
      if (groupFilter !== 'All' && groupName !== groupFilter) return false;
      if (!normalizedSearch) return true;
      return rows.some((row) => {
        const haystack = [row.kpi_label, row.kpi_code, row.description, row.event_types_csv]
          .join(' ')
          .toLowerCase();
        return haystack.includes(normalizedSearch);
      });
    });
  }, [groupFilter, groupedKpis, searchTerm]);

  const groupNames = useMemo(() => ['All', ...Object.keys(groupedKpis)], [groupedKpis]);

  return (
    <div className="dashboard-monitoring">
      <div className="monitoring-hero">
        <div>
          <div className="monitoring-eyebrow">Monitoring workspace</div>
          <h2>Farm KPI Setup</h2>
          <p>
            Build farm-specific KPI profiles here. The resolution register now lives on its own page so
            operators can configure thresholds and record issue handling separately.
          </p>
        </div>
        <div className="monitoring-hero-actions">
          <Link className="monitoring-link-chip monitoring-link-chip--active" to="/monitoring">Setup</Link>
          <Link className="monitoring-link-chip" to="/monitoring/resolutions">Resolutions</Link>
          <Link className="monitoring-link-chip" to="/monitoring/live">Live view</Link>
        </div>
      </div>

      <div className="monitoring-kpis monitoring-kpis--three">
        <div className="mkpi">
          <div className="mkpi-label">Configured Farms</div>
          <div className="mkpi-value">{profiles.length}</div>
        </div>
        <div className="mkpi">
          <div className="mkpi-label">Enabled KPIs In Form</div>
          <div className="mkpi-value">{enabledCount}</div>
        </div>
        <div className="mkpi">
          <div className="mkpi-label">Current Editing Mode</div>
          <div className="mkpi-value mkpi-value--small">{selectedFarmId ? `Farm ${selectedFarmId}` : 'New profile'}</div>
        </div>
      </div>

      {error && <div className="monitoring-alert monitoring-alert-error">{error}</div>}
      {success && <div className="monitoring-alert monitoring-alert-success">{success}</div>}

      <div className="monitoring-grid">
        <section className="monitoring-card monitoring-card--wide">
          <div className="monitoring-card-title-row">
            <h3>{selectedFarmId ? `Edit Farm ${selectedFarmId}` : 'Create Farm KPI Profile'}</h3>
            <button type="button" className="btn btn-secondary btn-sm" onClick={onResetForm}>
              New Profile
            </button>
          </div>

          <div className="monitoring-summary-strip">
            <div>
              <strong>Farm</strong>
              <span>{form.farm_id || 'Not selected yet'}</span>
            </div>
            <div>
              <strong>Status</strong>
              <span>{form.is_active ? 'Active monitoring' : 'Inactive draft'}</span>
            </div>
            <div>
              <strong>Enabled KPIs</strong>
              <span>{enabledCount}</span>
            </div>
          </div>

          <form onSubmit={onSubmit} className="monitoring-form">
            <div className="monitoring-form-grid monitoring-form-grid--profile">
              <label>
                Farm ID *
                <input
                  name="farm_id"
                  type="number"
                  min="1"
                  value={form.farm_id}
                  onChange={onProfileChange}
                  placeholder="e.g. 24263"
                  required
                />
                <small className="monitoring-field-help">Use the numeric farm identifier from the production register.</small>
              </label>

              <label className="monitoring-check">
                <input
                  name="is_active"
                  type="checkbox"
                  checked={Boolean(form.is_active)}
                  onChange={onProfileChange}
                />
                <span>Active Monitoring</span>
              </label>
            </div>

            <label>
              Farm Notes
              <textarea
                name="notes"
                rows="3"
                value={form.notes || ''}
                onChange={onProfileChange}
                placeholder="Monitoring scope, farm assumptions, stakeholder notes, and escalation context"
              />
            </label>

            <div className="monitoring-toolbar">
              <label>
                Find KPI
                <input
                  type="text"
                  value={searchTerm}
                  onChange={(e) => setSearchTerm(e.target.value)}
                  placeholder="Search by name, code, event type"
                />
              </label>

              <label>
                Group
                <select value={groupFilter} onChange={(e) => setGroupFilter(e.target.value)}>
                  {groupNames.map((groupName) => (
                    <option key={groupName} value={groupName}>{groupName}</option>
                  ))}
                </select>
              </label>
            </div>

            {loading ? (
              <div className="monitoring-loading">Loading KPI catalog...</div>
            ) : (
              <div className="monitoring-sections">
                {visibleGroups.map(([groupName, rows]) => (
                  <section key={groupName} className="monitoring-section">
                    <div className="monitoring-section-head">
                      <h4>{groupName}</h4>
                      <span>{rows.filter((row) => row.is_enabled).length} enabled</span>
                    </div>

                    <div className="monitoring-kpi-list">
                      {rows.map((row) => (
                        <article key={row.kpi_code} className={`monitoring-kpi-item ${row.is_enabled ? 'is-enabled' : ''}`}>
                          <div className="monitoring-kpi-top">
                            <label className="monitoring-check monitoring-check--kpi">
                              <input
                                type="checkbox"
                                checked={Boolean(row.is_enabled)}
                                onChange={(e) => onKpiChange(row.kpi_code, 'is_enabled', e.target.checked)}
                              />
                              <span>{row.kpi_label}</span>
                            </label>
                            <span className="monitoring-kpi-code">{row.kpi_code}</span>
                          </div>

                          <p className="monitoring-kpi-description">{row.description}</p>

                          <div className="monitoring-form-grid monitoring-form-grid--kpi">
                            <label>
                              Period (days)
                              <input
                                type="number"
                                min="1"
                                value={row.period_days}
                                disabled={!row.is_enabled}
                                onChange={(e) => onKpiChange(row.kpi_code, 'period_days', e.target.value)}
                              />
                              <small className="monitoring-field-help">Rolling window used when counting this KPI.</small>
                            </label>

                            <label>
                              Minimum Count / Threshold
                              <input
                                type="number"
                                min="0"
                                value={row.minimum_count}
                                disabled={!row.is_enabled}
                                onChange={(e) => onKpiChange(row.kpi_code, 'minimum_count', e.target.value)}
                              />
                              <small className="monitoring-field-help">Alert comparison target for this farm.</small>
                            </label>

                            <label>
                              Is Good
                              <select
                                value={row.is_good}
                                disabled={!row.is_enabled}
                                onChange={(e) => onKpiChange(row.kpi_code, 'is_good', e.target.value)}
                              >
                                <option value="Yes">Yes</option>
                                <option value="No">No</option>
                                <option value="Neutral">Neutral</option>
                              </select>
                            </label>

                            <label>
                              Source Event Types
                              <input
                                type="text"
                                value={row.event_types_csv}
                                disabled={!row.is_enabled}
                                onChange={(e) => onKpiChange(row.kpi_code, 'event_types_csv', e.target.value)}
                              />
                              <small className="monitoring-field-help">Comma-separated event names used by the extractor.</small>
                            </label>
                          </div>

                          <div className="monitoring-kpi-meta">
                            <div>
                              <strong>Indicator:</strong> {row.indicator_name}
                            </div>
                            <div>
                              <strong>Extraction rule:</strong> {row.extraction_rule}
                            </div>
                          </div>
                        </article>
                      ))}
                    </div>
                  </section>
                ))}
              </div>
            )}

            <div className="monitoring-actions">
              <button type="submit" className="btn btn-primary" disabled={saving}>
                {saving ? 'Saving...' : 'Save KPI Settings'}
              </button>
            </div>
          </form>
        </section>

        <section className="monitoring-card">
          <div className="monitoring-card-title-row">
            <h3>Configured Farms</h3>
            <button type="button" className="btn btn-secondary btn-sm" onClick={fetchProfiles}>
              Refresh
            </button>
          </div>

          {loading ? (
            <div className="monitoring-loading">Loading monitoring profiles...</div>
          ) : profiles.length === 0 ? (
            <div className="monitoring-empty">No farm KPI profiles yet. Create the first monitored farm.</div>
          ) : (
            <div className="monitoring-table-wrap">
              <table className="monitoring-table">
                <thead>
                  <tr>
                    <th>Farm</th>
                    <th>Status</th>
                    <th>Enabled KPIs</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {profiles.map((row) => (
                    <tr key={row.farm_id}>
                      <td>{row.farm_id}</td>
                      <td>
                        <span className={`status-badge ${row.is_active ? 'active' : 'inactive'}`}>
                          {row.is_active ? 'Active' : 'Inactive'}
                        </span>
                      </td>
                      <td>{row.enabled_kpis_count ?? 0} / {row.total_kpis_count ?? 0}</td>
                      <td>
                        <div className="row-actions">
                          <button type="button" className="btn btn-secondary btn-xs" onClick={() => onPickProfile(row.farm_id)}>
                            Edit
                          </button>
                          {row.is_active && (
                            <button type="button" className="btn btn-danger btn-xs" onClick={() => onDeactivate(row.farm_id)}>
                              Deactivate
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <div className="monitoring-card-title-row monitoring-card-title-row--spaced">
            <h3>Resolution Register</h3>
            <Link className="monitoring-link-inline" to="/monitoring/resolutions">Open page</Link>
          </div>
          <div className="monitoring-empty">Issue logging and recent resolution history now live on the dedicated resolutions page.</div>
        </section>
      </div>
    </div>
  );
}
