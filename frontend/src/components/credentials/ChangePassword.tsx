import { FormEvent, useState } from 'react';
import { api } from '../../api/client';
import { Field } from '../common/Field';
import { Modal } from '../common/Modal';
import { PasswordPair } from '../common/PasswordPair';

export function ChangePassword({ onClose, onSaved }: { onClose: () => void; onSaved: () => void }) {
  const [current, setCurrent] = useState('');
  const [password, setPassword] = useState('');
  const [confirmation, setConfirmation] = useState('');
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (password !== confirmation) { setError('Passwords do not match.'); return; }
    setPending(true);
    setError('');
    try {
      await api('/auth/password', {
        method: 'POST',
        body: JSON.stringify({ current_password: current, password, password_confirmation: confirmation }),
      });
      onSaved();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setPending(false);
    }
  }

  return <Modal title="Change password" onClose={onClose}>
    <form className="form-grid" onSubmit={submit}>
      <Field label="Current password" full><input required type="password" autoComplete="current-password"
        maxLength={256} value={current} onChange={(e) => setCurrent(e.target.value)} /></Field>
      <PasswordPair label="New password" password={password} confirmation={confirmation}
        onPassword={setPassword} onConfirmation={setConfirmation} full />
      {error && <div className="alert error full" role="alert">{error}</div>}
      <div className="modal-actions full">
        <button type="button" onClick={onClose}>Cancel</button>
        <button className="primary" disabled={pending}>Save password</button>
      </div>
    </form>
  </Modal>;
}
