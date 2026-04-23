import React, { createContext, useContext, useState, useEffect, useCallback } from 'react';
import { authAPI } from '../services/api';

const AuthContext = createContext(null);

function normalizeUserPayload(payload) {
  if (!payload) return null;

  if (payload.user && typeof payload.user === 'object') {
    return payload.user;
  }

  const { token, remember_token, ...user } = payload;
  return user.id ? user : null;
}

function extractSessionToken(payload) {
  if (!payload) return null;
  if (typeof payload.token === 'string' && payload.token.trim()) return payload.token;
  if (typeof payload.remember_token === 'string' && payload.remember_token.trim()) return payload.remember_token;
  return null;
}

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const token = localStorage.getItem('admin_token');
    const stored = localStorage.getItem('admin_user');
    if (token && stored) {
      try { setUser(JSON.parse(stored)); } catch { localStorage.clear(); }
    }
    setLoading(false);
  }, []);

  const login = useCallback(async (email, password) => {
    const { data } = await authAPI.login({ username: email, password });
    const ok = String(data?.code ?? data?.status ?? '0') === '1';

    if (!ok) {
      throw new Error(data?.message || 'Login failed');
    }

    const payload = data?.data || {};
    const userData = normalizeUserPayload(payload);

    if (!userData) {
      throw new Error('Login response is missing user data');
    }

    const token = extractSessionToken(payload);
    if (token) {
      localStorage.setItem('admin_token', token);
    } else {
      localStorage.removeItem('admin_token');
    }

    localStorage.setItem('admin_user', JSON.stringify(userData));
    setUser(userData);
    return data;
  }, []);

  const logout = useCallback(() => {
    localStorage.removeItem('admin_token');
    localStorage.removeItem('admin_user');
    setUser(null);
  }, []);

  return (
    <AuthContext.Provider value={{ user, loading, login, logout, isAuthenticated: !!user }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used within AuthProvider');
  return ctx;
}
