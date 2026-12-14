import { useLocation } from 'react-router-dom';
import { sections } from '../../auth/access';

export function Topbar() {
  const { pathname } = useLocation();
  const section = sections.find((item) => item.path === '/' + pathname.split('/')[1]);
  return (
    <header className="topbar">
      <div>
        <h1>{section?.title ?? 'Inventory Scanner'}</h1>
        <span>Independent credentialed asset inventory</span>
      </div>
      <div className="live"><i /> System connected</div>
    </header>
  );
}