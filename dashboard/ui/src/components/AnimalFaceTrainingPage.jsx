import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { animalFaceAPI } from '../services/api';
import '../styles/AnimalFace.css';

const TRAINING_ACCEPTED_MIME_TYPES = new Set([
  'image/jpeg',
  'image/png',
  'image/webp',
  'image/bmp',
]);

const TRAINING_ACCEPTED_EXTENSIONS = new Set(['jpg', 'jpeg', 'png', 'webp', 'bmp']);
const DEFAULT_MAX_UPLOAD_FILE_BYTES = 10 * 1024 * 1024;

function IconButton({ title, active, onClick, disabled, children, className = '' }) {
  return (
    <button
      type="button"
      className={`animal-face-icon-btn ${active ? 'is-active' : ''} ${className}`.trim()}
      onClick={onClick}
      disabled={disabled}
      aria-label={title}
      title={title}
    >
      {children}
    </button>
  );
}

function fmtDate(value) {
  if (!value) return '—';
  const dt = new Date(value);
  if (Number.isNaN(dt.getTime())) return String(value);
  return dt.toLocaleString();
}

function toPositiveInt(value, fallback) {
  const n = Number(value);
  if (!Number.isFinite(n)) return fallback;
  const parsed = Math.floor(n);
  return parsed > 0 ? parsed : fallback;
}

function basenameFromPath(value) {
  const raw = String(value || '').trim().replace(/\\/g, '/');
  if (!raw) return '';
  const parts = raw.split('/');
  return parts[parts.length - 1] || '';
}

function toFormState(animal = {}) {
  return {
    farm_id: animal.farm_id == null ? '' : String(animal.farm_id),
    e_id: animal.e_id || '',
    v_id: animal.v_id || '',
    status: animal.status || '',
    sex: animal.sex || '',
    dob: animal.dob || '',
    type: animal.type || '',
    breed: animal.breed || '',
    color: animal.color || '',
  };
}

function isCustomValue(value, options = []) {
  const v = String(value || '').trim();
  if (!v) return false;
  return !options.map((o) => String(o || '').trim().toLowerCase()).includes(v.toLowerCase());
}

function isTrainingSupportedImage(file) {
  const name = String(file?.name || '').trim().toLowerCase();
  const ext = name.includes('.') ? name.split('.').pop() : '';
  const type = String(file?.type || '').trim().toLowerCase();
  return TRAINING_ACCEPTED_MIME_TYPES.has(type) || TRAINING_ACCEPTED_EXTENSIONS.has(ext);
}

function splitSupportedFiles(files = [], maxFileBytes = DEFAULT_MAX_UPLOAD_FILE_BYTES) {
  const accepted = [];
  const rejected = [];
  for (const file of files) {
    if (isTrainingSupportedImage(file) && Number(file?.size || 0) <= maxFileBytes) {
      accepted.push(file);
    } else {
      rejected.push(file);
    }
  }
  return { accepted, rejected };
}

export default function AnimalFaceTrainingPage() {
  const [searchParams, setSearchParams] = useSearchParams();

  const [search, setSearch] = useState(() => searchParams.get('search') || '');
  const [farmId, setFarmId] = useState(() => searchParams.get('farm') || '');
  const [minEvents, setMinEvents] = useState(() => toPositiveInt(searchParams.get('min_events'), 1));
  const [candidates, setCandidates] = useState([]);
  const [selected, setSelected] = useState({});
  const [selectedAnimals, setSelectedAnimals] = useState([]);
  const [pageSize, setPageSize] = useState(() => toPositiveInt(searchParams.get('page_size'), 20));
  const [page, setPage] = useState(() => toPositiveInt(searchParams.get('page'), 1));
  const [loading, setLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [editorLoading, setEditorLoading] = useState(false);
  const [editorSaving, setEditorSaving] = useState(false);
  const [galleryBusy, setGalleryBusy] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');
  const [activeAnimalId, setActiveAnimalId] = useState(null);
  const [isEditorModalOpen, setIsEditorModalOpen] = useState(false);
  const [editorData, setEditorData] = useState(null);
  const [animalForm, setAnimalForm] = useState(() => toFormState());
  const [uploadFiles, setUploadFiles] = useState([]);
  const [uploadSetMain, setUploadSetMain] = useState(false);
  const [uploadNote, setUploadNote] = useState('');
  const [uploadProgress, setUploadProgress] = useState(0);
  const [uploadDragActive, setUploadDragActive] = useState(false);
  const [customMode, setCustomMode] = useState({ type: false, breed: false, color: false });

  const updateUrlState = useCallback((next = {}) => {
    const nextSearch = next.search ?? search;
    const nextFarm = next.farmId ?? farmId;
    const nextMinEvents = toPositiveInt(next.minEvents ?? minEvents, 1);
    const nextPage = toPositiveInt(next.page ?? page, 1);
    const nextPageSize = toPositiveInt(next.pageSize ?? pageSize, 20);

    const params = new URLSearchParams();
    if (String(nextSearch).trim()) params.set('search', String(nextSearch).trim());
    if (String(nextFarm).trim()) params.set('farm', String(nextFarm).trim());
    params.set('min_events', String(nextMinEvents));
    params.set('page', String(nextPage));
    params.set('page_size', String(nextPageSize));

    setSearchParams(params, { replace: true });
  }, [farmId, minEvents, page, pageSize, search, setSearchParams]);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [candidatesRes, selectedRes] = await Promise.all([
        animalFaceAPI.trainingCandidates({
          search,
          min_events: minEvents,
          farm_id: farmId ? Number(farmId) : undefined,
          limit: 500,
        }),
        animalFaceAPI.selectedAnimals(),
      ]);

      const candidateRows = candidatesRes.data?.data || [];
      const selectedRows = selectedRes.data?.data || [];

      setCandidates(candidateRows);
      setSelectedAnimals(selectedRows);

      const selectedMap = {};
      for (const row of selectedRows) {
        selectedMap[row.animal_id] = true;
      }
      setSelected(selectedMap);

      if (candidateRows.length === 0) {
        setActiveAnimalId(null);
      } else {
        setActiveAnimalId((prev) => {
          if (prev && candidateRows.some((row) => Number(row.animal_id) === Number(prev))) {
            return prev;
          }
          return Number(candidateRows[0].animal_id);
        });
      }
    } catch (err) {
      setError(err?.response?.data?.error || 'Failed to load training data.');
    } finally {
      setLoading(false);
    }
  }, [farmId, minEvents, search]);

  const loadEditor = useCallback(async (animalId) => {
    if (!animalId) {
      setEditorData(null);
      setAnimalForm(toFormState());
      return;
    }

    setEditorLoading(true);
    try {
      const res = await animalFaceAPI.trainingAnimalEditor(animalId, { gallery_limit: 48 });
      const payload = res.data?.data || null;
      setEditorData(payload);
      const nextForm = toFormState(payload?.animal || {});
      setAnimalForm(nextForm);

      const opts = payload?.form_options || {};
      const typeOptions = Array.isArray(opts.type) ? opts.type : [];
      const breedOptions = Array.isArray(opts.breed) ? opts.breed : [];
      const colorOptions = Array.isArray(opts.color) ? opts.color : [];

      setCustomMode({
        type: isCustomValue(nextForm.type, typeOptions),
        breed: isCustomValue(nextForm.breed, breedOptions),
        color: isCustomValue(nextForm.color, colorOptions),
      });
    } catch (err) {
      setError(err?.response?.data?.error || 'Failed to load animal editor details.');
      setEditorData(null);
      setAnimalForm(toFormState());
      setCustomMode({ type: false, breed: false, color: false });
    } finally {
      setEditorLoading(false);
    }
  }, []);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const selectedIds = useMemo(
    () => Object.keys(selected).filter((id) => selected[id]).map((id) => Number(id)),
    [selected]
  );

  const selectableIds = useMemo(
    () => candidates.map((row) => Number(row.animal_id)),
    [candidates]
  );

  const totalPages = useMemo(
    () => Math.max(1, Math.ceil(candidates.length / pageSize)),
    [candidates.length, pageSize]
  );

  const pagedCandidates = useMemo(() => {
    const start = (page - 1) * pageSize;
    return candidates.slice(start, start + pageSize);
  }, [candidates, page, pageSize]);

  const pageStart = candidates.length === 0 ? 0 : (page - 1) * pageSize + 1;
  const pageEnd = Math.min(candidates.length, page * pageSize);

  useEffect(() => {
    const nextSearch = searchParams.get('search') || '';
    const nextFarm = searchParams.get('farm') || '';
    const nextMin = toPositiveInt(searchParams.get('min_events'), 1);
    const nextPage = toPositiveInt(searchParams.get('page'), 1);
    const nextPageSize = toPositiveInt(searchParams.get('page_size'), 20);

    if (nextSearch !== search) setSearch(nextSearch);
    if (nextFarm !== farmId) setFarmId(nextFarm);
    if (nextMin !== minEvents) setMinEvents(nextMin);
    if (nextPage !== page) setPage(nextPage);
    if (nextPageSize !== pageSize) setPageSize(nextPageSize);
  }, [farmId, minEvents, page, pageSize, search, searchParams]);

  useEffect(() => {
    // Keep URL page stable during initial load; clamp only after data is available.
    if (!loading && candidates.length > 0 && page > totalPages) {
      setPage(totalPages);
      updateUrlState({ page: totalPages });
    }
  }, [candidates.length, loading, page, totalPages, updateUrlState]);

  const syncSelectedAnimals = async (nextMap) => {
    const ids = Object.keys(nextMap)
      .filter((id) => nextMap[id])
      .map((id) => Number(id));

    try {
      const res = await animalFaceAPI.saveSelectedAnimals(ids);
      setSelectedAnimals(res.data?.data || []);
    } catch (err) {
      setError(err?.response?.data?.error || 'Failed to save selected animals.');
    }
  };

  const onToggle = async (animalId) => {
    const next = { ...selected, [animalId]: !selected[animalId] };
    setSelected(next);
    await syncSelectedAnimals(next);
  };

  const onRowClick = async (row) => {
    setActiveAnimalId(Number(row.animal_id));
  };

  const openEditorModal = async (animalId) => {
    const nextId = Number(animalId);
    if (!nextId) return;
    setActiveAnimalId(nextId);
    setIsEditorModalOpen(true);
    await loadEditor(nextId);
  };

  const closeEditorModal = () => {
    setIsEditorModalOpen(false);
  };

  useEffect(() => {
    if (!isEditorModalOpen) return undefined;

    const originalOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';

    const onEsc = (event) => {
      if (event.key === 'Escape') {
        closeEditorModal();
      }
    };
    window.addEventListener('keydown', onEsc);

    return () => {
      document.body.style.overflow = originalOverflow;
      window.removeEventListener('keydown', onEsc);
    };
  }, [isEditorModalOpen]);

  const toggleSelectEligible = async () => {
    const allSelected = selectableIds.length > 0 && selectableIds.every((id) => selected[id]);
    const next = { ...selected };
    if (allSelected) {
      for (const id of selectableIds) {
        next[id] = false;
      }
    } else {
      for (const id of selectableIds) {
        next[id] = true;
      }
    }
    setSelected(next);
    await syncSelectedAnimals(next);
  };

  const createSession = async () => {
    if (selectedIds.length === 0) {
      setError('Select at least one animal for training.');
      return;
    }

    setSubmitting(true);
    setError('');
    setSuccess('');

    try {
      await animalFaceAPI.createTrainingSession({
        animal_ids: selectedIds,
        strategy: 'few-shot-replay',
        min_images_per_animal: 1,
        notes: 'Created from web portal training screen',
      });
      setSuccess(`Training session queued for ${selectedIds.length} animals.`);
      setSelected({});
      await loadData();
    } catch (err) {
      setError(err?.response?.data?.error || 'Unable to create training session.');
    } finally {
      setSubmitting(false);
    }
  };

  const reloadEditorAndTable = async () => {
    if (activeAnimalId) {
      await loadEditor(activeAnimalId);
    }
    await loadData();
  };

  const saveBasicInfo = async () => {
    if (!activeAnimalId) return;
    const payload = {
      e_id: animalForm.e_id,
      v_id: animalForm.v_id,
      status: animalForm.status,
      sex: animalForm.sex,
      dob: animalForm.dob,
      type: animalForm.type,
      breed: animalForm.breed,
      color: animalForm.color,
    };

    setEditorSaving(true);
    setError('');
    setSuccess('');
    try {
      const res = await animalFaceAPI.updateTrainingAnimalBasicInfo(activeAnimalId, payload);
      const data = res.data?.data || null;
      setEditorData(data);
      setAnimalForm(toFormState(data?.animal || {}));
      setSuccess('Animal basic info updated successfully.');
      await loadData();
    } catch (err) {
      setError(err?.response?.data?.error || 'Failed to update animal basic info.');
    } finally {
      setEditorSaving(false);
    }
  };

  const uploadRemoteGallery = async () => {
    if (!activeAnimalId) return;
    if (!uploadFiles.length) {
      setError('Select at least one image to upload.');
      return;
    }

    setGalleryBusy(true);
    setUploadProgress(0);
    setError('');
    setSuccess('');
    try {
      const formData = new FormData();
      uploadFiles.forEach((file) => formData.append('images[]', file));
      formData.append('set_main', uploadSetMain ? '1' : '0');
      if (uploadNote.trim()) formData.append('note', uploadNote.trim());
      await animalFaceAPI.remoteGalleryUpload(activeAnimalId, formData, {
        onUploadProgress: (event) => {
          const total = Number(event?.total || 0);
          const loaded = Number(event?.loaded || 0);
          if (total > 0) {
            const pct = Math.max(0, Math.min(100, Math.round((loaded / total) * 100)));
            setUploadProgress(pct);
          }
        },
      });
      setUploadProgress(100);
      setSuccess(`Uploaded ${uploadFiles.length} image(s) to remote gallery.`);
      setUploadFiles([]);
      setUploadNote('');
      setUploadSetMain(false);
      await reloadEditorAndTable();
    } catch (err) {
      setError(err?.response?.data?.error || 'Failed to upload to remote gallery.');
    } finally {
      setGalleryBusy(false);
      setTimeout(() => setUploadProgress(0), 600);
    }
  };

  const onPickUploadFiles = (files) => {
    const incoming = Array.from(files || []);
    if (!incoming.length) return;

    const { accepted, rejected } = splitSupportedFiles(incoming, uploadMaxFileBytes);
    if (rejected.length > 0) {
      const names = rejected.slice(0, 4).map((f) => f.name).join(', ');
      const more = rejected.length > 4 ? ` +${rejected.length - 4} more` : '';
      setError(`Rejected ${rejected.length} invalid file(s): ${names}${more}. Allowed: JPG, JPEG, PNG, WEBP, BMP up to ${uploadMaxFileMb} MB each.`);
    }

    if (accepted.length === 0) return;

    setUploadFiles((prev) => {
      const merged = [...prev, ...accepted];
      const dedup = [];
      const seen = new Set();
      for (const f of merged) {
        const key = `${f.name}::${f.size}::${f.lastModified}`;
        if (!seen.has(key)) {
          seen.add(key);
          dedup.push(f);
        }
      }
      return dedup;
    });
  };

  const onDropUploadFiles = (event) => {
    event.preventDefault();
    event.stopPropagation();
    setUploadDragActive(false);
    onPickUploadFiles(event.dataTransfer?.files || []);
  };

  const setMainRemoteImage = async (imageId) => {
    if (!activeAnimalId || !imageId) return;
    setGalleryBusy(true);
    setError('');
    setSuccess('');
    try {
      await animalFaceAPI.remoteGallerySetMain(activeAnimalId, { image_id: imageId });
      setSuccess('Main photo updated from gallery image.');
      await reloadEditorAndTable();
    } catch (err) {
      setError(err?.response?.data?.error || 'Failed to set main photo.');
    } finally {
      setGalleryBusy(false);
    }
  };

  const deleteRemoteImage = async (imageId) => {
    if (!activeAnimalId || !imageId) return;
    setGalleryBusy(true);
    setError('');
    setSuccess('');
    try {
      await animalFaceAPI.remoteGalleryDelete(activeAnimalId, imageId);
      setSuccess('Gallery image deleted.');
      await reloadEditorAndTable();
    } catch (err) {
      setError(err?.response?.data?.error || 'Failed to delete gallery image.');
    } finally {
      setGalleryBusy(false);
    }
  };

  const activeMainBase = basenameFromPath(editorData?.animal?.photo);
  const remoteImages = editorData?.gallery?.images || [];
  const formOptions = editorData?.form_options || {};
  const uploadMaxFileBytes = Number(formOptions?.rules?.upload_max_file_bytes || DEFAULT_MAX_UPLOAD_FILE_BYTES);
  const uploadMaxFileMb = Math.max(1, Math.round((uploadMaxFileBytes / (1024 * 1024)) * 10) / 10);
  const statusOptions = Array.isArray(formOptions.status) && formOptions.status.length
    ? formOptions.status
    : ['Active', 'Archived', 'Sold', 'Dead', 'Slaughtered'];
  const sexOptions = Array.isArray(formOptions.sex) && formOptions.sex.length
    ? formOptions.sex
    : ['Female', 'Male', 'Unknown'];
  const typeOptions = Array.isArray(formOptions.type) ? formOptions.type : [];
  const breedOptions = Array.isArray(formOptions.breed) ? formOptions.breed : [];
  const colorOptions = Array.isArray(formOptions.color) ? formOptions.color : [];

  return (
    <div className="animal-face-page">
      <div className="animal-face-card animal-face-training-toolbar">
        <input
          className="animal-face-training-input"
          value={search}
          onChange={(e) => {
            const value = e.target.value;
            setSearch(value);
            setPage(1);
            updateUrlState({ search: value, page: 1 });
          }}
          placeholder="Search animal..."
        />
        <input
          className="animal-face-training-input"
          value={farmId}
          onChange={(e) => {
            const value = e.target.value;
            setFarmId(value);
            setPage(1);
            updateUrlState({ farmId: value, page: 1 });
          }}
          placeholder="Farm"
        />
        <input
          className="animal-face-training-input"
          type="number"
          min="0"
          value={minEvents}
          onChange={(e) => {
            const value = toPositiveInt(e.target.value || 1, 1);
            setMinEvents(value);
            setPage(1);
            updateUrlState({ minEvents: value, page: 1 });
          }}
          placeholder="Min events"
        />
        <div className="animal-face-toolbar-right">
          <div className="animal-face-summary-inline">
            <span>{candidates.length} C</span>
            <span>{selectedAnimals.length} S</span>
          </div>
          <select
            className="animal-face-page-size"
            value={pageSize}
            onChange={(e) => {
              const value = toPositiveInt(e.target.value || 20, 20);
              setPageSize(value);
              setPage(1);
              updateUrlState({ pageSize: value, page: 1 });
            }}
            aria-label="Page size"
            title="Rows per page"
          >
            <option value={10}>10</option>
            <option value={20}>20</option>
            <option value={40}>40</option>
            <option value={80}>80</option>
          </select>
          <div className="animal-face-view-toggle">
            <IconButton
              title="Refresh"
              onClick={loadData}
              disabled={loading || submitting}
            >
              <svg viewBox="0 0 16 16" aria-hidden="true">
                <path d="M8 2.2a5.8 5.8 0 015.66 4.5h-1.7A4.3 4.3 0 008 3.7a4.3 4.3 0 00-3.36 7l1-.82A3 3 0 118 11h-.4V9.5h4v4H10V12a4.8 4.8 0 11-2-9.8z" fill="currentColor"/>
              </svg>
            </IconButton>
            <IconButton
              title={selectableIds.length > 0 && selectableIds.every((id) => selected[id]) ? 'Clear selection' : 'Select all'}
              onClick={toggleSelectEligible}
              disabled={selectableIds.length === 0 || submitting}
            >
              <svg viewBox="0 0 16 16" aria-hidden="true">
                <rect x="2" y="2" width="12" height="12" rx="2" fill="none" stroke="currentColor" strokeWidth="1.5" />
                <path d="M4.5 8l2.2 2.2L11.5 5.5" fill="none" stroke="currentColor" strokeWidth="1.5" />
              </svg>
            </IconButton>
            <IconButton
              title={submitting ? 'Queueing training' : `Queue training (${selectedIds.length})`}
              onClick={createSession}
              disabled={submitting || selectedIds.length === 0}
              className="is-success"
            >
              <svg viewBox="0 0 16 16" aria-hidden="true">
                <path d="M5 3.5v9l7-4.5-7-4.5z" fill="currentColor" />
              </svg>
            </IconButton>
            <Link to="/animal-face/training/media" className="animal-face-icon-link" title="Open image controls" aria-label="Open image controls">
              <svg viewBox="0 0 16 16" aria-hidden="true">
                <rect x="2" y="3" width="12" height="10" rx="1.5" fill="none" stroke="currentColor" strokeWidth="1.4"/>
                <circle cx="6" cy="7" r="1.2" fill="currentColor"/>
                <path d="M4 11l2.4-2.2 2 1.8 1.9-1.5L12 11" fill="none" stroke="currentColor" strokeWidth="1.2"/>
              </svg>
            </Link>
          </div>
        </div>
      </div>

      {error && <div className="animal-face-alert animal-face-alert--error">{error}</div>}
      {success && <div className="animal-face-alert animal-face-alert--success">{success}</div>}

      <div className="animal-face-main-col">
        <div className="animal-face-card">
          <div className="animal-face-table-wrap">
            <table className="animal-face-table animal-face-table--compact">
              <thead>
                <tr>
                  <th>S</th>
                  <th>Animal</th>
                  <th>Farm</th>
                  <th>St</th>
                  <th>Ev</th>
                  <th>Ready</th>
                  <th>Last</th>
                  <th>Edit</th>
                </tr>
              </thead>
              <tbody>
                {loading ? (
                  <tr><td colSpan="8">Loading...</td></tr>
                ) : candidates.length === 0 ? (
                  <tr><td colSpan="8">No animals.</td></tr>
                ) : (
                  pagedCandidates.map((row) => (
                    (() => {
                      const thumb = row.photo_url && String(row.photo || '').toLowerCase() !== 'logo.png'
                        ? row.photo_url
                        : '';
                      return (
                    <tr
                      key={row.animal_id}
                      className={`animal-face-row ${selected[row.animal_id] ? 'is-selected' : ''} ${Number(activeAnimalId) === Number(row.animal_id) ? 'is-active' : ''}`}
                      onClick={() => onRowClick(row)}
                    >
                      <td onClick={(event) => event.stopPropagation()}>
                        <input
                          type="checkbox"
                          checked={Boolean(selected[row.animal_id])}
                          onChange={() => onToggle(row.animal_id)}
                        />
                      </td>
                      <td>
                        <div className="animal-face-animal-cell">
                          {thumb ? (
                            <img src={thumb} alt={row.label} className="animal-face-candidate-thumb" />
                          ) : null}
                          <div>
                            <strong>{row.label}</strong>
                            <div className="animal-face-subtle">#{row.animal_id}</div>
                          </div>
                        </div>
                      </td>
                      <td>{row.farm_id || '—'}</td>
                      <td>{row.status || '—'}</td>
                      <td>{row.event_count}</td>
                      <td>
                        <span className={`animal-face-badge ${row.eligible_for_training ? 'is-good' : 'is-warn'}`}>
                          {row.eligible_for_training ? 'Yes' : 'No'}
                        </span>
                      </td>
                      <td>{fmtDate(row.last_event_at || row.created_at)}</td>
                      <td>
                        <button
                          type="button"
                          className="btn btn-secondary btn-xs"
                          onClick={(event) => {
                            event.stopPropagation();
                            openEditorModal(row.animal_id);
                          }}
                        >
                          Open
                        </button>
                      </td>
                    </tr>
                      );
                    })()
                  ))
                )}
              </tbody>
            </table>
          </div>
          <div className="animal-face-pagination">
            <span className="animal-face-subtle">{pageStart}-{pageEnd} / {candidates.length}</span>
            <button
              type="button"
              className="btn btn-secondary btn-xs"
              onClick={() => {
                const next = Math.max(1, page - 1);
                setPage(next);
                updateUrlState({ page: next });
              }}
              disabled={page <= 1 || loading}
            >
              Prev
            </button>
            <span className="animal-face-subtle">Page {page}/{totalPages}</span>
            <button
              type="button"
              className="btn btn-secondary btn-xs"
              onClick={() => {
                const next = Math.min(totalPages, page + 1);
                setPage(next);
                updateUrlState({ page: next });
              }}
              disabled={page >= totalPages || loading}
            >
              Next
            </button>
          </div>
        </div>
      </div>

      {isEditorModalOpen && (
        <div className="animal-face-lightbox" onClick={closeEditorModal}>
          <div className="animal-face-lightbox-content animal-face-training-modal" onClick={(e) => e.stopPropagation()}>
            {!activeAnimalId ? (
              <p className="animal-face-subtle">Pick an animal to edit basic info and remote gallery.</p>
            ) : editorLoading ? (
              <p className="animal-face-subtle">Loading animal editor...</p>
            ) : (
              <>
                <div className="animal-face-lightbox-header animal-face-training-modal-header">
                  <div className="animal-face-editor-header animal-face-training-modal-title" style={{ marginBottom: 0 }}>
                    <strong>{editorData?.animal?.label || `Animal #${activeAnimalId}`}</strong>
                    <span className="animal-face-subtle">ID {activeAnimalId} • Remote Editor</span>
                  </div>
                  <button type="button" className="btn btn-secondary btn-xs" onClick={closeEditorModal}>Close</button>
                </div>

                <div className="animal-face-training-modal-body">
                  <section className="animal-face-training-modal-pane animal-face-training-modal-pane--form">
                    <div className="animal-face-form-grid animal-face-editor-grid animal-face-editor-grid--compact">
                      <label>Farm ID
                        <input
                          value={animalForm.farm_id}
                          disabled
                          readOnly
                          placeholder="Farm ID"
                        />
                      </label>
                      <label>
                        Status
                        <div className="animal-face-radio-group">
                          {statusOptions.map((option) => (
                            <label key={option} className="animal-face-radio-option">
                              <input
                                type="radio"
                                name="animal-status"
                                value={option}
                                checked={String(animalForm.status || '').toLowerCase() === String(option).toLowerCase()}
                                onChange={() => setAnimalForm((prev) => ({ ...prev, status: option }))}
                              />
                              <span>{option}</span>
                            </label>
                          ))}
                        </div>
                      </label>
                      <label>EID
                        <input
                          value={animalForm.e_id}
                          onChange={(e) => setAnimalForm((prev) => ({ ...prev, e_id: e.target.value }))}
                          placeholder="Electronic ID"
                        />
                      </label>
                      <label>VID
                        <input
                          value={animalForm.v_id}
                          onChange={(e) => setAnimalForm((prev) => ({ ...prev, v_id: e.target.value }))}
                          placeholder="Visual ID"
                        />
                      </label>
                      <label>
                        Sex
                        <div className="animal-face-radio-group">
                          {sexOptions.map((option) => (
                            <label key={option} className="animal-face-radio-option">
                              <input
                                type="radio"
                                name="animal-sex"
                                value={option}
                                checked={String(animalForm.sex || '').toLowerCase() === String(option).toLowerCase()}
                                onChange={() => setAnimalForm((prev) => ({ ...prev, sex: option }))}
                              />
                              <span>{option}</span>
                            </label>
                          ))}
                        </div>
                      </label>
                      <label>DOB
                        <input
                          type="date"
                          value={animalForm.dob}
                          onChange={(e) => setAnimalForm((prev) => ({ ...prev, dob: e.target.value }))}
                        />
                      </label>
                      <label>Type
                        <select
                          value={customMode.type ? '__custom__' : (animalForm.type || '')}
                          onChange={(e) => {
                            const v = e.target.value;
                            if (v === '__custom__') {
                              setCustomMode((prev) => ({ ...prev, type: true }));
                              setAnimalForm((prev) => ({ ...prev, type: '' }));
                              return;
                            }
                            setCustomMode((prev) => ({ ...prev, type: false }));
                            setAnimalForm((prev) => ({ ...prev, type: v }));
                          }}
                        >
                          <option value="">Select type</option>
                          {typeOptions.map((option) => <option key={option} value={option}>{option}</option>)}
                          <option value="__custom__">Custom...</option>
                        </select>
                        {customMode.type ? (
                          <input
                            value={animalForm.type}
                            onChange={(e) => setAnimalForm((prev) => ({ ...prev, type: e.target.value }))}
                            placeholder="Custom type"
                          />
                        ) : null}
                      </label>
                      <label>Breed
                        <select
                          value={customMode.breed ? '__custom__' : (animalForm.breed || '')}
                          onChange={(e) => {
                            const v = e.target.value;
                            if (v === '__custom__') {
                              setCustomMode((prev) => ({ ...prev, breed: true }));
                              setAnimalForm((prev) => ({ ...prev, breed: '' }));
                              return;
                            }
                            setCustomMode((prev) => ({ ...prev, breed: false }));
                            setAnimalForm((prev) => ({ ...prev, breed: v }));
                          }}
                        >
                          <option value="">Select breed</option>
                          {breedOptions.map((option) => <option key={option} value={option}>{option}</option>)}
                          <option value="__custom__">Custom...</option>
                        </select>
                        {customMode.breed ? (
                          <input
                            value={animalForm.breed}
                            onChange={(e) => setAnimalForm((prev) => ({ ...prev, breed: e.target.value }))}
                            placeholder="Custom breed"
                          />
                        ) : null}
                      </label>
                      <label>Color
                        <select
                          value={customMode.color ? '__custom__' : (animalForm.color || '')}
                          onChange={(e) => {
                            const v = e.target.value;
                            if (v === '__custom__') {
                              setCustomMode((prev) => ({ ...prev, color: true }));
                              setAnimalForm((prev) => ({ ...prev, color: '' }));
                              return;
                            }
                            setCustomMode((prev) => ({ ...prev, color: false }));
                            setAnimalForm((prev) => ({ ...prev, color: v }));
                          }}
                        >
                          <option value="">Select color</option>
                          {colorOptions.map((option) => <option key={option} value={option}>{option}</option>)}
                          <option value="__custom__">Custom...</option>
                        </select>
                        {customMode.color ? (
                          <input
                            value={animalForm.color}
                            onChange={(e) => setAnimalForm((prev) => ({ ...prev, color: e.target.value }))}
                            placeholder="Custom color"
                          />
                        ) : null}
                      </label>
                    </div>

                    <div className="animal-face-actions-row animal-face-actions-row--compact">
                      <button
                        type="button"
                        className="btn btn-primary btn-xs"
                        disabled={editorSaving}
                        onClick={saveBasicInfo}
                      >
                        {editorSaving ? 'Saving...' : 'Save Basic Info'}
                      </button>
                      <button
                        type="button"
                        className="btn btn-secondary btn-xs"
                        disabled={editorLoading || editorSaving}
                        onClick={() => loadEditor(activeAnimalId)}
                      >
                        Refresh
                      </button>
                    </div>

                    <div className="animal-face-remote-upload-box animal-face-remote-upload-box--compact">
                      <div className="animal-face-card-title">Upload / Replace</div>
                      <div
                        className={`animal-face-dropzone ${uploadDragActive ? 'is-active' : ''} ${galleryBusy ? 'is-disabled' : ''}`}
                        onDragEnter={(e) => {
                          e.preventDefault();
                          e.stopPropagation();
                          if (!galleryBusy) setUploadDragActive(true);
                        }}
                        onDragOver={(e) => {
                          e.preventDefault();
                          e.stopPropagation();
                          if (!galleryBusy) setUploadDragActive(true);
                        }}
                        onDragLeave={(e) => {
                          e.preventDefault();
                          e.stopPropagation();
                          setUploadDragActive(false);
                        }}
                        onDrop={onDropUploadFiles}
                      >
                        <strong>Drag & drop training images here</strong>
                        <span className="animal-face-subtle">or click Browse below. Allowed: JPG, JPEG, PNG, WEBP, BMP up to {uploadMaxFileMb} MB each.</span>
                        <input
                          type="file"
                          multiple
                          accept=".jpg,.jpeg,.png,.webp,.bmp,image/jpeg,image/png,image/webp,image/bmp"
                          onChange={(e) => onPickUploadFiles(e.target.files || [])}
                          disabled={galleryBusy}
                        />
                      </div>
                      {uploadFiles.length > 0 ? (
                        <div className="animal-face-upload-summary">
                          <span>{uploadFiles.length} file(s) ready</span>
                          <button
                            type="button"
                            className="btn btn-secondary btn-xs"
                            onClick={() => setUploadFiles([])}
                            disabled={galleryBusy}
                          >
                            Clear
                          </button>
                        </div>
                      ) : null}
                      <label className="animal-face-select-toggle">
                        <input
                          type="checkbox"
                          checked={uploadSetMain}
                          onChange={(e) => setUploadSetMain(e.target.checked)}
                        />
                        Set first upload as main
                      </label>
                      <input
                        className="animal-face-training-input"
                        value={uploadNote}
                        onChange={(e) => setUploadNote(e.target.value)}
                        placeholder="Note (optional)"
                      />
                      <div className="animal-face-actions-row animal-face-actions-row--compact">
                        <button
                          type="button"
                          className="btn btn-secondary btn-xs"
                          disabled={galleryBusy || uploadFiles.length === 0}
                          onClick={uploadRemoteGallery}
                        >
                          {galleryBusy ? `Uploading ${uploadProgress}%` : `Upload (${uploadFiles.length})`}
                        </button>
                        <button
                          type="button"
                          className="btn btn-secondary btn-xs"
                          disabled={galleryBusy}
                          onClick={() => loadEditor(activeAnimalId)}
                        >
                          Refresh Gallery
                        </button>
                      </div>
                      {galleryBusy || uploadProgress > 0 ? (
                        <div className="animal-face-upload-progress" role="progressbar" aria-valuenow={uploadProgress} aria-valuemin={0} aria-valuemax={100}>
                          <div className="animal-face-upload-progress__fill" style={{ width: `${uploadProgress}%` }} />
                          <span>{uploadProgress}%</span>
                        </div>
                      ) : null}
                    </div>
                  </section>

                  <section className="animal-face-training-modal-pane animal-face-training-modal-pane--gallery">
                    <div className="animal-face-card-title">Gallery Images ({remoteImages.length})</div>
                    <div className="animal-face-remote-gallery-grid animal-face-remote-gallery-grid--modal">
                      {remoteImages.length === 0 ? (
                        <p className="animal-face-subtle">No remote gallery images found for this animal.</p>
                      ) : (
                        remoteImages.map((image) => {
                          const isMain = Boolean(image?.is_main) || (basenameFromPath(image?.src) === activeMainBase && activeMainBase);
                          const previewUrl = image?.url || image?.src || '';
                          return (
                            <div key={image.id || image.src} className={`animal-face-remote-card animal-face-remote-card--compact ${isMain ? 'is-main' : ''}`}>
                              <img
                                src={previewUrl}
                                alt={image?.filename || `Image ${image?.id || ''}`}
                                className="animal-face-remote-thumb animal-face-remote-thumb--compact"
                              />
                              <div className="animal-face-remote-meta">
                                <span className="animal-face-subtle">#{image?.id || '—'}</span>
                                {isMain ? <span className="animal-face-badge is-good">Main</span> : null}
                                {image?.exists === false ? <span className="animal-face-badge is-bad">Missing</span> : null}
                              </div>
                              <div className="animal-face-subtle animal-face-ellipsis" title={image?.filename || basenameFromPath(image?.src) || ''}>
                                {image?.filename || basenameFromPath(image?.src) || '—'}
                              </div>
                              <div className="animal-face-actions-row animal-face-actions-row--compact">
                                <button
                                  type="button"
                                  className="btn btn-secondary btn-xs"
                                  disabled={galleryBusy || isMain}
                                  onClick={() => setMainRemoteImage(image?.id)}
                                >
                                  Main
                                </button>
                                <button
                                  type="button"
                                  className="btn btn-danger btn-xs"
                                  disabled={galleryBusy}
                                  onClick={() => deleteRemoteImage(image?.id)}
                                >
                                  Remove
                                </button>
                              </div>
                            </div>
                          );
                        })
                      )}
                    </div>
                  </section>
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
