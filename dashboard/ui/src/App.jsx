import React, { lazy, Suspense } from 'react';
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { AuthProvider } from './contexts/AuthContext';
import { useAuth } from './contexts/useAuth';
import Login from './pages/Login';
import Dashboard from './pages/Dashboard';

const DashboardHome    = lazy(() => import('./components/DashboardHome'));
const UsersPage        = lazy(() => import('./components/UsersPage'));
const TripsPage        = lazy(() => import('./components/TripsPage'));
const NegotiationsPage = lazy(() => import('./components/NegotiationsPage'));
const BookingsPage     = lazy(() => import('./components/BookingsPage'));
const PaymentsPage     = lazy(() => import('./components/PaymentsPage'));
const WalletsPage      = lazy(() => import('./components/WalletsPage'));
const PayoutsPage      = lazy(() => import('./components/PayoutsPage'));
const ChatsPage        = lazy(() => import('./components/ChatsPage'));
const CompaniesPage    = lazy(() => import('./components/CompaniesPage'));
const RouteStagesPage  = lazy(() => import('./components/RouteStagesPage'));
const DashboardHealth = lazy(() => import('./components/DashboardHealth'));
const DashboardFinance = lazy(() => import('./components/DashboardFinance'));
const DashboardReproduction = lazy(() => import('./components/DashboardReproduction'));
const DashboardVaccination = lazy(() => import('./components/DashboardVaccination'));
const DashboardOfflineOps      = lazy(() => import('./components/DashboardOfflineOps'));
const DashboardInterventions   = lazy(() => import('./components/DashboardInterventions'));
const DashboardMonitoring      = lazy(() => import('./components/DashboardMonitoring'));
const DashboardMonitoringForm  = lazy(() => import('./components/DashboardMonitoringForm'));
const DashboardMonitoringResolutions = lazy(() => import('./components/DashboardMonitoringResolutions'));
const DashboardMonitoringLive  = lazy(() => import('./components/DashboardMonitoringLive'));
const DashboardMonitoringSnapshots = lazy(() => import('./components/DashboardMonitoringSnapshots'));
const AnimalFaceTrainingPage = lazy(() => import('./components/AnimalFaceTrainingPage'));
const AnimalFaceTrainingMediaPage = lazy(() => import('./components/AnimalFaceTrainingMediaPage'));
const AnimalFaceIdentifyPage = lazy(() => import('./components/AnimalFaceIdentifyPage'));
const AnimalFaceEnrollPage = lazy(() => import('./components/AnimalFaceEnrollPage'));
const AnimalFacePredictionHistoryPage = lazy(() => import('./components/AnimalFacePredictionHistoryPage'));
const AnimalFaceModelStatusPage = lazy(() => import('./components/AnimalFaceModelStatusPage'));

const Loader = () => <div className="page-loader">Loading…</div>;

function ProtectedRoute({ children }) {
  const { isAuthenticated, loading } = useAuth();
  if (loading) return <Loader />;
  return isAuthenticated ? children : <Navigate to="/login" />;
}

function PublicRoute({ children }) {
  const { isAuthenticated, loading } = useAuth();
  if (loading) return <Loader />;
  return !isAuthenticated ? children : <Navigate to="/" />;
}

function AppRoutes() {
  return (
    <Routes>
      <Route path="/login" element={<PublicRoute><Login /></PublicRoute>} />
      <Route path="/" element={<ProtectedRoute><Dashboard /></ProtectedRoute>}>
        <Route index element={<Suspense fallback={<Loader />}><DashboardHome /></Suspense>} />
        <Route path="users" element={<Suspense fallback={<Loader />}><UsersPage /></Suspense>} />
        <Route path="trips" element={<Suspense fallback={<Loader />}><TripsPage /></Suspense>} />
        <Route path="negotiations" element={<Suspense fallback={<Loader />}><NegotiationsPage /></Suspense>} />
        <Route path="bookings" element={<Suspense fallback={<Loader />}><BookingsPage /></Suspense>} />
        <Route path="payments" element={<Suspense fallback={<Loader />}><PaymentsPage /></Suspense>} />
        <Route path="wallets" element={<Suspense fallback={<Loader />}><WalletsPage /></Suspense>} />
        <Route path="payouts" element={<Suspense fallback={<Loader />}><PayoutsPage /></Suspense>} />
        <Route path="chats" element={<Suspense fallback={<Loader />}><ChatsPage /></Suspense>} />
        <Route path="companies" element={<Suspense fallback={<Loader />}><CompaniesPage /></Suspense>} />
        <Route path="route-stages" element={<Suspense fallback={<Loader />}><RouteStagesPage /></Suspense>} />
        <Route path="health" element={<Suspense fallback={<Loader />}><DashboardHealth /></Suspense>} />
        <Route path="finance" element={<Suspense fallback={<Loader />}><DashboardFinance /></Suspense>} />
        <Route path="reproduction" element={<Suspense fallback={<Loader />}><DashboardReproduction /></Suspense>} />
        <Route path="vaccination" element={<Suspense fallback={<Loader />}><DashboardVaccination /></Suspense>} />
        <Route path="offline-ops" element={<Suspense fallback={<Loader />}><DashboardOfflineOps /></Suspense>} />
        <Route path="interventions" element={<Suspense fallback={<Loader />}><DashboardInterventions /></Suspense>} />
        <Route path="monitoring" element={<Suspense fallback={<Loader />}><DashboardMonitoring /></Suspense>} />
        <Route path="monitoring/setup" element={<Suspense fallback={<Loader />}><DashboardMonitoringForm /></Suspense>} />
        <Route path="monitoring/setup/:farmId" element={<Suspense fallback={<Loader />}><DashboardMonitoringForm /></Suspense>} />
        <Route path="monitoring/resolutions" element={<Suspense fallback={<Loader />}><DashboardMonitoringResolutions /></Suspense>} />
        <Route path="monitoring/live" element={<Suspense fallback={<Loader />}><DashboardMonitoringLive /></Suspense>} />
        <Route path="monitoring/snapshots" element={<Suspense fallback={<Loader />}><DashboardMonitoringSnapshots /></Suspense>} />
        <Route path="animal-face/training" element={<Navigate to="/animal-face/training/select" replace />} />
        <Route path="animal-face/training/select" element={<Suspense fallback={<Loader />}><AnimalFaceTrainingPage /></Suspense>} />
        <Route path="animal-face/training/media" element={<Suspense fallback={<Loader />}><AnimalFaceTrainingMediaPage /></Suspense>} />
        <Route path="animal-face/identify" element={<Suspense fallback={<Loader />}><AnimalFaceIdentifyPage /></Suspense>} />
        <Route path="animal-face/enroll" element={<Suspense fallback={<Loader />}><AnimalFaceEnrollPage /></Suspense>} />
        <Route path="animal-face/predictions" element={<Suspense fallback={<Loader />}><AnimalFacePredictionHistoryPage /></Suspense>} />
        <Route path="animal-face/model" element={<Suspense fallback={<Loader />}><AnimalFaceModelStatusPage /></Suspense>} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}

export default function App() {
  return (
    <BrowserRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <AuthProvider>
        <AppRoutes />
      </AuthProvider>
    </BrowserRouter>
  );
}
