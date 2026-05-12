import React, { useState } from 'react';
import { Outlet, useLocation } from 'react-router-dom';
import { useAuth } from '../contexts/useAuth';
import Sidebar from '../components/Sidebar';
import { FiMenu, FiLogOut } from 'react-icons/fi';

const TITLES = {
  '/': 'U-LITS Analytics Dashboard',
  '/health': 'Health & Risk Overview',
  '/finance': 'Financial Performance',
  '/reproduction': 'Reproduction & Breeding',
  '/vaccination': 'Preventive Health & Vaccination',
  '/offline-ops': 'Offline Operations & Sync',
  '/interventions': 'Intervention Intelligence',
  '/monitoring': 'Farm Monitoring',
  '/monitoring/setup': 'New KPI Profile',
  '/monitoring/resolutions': 'Monitoring Issue Resolutions',
  '/monitoring/live': 'Live Monitoring',
  '/animal-face/training': 'Animal Face Training',
  '/animal-face/training/select': 'Training Animal Editor',
  '/animal-face/training/media': 'Training Image Controls',
  '/animal-face/identify': 'Animal Face Detect & Feedback',
  '/animal-face/model': 'Animal Face Model Status',
};

export default function Dashboard() {
  const { user, logout } = useAuth();
  const location = useLocation();
  const title = TITLES[location.pathname] || 'Dashboard';
  const [sidebarOpen, setSidebarOpen] = useState(false);

  return (
    <div className="dashboard">
      <Sidebar open={sidebarOpen} onClose={() => setSidebarOpen(false)} />
      <div className="dashboard-main">
        <header className="dashboard-header">
          <button className="menu-toggle" onClick={() => setSidebarOpen(true)}>
            <FiMenu />
          </button>
          <h1 className="header-title">{title}</h1>
          <div className="header-user">
            <img src="/ulits-logo.png" alt="U-LITS logo" className="header-logo-img" />
            <span className="header-username">{user?.name || 'Admin'}</span>
            <button className="btn-icon" onClick={logout} title="Sign out">
              <FiLogOut />
            </button>
          </div>
        </header>
        <div className="dashboard-content">
          <Outlet />
        </div>
      </div>
    </div>
  );
}
