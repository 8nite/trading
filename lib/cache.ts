// Request-scoped memoization. Wraps upstream fetchers in React cache() so that
// a single page render (which calls getHealth + getActionItems + getPnlRollup +
// section data) only hits each upstream ONCE per request.
// Fallback: plain memo when React.cache is unavailable (e.g. called from route handler).

import { cache } from "react";
import { getMT4Health, getMT4Signals, getMT4Positions, getMT4DecisionInsights } from "./mt4";
import { getHSISummary, getHSITrades } from "./hsi";
import { getStocksSummary } from "./stocks";
import { getFundOverview, getNewsScoreSummary, getEquityCurve, getNews, isMongoConfigured, getFundPositions, getSameDayRoundTrips } from "./mongo";
import { getQuality } from "./dataquality";
import { getExposure } from "./exposure";
import { getMarketReport } from "./market";
import { getSocialSummary, getSocialTradeState, getDecisionTraces } from "./social";
import { getHsiSocialSummary } from "./hsi-social";
import { getPolymarketSummary, getPolymarketLiveSummary, getPolymarketLivePnl, getPolymarketMirrorSummary, getPolymarketPaperTrades } from "./polymarket";
import { getFmMiroFishRuns, getFmMiroFishStatus } from "./fm-mirofish";

export const cachedMT4Health = cache(() => getMT4Health());
export const cachedMT4Signals = cache((limit: number, status?: string, symbol?: string) => getMT4Signals({ limit, status, symbol }));
export const cachedMT4Positions = cache(() => getMT4Positions());
export const cachedMT4DecisionInsights = cache(() => getMT4DecisionInsights());
export const cachedHSISummary = cache(() => getHSISummary());
export const cachedHSITrades = cache((days: number, limit: number) => getHSITrades({ days, limit }));
export const cachedStocksSummary = cache(() => getStocksSummary());
export const cachedFundOverview = cache(() => getFundOverview());
export const cachedNewsScoreSummary = cache(() => getNewsScoreSummary());
export const cachedEquityCurve = cache((days?: number) => getEquityCurve(days));
export const cachedNewsLatest = cache(() => isMongoConfigured() ? getNews({ limit: 1 }) : Promise.resolve([]));
export const cachedNewsWire = cache(() => isMongoConfigured() ? getNews({ limit: 5 }) : Promise.resolve([]));
export const cachedFundPositions = cache(() => isMongoConfigured() ? getFundPositions() : Promise.resolve([]));
export const cachedQuality = cache(() => getQuality());
export const cachedExposure = cache(() => getExposure());
export const cachedMarketReport = cache(() => getMarketReport());
export const cachedSocialSummary = cache(() => isMongoConfigured() ? getSocialSummary() : Promise.resolve(null));
export const cachedSocialTradeState = cache(() => isMongoConfigured() ? getSocialTradeState() : Promise.resolve(null));
export const cachedDecisionTraces = cache((limit: number, system?: string) => isMongoConfigured() ? getDecisionTraces(limit, system) : Promise.resolve([]));
export const cachedHsiSocialSummary = cache(() => isMongoConfigured() ? getHsiSocialSummary() : Promise.resolve(null));
export const cachedSameDayRoundTrips = cache((days: number = 14) => isMongoConfigured() ? getSameDayRoundTrips(days) : Promise.resolve([]));
export const cachedPolymarketSummary = cache(() => getPolymarketSummary());
export const cachedPolymarketLiveSummary = cache(() => getPolymarketLiveSummary());
export const cachedPolymarketLivePnl = cache(() => getPolymarketLivePnl());
export const cachedPolymarketMirrorSummary = cache(() => getPolymarketMirrorSummary());
export const cachedPolymarketPaperTrades = cache(() => getPolymarketPaperTrades());
export const cachedFmMirofishStatus = cache(() => isMongoConfigured() ? getFmMiroFishStatus().catch(() => null) : Promise.resolve(null));
export const cachedFmMirofishRuns = cache(() => isMongoConfigured() ? getFmMiroFishRuns(14, 10).catch(() => []) : Promise.resolve([]));
