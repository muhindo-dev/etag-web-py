import React, { useRef, useState } from 'react';
import { animalFaceAPI } from '../services/api';
import '../styles/AnimalFace.css';

function QualityGateRow({ item }) {
  const pct = Math.round((item.score || 0) * 100);
  const col = item.passed ? '#16a34a' : '#dc2626';
  return (
    <div className="af-quality-row">
      <span className={`af-quality-dot`} style={{ background: col }} />
      <span className="af-quality-filename" title={item.path}>{(item.path || '').split('/').pop()}</span>
      <span style={{ color: col, fontWeight: 600, minWidth: 36 }}>{pct}%</span>
      <span className="af-hint" style={{ fontSize: 11 }}>
        {item.passed ? 'Passed' : (item.issues || []).join(', ')}
      </span>
    </div>
  );
}

export default function AnimalFaceEnrollPage() {
  const fileInputRef = useRef(null);
  const [animalId, setAnimalId] = useState('');
  const [files, setFiles] = useState([]);
  const [previews, setPreviews] = useState([]);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState(null);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');

  const setFileList = (fileArr) => {
    const valid = fileArr.filter((f) => f.type.startsWith('image/'));
    setFiles(valid);
    setPreviews(valid.map((f) => URL.createObjectURL(f)));
    setResult(null); setError(''); setSuccess('');
  };

  const onDrop = (e) => {
    e.preventDefault();
    setFileList(Array.from(e.dataTransfer.files || []));
  };

  const reset = () => {
    setFiles([]); setPreviews([]); setAnimalId('');
    setResult(null); setError(''); setSuccess('');
  };

  const onEnroll = async () => {
    if (!animalId) { setError('Enter an Animal ID.'); return; }
    if (!files.length) { setError('Upload at least one face image.'); return; }
    setLoading(true); setError(''); setSuccess(''); setResult(null);
    try {
      const fd = new FormData();
      fd.append('animal_id', animalId);
      files.forEach((f) => fd.append('images', f));
      const res = await animalFaceAPI.enroll(fd);
      const data = res.data?.data || {};
      setResult(data);
      const enrolled = data.images_enrolled ?? data.n_enrolled ?? files.length;
      const failed = data.quality_report?.failed ?? 0;
      setSuccess(
        `Enrolled ${enrolled} image(s) for animal #${animalId}` +
        (failed > 0 ? ` · ${failed} image(s) failed the quality gate.` : '.')
      );
      setFiles([]); setPreviews([]);
    } catch (err) {
      setError(err?.response?.data?.message || err?.response?.data?.error || 'Enrollment failed. Ensure the model is trained first.');
    } finally {
      setLoading(false);
    }
  };

  const qReport = result?.quality_report;

  return (
    <div className="animal-face-page">
      <div className="af-page-header">
        <div>
          <h2 className="af-page-title">Enroll Animal</h2>
          <p className="af-page-subtitle">Add face images for an existing animal — no full retraining needed</p>
        </div>
      </div>

      {error && <div className="af-alert af-alert--error">{error}</div>}
      {success && <div className="af-alert af-alert--success">{success}</div>}

      <div className="af-enroll-layout">
        <div className="af-card" style={{ flex: 1 }}>
          <div className="af-card-title">Animal &amp; Images</div>

          <label className="af-field-label">
            Animal ID <em style={{ color: '#888', fontWeight: 400 }}>(numeric ID from database)</em>
            <input
              type="number"
              value={animalId}
              onChange={(e) => setAnimalId(e.target.value)}
              placeholder="e.g. 15783"
              className="af-input"
            />
          </label>

          <div
            className={`af-drop-zone af-drop-zone--multi ${previews.length ? 'af-drop-zone--filled' : ''}`}
            onDrop={onDrop}
            onDragOver={(e) => e.preventDefault()}
            onClick={() => fileInputRef.current?.click()}
            style={{ marginTop: 14 }}
          >
            {previews.length === 0 ? (
              <div className="af-drop-placeholder">
                <div className="af-drop-icon-wrap">
                  <svg width="36" height="36" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5">
                    <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
                    <polyline points="17 8 12 3 7 8" />
                    <line x1="12" y1="3" x2="12" y2="15" />
                  </svg>
                </div>
                <p className="af-drop-title">Drop images here</p>
                <p className="af-drop-hint">Select multiple files · JPG PNG WEBP</p>
              </div>
            ) : (
              <div className="af-enroll-thumbs">
                {previews.map((src, i) => (
                  <img key={i} src={src} alt={`preview ${i + 1}`} className="af-enroll-thumb" />
                ))}
              </div>
            )}
            <input
              ref={fileInputRef}
              type="file"
              accept="image/*"
              multiple
              onChange={(e) => setFileList(Array.from(e.target.files || []))}
              style={{ display: 'none' }}
            />
          </div>

          {files.length > 0 && (
            <p className="af-hint" style={{ marginTop: 6 }}>
              {files.length} image{files.length !== 1 ? 's' : ''} selected
            </p>
          )}

          <div className="af-upload-btn-row" style={{ marginTop: 16 }}>
            <button className="btn btn-primary" onClick={onEnroll} disabled={loading}>
              {loading ? <><span className="af-btn-spinner" /> Enrolling…</> : 'Enroll Animal'}
            </button>
            {(files.length > 0 || animalId || result) && (
              <button className="btn btn-secondary" onClick={reset}>Reset</button>
            )}
          </div>
        </div>

        {/* Results */}
        {result && (
          <div className="af-card" style={{ flex: 1 }}>
            <div className="af-card-title">Enrollment Result</div>
            <div className="af-kpi-row af-kpi-row--wrap">
              <div className="af-kpi">
                <span>Animal ID</span>
                <strong>#{result.animal_id}</strong>
              </div>
              <div className="af-kpi">
                <span>Enrolled</span>
                <strong style={{ color: '#16a34a' }}>{result.images_enrolled ?? result.n_enrolled ?? '—'}</strong>
              </div>
              {qReport && (
                <>
                  <div className="af-kpi">
                    <span>Passed gate</span>
                    <strong>{qReport.passed ?? '—'}</strong>
                  </div>
                  <div className="af-kpi">
                    <span>Failed gate</span>
                    <strong style={{ color: qReport.failed > 0 ? '#dc2626' : '#6b7280' }}>
                      {qReport.failed ?? 0}
                    </strong>
                  </div>
                </>
              )}
              <div className="af-kpi">
                <span>Enrolled At</span>
                <strong style={{ fontSize: 12 }}>
                  {result.enrolled_at ? new Date(result.enrolled_at).toLocaleString() : '—'}
                </strong>
              </div>
            </div>

            {qReport?.failed_details?.length > 0 && (
              <>
                <div className="af-card-title" style={{ marginTop: 16 }}>Quality Gate Details</div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {(qReport.failed_details || []).map((item, i) => (
                    <QualityGateRow key={i} item={item} />
                  ))}
                </div>
                <p className="af-hint" style={{ marginTop: 8 }}>
                  Failed images were too blurry or had poor brightness. Use clearer, well-lit photos.
                </p>
              </>
            )}

            <p className="af-hint" style={{ marginTop: 12 }}>
              The animal's embeddings are now updated. Run a detection to verify recognition.
            </p>
          </div>
        )}
      </div>
    </div>
  );
}
