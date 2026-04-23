import React, { useEffect, useRef, useState } from 'react';
import { monitoringAPI } from '../services/api';
import '../styles/DashboardMonitoring.css';

const DEFAULT_FORM = {
  farm_id: '',
  is_active: true,
  min_animals_milked_per_day: 5,
  min_milking_records_per_day: 5,
  expected_calvings_per_month: 2,
  max_days_since_animal_registered_without_event: 14,
  min_events_per_animal_per_month: 1,
  min_vaccination_coverage_pct: 80,
  min_total_animals: 10,
  notes: '',
};

const NUMERIC_FIELDS = [
  'farm_id',
  'min_animals_milked_per_day',
  'min_milking_records_per_day',
  'expected_calvings_per_month',
  'max_days_since_animal_registered_without_event',
  'min_events_per_animal_per_month',
  'min_vaccination_coverage_pct',
  'min_total_animals',
];

function toPayload(form) {
  const payload = { ...form };
  NUMERIC_FIELDS.forEach((key) => {
    const value = payload[key];
    payload[key] = value === '' || value === null ? null : Number(value);
  });
  payload.is_active = Boolean(payload.is_active);
  return payload;
}

export default function DashboardMonitoring() {
  const [form, setForm] = useState(DEFAULT_FORM);
  const [profiles, setProfiles] = useState([]);
  const [selectedFarmId, setSelectedFarmId] = useState('');
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');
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

  useEffect(() => {
    fetchProfiles();
  }, []);

  async function fetchProfiles() {
    try {
      setLoading(true);
      setError('');
      const response = await monitoringAPI.listProfiles(false);
      const rows = response?.data?.data || [];
      setProfiles(rows);
    } catch (err) {
      setError(err?.response?.data?.error || err.message || 'Failed to load monitoring profiles.');
    } finally {
      setLoading(false);
    }
  }

  function onChange(e) {
    const { name, value, type, checked } = e.target;
    setForm((prev) => ({
      ...prev,
      [name]: type === 'checkbox' ? checked : value,
    }));
  }

  async function onSubmit(e) {
    e.preventDefault();
    setSuccess('');
    setError('');

    if (!form.farm_id) {
      setError('Farm ID is required.');
      return;
    }

    try {
      setSaving(true);
      const payload = toPayload(form);
      await monitoringAPI.upsertProfile(payload);
      flashSuccess(`Monitoring profile saved for farm ${payload.farm_id}.`);
      await fetchProfiles();
      setSelectedFarmId(String(payload.farm_id));
    } catch (err) {
      flashError(err?.response?.data?.error || err.message || 'Failed to save monitoring profile.');
    } finally {
      setSaving(false);
    }
  }

  async function onPickProfile(farmId) {
    try {
      setError('');
      setSuccess('');
      clearTimeout(successTimer.current);
      clearTimeout(errorTimer.current);
      const response = await monitoringAPI.getProfile(farmId);
      const profile = response?.data?.data;
      if (!profile) return;
      setSelectedFarmId(String(farmId));
      setForm({
        ...DEFAULT_FORM,
        ...profile,
        farm_id: profile.farm_id ?? '',
      });
    } catch (err) {
      setError(err?.response?.data?.error || err.message || 'Failed to load selected profile.');
    }
  }

  async function onDeactivate(farmId) {
    if (!window.confirm(`Deactivate monitoring for Farm ${farmId}? This will stop live alerts for this farm.`)) return;
    try {
      setError('');
      setSuccess('');
      await monitoringAPI.deactivateProfile(farmId);
      flashSuccess(`Farm ${farmId} monitoring was deactivated.`);
      await fetchProfiles();
      if (String(farmId) === String(selectedFarmId)) {
        setForm(DEFAULT_FORM);
        setSelectedFarmId('');
      }
    } catch (err) {
      flashError(err?.response?.data?.error || err.message || 'Failed to deactivate profile.');
    }
  }

  function onResetForm() {
    setForm(DEFAULT_FORM);
    setSelectedFarmId('');
    setError('');
    setSuccess('');
  }

  return (
    <div className="dashboard-monitoring">
      {error && <div className="monitoring-alert monitoring-alert-error">{error}</div>}
      {success && <div className="monitoring-alert monitoring-alert-success">{success}</div>}

      <div className="monitoring-grid">
        <section className="monitoring-card">
          <div className="monitoring-card-title-row">
            <h3>{selectedFarmId ? `Edit Farm ${selectedFarmId}` : 'Create Monitoring Profile'}</h3>
            <button type="button" className="btn btn-secondary btn-sm" onClick={onResetForm}>
              New Profile
            </button>
          </div>

          <form onSubmit={onSubmit} className="monitoring-form">
            <div className="monitoring-form-grid">
              <label>
                Farm ID *
                <input
                  name="farm_id"
                  type="number"
                  min="1"
                  value={form.farm_id}
                  onChange={onChange}
                  placeholder="e.g. 24263"
                  required
                />
              </label>

              <label className="monitoring-check">
                <input
                  name="is_active"
                  type="checkbox"
                  checked={Boolean(form.is_active)}
                  onChange={onChange}
                />
                <span>Active Monitoring</span>
              </label>

              <label>
                Min Animals Milked / Day
                <input
                  name="min_animals_milked_per_day"
                  type="number"
                  min="0"
                  value={form.min_animals_milked_per_day}
                  onChange={onChange}
                />
              </label>

              <label>
                Min Milking Records / Day
                <input
                  name="min_milking_records_per_day"
                  type="number"
                  min="0"
                  value={form.min_milking_records_per_day}
                  onChange={onChange}
                />
              </label>

              <label>
                Expected Calvings / Month
                <input
                  name="expected_calvings_per_month"
                  type="number"
                  min="0"
                  value={form.expected_calvings_per_month}
                  onChange={onChange}
                />
              </label>

              <label>
                Max Days to First Event
                <input
                  name="max_days_since_animal_registered_without_event"
                  type="number"
                  min="0"
                  value={form.max_days_since_animal_registered_without_event}
                  onChange={onChange}
                />
              </label>

              <label>
                Min Events / Animal / Month
                <input
                  name="min_events_per_animal_per_month"
                  type="number"
                  min="0"
                  value={form.min_events_per_animal_per_month}
                  onChange={onChange}
                />
              </label>

              <label>
                Min Vaccination Coverage (%)
                <input
                  name="min_vaccination_coverage_pct"
                  type="number"
                  min="0"
                  max="100"
                  step="0.1"
                  value={form.min_vaccination_coverage_pct}
                  onChange={onChange}
                />
              </label>

              <label>
                Min Total Animals
                <input
                  name="min_total_animals"
                  type="number"
                  min="0"
                  value={form.min_total_animals}
                  onChange={onChange}
                />
              </label>
            </div>

            <label>
              Notes
              <textarea
                name="notes"
                rows="3"
                value={form.notes || ''}
                onChange={onChange}
                placeholder="Scope notes, assumptions, and alerts context for this farm"
              />
            </label>

            <div className="monitoring-actions">
              <button type="submit" className="btn btn-primary" disabled={saving}>
                {saving ? 'Saving...' : 'Save Monitoring Record'}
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
            <div className="monitoring-empty">No monitoring records yet. Create your first one.</div>
          ) : (
            <div className="monitoring-table-wrap">
              <table className="monitoring-table">
                <thead>
                  <tr>
                    <th>Farm</th>
                    <th>Status</th>
                    <th>Milk/Day</th>
                    <th>Events/Animal</th>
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
                      <td>{row.min_animals_milked_per_day ?? '-'}</td>
                      <td>{row.min_events_per_animal_per_month ?? '-'}</td>
                      <td>
                        <div className="row-actions">
                          <button
                            type="button"
                            className="btn btn-secondary btn-xs"
                            onClick={() => onPickProfile(row.farm_id)}
                          >
                            Edit
                          </button>
                          {row.is_active && (
                            <button
                              type="button"
                              className="btn btn-danger btn-xs"
                              onClick={() => onDeactivate(row.farm_id)}
                            >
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
        </section>
      </div>
    </div>
  );
}
