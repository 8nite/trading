import { NavLinks } from "./NavLinks";
import { HealthBadge } from "./HealthBadge";

export function Nav() {
  return (
    <nav className="border-b border-line-1 bg-bg-1">
      <div className="max-w-[1800px] mx-auto px-4 flex items-center gap-1 h-10">
        <span className="font-mono text-xs text-fg-1 mr-4">trading-dashboard</span>
        <NavLinks />
        <span className="ml-auto pl-3">
          <HealthBadge />
        </span>
      </div>
    </nav>
  );
}
