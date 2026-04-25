import React from 'react';
import { NavLink } from 'react-router-dom';
import {
  FiHome,
  FiHeart,
  FiDollarSign,
  FiGitBranch,
  FiShield,
  FiCloud,
  FiTarget,
  FiList,
  FiActivity,
  FiClipboard,
  FiX,
} from 'react-icons/fi';

const NAV = [
  { to: '/', icon: FiHome, label: 'Analytics Dashboard', end: true },
  { to: '/health', icon: FiHeart, label: 'Health & Risk Overview' },
  { to: '/finance', icon: FiDollarSign, label: 'Financial Performance' },
  { to: '/reproduction', icon: FiGitBranch, label: 'Reproduction & Breeding' },
  { to: '/vaccination', icon: FiShield, label: 'Preventive Health & Vaccination' },
  { to: '/offline-ops', icon: FiCloud, label: 'Offline Operations & Sync' },
  { to: '/interventions', icon: FiTarget, label: 'Intervention Intelligence' },
  { to: '/monitoring', icon: FiList, label: 'Farm Monitoring Setup', end: true },
  { to: '/monitoring/resolutions', icon: FiClipboard, label: 'Monitoring Resolutions' },
  { to: '/monitoring/live', icon: FiActivity, label: 'Live Monitoring' },
];

export default function Sidebar({ open, onClose }) {
  return (
    <>
      <div className="sidebar-overlay" onClick={onClose} />
      <nav className={`sidebar ${open ? 'sidebar--open' : ''}`}>
        <div className="sidebar-brand">
          <img src="/ulits-logo.png" alt="U-LITS logo" className="brand-logo-img" />
          <div className="brand-info">
            <span className="brand-text">U-LITS</span>
            <span className="brand-tag">Analytics Intelligence</span>
          </div>
          <button className="sidebar-close" onClick={onClose} aria-label="Close sidebar"><FiX /></button>
        </div>
        <ul className="sidebar-nav">
          {NAV.map(({ to, icon: Icon, label, end }) => (
            <li key={to}>
              <NavLink
                to={to}
                end={end}
                className={({ isActive }) => `nav-link ${isActive ? 'nav-link--active' : ''}`}
                onClick={onClose}
              >
                <span className="nav-icon-wrap">
                  <Icon className="nav-icon" />
                </span>
                <span>{label}</span>
              </NavLink>
            </li>
          ))}
        </ul>
        <div className="sidebar-footer">U-LITS Analytics © 2026</div>
      </nav>
    </>
  );
}
