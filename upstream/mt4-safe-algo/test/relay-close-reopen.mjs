// Relay close/reopen-same-ccy regression (offline, no DB).
// Run: node test/relay-close-reopen.mjs   (compiles copyEngine.ts via local tsc)
// Covers: same-sync CLOSE-old + OPEN-new, onePerSymbol dup-block while the old
// leg is still live, never-re-copy of closed tickets, CLOSE-before-OPEN
// command ordering in the sync route, EA exact-ticket dedupe guard.
import { execSync } from "child_process";
import { mkdtempSync, readFileSync } from "fs";
import { tmpdir } from "os";
import { join } from "path";

const ROOT = new URL("..", import.meta.url).pathname;
const tmp = mkdtempSync(join(tmpdir(), "dc-relay-test-"));
execSync(`node_modules/.bin/tsc src/lib/copyEngine.ts --outDir ${tmp} --module nodenext --target es2022 --moduleResolution nodenext`, { cwd: ROOT, stdio: "pipe" });
const { decide, defaultPolicy } = await import(join(tmp, "copyEngine.js"));

const NOW = Date.now();
const pol = () => ({ ...defaultPolicy(11646258, 11632704), dryRun: false });
let fail = 0;
const check = (n, c) => { console.log((c ? "PASS" : "FAIL") + " " + n); if (!c) fail++; };
const live = (tk, mt) => ({ ticket: tk, symbol: "eurusd", type: "buy", lots: 0.03, openPrice: 1.1, openTime: NOW / 1000 - 3600, price: 1.101, profit: 5, swap: 0, commission: 0, comment: "DC" + mt });
const openRow = (mt, lt, st = "open") => ({ followerAccountId: 11646258, masterTicket: mt, localTicket: lt, symbol: "EURUSD", type: "buy", masterLots: 0.03, localLots: 0.03, status: st });

// 1. Master basket-reset: close #A + reopen #B same ccy between syncs
const r1 = decide({ policy: pol(), nowMs: NOW,
  masters: [{ ticket: 2002, symbol: "eurusd", type: "buy", lots: 0.03, seenAt: NOW - 4000 }],
  journal: [openRow(1001, 5001)], reported: [live(5001, 1001)],
  closedTickets: [], balance: 2350, equity: 2300, specs: [] });
check("reopen: CLOSE old emitted", r1.closes.length === 1 && r1.closes[0].masterTicket === 1001);
check("reopen: OPEN new emitted", r1.opens.length === 1 && r1.opens[0].masterTicket === 2002);

// 2. Old leg still on master + new same-sym leg -> onePerSymbol blocks
const r2 = decide({ policy: pol(), nowMs: NOW,
  masters: [{ ticket: 1001, symbol: "eurusd", type: "buy", lots: 0.03, seenAt: NOW - 3600000 },
            { ticket: 2002, symbol: "eurusd", type: "buy", lots: 0.03, seenAt: NOW - 4000 }],
  journal: [openRow(1001, 5001)], reported: [live(5001, 1001)],
  closedTickets: [], balance: 2350, equity: 2300, specs: [] });
check("dup-sym blocked while old leg live", r2.opens.length === 0 && r2.stats.skippedCapacity === 1);

// 3. Closed ticket reappearing is never re-copied
const r3 = decide({ policy: pol(), nowMs: NOW,
  masters: [{ ticket: 1001, symbol: "eurusd", type: "buy", lots: 0.03, seenAt: NOW - 4000 }],
  journal: [{ ...openRow(1001, 5001), status: "closed", closeReason: "mirror" }],
  reported: [], closedTickets: [5001], balance: 2350, equity: 2300, specs: [] });
check("closed ticket never re-copied", r3.opens.length === 0);

// 4. Sync route ordering invariants (static)
const route = readFileSync(join(ROOT, "src/app/api/relay/sync/route.ts"), "utf8");
check("route emits CLOSEs before OPENs",
  route.indexOf("for (const c of out.closes)") < route.indexOf("for (const o of out.opens)"));
check("resend partitions CLOSE first", route.includes('a.action === "CLOSE" ? -1 : 1'));

// 5. EA exact-ticket dedupe (no prefix false-positive on reopen)
const ea = readFileSync(join(ROOT, "mt4/DeepCopy_Relay.mq4"), "utf8");
check("EA digit-boundary guard present", ea.includes("longer ticket, not ours"));

// 6. Exposure guard: the 2026-11-19 blow-up shape must not open
const r6 = decide({ policy: { ...pol(), maxConcurrent: 0, equityStopPct: 0 }, nowMs: NOW,
  masters: [{ ticket: 3001, symbol: "eurusd", type: "buy", lots: 0.03, seenAt: NOW - 4000 }],
  journal: [], reported: [], closedTickets: [], balance: 2900, equity: 2900, specs: [] });
check("unbounded policy (no leg cap, no equity stop) refuses opens", r6.opens.length === 0);

// 7. closeOnly freezes opens but keeps mirror closes flowing
const r7 = decide({ policy: { ...pol(), closeOnly: true }, nowMs: NOW,
  masters: [{ ticket: 3002, symbol: "eurusd", type: "buy", lots: 0.03, seenAt: NOW - 4000 }],
  journal: [openRow(3001, 5001)], reported: [live(5001, 3001)],
  closedTickets: [], balance: 131, equity: 125, specs: [] });
check("closeOnly: no new opens, master-gone leg still closed",
  r7.opens.length === 0 && r7.closes.length === 1 && r7.closes[0].masterTicket === 3001);

// 8. One guard is enough: leg cap alone (equity stop off) still opens
const r8 = decide({ policy: { ...pol(), maxConcurrent: 8, equityStopPct: 0 }, nowMs: NOW,
  masters: [{ ticket: 3003, symbol: "eurusd", type: "buy", lots: 0.03, seenAt: NOW - 4000 }],
  journal: [], reported: [], closedTickets: [], balance: 2900, equity: 2900, specs: [] });
check("leg cap alone is a valid guard", r8.opens.length === 1);

// 9-12. Entry/exit parity with the master (the live target policy)
const target = () => ({ ...pol(), minMasterLots: 0.03, maxMasterLots: 0.07,
  maxConcurrent: 40, ownTPpips: 0, ownSLpips: 0, maxHoldHours: 0,
  equityStopPct: 0, closeOnly: false,
  sizing: { ...pol().sizing, mode: 0, fixedLots: 0.03, hardMaxLots: 0.03 } });
const m9 = { ticket: 4001, symbol: "nzdusd", type: "sell", lots: 0.05, seenAt: NOW - 4000 };
const r9 = decide({ policy: target(), nowMs: NOW, masters: [m9], journal: [], reported: [],
  closedTickets: [], balance: 2000, equity: 2000, specs: [] });
check("entry parity: same symbol+direction, 0.03 lots",
  r9.opens.length === 1 && r9.opens[0].symbol === "NZDUSD" && r9.opens[0].type === "sell" && r9.opens[0].lots === 0.03);

const openCopy = { followerAccountId: 11646258, masterTicket: 4001, localTicket: 6001,
  symbol: "NZDUSD", type: "sell", masterLots: 0.05, localLots: 0.03, status: "open" };
const liveCopy = { ticket: 6001, symbol: "nzdusd", type: "sell", lots: 0.03, openPrice: 0.59,
  openTime: NOW / 1000 - 7200, price: 0.585, profit: 150, swap: 0, commission: 0, comment: "DC4001" };
const r10 = decide({ policy: target(), nowMs: NOW, masters: [], journal: [openCopy],
  reported: [liveCopy], closedTickets: [], balance: 2000, equity: 2150, specs: [] });
check("exit parity: master closed -> CLOSE emitted for the copy",
  r10.closes.length === 1 && r10.closes[0].localTicket === 6001 && r10.opens.length === 0);

const r11 = decide({ policy: target(), nowMs: NOW, masters: [m9], journal: [openCopy],
  reported: [liveCopy], closedTickets: [], balance: 2000, equity: 2150, specs: [] });
check("no exit while the master leg is still open", r11.closes.length === 0);

const r12 = decide({ policy: target(), nowMs: NOW, masters: [m9], journal: [openCopy],
  reported: [{ ...liveCopy, price: 0.55, profit: 400 }], closedTickets: [],
  balance: 2000, equity: 2400, specs: [] });
check("no own TP/SL exit (mirror-master only)", r12.closes.length === 0);

process.exit(fail ? 1 : 0);
