import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import ReactCrop from 'react-image-crop';
import 'react-image-crop/dist/ReactCrop.css';
import { animalFaceAPI } from '../services/api';
import '../styles/AnimalFace.css';

const DEFAULT_CROP = {
  unit: '%',
  x: 10,
  y: 10,
  width: 60,
  height: 60,
};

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

export default function AnimalFaceTrainingMediaPage() {
  const [selectedAnimals, setSelectedAnimals] = useState([]);
  const [loading, setLoading] = useState(false);
  const [uploadingAnimals, setUploadingAnimals] = useState({});
  const [selectedForTraining, setSelectedForTraining] = useState({});
  const [queueing, setQueueing] = useState(false);
  const [syncingRemote, setSyncingRemote] = useState(false);
  const [viewMode, setViewMode] = useState('grid');
  const [searchTerm, setSearchTerm] = useState('');
  const [usageFilter, setUsageFilter] = useState('all');
  const [readinessFilter, setReadinessFilter] = useState('all');
  const [showOnlyUnusedImages, setShowOnlyUnusedImages] = useState(false);
  const [viewer, setViewer] = useState({
    open: false,
    src: '',
    title: '',
    animalId: null,
    imagePath: '',
    isClean: false,
    isCropped: false,
    readyForTraining: false,
  });
  const [cropSelection, setCropSelection] = useState(DEFAULT_CROP);
  const [isCropModeEnabled, setIsCropModeEnabled] = useState(false);
  const cropImgRef = useRef(null);
  const [imageEditorBusy, setImageEditorBusy] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');

  const isUploading = useMemo(
    () => Object.values(uploadingAnimals).some(Boolean),
    [uploadingAnimals]
  );

  const selectedAnimalIds = useMemo(
    () => Object.keys(selectedForTraining).filter((id) => selectedForTraining[id]).map((id) => Number(id)),
    [selectedForTraining]
  );

  const totalImages = useMemo(
    () => selectedAnimals.reduce((acc, animal) => {
      const main = animal.main_image ? 1 : 0;
      const extras = (animal.extra_images || []).length;
      return acc + main + extras;
    }, 0),
    [selectedAnimals]
  );

  const isImageReadyForTraining = (img) => Boolean(img?.ready_for_training) && (Boolean(img?.is_clean) || Boolean(img?.is_cropped));

  const normalizePercentCrop = (crop) => {
    if (!crop) return DEFAULT_CROP;
    const x = Number(crop.x || 0);
    const y = Number(crop.y || 0);
    const width = Number(crop.width || 0);
    const height = Number(crop.height || 0);
    return {
      unit: '%',
      x: Math.max(0, Math.min(100, x)),
      y: Math.max(0, Math.min(100, y)),
      width: Math.max(0, Math.min(100, width)),
      height: Math.max(0, Math.min(100, height)),
    };
  };

  const renderImageBadges = (img) => {
    const clean = Boolean(img?.is_clean);
    const cropped = Boolean(img?.is_cropped);
    if (!clean && !cropped) return null;
    return (
      <span className="animal-face-preview-badges">
        {clean ? <span className="animal-face-quality-badge is-clean">Clean</span> : null}
        {cropped ? <span className="animal-face-quality-badge is-cropped">Cropped</span> : null}
      </span>
    );
  };

  const filteredAnimals = useMemo(() => {
    const term = searchTerm.trim().toLowerCase();
    return selectedAnimals.filter((animal) => {
      const label = String(animal.label || '').toLowerCase();
      const idText = String(animal.animal_id || '');
      const matchesSearch = term.length === 0 || label.includes(term) || idText.includes(term);

      const total = Number(animal.total_images || 0);
      const unused = Number(animal.unused_images || 0);
      const ready = Number(animal.ready_images || 0) >= 3;

      const matchesUsage =
        usageFilter === 'all' ||
        (usageFilter === 'has-unused' && unused > 0) ||
        (usageFilter === 'fully-used' && total > 0 && unused === 0);

      const matchesReadiness =
        readinessFilter === 'all' ||
        (readinessFilter === 'ready' && ready) ||
        (readinessFilter === 'not-ready' && !ready);

      return matchesSearch && matchesUsage && matchesReadiness;
    });
  }, [selectedAnimals, searchTerm, usageFilter, readinessFilter]);

  const findImageByPath = (animal, imagePath) => {
    if (!animal || !imagePath) return null;
    const cleanPath = String(imagePath).trim();
    const main = animal.main_image;
    if (main?.path && String(main.path).trim() === cleanPath) {
      return { image: main, isMain: true };
    }
    const extras = animal.extra_images || [];
    for (const img of extras) {
      if (img?.path && String(img.path).trim() === cleanPath) {
        return { image: img, isMain: false };
      }
    }
    return null;
  };

  const buildUncroppedQueue = useCallback((animals) => {
    const queue = [];
    for (const animal of animals || []) {
      if (animal?.main_image?.path && !Boolean(animal.main_image.is_cropped)) {
        queue.push({
          animalId: animal.animal_id,
          imagePath: animal.main_image.path,
          title: `${animal.label} - Main Image`,
        });
      }
      for (const img of animal?.extra_images || []) {
        if (img?.path && !Boolean(img.is_cropped)) {
          queue.push({
            animalId: animal.animal_id,
            imagePath: img.path,
            title: `${animal.label} - ${img.filename || 'Training Image'}`,
          });
        }
      }
    }
    return queue;
  }, []);

  const trainingScopeAnimals = useMemo(() => {
    if (selectedAnimalIds.length === 0) return selectedAnimals;
    const selectedSet = new Set(selectedAnimalIds);
    return selectedAnimals.filter((animal) => selectedSet.has(Number(animal.animal_id)));
  }, [selectedAnimalIds, selectedAnimals]);

  const uncroppedQueue = useMemo(
    () => buildUncroppedQueue(trainingScopeAnimals),
    [buildUncroppedQueue, trainingScopeAnimals]
  );

  const currentQueueIndex = useMemo(
    () =>
      uncroppedQueue.findIndex(
        (item) =>
          Number(item.animalId) === Number(viewer.animalId) &&
          String(item.imagePath || '').trim() === String(viewer.imagePath || '').trim()
      ),
    [uncroppedQueue, viewer.animalId, viewer.imagePath]
  );

  const loadSelectedAnimals = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const selectedRes = await animalFaceAPI.selectedAnimals();
      const rows = selectedRes.data?.data || [];
      setSelectedAnimals(rows);

      setSelectedForTraining((prev) => {
        const nextSelected = {};
        for (const row of rows) {
          if (prev[row.animal_id]) {
            nextSelected[row.animal_id] = true;
          }
        }
        return nextSelected;
      });
    } catch (err) {
      setError(err?.response?.data?.error || 'Failed to load selected animals.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadSelectedAnimals();
  }, [loadSelectedAnimals]);

  const toggleAnimal = (animalId) => {
    setSelectedForTraining((prev) => ({ ...prev, [animalId]: !prev[animalId] }));
  };

  const toggleSelectAll = () => {
    if (selectedAnimalIds.length === filteredAnimals.length) {
      setSelectedForTraining({});
      return;
    }
    const next = {};
    for (const animal of filteredAnimals) {
      next[animal.animal_id] = true;
    }
    setSelectedForTraining(next);
  };

  const queueTraining = async () => {
    if (selectedAnimalIds.length === 0) {
      setError('Select at least one animal card to queue training.');
      return;
    }

    const notReady = selectedAnimals
      .filter((animal) => selectedForTraining[animal.animal_id])
      .filter((animal) => Number(animal.ready_images || 0) < 3)
      .map((animal) => animal.animal_id);

    if (notReady.length > 0) {
      setError(`Some selected animals are not ready (need at least 3 clean/cropped + ready images): ${notReady.join(', ')}`);
      return;
    }

    setQueueing(true);
    setError('');
    setSuccess('');
    try {
      await animalFaceAPI.createTrainingSession({
        animal_ids: selectedAnimalIds,
        strategy: 'few-shot-replay',
        min_images_per_animal: 3,
        notes: 'Queued from media controls page',
      });
      await loadSelectedAnimals();
      setSuccess(`Training queued for ${selectedAnimalIds.length} selected animals.`);
    } catch (err) {
      setError(err?.response?.data?.error || 'Failed to queue training for selected animals.');
    } finally {
      setQueueing(false);
    }
  };

  const importRemoteForAnimal = async (animalId) => {
    setUploadingAnimals((prev) => ({ ...prev, [animalId]: true }));
    setError('');
    setSuccess('');
    try {
      const res = await animalFaceAPI.importLaravelGallery(animalId, {
        limit: 12,
        set_main_if_missing: true,
      });
      const imported = Number(res?.data?.data?.imported || 0);
      await loadSelectedAnimals();
      setSuccess(`Imported ${imported} image(s) for #${animalId}.`);
    } catch (err) {
      setError(err?.response?.data?.error || `Failed to import remote images for #${animalId}.`);
    } finally {
      setUploadingAnimals((prev) => ({ ...prev, [animalId]: false }));
    }
  };

  const importRemoteForSelected = async () => {
    if (selectedAnimalIds.length === 0) {
      setError('Select at least one animal card first.');
      return;
    }
    setSyncingRemote(true);
    setError('');
    setSuccess('');
    let importedTotal = 0;

    try {
      for (const animalId of selectedAnimalIds) {
        const res = await animalFaceAPI.importLaravelGallery(animalId, {
          limit: 12,
          set_main_if_missing: true,
        });
        importedTotal += Number(res?.data?.data?.imported || 0);
      }
      await loadSelectedAnimals();
      setSuccess(`Imported ${importedTotal} image(s) for ${selectedAnimalIds.length} selected animal(s).`);
    } catch (err) {
      setError(err?.response?.data?.error || 'Failed while importing remote gallery images.');
    } finally {
      setSyncingRemote(false);
    }
  };

  const uploadFiles = async (animalId, fileList, uploadType) => {
    const files = Array.from(fileList || []);
    if (files.length === 0) return;

    setUploadingAnimals((prev) => ({ ...prev, [animalId]: true }));
    setError('');
    setSuccess('');

    try {
      const formData = new FormData();
      if (uploadType === 'main') {
        formData.append('main_image', files[0]);
      } else {
        for (const file of files) {
          formData.append('images', file);
        }
      }

      await animalFaceAPI.uploadTrainingImages(animalId, formData);
      await loadSelectedAnimals();
      setSuccess('Training images uploaded successfully.');
    } catch (err) {
      setError(err?.response?.data?.error || 'Failed to upload training images.');
    } finally {
      setUploadingAnimals((prev) => ({ ...prev, [animalId]: false }));
    }
  };

  const onDrop = async (event, animalId, uploadType) => {
    event.preventDefault();
    event.stopPropagation();
    await uploadFiles(animalId, event.dataTransfer.files, uploadType);
  };

  const onDragOver = (event) => {
    event.preventDefault();
    event.stopPropagation();
  };

  const openViewerForImage = (animal, img, title) => {
    if (!img?.path) return;
    setCropSelection(DEFAULT_CROP);
    setIsCropModeEnabled(false);
    setViewer({
      open: true,
      src: animalFaceAPI.trainingFileUrl(img.path),
      title,
      animalId: animal.animal_id,
      imagePath: img.path,
      isClean: Boolean(img.is_clean),
      isCropped: Boolean(img.is_cropped),
      readyForTraining: Boolean(img.ready_for_training),
    });
  };

  const openViewerFromQueueItem = useCallback(
    (queueItem) => {
      if (!queueItem) return;
      const animal = selectedAnimals.find((row) => Number(row.animal_id) === Number(queueItem.animalId));
      if (!animal) return;
      const found = findImageByPath(animal, queueItem.imagePath);
      if (!found?.image) return;
      openViewerForImage(animal, found.image, queueItem.title);
    },
    [selectedAnimals]
  );

  const jumpToQueueOffset = useCallback(
    (offset = 1) => {
      if (!uncroppedQueue.length) {
        setError('No uncropped images pending for selected training animals.');
        return false;
      }

      let targetIndex = 0;
      if (currentQueueIndex >= 0) {
        const queueLength = uncroppedQueue.length;
        targetIndex = ((currentQueueIndex + offset) % queueLength + queueLength) % queueLength;
      }

      openViewerFromQueueItem(uncroppedQueue[targetIndex]);
      return true;
    },
    [currentQueueIndex, openViewerFromQueueItem, uncroppedQueue]
  );

  const closeViewer = () => {
    setViewer({
      open: false,
      src: '',
      title: '',
      animalId: null,
      imagePath: '',
      isClean: false,
      isCropped: false,
      readyForTraining: false,
    });
    setCropSelection(DEFAULT_CROP);
    setIsCropModeEnabled(false);
  };

  const deleteViewerImage = async () => {
    if (!viewer.animalId || !viewer.imagePath) return;
    const confirmed = window.confirm('Delete this image? This cannot be undone.');
    if (!confirmed) return;

    setImageEditorBusy(true);
    setError('');
    setSuccess('');
    try {
      await animalFaceAPI.deleteTrainingImage(viewer.animalId, {
        image_path: viewer.imagePath,
      });
      await loadSelectedAnimals();
      closeViewer();
      setSuccess('Image deleted successfully.');
    } catch (err) {
      setError(err?.response?.data?.error || 'Failed to delete image.');
    } finally {
      setImageEditorBusy(false);
    }
  };

  const updateViewerFlags = async (patch) => {
    if (!viewer.animalId || !viewer.imagePath) return;
    const targetImagePath = viewer.imagePath;
    setImageEditorBusy(true);
    setError('');
    try {
      const res = await animalFaceAPI.updateTrainingImageFlags(viewer.animalId, {
        image_path: viewer.imagePath,
        ...patch,
      });

      const updated = res?.data?.data || {};
      const main = updated?.main_image;
      const extras = updated?.extra_images || [];
      const matchingImage = [main, ...extras].find(
        (img) => img && String(img.path || '').trim() === String(targetImagePath).trim()
      );

      if (matchingImage) {
        setViewer((prev) => ({
          ...prev,
          isClean: Boolean(matchingImage.is_clean),
          readyForTraining: Boolean(matchingImage.ready_for_training),
          isCropped: Boolean(matchingImage.is_cropped),
        }));
      } else {
        setViewer((prev) => ({
          ...prev,
          isClean:
            patch.is_clean !== undefined
              ? Boolean(patch.is_clean)
              : patch.isClean !== undefined
              ? Boolean(patch.isClean)
              : prev.isClean,
          readyForTraining:
            patch.ready_for_training !== undefined
              ? Boolean(patch.ready_for_training)
              : patch.readyForTraining !== undefined
              ? Boolean(patch.readyForTraining)
              : prev.readyForTraining,
        }));
      }

      await loadSelectedAnimals();
    } catch (err) {
      setError(err?.response?.data?.error || 'Failed to update image readiness flags.');
    } finally {
      setImageEditorBusy(false);
    }
  };

  const applyCropToViewerImage = async (advanceAfterCrop = false) => {
    if (!viewer.src || !viewer.animalId || !viewer.imagePath) return;
    if (!isCropModeEnabled) {
      setError('Enable crop mode first.');
      return;
    }
    const hasValidSelection = Number(cropSelection?.width || 0) > 0 && Number(cropSelection?.height || 0) > 0;
    if (!hasValidSelection) {
      setError('Select a crop region on the image before applying crop.');
      return;
    }
    setImageEditorBusy(true);
    setError('');
    try {
      // Use the already-loaded img element from the ref to avoid a duplicate network round-trip.
      const imageElement = cropImgRef.current || new Image();
      if (!cropImgRef.current) {
        imageElement.crossOrigin = 'anonymous';
        imageElement.src = `${viewer.src}?t=${Date.now()}`;
        await new Promise((resolve, reject) => {
          imageElement.onload = resolve;
          imageElement.onerror = reject;
        });
      }

      const iw = imageElement.naturalWidth;
      const ih = imageElement.naturalHeight;
      const x = Number(cropSelection?.x || 0);
      const y = Number(cropSelection?.y || 0);
      const width = Number(cropSelection?.width || 0);
      const height = Number(cropSelection?.height || 0);
      const sx = Math.max(0, Math.floor((x / 100) * iw));
      const sy = Math.max(0, Math.floor((y / 100) * ih));
      const sw = Math.max(10, Math.floor((width / 100) * iw));
      const sh = Math.max(10, Math.floor((height / 100) * ih));
      const cw = Math.min(sw, iw - sx);
      const ch = Math.min(sh, ih - sy);

      const canvas = document.createElement('canvas');
      canvas.width = cw;
      canvas.height = ch;
      const ctx = canvas.getContext('2d');
      if (!ctx) {
        throw new Error('Could not initialize crop canvas');
      }
      ctx.drawImage(imageElement, sx, sy, cw, ch, 0, 0, cw, ch);

      const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', 0.95));
      if (!blob) {
        throw new Error('Failed to create cropped image');
      }

      const formData = new FormData();
      formData.append('image_path', viewer.imagePath);
      formData.append('cropped_image', new File([blob], 'crop.jpg', { type: 'image/jpeg' }));

      const res = await animalFaceAPI.cropTrainingImage(viewer.animalId, formData);
      const updated = res?.data?.data || {};
      const croppedPath = updated?.cropped_image_path;
      const mainPath = updated?.main_image?.path;
      const imageRow = (() => {
        if (croppedPath && mainPath === croppedPath) {
          return updated.main_image;
        }
        const extras = updated?.extra_images || [];
        return extras.find((img) => img.path === croppedPath) || updated.main_image || null;
      })();

      let syncedImageRow = imageRow;
      if (imageRow?.path) {
        const flagsRes = await animalFaceAPI.updateTrainingImageFlags(viewer.animalId, {
          image_path: imageRow.path,
          is_clean: true,
          ready_for_training: true,
        });
        const flagsData = flagsRes?.data?.data || {};
        const flagMainPath = flagsData?.main_image?.path;
        if (flagMainPath && flagMainPath === imageRow.path) {
          syncedImageRow = flagsData.main_image;
        } else {
          const flagExtras = flagsData?.extra_images || [];
          syncedImageRow = flagExtras.find((img) => img.path === imageRow.path) || syncedImageRow;
        }
      }

      await loadSelectedAnimals();

      if (syncedImageRow?.path) {
        setViewer((prev) => ({
          ...prev,
          src: animalFaceAPI.trainingFileUrl(syncedImageRow.path),
          imagePath: syncedImageRow.path,
          isCropped: Boolean(syncedImageRow.is_cropped),
          readyForTraining: Boolean(syncedImageRow.ready_for_training),
          isClean: Boolean(syncedImageRow.is_clean),
        }));
      }

      // Return to stable preview mode after a successful crop.
      setIsCropModeEnabled(false);
      setCropSelection(DEFAULT_CROP);

      if (advanceAfterCrop) {
        window.requestAnimationFrame(() => {
          window.requestAnimationFrame(() => {
            jumpToQueueOffset(1);
          });
        });
      }

      setSuccess('Image cropped and marked clean and ready for training.');
    } catch (err) {
      setError(err?.response?.data?.error || err?.message || 'Failed to crop image.');
    } finally {
      setImageEditorBusy(false);
    }
  };

  useEffect(() => {
    if (!viewer.open) return undefined;
    const onKeyDown = (event) => {
      const tag = String(event.target?.tagName || '').toLowerCase();
      if (tag === 'input' || tag === 'textarea' || event.target?.isContentEditable) return;

      if (event.key === 'n' || event.key === 'N') {
        event.preventDefault();
        jumpToQueueOffset(1);
      }
      if (event.key === 'p' || event.key === 'P') {
        event.preventDefault();
        jumpToQueueOffset(-1);
      }
    };

    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [jumpToQueueOffset, viewer.open]);

  return (
    <div className="animal-face-page">
      <div className="animal-face-card animal-face-media-toolbar animal-face-media-toolbar--compact">
        <label className="animal-face-filter-field">
          <input
            type="text"
            value={searchTerm}
            onChange={(event) => setSearchTerm(event.target.value)}
            placeholder="Search animal..."
          />
        </label>
        <label className="animal-face-filter-field">
          <select value={usageFilter} onChange={(event) => setUsageFilter(event.target.value)}>
            <option value="all">All</option>
            <option value="has-unused">Unused</option>
            <option value="fully-used">Fully Used</option>
          </select>
        </label>
        <label className="animal-face-filter-field">
          <select value={readinessFilter} onChange={(event) => setReadinessFilter(event.target.value)}>
            <option value="all">All Ready</option>
            <option value="ready">Ready</option>
            <option value="not-ready">Not Ready</option>
          </select>
        </label>
        <label className="animal-face-inline-toggle">
          <input
            type="checkbox"
            checked={showOnlyUnusedImages}
            onChange={(event) => setShowOnlyUnusedImages(event.target.checked)}
          />
          Only Unused
        </label>
        <div className="animal-face-toolbar-right">
          <div className="animal-face-summary-inline">
            <span>{filteredAnimals.length} A</span>
            <span>{totalImages} I</span>
          </div>
          <div className="animal-face-view-toggle">
            <IconButton
              title={selectedAnimalIds.length === filteredAnimals.length ? 'Clear filtered selection' : 'Select filtered animals'}
              onClick={toggleSelectAll}
              disabled={filteredAnimals.length === 0}
            >
              <svg viewBox="0 0 16 16" aria-hidden="true">
                <rect x="2" y="2" width="12" height="12" rx="2" fill="none" stroke="currentColor" strokeWidth="1.5" />
                <path d="M4.5 8l2.2 2.2L11.5 5.5" fill="none" stroke="currentColor" strokeWidth="1.5" />
              </svg>
            </IconButton>
            <IconButton
              title={queueing ? 'Queueing training' : `Train selected (${selectedAnimalIds.length})`}
              onClick={queueTraining}
              disabled={queueing || selectedAnimalIds.length === 0 || isUploading}
              className="is-success"
            >
              <svg viewBox="0 0 16 16" aria-hidden="true">
                <path d="M5 3.5v9l7-4.5-7-4.5z" fill="currentColor" />
              </svg>
            </IconButton>
            <IconButton
              title={syncingRemote ? 'Importing selected from Laravel' : `Import selected (${selectedAnimalIds.length}) from Laravel`}
              onClick={importRemoteForSelected}
              disabled={syncingRemote || selectedAnimalIds.length === 0 || isUploading || queueing}
            >
              <svg viewBox="0 0 16 16" aria-hidden="true">
                <path d="M8 1.5a4.5 4.5 0 00-4.37 3.4A3.4 3.4 0 003.2 11.6H6v-1.5H3.2a1.9 1.9 0 010-3.8h1.2l.15-.6A3 3 0 0110.3 6h1a2 2 0 010 4H10V8.5H8.5V10H7a2 2 0 000 4h4.2a3.5 3.5 0 000-7h-.52A4.5 4.5 0 008 1.5z" fill="currentColor"/>
                <path d="M8 12.8l-2-2h1.2V8.9h1.6v1.9H10l-2 2z" fill="#fff"/>
              </svg>
            </IconButton>
            <IconButton
              title="Grid view"
              active={viewMode === 'grid'}
              onClick={() => setViewMode('grid')}
            >
              <svg viewBox="0 0 16 16" aria-hidden="true">
                <rect x="2" y="2" width="5" height="5" fill="currentColor" />
                <rect x="9" y="2" width="5" height="5" fill="currentColor" />
                <rect x="2" y="9" width="5" height="5" fill="currentColor" />
                <rect x="9" y="9" width="5" height="5" fill="currentColor" />
              </svg>
            </IconButton>
            <IconButton
              title="List view"
              active={viewMode === 'list'}
              onClick={() => setViewMode('list')}
            >
              <svg viewBox="0 0 16 16" aria-hidden="true">
                <rect x="2" y="3" width="12" height="2" fill="currentColor" />
                <rect x="2" y="7" width="12" height="2" fill="currentColor" />
                <rect x="2" y="11" width="12" height="2" fill="currentColor" />
              </svg>
            </IconButton>
          </div>
        </div>
      </div>

      {error && <div className="animal-face-alert animal-face-alert--error">{error}</div>}
      {success && <div className="animal-face-alert animal-face-alert--success">{success}</div>}

      <div className="animal-face-card">
        {loading ? <p className="animal-face-subtle">Loading...</p> : null}
        {!loading && selectedAnimals.length === 0 ? (
          <p className="animal-face-subtle">No selected animals.</p>
        ) : null}

        <div className={`animal-face-selected-list animal-face-selected-list--wide ${viewMode === 'grid' ? 'animal-face-selected-grid' : 'animal-face-selected-list-mode'}`}>
          {filteredAnimals.map((animal) => {
            const visibleMain = !showOnlyUnusedImages || !animal.main_image || Number(animal.main_image?.usage_count || 0) === 0;
            const visibleExtras = (animal.extra_images || []).filter((img) => {
              if (!showOnlyUnusedImages) return true;
              return Number(img.usage_count || 0) === 0;
            });
            return (
            <div key={animal.animal_id} className={`animal-face-selected-card animal-face-selected-card--compact ${selectedForTraining[animal.animal_id] ? 'is-selected' : ''}`}>
              <div className="animal-face-selected-header">
                <div className="animal-face-selected-header-row">
                  <label className="animal-face-select-toggle">
                    <input
                      type="checkbox"
                      checked={Boolean(selectedForTraining[animal.animal_id])}
                      onChange={() => toggleAnimal(animal.animal_id)}
                    />
                    <span>Train</span>
                  </label>
                  <IconButton
                    title={`Import remote gallery for #${animal.animal_id}`}
                    onClick={() => importRemoteForAnimal(animal.animal_id)}
                    disabled={Boolean(uploadingAnimals[animal.animal_id]) || syncingRemote || queueing}
                    className="animal-face-icon-btn--tiny"
                  >
                    <svg viewBox="0 0 16 16" aria-hidden="true">
                      <path d="M8 2.2a3.8 3.8 0 00-3.7 2.8A2.8 2.8 0 004 10.6h2V9.4H4a1.4 1.4 0 010-2.8h1l.14-.55A2.4 2.4 0 019.7 6h.9a1.6 1.6 0 010 3.2H10v1.2h.6a2.8 2.8 0 000-5.6h-.47A3.8 3.8 0 008 2.2z" fill="currentColor"/>
                      <path d="M8 12.9l-2-2h1.2V8.8h1.6v2.1H10l-2 2z" fill="#fff"/>
                    </svg>
                  </IconButton>
                </div>
                <div className="animal-face-selected-header-main">
                  <strong>{animal.label}</strong>
                  <span className="animal-face-subtle">#{animal.animal_id}</span>
                </div>
              </div>

              <div className="animal-face-selected-meta">
                <span>Farm {animal.farm_id || '—'}</span>
                <span>{(animal.main_image ? 1 : 0) + (animal.extra_images || []).length} imgs</span>
                <span>{Number(animal.unused_images || 0)} unused</span>
                <span>{Number(animal.ready_images || 0)} ready</span>
              </div>

              <div
                className="animal-face-dropzone"
                onDrop={(event) => onDrop(event, animal.animal_id, 'main')}
                onDragOver={onDragOver}
              >
                <div className="animal-face-dropzone-title">Main</div>
                <input
                  type="file"
                  accept="image/*"
                  onChange={(event) => uploadFiles(animal.animal_id, event.target.files, 'main')}
                />
                {animal.main_image?.path && visibleMain ? (
                  <button
                    type="button"
                    className="animal-face-preview-btn"
                    onClick={() => openViewerForImage(animal, animal.main_image, `${animal.label} - Main Image`)}
                  >
                    <span className="animal-face-preview-thumb-wrap">
                      <img
                        src={animalFaceAPI.trainingFileUrl(animal.main_image.path)}
                        alt="Main training"
                        className="animal-face-preview"
                      />
                      {renderImageBadges(animal.main_image)}
                    </span>
                  </button>
                ) : null}
                {animal.main_image?.path ? (
                  <div className="animal-face-subtle">Used {Number(animal.main_image?.usage_count || 0)}x | {isImageReadyForTraining(animal.main_image) ? 'Ready' : 'Not Ready'}</div>
                ) : null}
              </div>

              <div
                className="animal-face-dropzone"
                onDrop={(event) => onDrop(event, animal.animal_id, 'extra')}
                onDragOver={onDragOver}
              >
                <div className="animal-face-dropzone-title">Extras</div>
                <input
                  type="file"
                  accept="image/*"
                  multiple
                  onChange={(event) => uploadFiles(animal.animal_id, event.target.files, 'extra')}
                />
                <div className="animal-face-subtle">{visibleExtras.length} shown</div>
              </div>

              <div className="animal-face-preview-grid">
                {visibleExtras.slice(0, 12).map((img) => (
                  <button
                    type="button"
                    key={img.path}
                    className="animal-face-preview-mini-btn"
                    onClick={() => openViewerForImage(animal, img, `${animal.label} - ${img.filename || 'Training Image'}`)}
                  >
                    <span className="animal-face-preview-thumb-wrap">
                      <img
                        src={animalFaceAPI.trainingFileUrl(img.path)}
                        alt="Training"
                        className="animal-face-preview-mini"
                      />
                      {renderImageBadges(img)}
                    </span>
                    <span className="animal-face-preview-usage">Used {Number(img.usage_count || 0)}x | {isImageReadyForTraining(img) ? 'Ready' : 'Not Ready'}</span>
                  </button>
                ))}
              </div>

              {uploadingAnimals[animal.animal_id] ? (
                <div className="animal-face-subtle">Syncing...</div>
              ) : null}
            </div>
            );
          })}
        </div>
      </div>

      {viewer.open ? (
        <div className="animal-face-lightbox">
          <div className="animal-face-lightbox-content" onClick={(event) => event.stopPropagation()}>
            <div className="animal-face-lightbox-header">
              <strong>{viewer.title}</strong>
              <div className="animal-face-lightbox-header-actions">
                <button
                  className="btn btn-secondary btn-xs"
                  onClick={() => jumpToQueueOffset(-1)}
                  disabled={imageEditorBusy || !uncroppedQueue.length}
                  title="Previous uncropped image (P)"
                >
                  Prev Pending
                </button>
                <button
                  className="btn btn-primary btn-xs"
                  onClick={() => jumpToQueueOffset(1)}
                  disabled={imageEditorBusy || !uncroppedQueue.length}
                  title="Next uncropped image (N)"
                >
                  Next Pending
                </button>
                <button
                  className="btn btn-danger btn-xs"
                  onClick={deleteViewerImage}
                  disabled={imageEditorBusy}
                  title="Delete this image"
                >
                  Delete
                </button>
                <button className="btn btn-secondary btn-xs" onClick={closeViewer}>Close</button>
              </div>
            </div>

            <div className="animal-face-editor-toolbar">
              <label className="animal-face-inline-toggle">
                <input
                  type="checkbox"
                  checked={viewer.isClean}
                  onChange={(e) => updateViewerFlags({ is_clean: e.target.checked })}
                  disabled={imageEditorBusy}
                />
                Clean
              </label>
              <label className="animal-face-inline-toggle">
                <input
                  type="checkbox"
                  checked={viewer.readyForTraining}
                  onChange={(e) => updateViewerFlags({ ready_for_training: e.target.checked })}
                  disabled={imageEditorBusy}
                />
                Ready
              </label>
              <button
                type="button"
                className={`btn btn-xs ${isCropModeEnabled ? 'btn-primary' : 'btn-secondary'}`}
                onClick={() => {
                  setIsCropModeEnabled((prev) => {
                    const enabling = !prev;
                    if (enabling && cropImgRef.current) {
                      const img = cropImgRef.current;
                      const nw = img.naturalWidth || img.width || 100;
                      const nh = img.naturalHeight || img.height || 100;
                      const aspect = nw / (nh || 1);
                      // centre a 70% wide crop box, scale height by aspect so it looks natural
                      const cropW = 70;
                      const cropH = Math.min(90, Math.round(cropW / aspect));
                      const cropX = Math.round((100 - cropW) / 2);
                      const cropY = Math.round((100 - cropH) / 2);
                      setCropSelection({ unit: '%', x: cropX, y: cropY, width: cropW, height: cropH });
                    }
                    return enabling;
                  });
                }}
                disabled={imageEditorBusy}
              >
                {isCropModeEnabled ? 'Disable Crop' : 'Enable Crop'}
              </button>
              <span className="animal-face-subtle">{viewer.isCropped ? 'Cropped' : 'Uncropped'}</span>
              <span className="animal-face-subtle">
                {isCropModeEnabled ? 'Drag and resize the crop box on image' : 'Crop mode is off by default'}
              </span>
              <span className="animal-face-subtle">
                {uncroppedQueue.length > 0
                  ? `Pending queue: ${currentQueueIndex >= 0 ? currentQueueIndex + 1 : 1}/${uncroppedQueue.length} (N/P keys)`
                  : 'Pending queue: none'}
              </span>
            </div>

            <div className="animal-face-crop-actions">
              <button
                className="btn btn-primary btn-xs"
                onClick={() => applyCropToViewerImage(false)}
                disabled={imageEditorBusy || !isCropModeEnabled}
              >
                Apply Crop
              </button>
              <button
                className="btn btn-secondary btn-xs"
                onClick={() => applyCropToViewerImage(true)}
                disabled={imageEditorBusy || !isCropModeEnabled || !uncroppedQueue.length}
                title="Apply crop and jump to next pending image"
              >
                Crop + Next
              </button>
            </div>

            <div className="animal-face-crop-stage">
              <ReactCrop
                crop={isCropModeEnabled ? cropSelection : undefined}
                onChange={(_, percentCrop) => setCropSelection(normalizePercentCrop(percentCrop))}
                onComplete={(_, percentCrop) => setCropSelection(normalizePercentCrop(percentCrop))}
                disabled={!isCropModeEnabled}
                minWidth={5}
                minHeight={5}
                keepSelection={isCropModeEnabled}
                ruleOfThirds={isCropModeEnabled}
              >
                <img
                  ref={cropImgRef}
                  src={viewer.src}
                  alt={viewer.title}
                  className="animal-face-crop-image"
                />
              </ReactCrop>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
