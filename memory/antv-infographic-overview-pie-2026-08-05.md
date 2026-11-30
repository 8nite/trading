---
date_created: 2026-08-05
date_modified: 2026-08-05
tags: [infographic, antv, visualization, overview-dashboard, skill]
---

# AntV Infographic Pie Chart in Overview Dashboard

## What
Overview dashboard (`app/page.tsx`) now has an "Earnings & Portfolio" card using AntV Infographic donut chart: one pie chart, two toggle views (Earnings = 30d P&L per system; Portfolio = open exposure by asset class).

## How
- Component: `components/EarningsPortfolioPie.tsx` ("use client", `@antv/infographic` v0.2.19)
- Template: `chart-pie-donut-pill-badge`, constructor `{ theme: "dark", editable: false }`, render via `infographic.render(syntax)`
- Pie data field is `values` (label/value/desc). Negatives not chartable → use `Math.abs` for slice, signed value in `desc`.
- Mount/destroy lifecycle via `useEffect`; re-render on toggle via second `useEffect` keyed on memoized syntax (unstable array deps cause render loops).
- Client-side only (SSR empty div until mount) — safe with Next 14 server components.

## Skill install
Installed from https://github.com/antvis/Infographic (antv-infographic skills): `~/.config/opencode/skills/infographic-{creator,syntax-creator,structure-creator,item-creator}/`. `infographic-creator` produces standalone HTML via unpkg CDN; dashboard integration uses the npm package instead.

## Gotchas
- Dev compile of the page takes ~40s (4897 modules) — @antv/infographic is a heavy client bundle; prod build OK.
- Negative P&L → slice magnitude trick above; if all ≤ 0 show "no positive earnings to chart".
- Full template list in repo `src/templates/` (pie: plain-text, compact-card, pill-badge, donut variants).

## Related
[[market-overview-glance-2026-08-04]] [[ai-team-dashboard-2026-08-04]]

## Deploy
- 2026-08-05: image `registry.nexvision.cc/8nite/trading-dashboard:infographic-pie-20260805` (digest sha256:8f73dedbba) rolled out to k8s ns `trading`; prod /login 200, /api/health ok. Local dev verified in headless Chrome before push.
