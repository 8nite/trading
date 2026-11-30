/**
 * Central symbol alias registry.
 * Maps any known alias → canonical instrument name used in MongoDB and CSV loader.
 *
 * Add new aliases here; the rest of the stack picks them up automatically.
 */
const ALIASES = {
  // Gold
  XAUUSD:   'XAUUSD',
  GOLD:     'XAUUSD',
  GC:       'XAUUSD',
  XAU:      'XAUUSD',
  XAUSD:    'XAUUSD',
  GOLDUSD:  'XAUUSD',

  // Bitcoin
  BTCUSD:   'BTCUSD',
  BTC:      'BTCUSD',
  BITCOIN:  'BTCUSD',
  BTCUSDT:  'BTCUSD',
  BTCUSDTPERP: 'BTCUSD',

  // S&P 500 / US stock index
  USA500:      'USA500',
  US50:        'USA500',
  SPX500:      'USA500',
  SPX:         'USA500',
  SP500:       'USA500',
  ES:          'USA500',
  SPX500USD:   'USA500',
  USA500INDEX: 'USA500',  // legacy MongoDB import name

  // USD Index
  USDINDEX:      'USDINDEX',
  DX:            'USDINDEX',
  DXY:           'USDINDEX',
  DXUSD:         'USDINDEX',
  USDOLLARINDEX: 'USDINDEX',  // legacy MongoDB import name

  // WTI Crude Oil
  WTI:     'WTI',
  OIL:     'WTI',
  CRUDE:   'WTI',
  CL:      'WTI',
  USOIL:   'WTI',
  USCRUDE: 'WTI',
  WTI26:   'WTI26',   // 2026 sync file (live regime: 2026-04-01 → 2026-07-03)

  // Fast SPX500 slices for backtesting
  SPX500R:  'SPX500R',
  SPX2025:  'SPX2025',
  SPXSHOCK: 'SPXSHOCK',
  SPXMAY25: 'SPXMAY25',
  SPXWK:      'SPXWK',
  SPXPOST:    'SPXPOST',
  SPX2026BUL: 'SPX2026BUL',
  XAUMAY26:   'XAUMAY26',
  BTCMAY26:   'BTCMAY26',
  DXMAY26:    'DXMAY26',
  WTIMAY26:   'WTIMAY26',

  // H1 Aggregates
  BRENTH1: 'BRENTH1',

  // H1 Aggregates (for higher-timeframe strategy research)
  BTCUSDH1:  'BTCUSDH1',
  BTCH1:     'BTCUSDH1',
  DXUSDH1:   'USDINDEXH1',
  DXH1:      'USDINDEXH1',
  USDINDEXH1:'USDINDEXH1',
  DXYH1:     'USDINDEXH1',
};

/**
 * Resolve any symbol or alias to its canonical name.
 * Returns the input uppercased if no alias is found (graceful fallback).
 */
export function resolveSymbol(input) {
  if (!input) return null;
  const upper = input.toUpperCase().replace(/[^A-Z0-9]/g, '');
  return ALIASES[upper] ?? upper;
}

/** List all canonical instrument names (deduped). */
export function listCanonicalSymbols() {
  return [...new Set(Object.values(ALIASES))];
}

/** List all known aliases for a canonical symbol. */
export function listAliases(canonical) {
  const c = canonical.toUpperCase();
  return Object.entries(ALIASES)
    .filter(([, v]) => v === c)
    .map(([k]) => k);
}
