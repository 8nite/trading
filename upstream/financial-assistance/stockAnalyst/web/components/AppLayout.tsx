import { type PropsWithChildren } from 'react';
import TopNav from './TopNav';

export default function AppLayout({ children }: PropsWithChildren) {
  return (
    <div style={{ fontFamily: 'Inter, system-ui, sans-serif', background: '#ffffff', minHeight: '100vh' }}>
      <TopNav />
      <main style={{ padding: 24, maxWidth: 1400, margin: '0 auto' }}>{children}</main>
    </div>
  );
}

