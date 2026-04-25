import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { monitoringAPI } from '../../services/api';

export const DEFAULT_FORM = {
  farm_id: '',
  is_active: true,
  notes: '',
  kpi_settings: [],
};

export const DEFAULT_RESOLUTION_FORM = {
  kpi_code: '',
  resolution_note: '',
  next_tracking_start_at: '',
};

export function normalizeKpiRow(row) {
  return {
    ...row,
    is_enabled: Boolean(row?.is_enabled),
    period_days: row?.period_days ?? '',
    minimum_count: row?.minimum_count ?? '',
    is_good: row?.is_good || 'Neutral',
    notes: row?.notes || '',
    event_types_csv: row?.event_types_csv || '',
    extraction_rule: row?.extraction_rule || '',
  };
}

export function buildDefaultKpis(catalogRows) {
  return (catalogRows || []).map((row) => normalizeKpiRow({
    ...row,
    is_enabled: false,
    period_days: row.default_period_days,
    minimum_count: row.default_minimum_count,
    event_types_csv: (row.event_types || []).join(', '),
    is_good: row.default_is_good,
  }));
}

export function toPayload(form) {
  return {
    farm_id: form.farm_id === '' ? null : Number(form.farm_id),
    is_active: Boolean(form.is_active),
    notes: form.notes || '',
    kpi_settings: (form.kpi_settings || []).map((row) => ({
      ...row,
      farm_id: form.farm_id === '' ? null : Number(form.farm_id),
      is_enabled: Boolean(row.is_enabled),
      period_days: row.period_days === '' || row.period_days === null ? null : Number(row.period_days),
      minimum_count: row.minimum_count === '' || row.minimum_count === null ? null : Number(row.minimum_count),
      is_good: row.is_good || 'Neutral',
    })),
  };
}

export function useMonitoringWorkspace() {
  const [catalog, setCatalog] = useState([]);
  const [form, setForm] = useState(DEFAULT_FORM);
  const [profiles, setProfiles] = useState([]);
  const [resolutions, setResolutions] = useState([]);
  const [resolutionForm, setResolutionForm] = useState(DEFAULT_RESOLUTION_FORM);
  const [selectedFarmId, setSelectedFarmId] = useState('');
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [savingResolution, setSavingResolution] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');
  const successTimer = useRef(null);
  const errorTimer = useRef(null);

  const enabledCount = useMemo(
    () => (form.kpi_settings || []).filter((row) => row.is_enabled).length,
    [form.kpi_settings],
  );

  const groupedKpis = useMemo(() => {
    const groups = {};
    (form.kpi_settings || []).forEach((row) => {
      const key = row.kpi_group || 'General';
      if (!groups[key]) groups[key] = [];
      groups[key].push(row);
    });
    return groups;
  }, [form.kpi_settings]);

  const flashSuccess = useCallback((msg) => {
    setSuccess(msg);
    clearTimeout(successTimer.current);
    successTimer.current = setTimeout(() => setSuccess(''), 5000);
  }, []);

  const flashError = useCallback((msg) => {
    setError(msg);
    clearTimeout(errorTimer.current);
    errorTimer.current = setTimeout(() => setError(''), 8000);
  }, []);

  const fetchProfiles = useCallback(async () => {
    const response = await monitoringAPI.listProfiles(false);
    setProfiles(response?.data?.data || []);
  }, []);

  const fetchResolutions = useCallback(async (farmId = null) => {
    const response = await monitoringAPI.listResolutions({ farm_id: farmId || undefined, limit: 50 });
    setResolutions(response?.data?.data || []);
  }, []);

  const bootstrap = useCallback(async () => {
    try {
      setLoading(true);
      setError('');
      const [catalogRes, profilesRes, resolutionsRes] = await Promise.all([
        monitoringAPI.listKpis(),
        monitoringAPI.listProfiles(false),
        monitoringAPI.listResolutions({ limit: 20 }),
      ]);
      const catalogRows = catalogRes?.data?.data || [];
      setCatalog(catalogRows);
      setProfiles(profilesRes?.data?.data || []);
      setResolutions(resolutionsRes?.data?.data || []);
      setForm((prev) => ({
        ...prev,
        kpi_settings: buildDefaultKpis(catalogRows),
      }));
    } catch (err) {
      setError(err?.response?.data?.error || err.message || 'Failed to load monitoring workspace.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    bootstrap();
    return () => {
      clearTimeout(successTimer.current);
      clearTimeout(errorTimer.current);
    };
  }, [bootstrap]);

  const onProfileChange = useCallback((e) => {
    const { name, value, type, checked } = e.target;
    setForm((prev) => ({
      ...prev,
      [name]: type === 'checkbox' ? checked : value,
    }));
  }, []);

  const onKpiChange = useCallback((kpiCode, field, value) => {
    setForm((prev) => ({
      ...prev,
      kpi_settings: prev.kpi_settings.map((row) => {
        if (row.kpi_code !== kpiCode) return row;
        return {
          ...row,
          [field]: value,
        };
      }),
    }));
  }, []);

  const onSubmit = useCallback(async (e) => {
    e.preventDefault();
    setSuccess('');
    setError('');

    if (!form.farm_id) {
      flashError('Farm ID is required.');
      return false;
    }

    try {
      setSaving(true);
      const payload = toPayload(form);
      await monitoringAPI.upsertProfile(payload);
      flashSuccess(`Monitoring KPI settings saved for farm ${payload.farm_id}.`);
      await fetchProfiles();
      await fetchResolutions(payload.farm_id);
      setSelectedFarmId(String(payload.farm_id));
      return true;
    } catch (err) {
      flashError(err?.response?.data?.error || err.message || 'Failed to save monitoring profile.');
      return false;
    } finally {
      setSaving(false);
    }
  }, [fetchProfiles, fetchResolutions, flashError, flashSuccess, form]);

  const onPickProfile = useCallback(async (farmId) => {
    try {
      setError('');
      setSuccess('');
      const response = await monitoringAPI.getProfile(farmId);
      const profile = response?.data?.data;
      if (!profile) return;
      setSelectedFarmId(String(farmId));
      setForm({
        farm_id: profile.farm_id ?? '',
        is_active: Boolean(profile.is_active),
        notes: profile.notes || '',
        kpi_settings: (profile.kpi_settings || []).map(normalizeKpiRow),
      });
      setResolutionForm((prev) => ({ ...prev, kpi_code: '' }));
      await fetchResolutions(farmId);
    } catch (err) {
      flashError(err?.response?.data?.error || err.message || 'Failed to load selected profile.');
    }
  }, [fetchResolutions, flashError]);

  const onDeactivate = useCallback(async (farmId) => {
    if (!window.confirm(`Deactivate monitoring for Farm ${farmId}? This will stop tracking until re-enabled.`)) return false;
    try {
      await monitoringAPI.deactivateProfile(farmId);
      flashSuccess(`Farm ${farmId} monitoring was deactivated.`);
      await fetchProfiles();
      if (String(farmId) === String(selectedFarmId)) {
        setSelectedFarmId('');
        setForm({
          ...DEFAULT_FORM,
          kpi_settings: buildDefaultKpis(catalog),
        });
      }
      return true;
    } catch (err) {
      flashError(err?.response?.data?.error || err.message || 'Failed to deactivate profile.');
      return false;
    }
  }, [catalog, fetchProfiles, flashError, flashSuccess, selectedFarmId]);

  const onResetForm = useCallback(() => {
    setSelectedFarmId('');
    setForm({
      ...DEFAULT_FORM,
      kpi_settings: buildDefaultKpis(catalog),
    });
    setResolutionForm(DEFAULT_RESOLUTION_FORM);
    setError('');
    setSuccess('');
    fetchResolutions();
  }, [catalog, fetchResolutions]);

  const onSaveResolution = useCallback(async (e) => {
    e.preventDefault();
    if (!form.farm_id) {
      flashError('Select or save a farm profile before recording a resolution.');
      return false;
    }
    if (!resolutionForm.kpi_code) {
      flashError('Choose the KPI issue being resolved.');
      return false;
    }
    if (!resolutionForm.resolution_note.trim()) {
      flashError('Resolution note is required.');
      return false;
    }

    try {
      setSavingResolution(true);
      await monitoringAPI.createResolution({
        farm_id: Number(form.farm_id),
        kpi_code: resolutionForm.kpi_code,
        resolution_note: resolutionForm.resolution_note.trim(),
        next_tracking_start_at: resolutionForm.next_tracking_start_at || null,
      });
      flashSuccess(`Issue resolution saved for farm ${form.farm_id}.`);
      setResolutionForm(DEFAULT_RESOLUTION_FORM);
      await fetchResolutions(form.farm_id);
      return true;
    } catch (err) {
      flashError(err?.response?.data?.error || err.message || 'Failed to save issue resolution.');
      return false;
    } finally {
      setSavingResolution(false);
    }
  }, [fetchResolutions, flashError, flashSuccess, form.farm_id, resolutionForm]);

  return {
    catalog,
    enabledCount,
    error,
    fetchProfiles,
    fetchResolutions,
    flashError,
    flashSuccess,
    form,
    groupedKpis,
    loading,
    onDeactivate,
    onKpiChange,
    onPickProfile,
    onProfileChange,
    onResetForm,
    onSaveResolution,
    onSubmit,
    profiles,
    resolutionForm,
    resolutions,
    saving,
    savingResolution,
    selectedFarmId,
    setResolutionForm,
    success,
  };
}