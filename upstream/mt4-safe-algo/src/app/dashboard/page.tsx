"use client";

import { useEffect, useState } from "react";
import { format } from "date-fns";

interface Trade {
  ticket: number;
  symbol: string;
  type: string;
  lots: number;
  openPrice: number;
  stopLoss: number;
  takeProfit: number;
  openTime: string;
  profit: number;
}

interface RelayCopy {
  masterTicket: number;
  localTicket?: number;
  symbol?: string;
  type?: string;
  status?: string;
  closeReason?: string;
}

interface RelayCmd {
  id: string;
  action: string;
  masterTicket?: number;
  localTicket?: number;
  symbol?: string;
  lots?: number;
  reason?: string;
}

interface RelayFollower {
  config: {
    followerAccountId: number;
    masterAccountId: number;
    enabled: boolean;
    dryRun: boolean;
    minMasterLots: number;
    maxMasterLots: number;
    maxSignalAgeSec: number;
    ownTPpips: number;
    ownSLpips: number;
    maxHoldHours: number;
    onePerSymbol: boolean;
    maxConcurrent: number;
    equityStopPct: number;
    sizing?: { mode: number };
  };
  account: { balance: number; equity: number; lastUpdate?: string } | null;
  openCopies: RelayCopy[];
  recentClosed: RelayCopy[];
  pendingCommands: RelayCmd[];
}

interface RelayStatus {
  followers?: RelayFollower[];
}

export default function Dashboard() {
  const [trades, setTrades] = useState<Trade[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [relay, setRelay] = useState<RelayStatus | null>(null);

  useEffect(() => {
    const fetchTrades = async () => {
      try {
        const response = await fetch("/api/trades");
        const data = await response.json();

        if (data.error) {
          setError(data.error);
          setTrades([]);
        } else {
          setTrades(data.trades || []);
          setError(null);
        }
      } catch (error) {
        console.error("Error fetching trades:", error);
        setError("Failed to fetch trades");
        setTrades([]);
      } finally {
        setLoading(false);
      }
    };

    fetchTrades();
    const interval = setInterval(fetchTrades, 5000); // Update every 5 seconds

    const fetchRelay = async () => {
      try {
        const r = await fetch("/api/relay/status?all=1");
        setRelay(await r.json());
      } catch {
        /* relay section stays empty */
      }
    };
    fetchRelay();
    const relayInterval = setInterval(fetchRelay, 15000);

    return () => {
      clearInterval(interval);
      clearInterval(relayInterval);
    };
  }, []);

  if (error) {
    return (
      <div className="container mx-auto px-4 py-8">
        <div className="bg-red-50 border-l-4 border-red-400 p-4">
          <div className="flex">
            <div className="flex-shrink-0">
              <svg
                className="h-5 w-5 text-red-400"
                viewBox="0 0 20 20"
                fill="currentColor"
              >
                <path
                  fillRule="evenodd"
                  d="M10 18a8 8 0 100-16 8 8 0 000 16zM8.707 7.293a1 1 0 00-1.414 1.414L8.586 10l-1.293 1.293a1 1 0 101.414 1.414L10 11.414l1.293 1.293a1 1 0 001.414-1.414L11.414 10l1.293-1.293a1 1 0 00-1.414-1.414L10 8.586 8.707 7.293z"
                  clipRule="evenodd"
                />
              </svg>
            </div>
            <div className="ml-3">
              <p className="text-sm text-red-700">{error}</p>
            </div>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="container mx-auto px-4 py-8">
      <h1 className="text-3xl font-bold mb-6">Trading Dashboard</h1>

      {loading ? (
        <div className="flex justify-center items-center h-64">
          <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-blue-500"></div>
        </div>
      ) : trades.length === 0 ? (
        <div className="bg-white rounded-lg shadow p-6 text-center">
          <p className="text-gray-500">No open trades at the moment</p>
        </div>
      ) : (
        <div className="overflow-x-auto bg-white rounded-lg shadow">
          <table className="min-w-full divide-y divide-gray-200">
            <thead className="bg-gray-50">
              <tr>
                <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
                  Ticket
                </th>
                <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
                  Symbol
                </th>
                <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
                  Type
                </th>
                <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
                  Lots
                </th>
                <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
                  Open Price
                </th>
                <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
                  Stop Loss
                </th>
                <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
                  Take Profit
                </th>
                <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
                  Open Time
                </th>
                <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
                  Profit
                </th>
              </tr>
            </thead>
            <tbody className="bg-white divide-y divide-gray-200">
              {trades.map((trade) => (
                <tr key={trade.ticket}>
                  <td className="px-6 py-4 whitespace-nowrap text-sm font-medium text-gray-900">
                    {trade.ticket}
                  </td>
                  <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-500">
                    {trade.symbol}
                  </td>
                  <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-500">
                    <span
                      className={`px-2 inline-flex text-xs leading-5 font-semibold rounded-full ${
                        trade.type.toLowerCase() === "buy"
                          ? "bg-green-100 text-green-800"
                          : "bg-red-100 text-red-800"
                      }`}
                    >
                      {trade.type.toUpperCase()}
                    </span>
                  </td>
                  <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-500">
                    {trade.lots}
                  </td>
                  <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-500">
                    {trade.openPrice}
                  </td>
                  <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-500">
                    {trade.stopLoss}
                  </td>
                  <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-500">
                    {trade.takeProfit}
                  </td>
                  <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-500">
                    {format(new Date(trade.openTime), "yyyy-MM-dd HH:mm:ss")}
                  </td>
                  <td
                    className={`px-6 py-4 whitespace-nowrap text-sm font-medium ${
                      trade.profit >= 0 ? "text-green-600" : "text-red-600"
                    }`}
                  >
                    {trade.profit.toFixed(2)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* DeepCopy relay: server-side copy engine oversight (read-only).
          Policy edits need the API key — e.g.:
          curl -X PUT mt4.nexvision.cc/api/relay/config -H 'X-API-Key: $KEY'
            -d '{"accountId":11646258,"patch":{"dryRun":false}}' */}
      <h2 className="text-2xl font-bold mt-10 mb-4">DeepCopy Relay</h2>
      {!relay || !relay.followers || relay.followers.length === 0 ? (
        <div className="bg-white rounded-lg shadow p-6 text-center">
          <p className="text-gray-500">No relay followers yet (first EA sync seeds the config)</p>
        </div>
      ) : (
        relay.followers.map((f: RelayFollower) => (
          <div key={f.config.followerAccountId} className="bg-white rounded-lg shadow p-6 mb-4">
            <div className="flex flex-wrap gap-4 items-baseline mb-3">
              <span className="text-lg font-semibold">Follower {f.config.followerAccountId}</span>
              <span className="text-sm text-gray-500">→ master {f.config.masterAccountId}</span>
              <span className={`px-2 text-xs leading-5 font-semibold rounded-full ${f.config.enabled ? "bg-green-100 text-green-800" : "bg-gray-100 text-gray-500"}`}>
                {f.config.enabled ? "ENABLED" : "DISABLED"}
              </span>
              {f.config.dryRun && (
                <span className="px-2 text-xs leading-5 font-semibold rounded-full bg-yellow-100 text-yellow-800">
                  DRY-RUN (shadow, EA gets no commands)
                </span>
              )}
              {f.account && (
                <span className="text-sm text-gray-500 ml-auto">
                  bal {Number(f.account.balance).toFixed(2)} / eq {Number(f.account.equity).toFixed(2)}
                  {f.account.lastUpdate && ` · ${format(new Date(f.account.lastUpdate), "MM-dd HH:mm:ss")}`}
                </span>
              )}
            </div>
            <p className="text-xs text-gray-500 mb-3">
              lots [{f.config.minMasterLots}, {f.config.maxMasterLots}] · age ≤ {f.config.maxSignalAgeSec}s ·
              TP {f.config.ownTPpips}p / SL {f.config.ownSLpips}p · hold ≤ {f.config.maxHoldHours}h ·
              1/sym {String(f.config.onePerSymbol)} · max {f.config.maxConcurrent} · eq-stop {f.config.equityStopPct}% ·
              sizing m{f.config.sizing?.mode}
            </p>
            <div className="grid md:grid-cols-2 gap-4">
              <div>
                <h3 className="font-semibold text-sm mb-1">Open copies ({f.openCopies?.length ?? 0})</h3>
                {(f.openCopies?.length ?? 0) === 0 ? (
                  <p className="text-xs text-gray-400">none</p>
                ) : (
                  <table className="min-w-full text-xs">
                    <tbody>
                      {f.openCopies.map((c: RelayCopy) => (
                        <tr key={c.masterTicket} className="border-t">
                          <td className="py-1 pr-2">M#{c.masterTicket} → #{c.localTicket || "…"}</td>
                          <td className="py-1 pr-2">{c.symbol} {c.type}</td>
                          <td className="py-1">{c.status}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
              <div>
                <h3 className="font-semibold text-sm mb-1">Pending commands ({f.pendingCommands?.length ?? 0})</h3>
                {(f.pendingCommands?.length ?? 0) === 0 ? (
                  <p className="text-xs text-gray-400">none</p>
                ) : (
                  <table className="min-w-full text-xs">
                    <tbody>
                      {f.pendingCommands.map((c: RelayCmd) => (
                        <tr key={c.id} className="border-t">
                          <td className="py-1 pr-2 font-mono">{c.action}</td>
                          <td className="py-1 pr-2">M#{c.masterTicket}{c.localTicket ? ` → #${c.localTicket}` : ""}</td>
                          <td className="py-1 pr-2">{c.symbol} {c.lots ? `${c.lots} lots` : ""}</td>
                          <td className="py-1 text-gray-500">{c.reason}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
                <h3 className="font-semibold text-sm mt-3 mb-1">Recent closed ({f.recentClosed?.length ?? 0})</h3>
                {(f.recentClosed?.length ?? 0) === 0 ? (
                  <p className="text-xs text-gray-400">none</p>
                ) : (
                  <table className="min-w-full text-xs">
                    <tbody>
                      {f.recentClosed.slice(0, 10).map((c: RelayCopy) => (
                        <tr key={c.masterTicket} className="border-t">
                          <td className="py-1 pr-2">M#{c.masterTicket} → #{c.localTicket}</td>
                          <td className="py-1 text-gray-500">{c.closeReason}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            </div>
          </div>
        ))
      )}
    </div>
  );
}
