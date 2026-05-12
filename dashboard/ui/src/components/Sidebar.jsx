import React, { useState } from 'react';
import { NavLink, useLocation } from 'react-router-dom';
import {
  FiHome,
  FiHeart,
  FiDollarSign,
  FiList,
  FiActivity,
  FiClipboard,
  FiCamera,
  FiCpu,
  FiUserPlus,
  FiClock,
  FiX,
  FiChevronDown,
} from 'react-icons/fi';

const NAV_SECTIONS = [
  {
    id: 'main',
    items: [
      { to: '/', icon: FiHome, label: 'Analytics Dashboard', end: true },
      { to: '/monitoring', icon: FiList, label: 'Farm Monitoring Setup',
        matchFn: (loc) => loc.pathname === '/monitoring' || loc.pathname.startsWith('/monitoring/setup') },
      { to: '/monitoring/snapshots', icon: FiCamera, label: 'Snapshot History' },
      { to: '/monitoring/resolutions', icon: FiClipboard, label: 'Monitoring Resolutions' },
      { to: '/monitoring/live', icon: FiActivity, label: 'Live Monitoring' },
      { to: '/animal-face/training/select', icon: FiCpu, label: 'Training Animal Editor' },
      { to: '/animal-face/training/media', icon: FiCamera, label: 'Training Image Controls' },
      { to: '/animal-face/identify', icon: FiCamera, label: 'Animal Face Detect & Feedback' },
      { to: '/animal-face/enroll', icon: FiUserPlus, label: 'Enroll Animal' },
      { to: '/animal-face/predictions', icon: FiClock, label: 'Prediction History' },
      { to: '/animal-face/model', icon: FiList, label: 'Animal Face Model Status' },
    ],
  },
  {
    id: 'operations',
    label: 'Operations',
    defaultExpanded: false,
    items: [
      { to: '/health', icon: FiHeart, label: 'Health & Risk Overview' },
      { to: '/finance', icon: FiDollarSign, label: 'Financial Performance' },
    ],
  },
];

function SubmenuToggle({ sectionId, isExpanded, onToggle, label }) {
  return (
    <button
      className={`submenu-toggle ${isExpanded ? 'submenu-toggle--expanded' : ''}`}
      onClick={() => onToggle(sectionId)}
      aria-label={`Toggle ${label} menu`}
    >
      <span className="submenu-toggle-label">{label}</span>
      <FiChevronDown className="submenu-toggle-icon" />
    </button>
  );
}

export default function Sidebar({ open, onClose }) {
  const location = useLocation();
  const [expanded, setExpanded] = useState(
    NAV_SECTIONS.reduce((acc, sec) => ({
      ...acc,
      [sec.id]: sec.defaultExpanded !== false,
    }), {})
  );

  const toggleSection = (sectionId) => {
    setExpanded(prev => ({ ...prev, [sectionId]: !prev[sectionId] }));
  };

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
          {NAV_SECTIONS.map(section => (
            <li key={section.id} className={`nav-section ${expanded[section.id] ? 'nav-section--expanded' : ''}`}>
              {section.label ? (
                <>
                  <SubmenuToggle
                    sectionId={section.id}
                    isExpanded={expanded[section.id]}
                    onToggle={toggleSection}
                    label={section.label}
                  />
                  {expanded[section.id] && (
                    <ul className="submenu">
                      {section.items.map(({ to, icon: Icon, label, end, matchFn }) => (
                        <li key={to} className="submenu-item">
                          <NavLink
                            to={to}
                            end={end}
                            className={({ isActive }) =>
                              `nav-link nav-link--submenu ${(matchFn ? matchFn(location) : isActive) ? 'nav-link--active' : ''}`
                            }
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
                  )}
                </>
              ) : (
                <ul className="submenu submenu--no-toggle">
                  {section.items.map(({ to, icon: Icon, label, end, matchFn }) => (
                    <li key={to} className="submenu-item">
                      <NavLink
                        to={to}
                        end={end}
                        className={({ isActive }) =>
                          `nav-link ${(matchFn ? matchFn(location) : isActive) ? 'nav-link--active' : ''}`
                        }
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
              )}
            </li>
          ))}
        </ul>
        <div className="sidebar-footer">U-LITS Analytics © 2026</div>
      </nav>
    </>
  );
}
