"use client";

import { useCallback, useEffect, useState } from "react";
import { BACKEND_URL } from "@/lib/backend-url";

type DayDemand = { date: string; expected_portions: number; low: number; high: number; dish_count: number };
type TrendRow = { merchant_name: string; menu_item_name: string; date: string; trend: "rising" | "falling"; expected: number; story: string };
type AnomalyRow = {
  merchant_name: string; menu_item_name: string; date: string; actual: number;
  expected: number; z_score: number; direction: "spike" | "drop";
};
type Overview = {
  updated_at: string; method: string; merchants_included: number;
  demand_by_day: DayDemand[]; trending_up: TrendRow[]; trending_down: TrendRow[]; anomalies: AnomalyRow[];
  measured: { logged_days: number; prepared_portions: number; unsold_portions: number; discarded_portions: number; sold_out_dish_days: number };
};

// Campus-wide roll-up of the same per-merchant forecasts every merchant
// already sees on their own planning page -- this is the ML "smarter
// food-demand forecasting" priority at the level an admin actually plans at
// (the whole campus on a given day), not one stall at a time.
export default function CampusDemandOverview() {
  const [data, setData] = useState<Overview | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    try {
      const token = localStorage.getItem("token");
      if (!token) { setError("Please sign in again."); setLoading(false); return; }
      const response = await fetch(`${BACKEND_URL}/admin/food-planning/overview`, {
        headers: { Authorization: `Bearer ${token}` }, cache: "no-store",
      });
      if (!response.ok) throw new Error(`Could not load the campus demand overview (${response.status}).`);
      setData(await response.json());
      setError("");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not load the campus demand overview.");
    } finally { setLoading(false); }
  }, []);

  useEffect(() => {
    void load();
    const timer = setInterval(() => { if (!document.hidden) void load(); }, 30000);
    return () => clearInterval(timer);
  }, [load]);

  const peak = Math.max(1, ...(data?.demand_by_day.map((d) => d.expected_portions) ?? [0]));

  return <section className="rounded-2xl border border-teal-200 bg-white p-5 shadow-sm sm:p-6" aria-label="Campus-wide demand forecast">
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div>
        <p className="text-xs font-bold uppercase tracking-widest text-teal-700">Campus-wide forecast</p>
        <h2 className="mt-1 text-xl font-bold text-slate-900">Expected demand across all stalls</h2>
        <p className="mt-1 text-xs text-slate-500">{data ? `${data.method} Across ${data.merchants_included} active stall(s).` : "Loading…"}</p>
      </div>
      <button type="button" onClick={() => { setLoading(true); void load(); }} className="rounded-xl border px-4 py-2 text-sm font-semibold text-teal-700">Refresh</button>
    </div>
    {error && <p role="alert" className="mt-3 rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700">{error}</p>}
    {loading && <p className="mt-3 text-sm text-slate-500">Loading campus forecast…</p>}
    {data && <>
      {data.demand_by_day.length === 0 ? <p className="mt-4 text-sm text-slate-500">No upcoming pickup days with enough history to forecast yet.</p> : <>
        <div className="mt-5 flex items-end gap-3 overflow-x-auto pb-2">
          {data.demand_by_day.map((day) => <div key={day.date} className="flex min-w-[4.5rem] flex-col items-center gap-1">
            <span className="text-xs font-bold text-slate-700">{Math.round(day.expected_portions)}</span>
            <div className="w-8 rounded-t bg-teal-500" style={{ height: `${Math.max(6, (day.expected_portions / peak) * 96)}px` }} title={`${day.low}–${day.high} portions across ${day.dish_count} dishes`} />
            <span className="text-[10px] text-slate-500">{new Date(day.date).toLocaleDateString("en-MY", { weekday: "short", day: "numeric" })}</span>
          </div>)}
        </div>
        <p className="mt-2 text-xs text-slate-500">Expected total orders across every stall's dishes, by pickup day. Hover a bar for its planning range and dish count.</p>
      </>}
      <div className="mt-6 grid gap-4 sm:grid-cols-2">
        <div>
          <h3 className="text-sm font-bold text-slate-900">📈 Trending up campus-wide</h3>
          {data.trending_up.length === 0 ? <p className="mt-2 text-xs text-slate-500">Nothing showing a clear rise yet.</p> : <ul className="mt-2 space-y-2">
            {data.trending_up.map((row) => <li key={`${row.merchant_name}-${row.menu_item_name}-${row.date}`} className="rounded-xl border border-emerald-100 bg-emerald-50/60 p-3 text-xs">
              <p className="font-semibold text-slate-900">{row.menu_item_name} <span className="font-normal text-slate-500">· {row.merchant_name}</span></p>
              <p className="mt-1 text-slate-600">{row.story}</p>
            </li>)}
          </ul>}
        </div>
        <div>
          <h3 className="text-sm font-bold text-slate-900">📉 Trending down campus-wide</h3>
          {data.trending_down.length === 0 ? <p className="mt-2 text-xs text-slate-500">Nothing showing a clear drop yet.</p> : <ul className="mt-2 space-y-2">
            {data.trending_down.map((row) => <li key={`${row.merchant_name}-${row.menu_item_name}-${row.date}`} className="rounded-xl border border-red-100 bg-red-50/60 p-3 text-xs">
              <p className="font-semibold text-slate-900">{row.menu_item_name} <span className="font-normal text-slate-500">· {row.merchant_name}</span></p>
              <p className="mt-1 text-slate-600">{row.story}</p>
            </li>)}
          </ul>}
        </div>
      </div>
      <div className="mt-6">
        <h3 className="text-sm font-bold text-slate-900">🔎 Unusual days campus-wide</h3>
        {data.anomalies.length === 0 ? <p className="mt-2 text-xs text-slate-500">Nothing flagged as unusual in the last 30 days.</p> : <ul className="mt-2 space-y-2">
          {data.anomalies.map((row) => <li key={`${row.merchant_name}-${row.menu_item_name}-${row.date}`} className="flex items-center justify-between gap-3 rounded-xl border border-fuchsia-100 bg-fuchsia-50/60 p-3 text-xs">
            <div className="min-w-0"><span className="font-semibold text-slate-900">{row.menu_item_name}</span> <span className="text-slate-500">· {row.merchant_name} · {row.date}</span></div>
            <div className="flex items-center gap-2 text-right">
              <span className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${row.direction === "spike" ? "bg-emerald-100 text-emerald-700" : "bg-red-100 text-red-700"}`}>{row.direction === "spike" ? "▲ spike" : "▼ drop"}</span>
              <span className="text-slate-600">{row.actual} actual vs ~{row.expected} expected (z={row.z_score})</span>
            </div>
          </li>)}
        </ul>}
        <p className="mt-2 text-xs text-slate-500">Each dish's own verified history compared to itself, day by day -- a planning flag worth checking against what actually happened, not a verdict.</p>
      </div>
      <div className="mt-6 grid grid-cols-2 gap-3 md:grid-cols-5">
        {([
          ["Stalls included", data.merchants_included], ["Days logged (30d)", data.measured.logged_days],
          ["Prepared", data.measured.prepared_portions], ["Unsold", data.measured.unsold_portions],
          ["Discarded", data.measured.discarded_portions],
        ] as const).map(([label, value]) => <div key={label} className="rounded-xl border border-slate-200 bg-slate-50 p-3">
          <p className="text-[11px] font-medium text-slate-500">{label}</p><p className="mt-1 text-lg font-bold text-slate-900">{value}</p>
        </div>)}
      </div>
      <p className="mt-4 text-xs text-slate-500">A planning aid for campus-wide staffing and logistics, not automatic stock limits for any one stall.</p>
    </>}
  </section>;
}
