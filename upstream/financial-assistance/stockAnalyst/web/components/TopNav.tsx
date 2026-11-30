import Link from 'next/link';
import { useRouter } from 'next/router';

const isActivePath = (current: string, target: string) => {
  if (target === '/') return current === '/';
  return current === target || current.startsWith(`${target}/`);
};

export default function TopNav() {
  const router = useRouter();
  const pathname = router.pathname;

  const navLinkStyle = (active: boolean): React.CSSProperties => ({
    textDecoration: 'none',
    color: active ? '#111827' : '#374151',
    fontWeight: active ? 700 : 600,
    padding: '8px 10px',
    borderRadius: 10,
    background: active ? '#eef2ff' : 'transparent',
  });

  return (
    <header
      style={{
        position: 'sticky',
        top: 0,
        zIndex: 50,
        background: 'rgba(255,255,255,0.9)',
        backdropFilter: 'blur(8px)',
        borderBottom: '1px solid #e5e7eb',
      }}
    >
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 10,
          padding: '12px 24px',
          maxWidth: 1400,
          margin: '0 auto',
        }}
      >
        <div style={{ fontWeight: 800, letterSpacing: '-0.02em', color: '#111827' }}>Stock Analyst</div>
        <nav style={{ display: 'flex', alignItems: 'center', gap: 6, marginLeft: 14 }}>
          <Link href="/" style={navLinkStyle(isActivePath(pathname, '/'))}>
            Stocks
          </Link>
          <Link href="/events" style={navLinkStyle(isActivePath(pathname, '/events'))}>
            Event Lab
          </Link>
          <Link href="/paper" style={navLinkStyle(isActivePath(pathname, '/paper'))}>
            Virtual Paper Trade
          </Link>
        </nav>
      </div>
    </header>
  );
}
