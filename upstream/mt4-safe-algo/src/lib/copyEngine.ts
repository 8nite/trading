// Server-side copy-policy engine for the DeepCopy relay (pure, no I/O).
//
// The thin EA (mt4/DeepCopy_Relay.mq4) only uploads follower state and
// executes OPEN/CLOSE commands. Every policy decision lives here, with
// journal state in Mongo (relay_copies) — never in the terminal's
// OrdersHistoryTotal, which is limited by the History-tab date filter
// (the root cause of the v1.09 re-copy bug: same master ticket copied 5x).

export interface RelaySizing {
  mode: number; // 4 = balance ratio (default), 1 = risk %, 2 = pro-rata, 3 = master ratio, 0 = fixed, 5 = direct
  balanceForRatio: number;
  lotsForRatio: number;
  scaleWithMasterLots: boolean;
  baseMasterLots: number;
  hardMaxLots: number; // 0 = off
  riskPercent: number;
  baseEquity: number;
  baseProRataRatio: number;
  fixedLots: number;
  masterRatio: number;
}

export interface RelayPolicy {
  followerAccountId: number;
  masterAccountId: number;
  enabled: boolean;
  dryRun: boolean; // compute + log commands, don't send (shadow mode)
  minMasterLots: number; // APPLIES TO ALL SIZING MODES (v1.09 bug: was gated on mode==2)
  maxMasterLots: number; // 0 = off
  symbolSuffix: string;
  symbolBlacklist: string; // comma list, lower-case match
  maxSignalAgeSec: number; // 0 = off; master-leg age by server firstSeenAt
  onePerSymbol: boolean;
  maxConcurrent: number; // 0 = unlimited
  ownTPpips: number; // 0 = off
  ownSLpips: number; // 0 = off
  maxHoldHours: number; // 0 = off
  equityStopPct: number; // 0 = off; close-all, NEVER blocks new copies (operator directive)
  closeOnly: boolean; // true = freeze new opens, keep closes/reconcile running
  mirrorMasterClose: boolean;
  maxSpreadPips: number; // passed to EA as last-mile guard (server can't see spread)
  slippage: number;
  sizing: RelaySizing;
  updatedAt?: Date;
}

export interface MasterSignal {
  ticket: number;
  symbol: string; // as stored, e.g. "audcad"
  type: string; // buy | sell
  lots: number;
  seenAt: number; // epoch ms (firstSeenAt ?? timestamp)
}

export interface FollowerPosition {
  ticket: number;
  symbol: string;
  type: string;
  lots: number;
  openPrice: number;
  openTime: number; // epoch seconds (broker time)
  price: number; // current close price (bid for buy, ask for sell)
  profit: number;
  swap: number;
  commission: number;
  comment: string;
}

export type CopyStatus = "pending-open" | "open" | "closed";

export interface CopyRecord {
  followerAccountId: number;
  masterTicket: number;
  localTicket: number; // 0 while pending-open
  symbol: string;
  type: string;
  masterLots: number;
  localLots: number;
  status: CopyStatus;
  closeReason?: string;
  createdAt?: Date;
  closedAt?: Date;
}

export interface OpenDecision {
  masterTicket: number;
  symbol: string; // suffixed, upper-cased for the EA
  type: string; // buy | sell
  lots: number;
  maxSpreadPips: number;
  slippage: number;
  reason: string;
}

export interface CloseDecision {
  masterTicket: number;
  localTicket: number;
  reason: string;
}

export interface EngineResult {
  opens: OpenDecision[];
  closes: CloseDecision[];
  // journal transitions the route must persist
  markClosed: { masterTicket: number; reason: string }[];
  adopted: { masterTicket: number; localTicket: number }[];
  stats: {
    masters: number;
    openCopies: number;
    skippedBelowMin: number;
    skippedAboveMax: number;
    skippedStale: number;
    skippedCapacity: number;
    equityStop: boolean;
    floating: number;
  };
}

export function defaultPolicy(
  followerAccountId: number,
  masterAccountId: number
): RelayPolicy {
  return {
    followerAccountId,
    masterAccountId,
    enabled: true,
    dryRun: true, // operator flips off via dashboard/curl after shadow review
    minMasterLots: 0.03,
    maxMasterLots: 0.07,
    symbolSuffix: "",
    symbolBlacklist: "",
    maxSignalAgeSec: 900,
    onePerSymbol: true,
    maxConcurrent: 8,
    ownTPpips: 0, // off — mirror master close (time/TP exits lose vs mirror per 2026-07-21 study)
    ownSLpips: 0, // off — mirror master close; equityStopPct remains the only safety net
    maxHoldHours: 0, // off — time stops destroy the grid edge (7d expiry turned +$25.8k into -$1.2k)
    equityStopPct: 5.0,
    closeOnly: false,
    mirrorMasterClose: true,
    maxSpreadPips: 5.0,
    slippage: 5,
    sizing: {
      mode: 4,
      balanceForRatio: 2350.0,
      lotsForRatio: 0.04,
      scaleWithMasterLots: false,
      baseMasterLots: 0.01,
      hardMaxLots: 1.0,
      riskPercent: 1.0,
      baseEquity: 1000.0,
      baseProRataRatio: 0.35,
      fixedLots: 0.04,
      masterRatio: 0.1,
    },
  };
}

// Approximate pip size without broker digits (EA does the exact spread math).
export function pipSize(symbol: string): number {
  const s = symbol.toLowerCase();
  if (s.includes("jpy")) return 0.01;
  if (s.includes("xau") || s.includes("gold")) return 0.1;
  return 0.0001;
}

export function sizeLots(
  sizing: RelaySizing,
  equity: number,
  balance: number,
  masterLots: number,
  tickValue?: number,
  tickSize?: number
): number {
  const s = sizing;
  let lots = s.fixedLots;
  if (s.mode === 4) {
    const bal = balance > 0 ? balance : equity;
    lots = s.balanceForRatio > 0 && bal > 0 ? (bal / s.balanceForRatio) * s.lotsForRatio : s.lotsForRatio;
    if (s.scaleWithMasterLots && s.baseMasterLots > 0 && masterLots > 0)
      lots = lots * (masterLots / s.baseMasterLots);
  } else if (s.mode === 1) {
    // Risk-% needs tick value (EA-reported specs when available); else fixed fallback.
    if (sizing && tickValue && tickValue > 0 && tickSize && tickSize > 0) {
      const pip = 0.0001; // approx; EA clamps to broker step anyway
      const onePip = (tickValue * pip) / tickSize;
      const riskUSD = Math.max(100, equity) * (s.riskPercent / 100.0);
      lots = onePip > 0 ? riskUSD / (100 * onePip) : s.fixedLots; // ownSLpips applied by caller scale
    } else {
      lots = s.fixedLots;
    }
  } else if (s.mode === 2) {
    const eq = Math.max(100, equity);
    lots = masterLots * (eq / s.baseEquity) * s.baseProRataRatio;
  } else if (s.mode === 3) {
    lots = masterLots * s.masterRatio;
  } else if (s.mode === 5) {
    lots = masterLots > 0 ? masterLots : s.fixedLots;
  }
  if (s.hardMaxLots > 0) lots = Math.min(lots, s.hardMaxLots);
  return Math.max(0.01, Math.round(lots * 100) / 100);
}

function masterOfComment(comment: string): number {
  const m = /^DC(\d+)/.exec((comment || "").trim());
  return m ? parseInt(m[1], 10) : 0;
}

export interface EngineInput {
  policy: RelayPolicy;
  nowMs: number;
  masters: MasterSignal[];
  journal: CopyRecord[]; // all records for this follower
  reported: FollowerPosition[];
  closedTickets: number[]; // local tickets closed since last sync (EA-tracked)
  balance: number;
  equity: number;
  specs?: { symbol: string; tickValue: number; tickSize: number }[];
}

export function decide(input: EngineInput): EngineResult {
  const { policy: p, nowMs, masters, journal, reported, closedTickets, balance, equity } = input;
  const res: EngineResult = {
    opens: [],
    closes: [],
    markClosed: [],
    adopted: [],
    stats: {
      masters: masters.length,
      openCopies: 0,
      skippedBelowMin: 0,
      skippedAboveMax: 0,
      skippedStale: 0,
      skippedCapacity: 0,
      equityStop: false,
      floating: 0,
    },
  };
  const masterByTicket = new Map(masters.map((m) => [m.ticket, m]));
  const closedSet = new Set(
    journal.filter((j) => j.status === "closed").map((j) => j.masterTicket)
  );
  const reportedByMaster = new Map<number, FollowerPosition>();
  for (const r of reported) {
    const mt = masterOfComment(r.comment);
    if (mt > 0) reportedByMaster.set(mt, r);
    res.stats.floating += (r.profit || 0) + (r.swap || 0) + (r.commission || 0);
  }
  const closedLocal = new Set(closedTickets || []);

  // 1. Reconcile journal-open records against the live scan.
  //    Anything journal-open but not reported is gone from the terminal:
  //    journal it closed (adopts EA-side soft exits too — the relay EA has
  //    no local exits, so unreported == closed outside our commands).
  const openCopies: CopyRecord[] = [];
  for (const j of journal) {
    if (j.status === "closed") continue;
    const live =
      reportedByMaster.get(j.masterTicket) ||
      (j.localTicket > 0
        ? reported.find((r) => r.ticket === j.localTicket)
        : undefined);
    if (live) {
      // Refresh material fields from live truth every sync so cutover-adopted
      // blanks/zeros (rep missing on first adoption) self-heal instead of
      // persisting forever in the journal and order history.
      const masterLots = masterByTicket.get(j.masterTicket)?.lots ?? j.masterLots;
      const symbol = ((live.symbol || j.symbol || "") as string).toUpperCase();
      const type = live.type || j.type;
      const localLots = live.lots > 0 ? live.lots : j.localLots;
      if (
        j.status === "pending-open" ||
        j.localTicket !== live.ticket ||
        symbol !== j.symbol ||
        type !== j.type ||
        masterLots !== j.masterLots ||
        localLots !== j.localLots
      )
        res.adopted.push({ masterTicket: j.masterTicket, localTicket: live.ticket });
      openCopies.push({ ...j, localTicket: live.ticket, status: "open", symbol, type, masterLots, localLots });
    } else if (j.status === "pending-open" && j.localTicket === 0) {
      openCopies.push(j); // command in flight, keep waiting
    } else {
      res.markClosed.push({
        masterTicket: j.masterTicket,
        reason:
          j.localTicket > 0 && closedLocal.has(j.localTicket)
            ? "reported closed by EA"
            : "closed outside EA",
      });
    }
  }
  // Adopt EA-reported DC positions the journal never saw (result POST lost, or
  // v1.09 cutover copies): open iff master still open, else close forever.
  for (const [mt, r] of reportedByMaster) {
    if (journal.some((j) => j.masterTicket === mt)) continue;
    if (masterByTicket.has(mt)) {
      res.adopted.push({ masterTicket: mt, localTicket: r.ticket });
      openCopies.push({
        followerAccountId: p.followerAccountId,
        masterTicket: mt,
        localTicket: r.ticket,
        symbol: r.symbol,
        type: r.type,
        masterLots: masterByTicket.get(mt)!.lots,
        localLots: r.lots,
        status: "open",
      });
    } else {
      res.markClosed.push({ masterTicket: mt, reason: "adopted but master gone" });
    }
  }
  res.stats.openCopies = openCopies.length;

  // 2. Equity stop: close-all, alert-only, never blocks new copies.
  if (p.equityStopPct > 0 && equity > 0 && res.stats.floating <= (-equity * p.equityStopPct) / 100) {
    res.stats.equityStop = true;
    for (const c of openCopies)
      res.closes.push({ masterTicket: c.masterTicket, localTicket: c.localTicket, reason: "EQUITY STOP" });
    return res; // exits only; new copies still evaluated below on next sync
  }

  // 3. Per-copy exits (server-side; relay EA has no local TP/SL).
  const exited = new Set<number>();
  for (const c of openCopies) {
    const live = reportedByMaster.get(c.masterTicket) || reported.find((r) => r.ticket === c.localTicket);
    const m = masterByTicket.get(c.masterTicket);
    if (!m && p.mirrorMasterClose) {
      res.closes.push({ masterTicket: c.masterTicket, localTicket: c.localTicket, reason: `mirror master closed #${c.masterTicket}` });
      exited.add(c.masterTicket);
      continue;
    }
    if (!live || !live.price || !live.openPrice) continue;
    const pip = pipSize(live.symbol);
    const dist = (live.type === "buy" ? live.price - live.openPrice : live.openPrice - live.price) / pip;
    const ageSec = Math.max(0, nowMs / 1000 - (live.openTime || nowMs / 1000));
    if (p.ownTPpips > 0 && dist >= p.ownTPpips) {
      res.closes.push({ masterTicket: c.masterTicket, localTicket: c.localTicket, reason: `soft TP +${p.ownTPpips}p` });
      exited.add(c.masterTicket);
    } else if (p.ownSLpips > 0 && ageSec >= 10 && dist <= -p.ownSLpips) {
      res.closes.push({ masterTicket: c.masterTicket, localTicket: c.localTicket, reason: `soft SL -${p.ownSLpips}p` });
      exited.add(c.masterTicket);
    } else if (p.maxHoldHours > 0 && ageSec > p.maxHoldHours * 3600) {
      res.closes.push({ masterTicket: c.masterTicket, localTicket: c.localTicket, reason: `time stop ${p.maxHoldHours}h` });
      exited.add(c.masterTicket);
    }
  }
  const stillOpen = openCopies.filter((c) => !exited.has(c.masterTicket));
  const openSymbols = new Set(stillOpen.map((c) => c.symbol.toUpperCase()));
  // NOTE (close/reopen same-ccy race): exited legs free their symbol slot in
  // the SAME response, so a master basket-reset (close #A + open #B same ccy
  // between 5s syncs) yields CLOSE #A + OPEN #B together. The sync route MUST
  // emit/execute CLOSEs before OPENs (CLOSE-before-OPEN invariant) — else the
  // follower briefly holds 2x same-symbol exposure and the OPEN consumes
  // margin before the CLOSE frees it. Never "reserve" the slot instead: the
  // 5s-delay alternative just lags the grid for no safety gain once ordering
  // is close-first.

  // 4. New copies. Journal (any status) is authoritative: closed stays closed,
  //    pending-open stays pending — never re-emit (v1.09 Bug 4 fix).
  //    A policy with no exposure guard at all (no leg cap, no equity stop) is
  //    the exact shape that let follower 11646258 reach 94 legs / 3.62 lots on
  //    2026-11-19 and get stopped out; refuse new opens until one is restored.
  const unbounded = p.maxConcurrent <= 0 && p.equityStopPct <= 0;
  const known = new Set(journal.map((j) => j.masterTicket));
  for (const m of masters) {
    if (known.has(m.ticket) || closedSet.has(m.ticket)) continue;
    const type = m.type.toLowerCase();
    if (type !== "buy" && type !== "sell") continue;
    if (m.lots < p.minMasterLots) { res.stats.skippedBelowMin++; continue; }
    if (p.maxMasterLots > 0 && m.lots > p.maxMasterLots) { res.stats.skippedAboveMax++; continue; }
    if (p.maxSignalAgeSec > 0 && nowMs - m.seenAt > p.maxSignalAgeSec * 1000) { res.stats.skippedStale++; continue; }
    const bl = p.symbolBlacklist.toLowerCase();
    if (bl && ("," + bl + ",").includes("," + m.symbol.toLowerCase() + ",")) continue;
    if (p.closeOnly || unbounded) { res.stats.skippedCapacity++; continue; }
    const sym = (m.symbol + (p.symbolSuffix || "")).toUpperCase();
    if (p.onePerSymbol && openSymbols.has(sym)) { res.stats.skippedCapacity++; continue; }
    const projected = stillOpen.length + res.opens.length;
    if (p.maxConcurrent > 0 && projected >= p.maxConcurrent) { res.stats.skippedCapacity++; continue; }
    const spec = (input.specs || []).find((s) => s.symbol.toUpperCase() === sym);
    res.opens.push({
      masterTicket: m.ticket,
      symbol: sym,
      type,
      lots: sizeLots(p.sizing, equity, balance, m.lots, spec?.tickValue, spec?.tickSize),
      maxSpreadPips: p.maxSpreadPips,
      slippage: p.slippage,
      reason: `master ${m.lots} lots in [${p.minMasterLots},${p.maxMasterLots}]`,
    });
    openSymbols.add(sym);
  }
  return res;
}
