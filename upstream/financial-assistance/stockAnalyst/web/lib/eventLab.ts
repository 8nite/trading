export type TechnicalSignal = 'bullish' | 'bearish' | 'neutral';

export type EventLabUniverseRow = {
  symbol: string;
  name?: string;
  sector?: string;
  industry?: string;
  pe?: number;
  beta?: number;
  peg?: number;
  analysisScore?: number;
  suddenDeath?: boolean;
  technicalSignal?: TechnicalSignal;
  lastClose?: number;
  lastPriceDate?: string;
};

export type EventThemeMatch = {
  id: string;
  label: string;
  matchedKeywords: string[];
  strength: number;
  summary: string;
};

export type EventIdea = {
  symbol: string;
  name?: string;
  sector?: string;
  industry?: string;
  pe?: number;
  beta?: number;
  peg?: number;
  analysisScore?: number;
  technicalSignal: TechnicalSignal;
  lastClose?: number;
  lastPriceDate?: string;
  direction: 'long' | 'short' | 'watch';
  conviction: 'high' | 'medium' | 'low';
  scenarioFit: number;
  directionalScore: number;
  bullProbability: number;
  baseProbability: number;
  bearProbability: number;
  matchedThemes: string[];
  reasons: string[];
  risks: string[];
};

export type EventLabResponse = {
  narrative: string;
  mode: 'focus' | 'scan';
  detectedThemes: EventThemeMatch[];
  scannedSymbols: number;
  focusSymbols: string[];
  missingSymbols: string[];
  summary: string;
  topLongs: EventIdea[];
  topHedges: EventIdea[];
  watchlist: EventIdea[];
  ideas: EventIdea[];
  methodology: string[];
  generatedAt: string;
};

type ThemeDefinition = {
  id: string;
  label: string;
  summary: string;
  keywords: string[];
  positiveSectors?: string[];
  negativeSectors?: string[];
  positiveIndustries?: string[];
  negativeIndustries?: string[];
};

const THEMES: ThemeDefinition[] = [
  {
    id: 'rates_higher',
    label: 'Higher For Longer',
    summary: 'Hawkish rate expectations usually help banks and insurers while pressuring duration-heavy growth names and rate-sensitive sectors.',
    keywords: ['higher for longer', 'hawkish', 'rate hike', 'yields up', 'sticky inflation', 'inflation stays hot', 'fed stays restrictive'],
    positiveSectors: ['financial services'],
    negativeSectors: ['technology', 'real estate', 'utilities'],
    positiveIndustries: ['banks', 'insurance', 'capital markets', 'asset management'],
    negativeIndustries: ['reit', 'software', 'semiconductor'],
  },
  {
    id: 'rates_lower',
    label: 'Rate Cuts / Easing',
    summary: 'Easier policy typically supports long-duration growth, REITs, and utilities while compressing bank net interest tailwinds.',
    keywords: ['rate cut', 'cuts rates', 'dovish', 'easing', 'lower yields', 'fed pivots', 'pause rates'],
    positiveSectors: ['technology', 'real estate', 'utilities'],
    negativeSectors: ['financial services'],
    positiveIndustries: ['software', 'semiconductor', 'reit', 'renewable utilities'],
    negativeIndustries: ['banks', 'insurance'],
  },
  {
    id: 'ai_capex',
    label: 'AI Capex Surge',
    summary: 'Accelerating AI and data-center spend tends to benefit semis, software infrastructure, power equipment, and related suppliers.',
    keywords: [
      'ai spending',
      'ai capex',
      'data center',
      'data-center',
      'gpu demand',
      'gpu',
      'hyperscaler',
      'server demand',
      'server spending',
      'inference demand',
      'llm demand',
      'cloud capex',
    ],
    positiveSectors: ['technology', 'industrials', 'utilities', 'energy'],
    positiveIndustries: ['semiconductor', 'software - infrastructure', 'electrical equipment', 'computer hardware', 'semiconductor equipment'],
    negativeIndustries: ['business services'],
  },
  {
    id: 'oil_spike',
    label: 'Oil / Energy Spike',
    summary: 'Higher crude or natural-gas prices usually help energy producers and hurt fuel-sensitive transport and consumer names.',
    keywords: ['oil spike', 'crude surge', 'opec cut', 'energy shock', 'gas prices jump', 'brent above', 'supply disruption'],
    positiveSectors: ['energy'],
    negativeSectors: ['consumer cyclical', 'industrials'],
    positiveIndustries: ['oil & gas', 'exploration', 'midstream', 'oilfield services'],
    negativeIndustries: ['airlines', 'trucking', 'transportation', 'specialty chemicals'],
  },
  {
    id: 'trade_war',
    label: 'Tariffs / Trade Friction',
    summary: 'Tariffs and export controls tend to pressure globally exposed manufacturers, semis, autos, and import-heavy retailers.',
    keywords: ['tariff', 'trade war', 'export control', 'sanction', 'import duty', 'china tension', 'supply chain shock', 'export ban'],
    negativeSectors: ['technology', 'industrials', 'consumer cyclical', 'basic materials'],
    positiveIndustries: ['aerospace & defense'],
    negativeIndustries: ['semiconductor', 'auto manufacturers', 'apparel retail', 'farm & heavy construction machinery', 'electronic components'],
  },
  {
    id: 'cybersecurity',
    label: 'Cybersecurity Shock',
    summary: 'A large cyber event usually pulls spend toward security software and infrastructure vendors.',
    keywords: ['cyberattack', 'ransomware', 'data breach', 'security breach', 'zero-day', 'critical vulnerability', 'cyber incident'],
    positiveSectors: ['technology'],
    positiveIndustries: ['software - infrastructure', 'information technology services', 'software - application'],
  },
  {
    id: 'defense',
    label: 'Defense Spend',
    summary: 'Military escalation or higher defense budgets generally support aerospace and defense suppliers.',
    keywords: ['defense spending', 'military buildup', 'missile', 'conflict escalates', 'nato spending', 'weapons order'],
    positiveSectors: ['industrials'],
    positiveIndustries: ['aerospace & defense'],
    negativeIndustries: ['airlines', 'travel services'],
  },
  {
    id: 'consumer_slowdown',
    label: 'Consumer Slowdown',
    summary: 'A weak consumer usually favors defensive staples and discount formats while pressuring discretionary retail and travel.',
    keywords: ['consumer weakens', 'spending slowdown', 'recession risk', 'layoffs rise', 'unemployment jumps', 'soft landing fades', 'demand weakens'],
    positiveSectors: ['consumer defensive', 'healthcare', 'utilities'],
    negativeSectors: ['consumer cyclical', 'financial services', 'industrials', 'real estate'],
    positiveIndustries: ['discount stores', 'grocery stores'],
    negativeIndustries: ['travel services', 'restaurants', 'apparel retail', 'lodging', 'homebuilding'],
  },
];

const themeById = new Map(THEMES.map((theme) => [theme.id, theme]));

const clamp = (value: number, min: number, max: number) => Math.min(max, Math.max(min, value));

const normalizeText = (value?: string) =>
  (value ?? '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();

const lower = (value?: string) => normalizeText(value);

const uniq = (values: string[]) => Array.from(new Set(values));

const softmax = (values: number[]) => {
  const max = Math.max(...values);
  const exps = values.map((value) => Math.exp(value - max));
  const total = exps.reduce((sum, value) => sum + value, 0);
  return exps.map((value) => value / total);
};

const formatThemeReason = (label: string, kind: 'sector' | 'industry', value: string, direction: 'positive' | 'negative') =>
  direction === 'positive'
    ? `${label}: ${kind} match with ${value}`
    : `${label}: ${kind} is on the pressure side of this scenario (${value})`;

const collectKeywordHits = (text: string, keywords: string[]) =>
  keywords.filter((keyword) => text.includes(normalizeText(keyword)));

const collectNeedleMatches = (haystack: string, needles: string[]) =>
  needles.filter((needle) => haystack.includes(normalizeText(needle)));

const getTechnicalTilt = (signal: TechnicalSignal) => {
  if (signal === 'bullish') return 0.1;
  if (signal === 'bearish') return -0.1;
  return 0;
};

const getQualityTilt = (analysisScore?: number) => {
  if (typeof analysisScore !== 'number' || !Number.isFinite(analysisScore)) return 0;
  if (analysisScore >= 30) return 0.26;
  if (analysisScore >= 20) return 0.18;
  if (analysisScore >= 10) return 0.1;
  if (analysisScore >= 5) return 0.04;
  if (analysisScore <= 0) return -0.08;
  return 0;
};

const getValuationTilt = (pe?: number, peg?: number) => {
  let tilt = 0;
  if (typeof pe === 'number' && Number.isFinite(pe)) {
    if (pe > 0 && pe < 20) tilt += 0.04;
    if (pe > 45) tilt -= 0.04;
  }
  if (typeof peg === 'number' && Number.isFinite(peg)) {
    if (peg > 0 && peg < 1.5) tilt += 0.05;
    if (peg > 3) tilt -= 0.05;
  }
  return tilt;
};

const getRiskTilt = (beta?: number) => {
  if (typeof beta !== 'number' || !Number.isFinite(beta)) return 0;
  if (beta > 1.8) return -0.04;
  if (beta < 1.1) return 0.02;
  return 0;
};

export const detectEventThemes = (narrative: string): EventThemeMatch[] => {
  const text = lower(narrative);
  return THEMES.map((theme) => {
    const matchedKeywords = collectKeywordHits(text, theme.keywords);
    if (matchedKeywords.length === 0) return null;
    return {
      id: theme.id,
      label: theme.label,
      matchedKeywords: uniq(matchedKeywords),
      strength: clamp(0.7 + matchedKeywords.length * 0.12, 0.7, 1.2),
      summary: theme.summary,
    } satisfies EventThemeMatch;
  })
    .filter((match): match is EventThemeMatch => Boolean(match))
    .sort((a, b) => b.matchedKeywords.length - a.matchedKeywords.length);
};

const evaluateRow = (row: EventLabUniverseRow, themeMatches: EventThemeMatch[], focusMode: boolean): EventIdea => {
  const reasons: string[] = [];
  const risks: string[] = [];
  let exposure = 0;

  const sectorText = lower(row.sector);
  const industryText = lower(row.industry);

  for (const match of themeMatches) {
    const theme = themeById.get(match.id);
    if (!theme) continue;

    const positiveIndustryMatches = collectNeedleMatches(industryText, theme.positiveIndustries ?? []);
    const positiveSectorMatches = collectNeedleMatches(sectorText, theme.positiveSectors ?? []);
    const negativeIndustryMatches = collectNeedleMatches(industryText, theme.negativeIndustries ?? []);
    const negativeSectorMatches = collectNeedleMatches(sectorText, theme.negativeSectors ?? []);

    if (positiveIndustryMatches.length > 0) {
      exposure += 0.45 * match.strength;
      reasons.push(formatThemeReason(match.label, 'industry', positiveIndustryMatches[0]!, 'positive'));
    }
    if (positiveSectorMatches.length > 0) {
      exposure += 0.28 * match.strength;
      reasons.push(formatThemeReason(match.label, 'sector', positiveSectorMatches[0]!, 'positive'));
    }
    if (negativeIndustryMatches.length > 0) {
      exposure -= 0.45 * match.strength;
      reasons.push(formatThemeReason(match.label, 'industry', negativeIndustryMatches[0]!, 'negative'));
    }
    if (negativeSectorMatches.length > 0) {
      exposure -= 0.28 * match.strength;
      reasons.push(formatThemeReason(match.label, 'sector', negativeSectorMatches[0]!, 'negative'));
    }
  }

  exposure = clamp(exposure, -0.9, 0.9);

  const technicalSignal: TechnicalSignal = row.technicalSignal ?? 'neutral';
  const technicalTilt = getTechnicalTilt(technicalSignal);
  const qualityTilt = getQualityTilt(row.analysisScore);
  const valuationTilt = getValuationTilt(row.pe, row.peg);
  const riskTilt = getRiskTilt(row.beta);
  const relevancePenalty = themeMatches.length > 0 && Math.abs(exposure) < 0.05 ? (focusMode ? -0.04 : -0.1) : 0;
  const directionalScore = clamp(exposure * 0.72 + technicalTilt + qualityTilt + valuationTilt + riskTilt + relevancePenalty, -1, 1);
  const scenarioFit = clamp(
    Math.abs(exposure) * 0.85 +
      Math.max(0, qualityTilt + technicalTilt + valuationTilt) * 0.55 +
      (themeMatches.length === 0 ? 0.2 : 0),
    0,
    1,
  );

  if (typeof row.analysisScore === 'number' && row.analysisScore >= 20) {
    reasons.push(`High existing quality score (${row.analysisScore.toFixed(1)})`);
  } else if (typeof row.analysisScore === 'number' && row.analysisScore <= 0) {
    risks.push(`Weak existing quality score (${row.analysisScore.toFixed(1)})`);
  }

  if (technicalSignal === 'bullish') {
    reasons.push('Current technicals are bullish');
  } else if (technicalSignal === 'bearish') {
    risks.push('Current technicals are bearish');
  }

  if (typeof row.peg === 'number' && row.peg > 0 && row.peg < 1.5) {
    reasons.push(`Reasonable PEG (${row.peg.toFixed(2)})`);
  } else if (typeof row.peg === 'number' && row.peg > 3) {
    risks.push(`Rich PEG (${row.peg.toFixed(2)})`);
  }

  if (typeof row.beta === 'number' && row.beta > 1.8) {
    risks.push(`High beta (${row.beta.toFixed(2)}) increases scenario volatility`);
  }

  if (!(typeof row.lastClose === 'number' && Number.isFinite(row.lastClose) && row.lastClose > 0)) {
    risks.push('No recent local price found');
  }

  if (themeMatches.length > 0 && Math.abs(exposure) < 0.08) {
    risks.push('The narrative is not a clean sector or industry fit for this name');
  }

  const [bullProbability, baseProbability, bearProbability] = softmax([
    directionalScore * 2.8 + (technicalSignal === 'bullish' ? 0.25 : 0),
    0.95 - Math.abs(directionalScore) * 1.55,
    -directionalScore * 2.8 + (technicalSignal === 'bearish' ? 0.25 : 0),
  ]);

  const absScore = Math.abs(directionalScore);
  const direction: EventIdea['direction'] =
    directionalScore >= 0.22 ? 'long' : directionalScore <= -0.22 ? 'short' : 'watch';
  const conviction: EventIdea['conviction'] =
    absScore >= 0.55 ? 'high' : absScore >= 0.32 ? 'medium' : 'low';

  return {
    symbol: row.symbol,
    name: row.name,
    sector: row.sector,
    industry: row.industry,
    pe: row.pe,
    beta: row.beta,
    peg: row.peg,
    analysisScore: row.analysisScore,
    technicalSignal,
    lastClose: row.lastClose,
    lastPriceDate: row.lastPriceDate,
    direction,
    conviction,
    scenarioFit,
    directionalScore,
    bullProbability,
    baseProbability,
    bearProbability,
    matchedThemes: themeMatches.map((theme) => theme.label),
    reasons: uniq(reasons).slice(0, 4),
    risks: uniq(risks).slice(0, 4),
  };
};

const sectorSummary = (ideas: EventIdea[]) =>
  uniq(
    ideas
      .map((idea) => idea.sector)
      .filter((sector): sector is string => typeof sector === 'string' && sector.trim().length > 0),
  )
    .slice(0, 3)
    .join(', ');

export const buildEventLabResponse = (
  narrative: string,
  rows: EventLabUniverseRow[],
  focusSymbols: string[],
  missingSymbols: string[],
  maxIdeas: number,
): EventLabResponse => {
  const detectedThemes = detectEventThemes(narrative);
  const focusMode = focusSymbols.length > 0;
  const evaluated = rows
    .map((row) => evaluateRow(row, detectedThemes, focusMode))
    .sort((a, b) => b.directionalScore - a.directionalScore);

  const focusOrder = new Map(focusSymbols.map((symbol, index) => [symbol, index]));
  const ideas = focusMode
    ? [...evaluated].sort((a, b) => (focusOrder.get(a.symbol) ?? 999) - (focusOrder.get(b.symbol) ?? 999))
    : evaluated.slice(0, Math.max(maxIdeas * 2, 12));

  const topLongs = [...evaluated]
    .filter((idea) => idea.direction === 'long')
    .slice(0, maxIdeas);
  const topHedges = [...evaluated]
    .filter((idea) => idea.direction === 'short')
    .sort((a, b) => a.directionalScore - b.directionalScore)
    .slice(0, maxIdeas);
  const watchlist = [...evaluated]
    .filter((idea) => idea.direction === 'watch')
    .sort((a, b) => b.scenarioFit - a.scenarioFit)
    .slice(0, Math.min(maxIdeas, 6));

  const summary =
    detectedThemes.length === 0
      ? 'No clear macro or event theme was detected. This run leans on your existing quality and technical stack, so treat it as a ranked watchlist rather than a true event simulation.'
      : `Detected ${detectedThemes.map((theme) => theme.label).join(', ')}. Long ideas skew toward ${sectorSummary(topLongs) || 'matched sectors'}, while hedges or avoids skew toward ${sectorSummary(topHedges) || 'the names most exposed to the downside of this narrative'}.`;

  return {
    narrative,
    mode: focusMode ? 'focus' : 'scan',
    detectedThemes,
    scannedSymbols: rows.length,
    focusSymbols,
    missingSymbols,
    summary,
    topLongs,
    topHedges,
    watchlist,
    ideas,
    methodology: [
      'Detect scenario themes from the narrative using deterministic keyword matching.',
      'Score sector and industry alignment against the local stock universe.',
      'Blend that event fit with your app`s existing analysis score, technical signal, and simple valuation/risk nudges.',
      'Route only the long side into paper trading; hedges stay as research output.',
    ],
    generatedAt: new Date().toISOString(),
  };
};
