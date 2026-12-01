"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { BACKEND_URL } from "@/lib/backend-url";

type Forecast = {
  date: string; menu_item_id: string; menu_item_name: string;
  sample_days: number; expected: number | null; low: number | null; high: number | null;
  already_booked: number; confidence: "insufficient_data" | "limited" | "baseline" | "trained_model";
  availability_verified: boolean;
  excluded_censored_days: number;
  validation: { evaluated_days: number; mae: number | null; last_day_mae: number | null };
  prediction_method: "weekday_baseline" | "trained_model";
  trend: "rising" | "falling" | "steady" | "not_enough_data";
  recent_series: { date: string; portions: number }[];
  story: string;
  model_evaluation: { sample_days: number; selected: boolean; reason: string;
    holdout_days: number; holdout_baseline_mae: number | null; holdout_model_mae: number | null };
};
type FoodLog = {
  menu_item_id: string; menu_item_name: string; service_date: string;
  prepared_portions: number; unsold_portions: number; discarded_portions: number; sold_out: boolean;
  was_offered: boolean | null;
};
type Anomaly = {
  date: string; actual: number; expected: number; z_score: number;
  direction: "spike" | "drop"; menu_item_id: string; menu_item_name: string;
};
type Planning = {
  method: string; updated_at: string; history_offered_days: number; upcoming_slot_days: string[];
  menu_items: { id: string; name: string }[]; forecasts: Forecast[]; logs: FoodLog[];
  review_total: number; review_records: { service_date: string; menu_item_id: string;
    menu_item_name: string; confirmed_portions: number }[];
  anomalies: Anomaly[];
  measured: { logged_days: number; prepared_portions: number; unsold_portions: number;
    discarded_portions: number; sold_out_dish_days: number };
};

const todayMYT = () => new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Kuala_Lumpur", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());

export default function FoodPlanning() {
  const [data, setData] = useState<Planning | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [itemId, setItemId] = useState("");
  const [serviceDate, setServiceDate] = useState(todayMYT);
  const [prepared, setPrepared] = useState(0);
  const [unsold, setUnsold] = useState(0);
  const [discarded, setDiscarded] = useState(0);
  const [soldOut, setSoldOut] = useState(false);
  const [wasOffered, setWasOffered] = useState<"" | "yes" | "no">("");

  const load = useCallback(async () => {
    const token = localStorage.getItem("token");
    if (!token) { setError("Please sign in again."); setLoading(false); return; }
    try {
      const response = await fetch(`${BACKEND_URL}/merchants/me/food-planning`, {
        headers: { Authorization: `Bearer ${token}` }, cache: "no-store",
      });
      if (!response.ok) throw new Error(`Could not load food planning (${response.status}).`);
      const next: Planning = await response.json();
      setData(next);
      setItemId(previous => previous || next.menu_items[0]?.id || "");
      setError("");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not load food planning.");
    } finally { setLoading(false); }
  }, []);

  useEffect(() => {
    const initial = window.setTimeout(() => void load(), 0);
    const timer = window.setInterval(() => { if (!document.hidden) void load(); }, 20000);
    return () => { window.clearTimeout(initial); window.clearInterval(timer); };
  }, [load]);

  function selectExisting(menuItemId: string, date: string) {
    setItemId(menuItemId); setServiceDate(date);
    const existing = data?.logs.find(row => row.menu_item_id === menuItemId && row.service_date === date);
    setPrepared(existing?.prepared_portions || 0);
    setUnsold(existing?.unsold_portions || 0);
    setDiscarded(existing?.discarded_portions || 0);
    setSoldOut(existing?.sold_out || false);
    setWasOffered(existing?.was_offered === true ? "yes" : existing?.was_offered === false ? "no" : "");
    setMessage("");
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!itemId) return;
    if (!wasOffered) { setError("Confirm whether this dish was offered on that date."); return; }
    if (unsold + discarded > prepared) {
      setError("Unsold and discarded portions cannot exceed prepared portions."); return;
    }
    setSaving(true); setError(""); setMessage("");
    try {
      const response = await fetch(`${BACKEND_URL}/merchants/me/food-planning/${itemId}`, {
        method: "PUT", headers: { "Content-Type": "application/json", Authorization: `Bearer ${localStorage.getItem("token")}` },
        body: JSON.stringify({ service_date: serviceDate, was_offered: wasOffered === "yes", prepared_portions: prepared,
          unsold_portions: unsold, discarded_portions: discarded, sold_out: soldOut }),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Could not save this record.");
      setMessage("Daily food record saved.");
      await load();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not save this record.");
    } finally { setSaving(false); }
  }

  return <section className="space-y-5" aria-label="Food planning">
    <div className="rounded-2xl border border-orange-200 bg-gradient-to-r from-orange-50 to-amber-50 p-5">
      <h2 className="mt-1 text-2xl font-bold text-slate-900">Prepare with real data</h2>
      <p className="mt-2 text-sm text-slate-600">Record what you prepared and what remained. Demand estimates use your confirmed orders on days you offered pickup slots.</p>
    </div>
    {error && <p role="alert" className="rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700">{error}</p>}
    {message && <p role="status" className="rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-sm text-emerald-800">{message}</p>}
    {loading && <p className="text-sm text-slate-500">Loading planning data…</p>}
    {data && <>
      <p className="text-xs font-medium text-slate-500">Measured entries from the last 30 days</p>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3">
        {([
          ["Days logged", data.measured.logged_days], ["Portions prepared", data.measured.prepared_portions],
          ["Unsold", data.measured.unsold_portions], ["Discarded", data.measured.discarded_portions],
          ["Discarded share", data.measured.prepared_portions ? `${Math.round(100 * data.measured.discarded_portions / data.measured.prepared_portions)}%` : "—"],
          ["Sold-out dish days", data.measured.sold_out_dish_days],
        ] as const).map(([label, value], index) => <div key={label} className={`rounded-2xl border p-4 ${["border-sky-200 bg-sky-50", "border-violet-200 bg-violet-50", "border-amber-200 bg-amber-50", "border-rose-200 bg-rose-50", "border-teal-200 bg-teal-50", "border-indigo-200 bg-indigo-50"][index]}`}>
          <p className="text-xs font-medium text-slate-600">{label}</p><p className="mt-2 text-2xl font-bold text-slate-900">{value}</p>
        </div>)}
      </div>
      {data.anomalies.length > 0 && <div className="rounded-2xl border border-fuchsia-200 bg-fuchsia-50/60 p-5">
        <h3 className="font-bold text-slate-900">Unusual days worth a second look</h3>
        <p className="mt-1 text-xs text-slate-600">Days in the last 30 where a dish's confirmed orders were far from what the days before it would suggest -- a planning flag, not a verdict. Compare against what you remember happening that day.</p>
        <div className="mt-3 space-y-2">{data.anomalies.map(row => <div key={`${row.date}-${row.menu_item_id}`} className="flex items-center justify-between gap-3 rounded-xl border border-fuchsia-100 bg-white p-3 text-xs">
          <div className="min-w-0"><strong className="text-slate-900">{row.menu_item_name}</strong><span className="ml-2 text-slate-500">{row.date}</span></div>
          <div className="flex items-center gap-2 text-right">
            <span className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${row.direction === "spike" ? "bg-emerald-100 text-emerald-700" : "bg-red-100 text-red-700"}`}>{row.direction === "spike" ? "▲ spike" : "▼ drop"}</span>
            <span className="text-slate-600">{row.actual} actual vs ~{row.expected} expected (z={row.z_score})</span>
          </div>
        </div>)}</div>
      </div>}
      {data.review_total > 0 && <div className="rounded-2xl border border-amber-200 bg-amber-50 p-5">
        <h3 className="font-bold text-slate-900">Food records to review ({data.review_total})</h3>
        <p className="mt-1 text-xs text-slate-600">These dishes had a pickup day but no preparation record. Check whether each dish was actually offered; do not enter zero sales for an unavailable dish.</p>
        <div className="mt-3 flex flex-wrap gap-2">{data.review_records.slice(0, 10).map(row => <button key={`${row.service_date}-${row.menu_item_id}`} type="button"
          onClick={() => { selectExisting(row.menu_item_id, row.service_date); document.getElementById("daily-food-record")?.scrollIntoView({ behavior: "smooth", block: "center" }); }}
          className="rounded-lg border border-amber-300 bg-white px-3 py-2 text-left text-xs text-slate-800 hover:bg-amber-100">
          {row.service_date} · {row.menu_item_name}{row.confirmed_portions > 0 ? ` · ${row.confirmed_portions} confirmed` : ""}
        </button>)}</div>
        {data.review_total > 10 && <p className="mt-2 text-xs text-slate-600">Showing 10, with confirmed orders first. Save a record to see the next ones.</p>}
      </div>}
      <form id="daily-food-record" onSubmit={save} className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <h3 className="font-bold text-slate-900">Daily food record</h3>
        <p className="mt-1 text-xs text-slate-500">Unsold means still available at closing. Discarded means thrown away. Keep these counts separate. Today&apos;s entry can be edited after closing; record measured counts rather than guesses.</p>
        <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <label className="text-sm font-medium text-slate-700">Dish<select required value={itemId} onChange={e => selectExisting(e.target.value, serviceDate)} className="mt-1 w-full rounded-xl border p-2.5"><option value="">Choose a dish</option>{data.menu_items.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
          <label className="text-sm font-medium text-slate-700">Date<input required type="date" max={todayMYT()} value={serviceDate} onChange={e => selectExisting(itemId, e.target.value)} className="mt-1 w-full rounded-xl border p-2.5" /></label>
          <label className="text-sm font-medium text-slate-700">Was this dish offered?<select required value={wasOffered} onChange={e => { const choice = e.target.value as "yes" | "no"; setWasOffered(choice); if (choice === "no") { setPrepared(0); setUnsold(0); setDiscarded(0); setSoldOut(false); } }} className="mt-1 w-full rounded-xl border p-2.5"><option value="">Choose an answer</option><option value="yes">Yes, customers could order it</option><option value="no">No, it was unavailable</option></select></label>
          {([["Prepared", prepared, setPrepared], ["Unsold", unsold, setUnsold], ["Discarded", discarded, setDiscarded]] as const).map(([label, value, setter]) => <label key={label} className="text-sm font-medium text-slate-700">{label} portions<input required disabled={wasOffered !== "yes"} type="number" min="0" max="10000" value={value} onChange={e => setter(Number(e.target.value))} className="mt-1 w-full rounded-xl border p-2.5 disabled:bg-slate-100" /></label>)}
          <label className="flex items-center gap-2 self-end rounded-xl border p-2.5 text-sm font-medium text-slate-700"><input type="checkbox" disabled={wasOffered !== "yes"} checked={soldOut} onChange={e => setSoldOut(e.target.checked)} />Sold out today</label>
        </div>
        <button disabled={saving || !itemId} className="mt-4 rounded-xl bg-orange-700 px-5 py-2.5 text-sm font-semibold text-white disabled:opacity-50">{saving ? "Saving…" : "Save daily record"}</button>
      </form>
      <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <h3 className="font-bold text-slate-900">Upcoming pickup day estimates</h3>
        <p className="mt-1 text-xs text-slate-500">{data.method} Based on {data.history_offered_days} past offered days. Confirmed portions form the minimum.</p>
        {data.upcoming_slot_days.length === 0 ? <p className="mt-4 text-sm text-slate-500">Create future pickup slots to see planning estimates.</p> :
          <div className="mt-4 max-h-[32rem] space-y-3 overflow-auto">{data.forecasts.map(row => {
            const peak = Math.max(1, ...row.recent_series.map(point => point.portions));
            const trendBadge = ({ rising: ["📈 Rising", "bg-emerald-50 text-emerald-700"], falling: ["📉 Falling", "bg-red-50 text-red-700"],
              steady: ["➡️ Steady", "bg-slate-100 text-slate-600"], not_enough_data: null } as const)[row.trend];
            return <div key={`${row.date}-${row.menu_item_id}`} className="rounded-xl border border-slate-100 p-3 text-sm">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="min-w-0"><strong className="text-slate-900">{row.menu_item_name}</strong><span className="ml-2 text-slate-500">{row.date}</span></div>
                <div className="flex items-center gap-2">
                  {trendBadge && <span className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${trendBadge[1]}`}>{trendBadge[0]}</span>}
                  <span className="font-semibold text-orange-800">{row.expected === null ? "Not enough history" : `${row.low}–${row.high} portions`}</span>
                </div>
              </div>
              {/* Plain-language read of the same numbers the badge and range above come
                  from -- the point of this line is giving a merchant one sentence they
                  can act on without parsing MAE figures or sample-day counts. */}
              <p className="mt-2 text-slate-700">{row.story}</p>
              {row.recent_series.length > 1 && <div className="mt-2 flex items-end gap-0.5" aria-hidden="true">
                {row.recent_series.map((point, index) => <span key={point.date} title={`${point.date}: ${point.portions}`}
                  className={`w-2.5 rounded-t ${index === row.recent_series.length - 1 ? "bg-orange-500" : "bg-orange-200"}`}
                  style={{ height: `${Math.max(3, (point.portions / peak) * 24)}px` }} />)}
                <span className="ml-1 text-[10px] text-slate-400">last {row.recent_series.length} comparable days</span>
              </div>}
              <details className="mt-2"><summary className="cursor-pointer text-xs font-semibold text-orange-700">Show the numbers behind this</summary>
                <p className="mt-1 text-xs text-slate-500">{row.prediction_method === "trained_model" ? "Trained weekday/trend model" : "Weekday baseline"} · {row.already_booked} confirmed · {row.sample_days} comparable days{row.excluded_censored_days > 0 ? ` · ${row.excluded_censored_days} sold-out days excluded` : ""}{!row.availability_verified ? " · past dish availability unverified" : ""}</p>
                {row.model_evaluation.sample_days < 70 ? <p className="text-xs text-slate-500">Model needs 70 verified, uncapped dish days; {row.model_evaluation.sample_days} available.</p> :
                  <p className="text-xs text-slate-500">Later holdout: model error {row.model_evaluation.holdout_model_mae} vs baseline {row.model_evaluation.holdout_baseline_mae} portions across {row.model_evaluation.holdout_days} days.{!row.model_evaluation.selected ? " Baseline kept because it validated as well or better." : ""}</p>}
                {row.prediction_method === "weekday_baseline" && row.validation.evaluated_days > 0 && <p className="text-xs text-slate-500">Baseline walk-forward error: {row.validation.mae} portions across {row.validation.evaluated_days} test days.</p>}
              </details>
            </div>;
          })}</div>}
        <p className="mt-3 text-xs text-slate-500">These are decision aids, not automatic stock limits. A limited or missing history needs merchant judgment.</p>
      </div>
      {data.logs.length > 0 && <details className="rounded-2xl border border-slate-200 bg-white p-5"><summary className="cursor-pointer font-semibold text-slate-900">Recent food records</summary><div className="mt-3 space-y-2">{data.logs.map(row => <button key={`${row.service_date}-${row.menu_item_id}`} type="button" onClick={() => selectExisting(row.menu_item_id, row.service_date)} className="block w-full rounded-lg border p-2 text-left text-sm hover:bg-orange-50">{row.service_date} · {row.menu_item_name} · {row.was_offered === false ? "not offered" : `${row.prepared_portions} prepared · ${row.unsold_portions} unsold · ${row.discarded_portions} discarded`}{row.sold_out ? " · sold out" : ""}</button>)}</div></details>}
    </>}
  </section>;
}
