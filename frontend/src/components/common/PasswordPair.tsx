import { Field } from './Field';

export function PasswordPair({ password, confirmation, onPassword, onConfirmation, label = 'Password', full = false }: {
  password: string;
  confirmation: string;
  onPassword: (value: string) => void;
  onConfirmation: (value: string) => void;
  label?: string;
  full?: boolean;
}) {
  return <>
    <Field label={label} full={full}>
      <input required type="password" autoComplete="new-password" minLength={12} maxLength={256}
        value={password} onChange={(e) => onPassword(e.target.value)} />
    </Field>
    <Field label="Confirm password" full={full}>
      <input required type="password" autoComplete="new-password" maxLength={256}
        value={confirmation} onChange={(e) => onConfirmation(e.target.value)} />
    </Field>
  </>;
}
