import React, { useEffect, useId } from 'react';

type Props = { title: string; onClose: () => void; children: React.ReactNode; wide?: boolean; className?: string };

export function Modal({ title, onClose, children, wide = false, className = '' }: Props) {
  const headingId = useId();
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  return (
    <div className="overlay" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className={['modal', wide ? 'modal-wide' : '', className].filter(Boolean).join(' ')} role="dialog" aria-modal="true" aria-labelledby={headingId}>
        <div className="modal-head">
          <h2 id={headingId}>{title}</h2>
          <button type="button" aria-label="Close dialog" onClick={onClose}>×</button>
        </div>
        {children}
      </div>
    </div>
  );
}