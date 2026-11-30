"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import clsx from "clsx";

const links = [
  { href: "/", label: "Overview" },
  { href: "/mt4-signals", label: "MT4 Signals" },
  { href: "/hsi-options", label: "HSI Options" },
  { href: "/stocks", label: "Stocks" },
  { href: "/fund-manager", label: "Fund Manager" },
  { href: "/social", label: "Social" },
  { href: "/news", label: "News" },
  { href: "/ai-team", label: "AI Team" },
  { href: "/mirofish", label: "MiroFish Top" },
  { href: "/polymarket", label: "Polymarket" },
];

export function NavLinks() {
  const pathname = usePathname();
  return (
    <>
      {links.map((l) => (
        <Link
          key={l.href}
          href={l.href}
          className={clsx(
            "px-3 h-10 inline-flex items-center text-xs border-b-2 -mb-px",
            pathname === l.href
              ? "border-up text-fg-0"
              : "border-transparent text-fg-1 hover:text-fg-0"
          )}
        >
          {l.label}
        </Link>
      ))}
    </>
  );
}
