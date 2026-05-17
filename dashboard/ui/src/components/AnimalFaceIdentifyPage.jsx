import React, { useCallback, useEffect, useRef, useState } from 'react';
import { animalFaceAPI } from '../services/api';
import '../styles/AnimalFace.css';

/* ─── helpers ──────────────────────────────────────────────────────────────── */
function fmtPct(v) { return `${Number(v || 0).toFixed(1)}%`; }

function confidenceColor(pct) {
  if (pct >= 65) return '#16a34a';
  if (pct >= 40) return '#d97706';
  return '#dc2626';
}

function confidenceLabel(pct) {
  if (pct >= 65) return 'High';
  if (pct >= 40) return 'Medium';
  return 'Low';
}

function ConfidenceBar({ pct }) {
  const n = Math.min(100, Math.max(0, Number(pct) || 0));
  const col = confidenceColor(n);
  return (
    <div className="af-conf-bar-wrap">
      <div className="af-conf-bar" style={{ width: `${n}%`, background: col }} />
      <span style={{ color: col, fontWeight: 600 }}>{fmtPct(n)}</span>
    </div>
  );
}

function QualityDot({ score }) {
  const pct = Math.round((score || 0) * 100);
  const col = pct >= 70 ? '#16a34a' : pct >= 45 ? '#d97706' : '#dc2626';
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
      <span style={{ width: 10, height: 10, borderRadius: '50%', background: col, display: 'inline-block' }} />
      <span style={{ color: col, fontWeight: 600 }}>{pct}%</span>
    </span>
  );
}

function AnimalChip({ animalId, animalMap }) {
  const info = animalMap[String(animalId)];
  return (
    <span className="af-animal-chip">
      {info?.photo_url && (
        <img src={info.photo_url} alt="" className="af-chip-avatar" onError={(e) => { e.target.style.display = 'none'; }} />
      )}
      <span>{info?.label || `Animal #${animalId}`}</span>
      <span className="af-chip-id">#{animalId}</span>
    </span>
  );
}

/* ─── Main component ────────────────────────────────────────────────────────── */
export default function AnimalFaceIdentifyPage() {
  const fileInputRef = useRef(null);
  const cameraInputRef = useRef(null);
  const [imagePreview, setImagePreview] = useState(null);
  const [imageFile, setImageFile] = useState(null);
  const [result, setResult] = useState(null);
  const [animalMap, setAnimalMap] = useState({});
  const [selectedRank, setSelectedRank] = useState(null);
  const [feedbackSent, setFeedbackSent] = useState(false);
  const [loading, setLoading] = useState(false);
  const [feedbackLoading, setFeedbackLoading] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');
  const [detailsAnimal, setDetailsAnimal] = useState(null);
  const [detailsData, setDetailsData] = useState(null);
  const [detailsLoading, setDetailsLoading] = useState(false);

  const reset = useCallback(() => {
    setImagePreview(null); setImageFile(null); setResult(null);
    setAnimalMap({}); setSelectedRank(null); setFeedbackSent(false);
    setError(''); setSuccess('');
  }, []);

  const onFile = useCallback((file) => {
    if (!file) return;
    setImageFile(file);
    setResult(null); setAnimalMap({}); setSelectedRank(null);
    setFeedbackSent(false); setError(''); setSuccess('');
    const reader = new FileReader();
    reader.onload = (e) => setImagePreview(e.target.result);
    reader.readAsDataURL(file);
  }, []);

  const onDrop = (e) => {
    e.preventDefault();
    const f = e.dataTransfer.files?.[0];
    if (f?.type.startsWith('image/')) onFile(f);
  };

  const onDetect = async () => {
    if (!imageFile) { setError('Please upload an image first.'); return; }
    setLoading(true); setError(''); setSuccess(''); setResult(null); setAnimalMap({});
    setSelectedRank(null); setFeedbackSent(false);
    try {
      const fd = new FormData();
      fd.append('image', imageFile);
      const res = await animalFaceAPI.detect(fd);
      const data = res.data?.data || null;
      setResult(data);
      if (data?.top5?.length) {
        const ids = data.top5.map((r) => r.animal_id).filter(Boolean);
        if (ids.length) {
          try {
            const lr = await animalFaceAPI.lookupAnimals(ids);
            setAnimalMap(lr.data?.data || {});
          } catch (_) {}
        }
      }
    } catch (err) {
      setError(err?.response?.data?.message || err?.response?.data?.error || 'Detection failed. Make sure the model is trained.');
    } finally {
      setLoading(false);
    }
  };

  const openDetails = async (animalId) => {
    if (!animalId) return;
    setDetailsAnimal(animalId);
    setDetailsData(null);
    setDetailsLoading(true);
    try {
      const res = await animalFaceAPI.trainingAnimalEditor(animalId, { gallery_limit: 12 });
      setDetailsData(res.data?.data || null);
    } catch (_) { setDetailsData(null); }
    finally { setDetailsLoading(false); }
  };

  useEffect(() => {
    if (!detailsAnimal) return;
    const esc = (e) => { if (e.key === 'Escape') setDetailsAnimal(null); };
    document.body.style.overflow = 'hidden';
    window.addEventListener('keydown', esc);
    return () => { document.body.style.overflow = ''; window.removeEventListener('keydown', esc); };
  }, [detailsAnimal]);

  const sendFeedback = async (status) => {
    if (!result?.prediction_id) { setError('Run detection first.'); return; }
    if ((status === 'correct' || status === 'wrong') && selectedRank == null) {
      setError('Select one candidate from the results list before submitting feedback.');
      return;
    }
    const selected = (result.top5 || []).find((r) => Number(r.rank) === Number(selectedRank));
    setFeedbackLoading(true); setError(''); setSuccess('');
    try {
      await animalFaceAPI.feedback({
        prediction_id: result.prediction_id,
        status,
        require_selection: status === 'correct' || status === 'wrong',
        selected_rank: selected?.rank,
        selected_animal_id: selected?.animal_id,
        selected_matched_image: selected?.matched_image,
        predicted_animal_id: selected?.animal_id,
        correct_animal_id: status === 'wrong' ? Number(selected?.animal_id) : undefined,
        review_required: status !== 'correct',
      });
      setFeedbackSent(true);
      setSuccess('Feedback submitted — thank you! This helps improve model accuracy.');
    } catch (err) {
      setError(err?.response?.data?.error || 'Failed to submit feedback.');
    } finally {
      setFeedbackLoading(false);
    }
  };

  const topResult = result?.top5?.[0];
  const qualityScore = result?.quality_score ?? null;

  return (
    <div className="animal-face-page af-identify-page">
      {/* ── Header ── */}
      <div className="af-page-header">
        <div>
          <h2 className="af-page-title">Identify Animal</h2>
          <p className="af-page-subtitle">Upload a photo to match it against the trained gallery</p>
        </div>
      </div>

      {error && <div className="af-alert af-alert--error">{error}</div>}
      {success && <div className="af-alert af-alert--success">{success}</div>}

      <div className="af-identify-layout">
        {/* ── Left: Upload ── */}
        <div className="af-upload-col">
          <div
            className={`af-drop-zone ${imagePreview ? 'af-drop-zone--filled' : ''}`}
            onDrop={onDrop}
            onDragOver={(e) => e.preventDefault()}
            onClick={() => !imagePreview && fileInputRef.current?.click()}
          >
            {imagePreview ? (
              <img src={imagePreview} alt="preview" className="af-preview-img" />
            ) : (
              <div className="af-drop-placeholder">
                <div className="af-drop-icon-wrap">
                  <svg width="40" height="40" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5">
                    <rect x="3" y="3" width="18" height="18" rx="2" />
                    <circle cx="8.5" cy="8.5" r="1.5" />
                    <polyline points="21,15 16,10 5,21" />
                  </svg>
                </div>
                <p className="af-drop-title">Drop an image here</p>
                <p className="af-drop-hint">or click to browse · JPG PNG WEBP</p>
              </div>
            )}
            <input ref={fileInputRef} type="file" accept="image/*" onChange={(e) => onFile(e.target.files?.[0])} style={{ display: 'none' }} />
            <input ref={cameraInputRef} type="file" accept="image/*" capture="environment" onChange={(e) => onFile(e.target.files?.[0])} style={{ display: 'none' }} />
          </div>

          <div className="af-upload-btn-row">
            {!imagePreview ? (
              <>
                <button className="btn btn-primary" onClick={() => fileInputRef.current?.click()}>
                  Browse File
                </button>
                <button className="btn btn-secondary" onClick={() => cameraInputRef.current?.click()}>
                  Use Camera
                </button>
              </>
            ) : (
              <>
                <button className="btn btn-primary" onClick={onDetect} disabled={loading || feedbackLoading}>
                  {loading ? <><span className="af-btn-spinner" /> Detecting…</> : 'Run Detection'}
                </button>
                <button className="btn btn-secondary" onClick={() => fileInputRef.current?.click()}>
                  Change
                </button>
                <button className="btn btn-ghost" onClick={reset}>Clear</button>
              </>
            )}
          </div>

          {/* Quick meta bar when result is ready */}
          {result && !loading && (
            <div className="af-meta-chips">
              <div className="af-meta-chip">
                <span>Model</span>
                <strong className="af-mono">{result.model_version || '—'}</strong>
              </div>
              {qualityScore != null && (
                <div className="af-meta-chip">
                  <span>Image Quality</span>
                  <QualityDot score={qualityScore} />
                </div>
              )}
              <div className="af-meta-chip">
                <span>Confidence</span>
                <strong style={{ color: confidenceColor(topResult?.percentage || 0) }}>
                  {result.confidence_level || confidenceLabel(topResult?.percentage || 0)}
                </strong>
              </div>
              {result.prediction_id && (
                <div className="af-meta-chip">
                  <span>Prediction ID</span>
                  <strong className="af-mono" style={{ fontSize: 11 }}>{result.prediction_id}</strong>
                </div>
              )}
            </div>
          )}
        </div>

        {/* ── Right: Results ── */}
        <div className="af-result-col">
          {!result && !loading && (
            <div className="af-empty-state">
              <svg width="56" height="56" viewBox="0 0 24 24" fill="none" stroke="#c8a97a" strokeWidth="1.2">
                <circle cx="11" cy="11" r="8" />
                <line x1="21" y1="21" x2="16.65" y2="16.65" />
              </svg>
              <p>Upload an animal photo to identify it</p>
            </div>
          )}

          {loading && (
            <div className="af-loading-state">
              <div className="af-spinner-lg" />
              <p>Running identification…</p>
              <p className="af-hint">Extracting features and searching gallery</p>
            </div>
          )}

          {result && !loading && (
            <>
              {/* Result banner */}
              <div className={`af-result-banner ${result.is_unknown ? 'af-banner--unknown' : 'af-banner--match'}`}>
                {result.is_unknown ? (
                  <div className="af-banner-content">
                    <span className="af-banner-icon">⚠</span>
                    <div>
                      <strong>Unknown Animal</strong>
                      <p>No candidate reached the confidence threshold</p>
                    </div>
                  </div>
                ) : (
                  <div className="af-banner-content">
                    <span className="af-banner-icon">✓</span>
                    <div>
                      <strong>Best Match: <AnimalChip animalId={topResult?.animal_id} animalMap={animalMap} /></strong>
                      <p>Confidence: <strong style={{ color: '#fff' }}>{fmtPct(topResult?.percentage)}</strong></p>
                    </div>
                  </div>
                )}
              </div>

              {/* Top-match image */}
              {topResult?.matched_image && (
                <div className="af-matched-card" onClick={() => openDetails(topResult.animal_id)}>
                  <div className="af-matched-card-label">Best-Match Gallery Photo</div>
                  <img
                    src={animalFaceAPI.trainingFileUrl(topResult.matched_image)}
                    alt="matched"
                    className="af-matched-img-large"
                    onError={(e) => { e.target.style.display = 'none'; }}
                  />
                  <p className="af-matched-card-hint">Tap to view full animal profile →</p>
                </div>
              )}

              {/* Candidates table */}
              <div className="af-card">
                <div className="af-card-title">All Candidates</div>
                <div className="af-table-wrap">
                  <table className="af-table">
                    <thead>
                      <tr>
                        <th style={{ width: 32 }}>#</th>
                        <th>Animal</th>
                        <th style={{ width: 120 }}>Score</th>
                        <th style={{ minWidth: 160 }}>Confidence</th>
                        <th style={{ width: 48 }}>Pick</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(result.top5 || []).map((item, idx) => (
                        <tr
                          key={`${item.animal_id}-${idx}`}
                          className={[
                            idx === 0 ? 'af-row--top' : '',
                            Number(selectedRank) === Number(item.rank) ? 'af-row--selected' : '',
                          ].join(' ')}
                          onClick={() => setSelectedRank(item.rank)}
                          style={{ cursor: 'pointer' }}
                        >
                          <td>
                            <span className={`af-rank-badge ${idx === 0 ? 'af-rank-badge--1' : ''}`}>{idx + 1}</span>
                          </td>
                          <td>
                            <AnimalChip animalId={item.animal_id} animalMap={animalMap} />
                          </td>
                          <td className="af-mono" style={{ fontSize: 12 }}>
                            {Number(item.score).toFixed(4)}
                          </td>
                          <td>
                            <ConfidenceBar pct={item.percentage} />
                          </td>
                          <td>
                            <input
                              type="radio"
                              name="feedback-pick"
                              checked={Number(selectedRank) === Number(item.rank)}
                              onChange={() => setSelectedRank(item.rank)}
                              onClick={(e) => e.stopPropagation()}
                            />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              {/* Feedback */}
              {!feedbackSent ? (
                <div className="af-card af-feedback-card">
                  <div className="af-card-title">Was this identification correct?</div>
                  <p className="af-hint" style={{ marginBottom: 12 }}>
                    Select the correct candidate above, then tap a feedback button.
                  </p>
                  <div className="af-feedback-row">
                    <button
                      className="btn btn-success"
                      onClick={() => sendFeedback('correct')}
                      disabled={feedbackLoading}
                    >
                      ✓ Correct
                    </button>
                    <button
                      className="btn btn-danger"
                      onClick={() => sendFeedback('wrong')}
                      disabled={feedbackLoading}
                    >
                      ✗ Wrong
                    </button>
                    <button
                      className="btn btn-secondary"
                      onClick={() => sendFeedback('unknown')}
                      disabled={feedbackLoading}
                    >
                      ? Not Sure
                    </button>
                  </div>
                  {selectedRank != null && (
                    <p className="af-hint" style={{ marginTop: 8 }}>
                      Selected candidate: Rank #{selectedRank}
                    </p>
                  )}
                </div>
              ) : (
                <div className="af-card af-feedback-done">
                  <span>✓</span>
                  <strong>Feedback submitted — thank you!</strong>
                </div>
              )}
            </>
          )}
        </div>
      </div>

      {/* ── Animal Details Modal ── */}
      {detailsAnimal && (
        <div className="af-modal-backdrop" onClick={() => setDetailsAnimal(null)}>
          <div className="af-modal" onClick={(e) => e.stopPropagation()}>
            <div className="af-modal-header">
              <div>
                <span className="af-modal-eyebrow">Animal Profile</span>
                <h3 className="af-modal-title">
                  {detailsData?.animal?.label || `Animal #${detailsAnimal}`}
                </h3>
              </div>
              <button className="af-modal-close" onClick={() => setDetailsAnimal(null)}>✕</button>
            </div>
            <div className="af-modal-body">
              {detailsLoading && <div className="af-loading-state"><div className="af-spinner-lg" /><p>Loading…</p></div>}
              {!detailsLoading && detailsData?.animal && (
                <>
                  <div className="af-detail-grid">
                    {[
                      ['Animal ID', `#${detailsData.animal.animal_id}`],
                      ['Electronic ID', detailsData.animal.e_id],
                      ['Visual ID', detailsData.animal.v_id],
                      ['Farm', detailsData.animal.farm_id],
                      ['Status', detailsData.animal.status],
                      ['Sex', detailsData.animal.sex],
                      ['Type', detailsData.animal.type],
                      ['Breed', detailsData.animal.breed],
                      ['Color', detailsData.animal.color],
                      ['Date of Birth', detailsData.animal.dob ? new Date(detailsData.animal.dob).toLocaleDateString() : null],
                    ].map(([label, val]) => val ? (
                      <div key={label} className="af-detail-row">
                        <span className="af-detail-label">{label}</span>
                        <span className="af-detail-value">{val}</span>
                      </div>
                    ) : null)}
                  </div>
                  {detailsData.gallery?.length > 0 && (
                    <>
                      <div className="af-card-title" style={{ marginTop: 20 }}>
                        Training Gallery ({detailsData.gallery.length} images)
                      </div>
                      <div className="af-gallery-grid">
                        {detailsData.gallery.map((img, i) => (
                          <img
                            key={i}
                            src={animalFaceAPI.trainingFileUrl(img.file_path)}
                            alt={`gallery ${i + 1}`}
                            className="af-gallery-thumb"
                            onError={(e) => { e.target.style.display = 'none'; }}
                          />
                        ))}
                      </div>
                    </>
                  )}
                </>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
