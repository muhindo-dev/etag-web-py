import React, { useMemo, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { useMonitoringWorkspace } from './monitoring/useMonitoringWorkspace';
import FarmIdAutocomplete from './monitoring/FarmIdAutocomplete';
import '../styles/DashboardMonitoring.css';

export default function DashboardMonitoringForm() {
  const { farmId: paramFarmId } = useParams();
  const navigate = useNavigate();

  const {
    clearError,
    enabledCount,
    error,
    form,
    groupedKpis,
    loading,
    onKpiChange,
    onProfileChange,
    onSubmit,
    saving,
    selectedFarmId,
    success,
  } = useMonitoringWorkspace({ initialFarmId: paramFarmId || null });

  const [groupFilter, setGroupFilter] = useState('All');
  const [searchTerm, setSearchTerm] = useState('');

  const isEditing = Boolean(paramFarmId || selectedFarmId);

  const groupNames = useMemo(() => ['All', ...Object.keys(groupedKpis)], [groupedKpis]);

  const visibleGroups = useMemo(() => {
    const q = searchTerm.trim().toLowerCase();
    return Object.entries(groupedKpis).filter(([name, rows]) => {
      if (groupFilter !== 'All' && name !== groupFilter) return false;
      if (!q) return true;
      return rows.some((r) =>
        [r.kpi_label, r.kpi_code, r.description, r.event_types_csv].join(' ').toLowerCase().includes(q)
      );
    });
  }, [groupFilter, groupedKpis, searchTerm]);

  const handleSubmit = async (e) => {
    const savedFarmId = await onSubmit(e);
    if (savedFarmId) navigate(`/monitoring/setup/${savedFarmId}`);
  };

  return (
    <div className="dashboard-monitoring dashboard-monitoring--list">
      {/* Top bar */}
      <div className="mon-topbar">
        <div className="mon-topbar-left">
          <Link to="/monitoring" className="mon-back">← Farms</Link>
          <h2 className="mon-title">{isEditing ? `Farm #${paramFarmId || selectedFarmId}` : 'New Profile'}</h2>
        </div>
        <div className="mon-topbar-right">
          <span className="mon-kpi-count">{enabledCount} KPIs on</span>
        </div>
      </div>

      {error && (
        <div className="monitoring-alert monitoring-alert-error" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: '8px' }}>
          <span>{error}</span>
          <button type="button" onClick={clearError} style={{ background: 'none', border: 'none', cursor: 'pointer', fontWeight: 'bold', fontSize: '1.1em', lineHeight: 1, padding: '0 2px', flexShrink: 0 }}>×</button>
        </div>
      )}
      {success && <div className="monitoring-alert monitoring-alert-success">{success}</div>}

      <form id="kpi-form" onSubmit={handleSubmit} className="mon-form-body">
        {/* Profile strip */}
        <div className="mon-profile-strip">
          <label className="mon-field">
            <span>Farm ID *</span>
            <FarmIdAutocomplete
              value={form.farm_id}
              readOnly={isEditing}
              required
              onChange={(id, _row) => onProfileChange({ target: { name: 'farm_id', value: id } })}
            />
          </label>
          <label className="mon-field">
            <span>Notes</span>
            <input
              name="notes"
              type="text"
              value={form.notes || ''}
              onChange={onProfileChange}
              placeholder="Stakeholder notes or scope"
            />
          </label>
          <label className="mon-field">
            <span>Tracking Start Date</span>
            <input
              name="tracking_start_date"
              type="date"
              value={form.tracking_start_date || ''}
              onChange={onProfileChange}
            />
          </label>
          <label className="mon-check-inline">
            <input
              name="is_active"
              type="checkbox"
              checked={Boolean(form.is_active)}
              onChange={onProfileChange}
            />
            Active
          </label>
        </div>

        {/* KPI filter bar */}
        <div className="mon-filter-bar">
          <input
            className="mon-search"
            type="text"
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            placeholder="Search KPIs…"
          />
          <select className="mon-group-select" value={groupFilter} onChange={(e) => setGroupFilter(e.target.value)}>
            {groupNames.map((g) => <option key={g} value={g}>{g}</option>)}
          </select>
        </div>

        {/* KPI sections */}
        {loading ? (
          <div className="monitoring-loading">Loading catalog…</div>
        ) : (
          <div className="mon-sections">
            {visibleGroups.map(([groupName, rows]) => (
              <section key={groupName} className="mon-group">
                <div className="mon-group-head">
                  <span className="mon-group-name">{groupName}</span>
                  <span className="mon-group-count">{rows.filter((r) => r.is_enabled).length}/{rows.length}</span>
                </div>

                <div className="mon-kpi-grid-head">
                  <span>KPI</span>
                  <span>Period (d)</span>
                  <span>Min count</span>
                  <span>Is good?</span>
                  <span>Weight (1-10)</span>
                </div>

                {rows.map((row) => (
                  <div key={row.kpi_code} className={`mon-kpi-row ${row.is_enabled ? 'is-on' : ''}`}>
                    <label className="mon-kpi-toggle">
                      <input
                        type="checkbox"
                        checked={Boolean(row.is_enabled)}
                        onChange={(e) => onKpiChange(row.kpi_code, 'is_enabled', e.target.checked)}
                      />
                      <span className="mon-kpi-label">{row.kpi_label}</span>
                    </label>
                    <input
                      type="number" min="1"
                      className="mon-kpi-input"
                      value={row.period_days}
                      disabled={!row.is_enabled}
                      onChange={(e) => onKpiChange(row.kpi_code, 'period_days', e.target.value)}
                      placeholder="—"
                    />
                    <input
                      type="number" min="0"
                      className="mon-kpi-input"
                      value={row.minimum_count}
                      disabled={!row.is_enabled}
                      onChange={(e) => onKpiChange(row.kpi_code, 'minimum_count', e.target.value)}
                      placeholder="—"
                    />
                    <select
                      className="mon-kpi-select"
                      value={row.is_good}
                      disabled={!row.is_enabled}
                      onChange={(e) => onKpiChange(row.kpi_code, 'is_good', e.target.value)}
                    >
                      <option value="Yes">Yes</option>
                      <option value="No">No</option>
                      <option value="Neutral">Neutral</option>
                    </select>

                    <input
                      type="number" min="1" max="10"
                      className="mon-kpi-input"
                      value={row.point_weight ?? 5}
                      disabled={!row.is_enabled}
                      onChange={(e) => onKpiChange(row.kpi_code, 'point_weight', e.target.value)}
                      placeholder="5"
                    />

                  </div>
                ))}
              </section>
            ))}
          </div>
        )}

        {/* Form footer */}
        <div className="mon-form-footer">
          <Link to="/monitoring" className="btn btn-secondary">Cancel</Link>
          <button type="submit" className="btn btn-primary" disabled={saving || loading}>
            {saving ? 'Saving…' : 'Save profile'}
          </button>
        </div>
      </form>
    </div>
  );
}
