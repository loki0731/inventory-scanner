import { FormEvent, useEffect, useState } from 'react';
import { api, clearToken } from '../api/client';
import { Identity } from '../auth/access';
import { PasswordPair } from '../components/common/PasswordPair';

export function Login({ onLogin }: { onLogin: (identity: Identity) => void }) {
  const [mode, setMode] = useState<'setup' | 'login' | 'register'>('login');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [confirmation, setConfirmation] = useState('');
  const [setupCheck, setSetupCheck] = useState<number>(0);
  const [setupLoaded, setSetupLoaded] = useState(false);
  const [setupError, setSetupError] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [pending, setPending] = useState(false);

  useEffect(() => {
    let current = true;
    api<{ required: boolean }>('/auth/setup').then(({ required }) => {
      if (!current) return;
      setMode(required ? 'setup' : 'login');
      setSetupError('');
      setSetupLoaded(true);
    }).catch((e) => { if (current) setSetupError(e.message); });
    return () => { current = false; };
  }, [setupCheck]);

  function switchMode(next: typeof mode) {
    setMode(next);
    setPassword('');
    setConfirmation('');
    setError('');
    setNotice('');
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if ((mode === 'setup' || mode === 'register') && password !== confirmation) {
      setError('Passwords do not match.');
      return;
    }
    setPending(true);
    setError('');
    setNotice('');
    clearToken();
    try {
      const credentials = mode === 'setup' ? { password, password_confirmation: confirmation }
        : mode === 'register' ? { username, password, password_confirmation: confirmation }
        : { username, password };
      const result = await api<{ message: string } | null>(`/auth/${mode}`, {
        method: 'POST', body: JSON.stringify(credentials),
      });
      if (mode === 'register') {
        switchMode('login');
        setNotice(result?.message || 'Registration submitted.');
        return;
      }
      onLogin(await api<Identity>('/auth/me'));
    } catch (e) {
      clearToken();
      setError((e as Error).message);
      if (mode === 'setup') {
        try {
          const status = await api<{ required: boolean }>('/auth/setup');
          if (!status.required) {
            switchMode('login');
            setNotice('Administrator setup is complete. Sign in with your account.');
          }
        } catch { /* Keep the original setup error visible. */ }
      }
    } finally {
      setPending(false);
    }
  }

  if (!setupLoaded) return <div className="login-page"><section className="login-card">
    <h1>Sign in</h1>
    {setupError ? <>
      <div className="alert error" role="alert">{setupError}</div>
      <button onClick={() => { setSetupError(''); setSetupCheck((value) => value + 1); }}>Retry</button>
    </> : <p role="status">Checking setup…</p>}
  </section></div>;

  return <div className="login-page">
    <form className="login-card" onSubmit={submit}>
      <h1>{mode === 'setup' ? 'Set up administrator' : mode === 'register' ? 'Register' : 'Sign in'}</h1>
      {mode === 'setup' && <p>Set the password for <strong>administrator</strong>.</p>}
      {mode !== 'setup' && <label>Username
        <input required autoFocus minLength={3} maxLength={64} pattern="[a-zA-Z0-9_.\-]+" autoComplete="username"
          value={username} onChange={(e) => setUsername(e.target.value)} />
      </label>}
      {mode === 'login' ? <label>Password
        <input required type="password" maxLength={256} autoComplete="current-password"
          value={password} onChange={(e) => setPassword(e.target.value)} />
      </label> : <PasswordPair password={password} confirmation={confirmation}
        onPassword={setPassword} onConfirmation={setConfirmation} />}
      {notice && <div className="task-notice" role="status">{notice}</div>}
      {error && <div className="alert error" role="alert">{error}</div>}
      <button className="primary full" disabled={pending}>
        {mode === 'setup' ? 'Create administrator' : mode === 'register' ? 'Create account' : 'Sign in'}
      </button>
      {mode !== 'setup' && <div className="login-switch">
        {mode === 'login'
          ? <button type="button" disabled={pending} onClick={() => switchMode('register')}>Create an account</button>
          : <button type="button" disabled={pending} onClick={() => switchMode('login')}>Back to sign in</button>}
      </div>}
    </form>
  </div>;
}
