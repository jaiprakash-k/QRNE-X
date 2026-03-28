/**
 * QRNE-X Dashboard Application
 * Root component with auth flow and real-time signal routing dashboard.
 */

import { useState, useCallback } from 'react';
import Dashboard from './components/Dashboard';

const API_URL = import.meta.env.VITE_API_URL || 'http://localhost:3000';

function App() {
  const [token, setToken] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);

  const handleLogin = useCallback(async (email: string, password: string) => {
    setLoading(true);
    setError('');

    try {
      const res = await fetch(`${API_URL}/auth/login`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email, password }),
      });

      if (!res.ok) {
        const data = await res.json();
        throw new Error(data.detail || 'Login failed');
      }

      const data = await res.json();
      setToken(data.access_token);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Connection failed');
    } finally {
      setLoading(false);
    }
  }, []);

  if (!token) {
    return <LoginScreen onLogin={handleLogin} error={error} loading={loading} />;
  }

  return <Dashboard token={token} onLogout={() => setToken(null)} />;
}

// ================================================================
// Login Screen
// ================================================================

interface LoginProps {
  onLogin: (email: string, password: string) => void;
  error: string;
  loading: boolean;
}

function LoginScreen({ onLogin, error, loading }: LoginProps) {
  const [email, setEmail] = useState('admin@qrne-x.io');
  const [password, setPassword] = useState('admin123');

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    onLogin(email, password);
  };

  return (
    <div className="login-container">
      <div className="card login-card">
        <h2>QRNE-X</h2>
        <p>Quantum-Resonance Non-Reciprocal Exchange</p>

        <form onSubmit={handleSubmit}>
          <div className="form-group">
            <label htmlFor="email">Email</label>
            <input
              id="email"
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="admin@qrne-x.io"
              required
            />
          </div>

          <div className="form-group">
            <label htmlFor="password">Password</label>
            <input
              id="password"
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="••••••••"
              required
            />
          </div>

          <button type="submit" className="btn-primary" disabled={loading}>
            {loading ? 'Authenticating...' : 'Access Dashboard'}
          </button>

          {error && <p className="error-message">{error}</p>}
        </form>
      </div>
    </div>
  );
}

export default App;
