"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import clsx from "clsx";

const tabs = [
  { href: "/fund-manager", label: "Overview", exact: true },
  { href: "/fund-manager/news-impact", label: "News Impact", exact: true },
  { href: "/fund-manager/research", label: "Research & Workflow", exact: true },
  { href: "/fund-manager/regulatory-data", label: "Regulatory Data", exact: true },
];

export function FundTabs() {
  const pathname = usePathname();
  return (
    <nav className="flex flex-wrap gap-1 mb-3 border-b border-line-1">
      {tabs.map((t) => {
        const active = t.exact ? pathname === t.href : pathname.startsWith(t.href);
        return (
          <Link
            key={t.href}
            href={t.href}
            className={clsx(
              "px-3 h-9 inline-flex items-center text-xs border-b-2 -mb-px",
              active
                ? "border-up text-fg-0"
                : "border-transparent text-fg-1 hover:text-fg-0"
            )}
          >
            {t.label}
          </Link>
        );
      })}
    </nav>
  );
}
