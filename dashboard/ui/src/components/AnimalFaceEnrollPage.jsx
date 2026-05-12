import React, { useRef, useState } from 'react';
import { animalFaceAPI } from '../services/api';
import '../styles/AnimalFace.css';

export default function AnimalFaceEnrollPage() {
  const fileInputRef = useRef(null);
  const [animalId, setAnimalId] = useState('');
  const [files, setFiles] = useState([]);
  const [previews, setPreviews] = useState([]);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState(null);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');

  const onFilesChange = (e) => {
    const selected = Array.from(e.target.files || []).filter((f) => f.type.startsWith('image/'));
    setFiles(selected);
    setPreviews(selected.map((f) => URL.createObjectURL(f)));
    setResult(null);
    setError('');
    setSuccess('');
  };

  const onDrop = (e) => {
    e.preventDefault();
    const dropped = Array.from(e.dataTransfer.files || []).filter((f) => f.type.startsWith('image/'));
    if (!dropped.length) return;
    setFiles(dropped);
    setPreviews(dropped.map((f) => URL.createObjectURL(f)));
    setResult(null);
    setError('');
    setSuccess('');
  };

  const onEnroll = async () => {
    if (!animalId) { setError('Enter an animal ID.'); return; }
    if (!files.length) { setError('Upload at least one face image.'); return; }
    setLoading(true); setError(''); setSuccess(''); setResult(null);
    try {
      const formData = new FormData();
      formData.append('animal_id', animalId);
      files.forEach((f) => formData.append('images', f));
      const res = await animalFaceAPI.enroll(formData);
      const data = res.data?.data || {};
      setResult(data);
      setSuccess(`Enrolled ${data.images_enrolled ?? files.length} image(s) for animal #${animalId}.`);
      setFiles([]);
      setPreviews([]);
    } catch (err) {
      setError(err?.response?.data?.error || 'Enrollment failed. Make sure the model is trained first.');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="animal-face-page">
      <div className="animal-face-hero">
        <h2>Enroll a New Animal</h2>
        <p>
          Add face images for an animal that is already in the database. The model will
          compute embeddings incrementally — no full retraining required.
        </p>
      </div>

      {error && <div className="animal-face-alert animal-face-alert--error">{error}</div>}
      {success && <div className="animal-face-alert animal-face-alert--success">{success}</div>}

      <div className="animal-face-card">
        <div className="animal-face-card-title">Animal &amp; Images</div>

        <label className="af-field-label">
          <span>Animal ID <em>(from database)</em></span>
          <input
            type="number"
            value={animalId}
            onChange={(e) => setAnimalId(e.target.value)}
            placeholder="e.g. 15783"
            style={{ maxWidth: 200 }}
          />
        </label>

        <div
          className="af-drop-zone af-drop-zone--multi"
          onDrop={onDrop}
          onDragOver={(e) => e.preventDefault()}
          onClick={() => fileInputRef.current?.click()}
          style={{ marginTop: 12 }}
        >
          {previews.length === 0 ? (
            <div className="af-drop-placeholder">
              <span className="af-drop-icon">🖼</span>
              <p>Drag &amp; drop or click to select face images</p>
              <p className="animal-face-subtle">Select multiple files at once · JPG · PNG · WEBP</p>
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
            onChange={onFilesChange}
            style={{ display: 'none' }}
          />
        </div>

        {files.length > 0 && (
          <p className="animal-face-subtle" style={{ marginTop: 6 }}>
            {files.length} image{files.length !== 1 ? 's' : ''} selected
          </p>
        )}

        <div className="animal-face-actions-row" style={{ marginTop: 16 }}>
          <button className="btn btn-primary btn-sm" onClick={onEnroll} disabled={loading}>
            {loading ? 'Enrolling…' : 'Enroll Animal'}
          </button>
          {(files.length > 0 || animalId) && (
            <button className="btn btn-secondary btn-sm" onClick={() => { setFiles([]); setPreviews([]); setAnimalId(''); setResult(null); setError(''); setSuccess(''); }}>
              Reset
            </button>
          )}
        </div>
      </div>

      {result && (
        <div className="animal-face-card">
          <div className="animal-face-card-title">Enrollment Result</div>
          <div className="animal-face-kpi-row">
            <div className="animal-face-kpi"><span>Animal ID</span><strong>#{result.animal_id}</strong></div>
            <div className="animal-face-kpi"><span>Images enrolled</span><strong>{result.images_enrolled}</strong></div>
            <div className="animal-face-kpi"><span>Enrolled at</span><strong>{result.enrolled_at ? new Date(result.enrolled_at).toLocaleString() : '—'}</strong></div>
          </div>
          <p className="animal-face-subtle" style={{ marginTop: 8 }}>
            The animal's embeddings are now in the gallery. Run a detection to verify recognition.
          </p>
        </div>
      )}
    </div>
  );
}
