import axios from 'axios';

const api = axios.create({
  baseURL: '/api',
  headers: { 'Content-Type': 'application/json' },
});

const authClient = axios.create({
  baseURL: import.meta.env.VITE_AUTH_API_BASE_URL || '/auth-api',
  headers: { 'Content-Type': 'application/json' },
});

function attachSessionHeaders(config) {
  const token = localStorage.getItem('admin_token');
  const storedUser = localStorage.getItem('admin_user');

  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }

  if (storedUser) {
    try {
      const parsed = JSON.parse(storedUser);
      if (parsed?.id) {
        config.headers.user = String(parsed.id);
      }
    } catch {
      // Ignore malformed stored user and continue without user header.
    }
  }

  return config;
}

api.interceptors.request.use(attachSessionHeaders);
authClient.interceptors.request.use(attachSessionHeaders);

api.interceptors.response.use(
  (res) => res,
  (err) => {
    if (err.response?.status === 401) {
      localStorage.removeItem('admin_token');
      localStorage.removeItem('admin_user');
      window.location.href = '/login';
    }
    return Promise.reject(err);
  }
);

/* ── Auth ── */
export const authAPI = {
  login: (data) => authClient.post('/login', data),
  me: () => authClient.get('/me'),
};

/* ── U-LITS Analytics API ── */
export const analyticsAPI = {
  health: () => api.get('/health'),
  farmsSummary: () => api.get('/farms/summary'),
  districtsSummary: () => api.get('/districts/summary'),
  dailyMilk: (params) => api.get('/daily-milk', { params }),
  anomalies: (params) => api.get('/anomalies', { params }),
  advancedAnomalies: () => api.get('/anomalies/advanced'),
  quality: () => api.get('/quality'),
  weeklyReport: () => api.get('/weekly-report'),
  milkForecast: () => api.get('/forecast/milk'),
  diseaseRisk: () => api.get('/risk/disease'),
  mortalityRisk: () => api.get('/risk/mortality'),
  earlyWarnings: () => api.get('/warnings/early'),
  butcherySummary: () => api.get('/butchery/summary'),
  
  // B6 Financial Analytics
  financialSummary: () => api.get('/financial/summary'),
  financialTrends: () => api.get('/financial/trends'),
  
  // B6 Reproduction Analytics
  reproductionSummary: () => api.get('/reproduction/summary'),
  reproductionPregnancies: () => api.get('/reproduction/pregnancies'),

  // B7 Vaccination Analytics
  vaccinationSummary: () => api.get('/vaccination/summary'),
  vaccinationTrends: () => api.get('/vaccination/trends'),

  // B7 Offline Operations Analytics
  offlineSyncSummary: () => api.get('/offline-sync/summary'),
  offlineSyncFailures: () => api.get('/offline-sync/failures'),
  preventiveOpsAnomalies: () => api.get('/anomalies/preventive-ops'),
  operationalAlerts: () => api.get('/alerts/operational'),

  // B8 Intervention and Hotspot Analytics
  interventionOutcomes: () => api.get('/interventions/outcomes'),
  interventionSystem: () => api.get('/interventions/system'),
  hotspotDistricts: () => api.get('/hotspots/districts'),
  hotspotSubcounties: () => api.get('/hotspots/subcounties'),

  // B8 Field Reliability Scorecards
  reliabilityOperators: () => api.get('/reliability/operators'),
  reliabilityWorkflows: () => api.get('/reliability/workflows'),

  // B8 Cost of Delay Analytics
  costOfDelaySummary: () => api.get('/cost-of-delay/summary'),
  costOfDelaySignals: () => api.get('/cost-of-delay/signals'),

  // B8-05 Decision Queue
  decisionQueue: (params = {}) => api.get('/decision-queue', { params }),
  decisionQueueFarm: (farmId) => api.get(`/decision-queue/farm/${farmId}`),

  // B6/B7 Export
  exportReport: (reportType) => api.get(`/export/${reportType}`, { responseType: 'blob' }),
};

/* ── Farms ── */
export const farmsAPI = {
  /** AJAX search: GET /api/farms/search?q=<term>&limit=15 */
  search: (q, limit = 15) =>
    api.get('/farms/search', { params: { q: q.trim(), limit } }),
};

/* ── Farm Monitoring ── */
export const monitoringAPI = {
  listKpis: () => api.get('/monitoring/kpis'),
  listProfiles: (activeOnly = true) =>
    api.get('/monitoring/farms', { params: { active_only: activeOnly } }),
  getProfile: (farmId) => api.get(`/monitoring/farms/${farmId}`),
  upsertProfile: (payload) => api.post('/monitoring/farms', payload),
  deactivateProfile: (farmId) => api.delete(`/monitoring/farms/${farmId}`),
  listResolutions: (params = {}) => api.get('/monitoring/resolutions', { params }),
  createResolution: (payload) => api.post('/monitoring/resolutions', payload),
  evaluateFarm: (farmId) => api.get(`/monitoring/farms/${farmId}/evaluate`),
  evaluateAll: () => api.get('/monitoring/evaluate-all'),
  runLive: (payload = {}) => api.post('/monitoring/live/run', payload),
  liveOverview: (limitRuns = 10) =>
    api.get('/monitoring/live/overview', { params: { limit_runs: limitRuns } }),
  liveFarmLatest: (farmId) => api.get(`/monitoring/live/farms/${farmId}/latest`),
  liveFarmTimeline: (farmId, limit = 30) =>
    api.get(`/monitoring/live/farms/${farmId}/timeline`, { params: { limit } }),
  liveAlerts: (params = {}) => api.get('/monitoring/live/alerts', { params }),
  acknowledgeAlert: (alertId, acknowledgedBy = null) =>
    api.post(`/monitoring/live/alerts/${alertId}/acknowledge`, {
      acknowledged_by: acknowledgedBy,
    }),
  listRuns: (limit = 50) =>
    api.get('/monitoring/snapshots/runs', { params: { limit } }),
  getRunSnapshots: (runId) =>
    api.get(`/monitoring/snapshots/runs/${runId}`),
  deleteSnapshot: (snapshotId) =>
    api.delete(`/monitoring/snapshots/${snapshotId}`),
  farmTrend: (farmId, limit = 60) =>
    api.get(`/monitoring/farms/${farmId}/trend`, { params: { limit } }),
  resolveKpi: (snapshotId, kpiName, payload) =>
    api.post(`/monitoring/snapshots/${snapshotId}/kpis/${encodeURIComponent(kpiName)}/resolve`, payload),
  deleteResolution: (resolutionId) =>
    api.delete(`/monitoring/resolutions/${resolutionId}`),
  getSnapshotResolutions: (snapshotId) =>
    api.get(`/monitoring/snapshots/${snapshotId}/resolutions`),
};

/* ── Animal Face Portal ── */
export const animalFaceAPI = {
  // ── Training management ──────────────────────────────────────────────
  trainingCandidates: (params = {}) => api.get('/animal-face/training/candidates', { params }),
  trainingSessions: (limit = 50) => api.get('/animal-face/training/sessions', { params: { limit } }),
  createTrainingSession: (payload) => api.post('/animal-face/training/sessions', payload),
  completeTrainingSession: (sessionId) => api.post(`/animal-face/training/sessions/${sessionId}/complete`),
  selectedAnimals: () => api.get('/animal-face/training/selected-animals'),
  saveSelectedAnimals: (animalIds) => api.post('/animal-face/training/selected-animals', { animal_ids: animalIds }),
  uploadTrainingImages: (animalId, formData) =>
    api.post(`/animal-face/training/animals/${animalId}/images`, formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    }),
  deleteTrainingImage: (animalId, payload) =>
    api.delete(`/animal-face/training/animals/${animalId}/images`, { data: payload }),
  updateTrainingImageFlags: (animalId, payload) =>
    api.patch(`/animal-face/training/animals/${animalId}/images/flags`, payload),
  cropTrainingImage: (animalId, formData) =>
    api.post(`/animal-face/training/animals/${animalId}/images/crop`, formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    }),
  importLaravelGallery: (animalId, payload = {}) =>
    api.post(`/animal-face/training/animals/${animalId}/import-laravel-gallery`, payload),
  trainingFileUrl: (relativePath) => {
    const raw = String(relativePath || '').trim();
    if (!raw) return '';

    // Route expects path relative to outputs/animal_face/uploads.
    // Accept both full-style and already-relative inputs.
    let cleaned = raw.replace(/\\/g, '/').replace(/^\/+/, '');
    cleaned = cleaned.replace(/^outputs\/animal_face\/uploads\//, '');
    cleaned = cleaned.replace(/^animal_face\/uploads\//, '');
    cleaned = cleaned.replace(/^uploads\//, '');

    return `/api/animal-face/training/files/${encodeURI(cleaned)}`;
  },

  // ── Inference & feedback ─────────────────────────────────────────────
  /** POST /api/animal-face/detect — accepts FormData with image file OR JSON with image_path */
  detect: (payload) => {
    if (payload instanceof FormData) {
      return api.post('/animal-face/detect', payload, {
        headers: { 'Content-Type': 'multipart/form-data' },
      });
    }
    return api.post('/animal-face/detect', payload);
  },
  feedback: (payload) => api.post('/animal-face/feedback', payload),

  // ── Enrollment ───────────────────────────────────────────────────────
  /** POST /api/animal-face/enroll — { animal_id, images: [...paths] } */
  enroll: (payload) => {
    if (payload instanceof FormData) {
      return api.post('/animal-face/enroll', payload, {
        headers: { 'Content-Type': 'multipart/form-data' },
      });
    }
    return api.post('/animal-face/enroll', payload);
  },

  // ── Model status & history ───────────────────────────────────────────
  modelStatus: () => api.get('/animal-face/model/status'),
  /** GET /api/animal-face/predictions?limit=50 */
  predictions: (limit = 50) => api.get('/animal-face/predictions', { params: { limit } }),
  /** GET /api/animal-face/experiments?limit=20 */
  experiments: (limit = 20) => api.get('/animal-face/experiments', { params: { limit } }),
  /** POST /api/animal-face/retrain — force a full retrain immediately */
  retrain: () => api.post('/animal-face/retrain'),
  /** POST /api/animal-face/retrain/from-disk — retrain using images on disk */
  retrainFromDisk: () => api.post('/animal-face/retrain/from-disk'),
  /** POST /api/animal-face/retrain/from-feedback — retrain seeded by feedback corrections */
  retrainFromFeedback: () => api.post('/animal-face/retrain/from-feedback'),
  /** GET /api/animal-face/retrain/status — current async retrain job status */
  retrainStatus: () => api.get('/animal-face/retrain/status'),
  /** GET /api/animal-face/versions */
  modelVersions: (limit = 20) => api.get('/animal-face/versions', { params: { limit } }),
  /** GET /api/animal-face/confidence-trend/:animalId */
  confidenceTrend: (animalId, days = 30) =>
    api.get(`/animal-face/confidence-trend/${animalId}`, { params: { days } }),

  // ── Animal DB lookup ─────────────────────────────────────────────────
  /** GET /api/animal-face/animals/lookup?ids=1,2,3 */
  lookupAnimals: (ids) =>
    api.get('/animal-face/animals/lookup', { params: { ids: ids.join(',') } }),

  // ── Training animal remote editor ────────────────────────────────────
  trainingAnimalFormOptions: () =>
    api.get('/animal-face/training/animals/form-options'),
  trainingAnimalEditor: (animalId, params = {}) =>
    api.get(`/animal-face/training/animals/${animalId}/editor`, { params }),
  updateTrainingAnimalBasicInfo: (animalId, payload) =>
    api.patch(`/animal-face/training/animals/${animalId}/basic-info`, payload),
  remoteGalleryList: (animalId, params = {}) =>
    api.get(`/animal-face/training/animals/${animalId}/remote-gallery`, { params }),
  remoteGalleryUpload: (animalId, formData, config = {}) =>
    api.post(`/animal-face/training/animals/${animalId}/remote-gallery/upload`, formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
      ...config,
    }),
  remoteGallerySetMain: (animalId, payload) =>
    api.patch(`/animal-face/training/animals/${animalId}/remote-gallery/main`, payload),
  remoteGalleryDelete: (animalId, imageId) =>
    api.delete(`/animal-face/training/animals/${animalId}/remote-gallery/${imageId}`),
};

/* ── Admin ── */
export const adminAPI = {
  dashboard:    () => api.get('/admin/dashboard'),
  analytics:    (params) => api.get('/admin/analytics', { params }),
  revenueChart: (params) => api.get('/admin/revenue-chart', { params }),
  userGrowth:   (params) => api.get('/admin/user-growth', { params }),
  systemHealth: () => api.get('/admin/system/health'),
  systemCounts: () => api.get('/admin/system/counts'),

  users:        (params) => api.get('/admin/users', { params }),
  userShow:     (id) => api.get(`/admin/users/${id}`),
  userUpdate:   (id, data) => api.post(`/admin/users/${id}/update`, data),
  userResetPwd: (id, data) => api.post(`/admin/users/${id}/reset-password`, data),
  approveDriver:(id, data) => api.post(`/admin/users/${id}/approve-driver`, data || {}),
  rejectDriver: (id) => api.post(`/admin/users/${id}/reject-driver`),
  toggleStatus: (id) => api.post(`/admin/users/${id}/toggle-status`),
  userDelete:   (id) => api.post(`/admin/users/${id}/delete`),
  userWallet:   (id) => api.get(`/admin/users/${id}/wallet`),
  userWalletAdj:(id, data) => api.post(`/admin/users/${id}/wallet/adjust`, data),

  negotiations: (params) => api.get('/admin/negotiations', { params }),
  negotiationShow:  (id) => api.get(`/admin/negotiations/${id}`),
  negotiationStatus:(id, data) => api.post(`/admin/negotiations/${id}/update-status`, data),
  negotiationCancel:(id) => api.post(`/admin/negotiations/${id}/cancel`),

  trips:        (params) => api.get('/admin/trips', { params }),
  tripShow:     (id) => api.get(`/admin/trips/${id}`),
  tripStatus:   (id, data) => api.post(`/admin/trips/${id}/update-status`, data),
  tripCancel:   (id) => api.post(`/admin/trips/${id}/cancel`),

  bookings:     (params) => api.get('/admin/bookings', { params }),
  bookingShow:  (id) => api.get(`/admin/bookings/${id}`),
  bookingStatus:(id, data) => api.post(`/admin/bookings/${id}/update-status`, data),
  bookingAssign:(id, data) => api.post(`/admin/bookings/${id}/assign-driver`, data),
  bookingCancel:(id, data) => api.post(`/admin/bookings/${id}/cancel`, data),
  bookingMarkPaid:(id) => api.post(`/admin/bookings/${id}/mark-paid`),
  tripBookings: (params) => api.get('/admin/trip-bookings', { params }),

  payments:     (params) => api.get('/admin/payments', { params }),
  paymentShow:  (id) => api.get(`/admin/payments/${id}`),

  wallets:      (params) => api.get('/admin/wallets', { params }),
  transactions: (params) => api.get('/admin/transactions', { params }),

  payoutRequests: (params) => api.get('/admin/payout-requests', { params }),
  payoutApprove:  (id, data) => api.post(`/admin/payout-requests/${id}/approve`, data),
  payoutComplete: (id) => api.post(`/admin/payout-requests/${id}/complete`),
  payoutReject:   (id, data) => api.post(`/admin/payout-requests/${id}/reject`, data),

  chats:        (params) => api.get('/admin/chats', { params }),
  chatMessages: (id) => api.get(`/admin/chats/${id}/messages`),

  companies:    () => api.get('/admin/companies'),
  companyCreate:(data) => api.post('/admin/companies', data),
  companyUpdate:(id, data) => api.post(`/admin/companies/${id}`, data),
  companyDelete:(id) => api.post(`/admin/companies/${id}/delete`),

  routeStages:  () => api.get('/admin/route-stages'),
  routeStageCreate:(data) => api.post('/admin/route-stages', data),
  routeStageUpdate:(id, data) => api.post(`/admin/route-stages/${id}`, data),
  routeStageDelete:(id) => api.post(`/admin/route-stages/${id}/delete`),
};

export default api;
