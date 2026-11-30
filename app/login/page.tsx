export const dynamic = "force-dynamic";

export default function LoginPage({ searchParams }: { searchParams?: { error?: string } }) {
  return (
    <div className="min-h-screen flex items-center justify-center px-4">
      <form action="/api/login" method="POST" className="card p-6 w-full max-w-xs">
        <div className="font-mono text-xs text-fg-1 mb-4">trading-dashboard</div>
        <input
          type="password"
          name="password"
          placeholder="password"
          autoFocus
          className="w-full bg-[#0b0e14] border border-line-1 rounded px-3 py-2 text-sm font-mono mb-3 focus:outline-none focus:border-line-2"
        />
        {searchParams?.error && (
          <div className="text-down text-xs mb-3">incorrect password</div>
        )}
        <button
          type="submit"
          className="w-full bg-[#1f2734] hover:bg-[#2a3344] text-fg-0 rounded px-3 py-2 text-xs font-medium"
        >
          Enter
        </button>
      </form>
    </div>
  );
}
