import { FormEvent, useEffect, useState } from 'react';
import { api, setToken, clearToken } from '../api/client';
import { Identity } from '../auth/access';

export function Login({ onLogin }: { onLogin: (identity: Identity) => void }) {
  const [mode, setMode] = useState<'setup' | 'login' | 'register' | 'token'>('login');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [setupCheck, setSetupCheck] = useState<number>(0);
  const [setupLoaded, setSetupLoaded] = useState(false);
  const [apiTokenEnabled, setApiTokenEnabled] = useState(false);
  const [setupError, setSetupError] = useState('');
  const [token, setBearer] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [pending, setPending] = useState(false);

  useEffect(() => {
    let current = true;
    api<{ required: boolean; api_token_enabled: boolean }>('/auth/setup').then(({ required, api_token_enabled }) => {
      if (!current) return;
      setMode(required ? 'setup' : 'login');
      setApiTokenEnabled(api_token_enabled);
      setSetupError('');
      setSetupLoaded(true);
    }).catch((e) => { if (current) setSetupError(e.message); });
    return () => { current = false; };
  }, [setupCheck]);

  function switchMode(next: typeof mode) {
    setMode(next);
    setPassword('');
    setBearer('');
    setError('');
    setNotice('');
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setPending(true);
    setError('');
    setNotice('');
    clearToken();
    try {
      if (mode === 'token') {
        setToken(token.trim());
      } else {
        const result = await api<{ message: string } | null>(`/auth/${mode}`, {
          method: 'POST',
          body: JSON.stringify(mode === 'setup' ? { password } : { username, password }),
        });
        if (mode === 'register') {
          switchMode('login');
          setNotice(result?.message || 'Registration submitted.');
          return;
        }
      }
      onLogin(await api<Identity>('/auth/me'));
    } catch (e) {
      clearToken();
      setError((e as Error).message);
      if (mode === 'setup') {
        try {
          const status = await api<{ required: boolean; api_token_enabled: boolean }>('/auth/setup');
          if (!status.required) {
            switchMode('login');
            setApiTokenEnabled(status.api_token_enabled);
            setNotice('Administrator setup is complete. Sign in with your account.');
          }
        } catch { /* Keep the original setup error visible. */ }
      }
    } finally {
      setPending(false);
    }
  }

  if (!setupLoaded) return <div className="login-page"><section className="login-card">
    <h1>Inventory Scanner</h1>
    {setupError ? <>
      <div className="alert error" role="alert">{setupError}</div>
      <button onClick={() => { setSetupError(''); setSetupCheck((value) => value + 1); }}>Retry</button>
    </> : <p role="status">Checking setup…</p>}
  </section></div>;

  return <div className="login-page">
    <form className="login-card" onSubmit={submit}>
      <div className="brand-mark">IS</div>
      <h1>{mode === 'setup' ? 'Set up administrator' : mode === 'register' ? 'Register' : 'Sign in'}</h1>
      <p>Inventory Scanner</p>
      {mode === 'setup' && <p>Set the password for <strong>administrator</strong>.</p>}
      {mode === 'token' && <label>API token
        <input required autoFocus type="password" autoComplete="off" value={token} onChange={(e) => setBearer(e.target.value)} />
      </label>}
      {mode !== 'token' && <>
        {mode !== 'setup' && <label>Username
          <input required autoFocus minLength={3} maxLength={64} pattern="[a-zA-Z0-9_.\-]+" autoComplete="username"
            value={username} onChange={(e) => setUsername(e.target.value)} />
        </label>}
        <label>Password
          <input required type="password" minLength={mode === 'register' || mode === 'setup' ? 12 : 1} maxLength={256}
            autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
            value={password} onChange={(e) => setPassword(e.target.value)} />
        </label>

      </>}
      {notice && <div className="task-notice" role="status">{notice}</div>}
      {error && <div className="alert error" role="alert">{error}</div>}
      <button className="primary full" disabled={pending || (mode === 'token' && !token.trim())}>
        {mode === 'setup' ? 'Create administrator' : mode === 'register' ? 'Create account' : 'Sign in'}
      </button>
      {mode !== 'setup' && <div className="login-switch">
        {mode === 'login' ? <>
          <button type="button" disabled={pending} onClick={() => switchMode('register')}>Create an account</button>
          {apiTokenEnabled && <button type="button" disabled={pending} onClick={() => switchMode('token')}>Use API token</button>}
        </> : <button type="button" disabled={pending} onClick={() => switchMode('login')}>Back to sign in</button>}
      </div>}
    </form>
  </div>;
}
