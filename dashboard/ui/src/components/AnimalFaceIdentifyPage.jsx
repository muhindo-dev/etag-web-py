import React, { useCallback, useEffect, useRef, useState } from 'react';
import { animalFaceAPI } from '../services/api';
import '../styles/AnimalFace.css';

function fmtPct(value) {
  const num = Number(value || 0);
  return `${num.toFixed(1)}%`;
}

function ConfidenceBar({ pct }) {
  const clamped = Math.min(100, Math.max(0, Number(pct) || 0));
  const color = clamped >= 60 ? '#22c55e' : clamped >= 35 ? '#f59e0b' : '#ef4444';
  return (
    <div className="af-conf-bar-wrap">
      <div className="af-conf-bar" style={{ width: `${clamped}%`, background: color }} />
      <span>{fmtPct(clamped)}</span>
    </div>
  );
}

function AnimalLabel({ animalId, animalMap }) {
  const info = animalMap[String(animalId)];
  if (!info) return <span>#{animalId}</span>;
  return (
    <span className="af-animal-label-inline">
      {info.photo_url && (
        <img src={info.photo_url} alt={info.label} className="af-result-thumb" />
      )}
      <span>
        <strong>{info.label}</strong>
        <span className="animal-face-subtle"> #{animalId}</span>
      </span>
    </span>
  );
}

export default function AnimalFaceIdentifyPage() {
  const fileInputRef = useRef(null);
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
  const [showDetailsModal, setShowDetailsModal] = useState(false);
  const [modalAnimalId, setModalAnimalId] = useState(null);
  const [modalDetails, setModalDetails] = useState(null);
  const [modalLoading, setModalLoading] = useState(false);

  const onFileChange = useCallback((file) => {
    if (!file) return;
    setImageFile(file);
    setResult(null);
    setAnimalMap({});
    setSelectedRank(null);
    setFeedbackSent(false);
    setError('');
    setSuccess('');
    const reader = new FileReader();
    reader.onload = (e) => setImagePreview(e.target.result);
    reader.readAsDataURL(file);
  }, []);

  const onInputChange = (e) => {
    const file = e.target.files?.[0];
    if (file) onFileChange(file);
  };

  const onDrop = (e) => {
    e.preventDefault();
    const file = e.dataTransfer.files?.[0];
    if (file && file.type.startsWith('image/')) onFileChange(file);
  };

  const onDetect = async () => {
    if (!imageFile) { setError('Upload an image first.'); return; }
    setLoading(true); setError(''); setSuccess(''); setResult(null); setAnimalMap({}); setSelectedRank(null); setFeedbackSent(false);
    try {
      const formData = new FormData();
      formData.append('image', imageFile);
      const res = await animalFaceAPI.detect(formData);
      const data = res.data?.data || null;
      setResult(data);
      if (data?.top5?.length) {
        const ids = data.top5.map((r) => r.animal_id).filter(Boolean);
        if (ids.length) {
          try {
            const lookupRes = await animalFaceAPI.lookupAnimals(ids);
            setAnimalMap(lookupRes.data?.data || {});
          } catch (_) {}
        }
      }
    } catch (err) {
      setError(err?.response?.data?.error || 'Detection failed. Ensure the model is trained.');
    } finally {
      setLoading(false);
    }
  };

  const openDetailsModal = async (animalId) => {
    if (!animalId) return;
    setModalAnimalId(animalId);
    setShowDetailsModal(true);
    setModalLoading(true);
    try {
      const res = await animalFaceAPI.trainingAnimalEditor(animalId, { gallery_limit: 12 });
      setModalDetails(res.data?.data || null);
    } catch (err) {
      console.error('Failed to load animal details:', err);
      setModalDetails(null);
    } finally {
      setModalLoading(false);
    }
  };

  const closeDetailsModal = () => {
    setShowDetailsModal(false);
    setModalAnimalId(null);
    setModalDetails(null);
  };

  useEffect(() => {
    if (!showDetailsModal) return undefined;

    const originalOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';

    const onEsc = (event) => {
      if (event.key === 'Escape') {
        closeDetailsModal();
      }
    };
    window.addEventListener('keydown', onEsc);

    return () => {
      document.body.style.overflow = originalOverflow;
      window.removeEventListener('keydown', onEsc);
    };
  }, [showDetailsModal]);

  const sendFeedback = async (status) => {
    if (!result?.prediction_id) { setError('Run detection first.'); return; }
    if ((status === 'correct' || status === 'wrong') && selectedRank == null) {
      setError('Select one matched image from the list before submitting feedback.');
      return;
    }
    const selected = (result.top5 || []).find((r) => Number(r.rank) === Number(selectedRank));
    if ((status === 'correct' || status === 'wrong') && !selected) {
      setError('Selected candidate is invalid. Please select from the current list.');
      return;
    }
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
      setSuccess(`Feedback submitted: "${status}". This helps the model improve.`);
    } catch (err) {
      setError(err?.response?.data?.error || 'Failed to submit feedback.');
    } finally {
      setFeedbackLoading(false);
    }
  };

  const topResult = result?.top5?.[0];
  const qualityPct = result?.quality_score != null ? Math.round(Number(result.quality_score) * 100) : null;

  return (
    <div className="animal-face-page af-identify-page">
      <div className="af-identify-header">
        <h2>Identify Animal</h2>
      </div>

      {error && <div className="animal-face-alert animal-face-alert--error">{error}</div>}
      {success && <div className="animal-face-alert animal-face-alert--success">{success}</div>}

      <div className="af-identify-layout">
        {/* Upload column */}
        <div className="af-upload-col">
          <div
            className={`af-drop-zone ${imagePreview ? 'has-image' : ''}`}
            onDrop={onDrop}
            onDragOver={(e) => e.preventDefault()}
            onClick={() => fileInputRef.current?.click()}
          >
            {imagePreview ? (
              <img src={imagePreview} alt="preview" className="af-preview-img" />
            ) : (
              <div className="af-drop-placeholder">
                <span className="af-drop-icon">+</span>
                <p>Drop image or click to browse</p>
                <p className="animal-face-subtle">JPG / PNG / WEBP</p>
              </div>
            )}
            <input ref={fileInputRef} type="file" accept="image/*" onChange={onInputChange} style={{ display: 'none' }} />
          </div>
          {imagePreview && (
            <div className="af-upload-actions">
              <button className="btn btn-primary btn-sm" onClick={onDetect} disabled={loading || feedbackLoading}>
                {loading ? 'Detecting…' : 'Run Detection'}
              </button>
              <button className="btn btn-secondary btn-sm" onClick={() => { setImagePreview(null); setImageFile(null); setResult(null); setAnimalMap({}); setFeedbackSent(false); setError(''); setSuccess(''); }}>
                Clear
              </button>
            </div>
          )}
        </div>

        {/* Results column */}
        <div className="af-result-col">
          {!result && !loading && (
            <div className="af-result-empty"><span>Waiting for image</span></div>
          )}
          {loading && (
            <div className="af-result-loading"><div className="af-spinner" /><span>Running detection…</span></div>
          )}
          {result && !loading && (
            <>
              <div className={`af-result-banner ${result.is_unknown ? 'is-unknown' : 'is-match'}`}>
                {result.is_unknown
                  ? <span>⚠ <strong>Unknown animal</strong> — no candidate reached 20% confidence</span>
                  : <span>✓ Best match: <strong><AnimalLabel animalId={topResult?.animal_id} animalMap={animalMap} /></strong> at <strong>{fmtPct(topResult?.percentage)}</strong></span>
                }
              </div>

              <div className="animal-face-kpi-row af-result-meta">
                <div className="animal-face-kpi"><span>Prediction ID</span><strong className="af-mono">{result.prediction_id}</strong></div>
                <div className="animal-face-kpi"><span>Model</span><strong className="af-mono">{result.model_version || '—'}</strong></div>
                {qualityPct != null && (
                  <div className="animal-face-kpi"><span>Image quality</span><strong style={{ color: qualityPct >= 60 ? '#22c55e' : '#f59e0b' }}>{qualityPct}%</strong></div>
                )}
                {result.detection?.faces_found != null && (
                  <div className="animal-face-kpi"><span>Faces found</span><strong>{result.detection.faces_found}</strong></div>
                )}
              </div>

              <div className="animal-face-card" style={{ marginTop: 0 }}>
                <div className="animal-face-card-title">Match Results</div>
                <div className="animal-face-table-wrap">
                  <table className="animal-face-table">
                    <thead><tr><th>#</th><th>Animal</th><th>Raw Score</th><th>Confidence</th><th>Select</th></tr></thead>
                    <tbody>
                      {(result.top5 || []).map((item, idx) => (
                        <tr
                          key={`${item.animal_id}-${idx}`}
                          className={`${idx === 0 ? 'af-top-row' : ''} ${Number(selectedRank) === Number(item.rank) ? 'af-selected-row' : ''}`}
                          onClick={() => setSelectedRank(item.rank)}
                        >
                          <td>{idx + 1}</td>
                          <td><AnimalLabel animalId={item.animal_id} animalMap={animalMap} /></td>
                          <td className="af-mono">{Number(item.score).toFixed(4)}</td>
                          <td style={{ minWidth: 140 }}><ConfidenceBar pct={item.percentage} /></td>
                          <td>
                            <input
                              type="radio"
                              name="selected-feedback-match"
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
                <p className="animal-face-subtle" style={{ marginTop: 8 }}>
                  Select exactly one candidate image before submitting <strong>Correct</strong> or <strong>Wrong</strong> feedback.
                </p>
              </div>

              {topResult?.matched_image && (
                <div className="animal-face-card af-matched-card">
                  <div className="animal-face-card-title">Best-Match Gallery Image</div>
                  <div
                    className="af-matched-img-wrap"
                    onClick={() => openDetailsModal(topResult.animal_id)}
                    onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') openDetailsModal(topResult.animal_id); }}
                    role="button"
                    tabIndex="0"
                  >
                    <img
                      src={animalFaceAPI.trainingFileUrl(topResult.matched_image)}
                      alt="matched gallery"
                      className="af-matched-img"
                      onError={(e) => { e.target.style.display = 'none'; }}
                    />
                  </div>
                  <p className="animal-face-subtle" style={{ marginTop: 8, cursor: 'pointer' }} onClick={() => openDetailsModal(topResult.animal_id)}>
                    Click image or <strong>view details →</strong>
                  </p>
                </div>
              )}

              {!feedbackSent ? (
                <div className="animal-face-card af-feedback-card">
                  <div className="animal-face-card-title">Feedback</div>
                  <div className="af-feedback-actions">
                    <button className="btn btn-success btn-sm" onClick={() => sendFeedback('correct')} disabled={feedbackLoading}>✓ Correct</button>
                    <button className="btn btn-warning btn-sm" onClick={() => sendFeedback('wrong')} disabled={feedbackLoading}>✗ Wrong</button>
                    <button className="btn btn-secondary btn-sm" onClick={() => sendFeedback('unknown')} disabled={feedbackLoading}>? Unknown</button>
                  </div>
                  {selectedRank != null && (
                    <div className="animal-face-subtle">
                      Selected candidate rank: #{selectedRank}
                    </div>
                  )}
                </div>
              ) : (
                <div className="animal-face-card af-feedback-card af-feedback-done">
                  <strong>✓ Feedback submitted</strong>
                </div>
              )}
            </>
          )}
        </div>
      </div>

      {showDetailsModal && (
        <div className="animal-face-lightbox" onClick={closeDetailsModal}>
          <div className="animal-face-lightbox-content af-details-modal" onClick={(e) => e.stopPropagation()}>
            {!modalAnimalId ? (
              <p className="animal-face-subtle">No animal selected.</p>
            ) : modalLoading ? (
              <p className="animal-face-subtle" style={{ padding: '20px', textAlign: 'center' }}>Loading animal details...</p>
            ) : (
              <>
                <div className="animal-face-lightbox-header" style={{ padding: '14px 16px' }}>
                  <div>
                    <div style={{ fontSize: '0.76rem', color: '#999', marginBottom: '4px' }}>Animal Details</div>
                    <h3 style={{ margin: 0, fontSize: '1.2rem', color: '#6b3c00' }}>
                      {modalDetails?.animal?.label || `Animal #${modalAnimalId}`}
                    </h3>
                  </div>
                  <button type="button" className="btn btn-secondary btn-xs" onClick={closeDetailsModal}>Close</button>
                </div>

                <div style={{ padding: '0 16px 16px', overflowY: 'auto', maxHeight: 'calc(100vh - 200px)' }}>
                  {modalDetails?.animal && (
                    <>
                      <div className="animal-face-card" style={{ marginBottom: '12px' }}>
                        <div className="animal-face-card-title">Basic Information</div>
                        <div className="af-details-grid">
                          <div className="af-detail-item">
                            <span className="af-detail-label">Animal ID</span>
                            <span className="af-detail-value">#{modalDetails.animal.animal_id}</span>
                          </div>
                          <div className="af-detail-item">
                            <span className="af-detail-label">Farm ID</span>
                            <span className="af-detail-value">{modalDetails.animal.farm_id || '—'}</span>
                          </div>
                          <div className="af-detail-item">
                            <span className="af-detail-label">Electronic ID</span>
                            <span className="af-detail-value">{modalDetails.animal.e_id || '—'}</span>
                          </div>
                          <div className="af-detail-item">
                            <span className="af-detail-label">Visual ID</span>
                            <span className="af-detail-value">{modalDetails.animal.v_id || '—'}</span>
                          </div>
                          <div className="af-detail-item">
                            <span className="af-detail-label">Status</span>
                            <span className="af-detail-value">{modalDetails.animal.status || '—'}</span>
                          </div>
                          <div className="af-detail-item">
                            <span className="af-detail-label">Sex</span>
                            <span className="af-detail-value">{modalDetails.animal.sex || '—'}</span>
                          </div>
                          <div className="af-detail-item">
                            <span className="af-detail-label">Date of Birth</span>
                            <span className="af-detail-value">
                              {modalDetails.animal.dob
                                ? new Date(modalDetails.animal.dob).toLocaleDateString()
                                : '—'}
                            </span>
                          </div>
                          <div className="af-detail-item">
                            <span className="af-detail-label">Type</span>
                            <span className="af-detail-value">{modalDetails.animal.type || '—'}</span>
                          </div>
                          <div className="af-detail-item">
                            <span className="af-detail-label">Breed</span>
                            <span className="af-detail-value">{modalDetails.animal.breed || '—'}</span>
                          </div>
                          <div className="af-detail-item">
                            <span className="af-detail-label">Color</span>
                            <span className="af-detail-value">{modalDetails.animal.color || '—'}</span>
                          </div>
                        </div>
                      </div>

                      {modalDetails?.animal?.photo_url && (
                        <div className="animal-face-card" style={{ marginBottom: '12px' }}>
                          <div className="animal-face-card-title">Main Photo</div>
                          <img
                            src={modalDetails.animal.photo_url}
                            alt="animal"
                            style={{
                              maxWidth: '100%',
                              height: 'auto',
                              maxHeight: '300px',
                              objectFit: 'contain',
                              borderRadius: '6px',
                            }}
                            onError={(e) => { e.target.style.display = 'none'; }}
                          />
                        </div>
                      )}

                      {modalDetails?.gallery?.length > 0 && (
                        <div className="animal-face-card">
                          <div className="animal-face-card-title">Training Gallery ({modalDetails.gallery.length} images)</div>
                          <div className="af-gallery-grid">
                            {modalDetails.gallery.map((img, idx) => (
                              <div key={idx} className="af-gallery-thumb-wrap">
                                <img
                                  src={animalFaceAPI.trainingFileUrl(img.file_path)}
                                  alt={`gallery ${idx + 1}`}
                                  className="af-gallery-thumb"
                                  onError={(e) => { e.target.style.display = 'none'; }}
                                />
                              </div>
                            ))}
                          </div>
                        </div>
                      )}
                    </>
                  )}
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
