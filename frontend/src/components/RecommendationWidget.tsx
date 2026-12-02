"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { BACKEND_URL } from "@/lib/backend-url";
import { isDisplayableFood } from "@/lib/menu-visibility";
import { customerPrice, offerIsActive } from "@/lib/promotions";
import { EMPTY_FILTERS, matchesFilters, metadata, type DiscoveryItem, type DiscoveryMerchant, type MenuFilters } from "@/lib/menu-filters";
import { parseMenuDescription, getMenuCustomizationPolicy } from "@/lib/menu-customizations";
import OfferPrice from "./OfferPrice";

// "RM5 & Below" was dropped -- feedback was that it isn't actually a price
// point campus customers shop by, so it wasn't earning its spot as a tab.
const TABS = [
  ["all", "🍽️", "Browse all"], ["deals", "🏷️", "Deals & Discounts"],
  ["value", "✨", "Best Value"], ["budget", "💰", "Under RM10"],
  ["not-spicy", "🌱", "Not Spicy"],
  ["popular", "⭐", "Campus Favourites"],
];
const control = "rounded-xl border border-slate-200 bg-white px-3 py-2.5 text-sm text-slate-700 outline-none focus:border-orange-500 focus:ring-2 focus:ring-orange-100";

export default function RecommendationWidget({ items, merchants, onViewItem, onAddToCart, loading }: {
  items: DiscoveryItem[]; merchants: DiscoveryMerchant[]; onViewItem?: (item: DiscoveryItem) => void;
  onAddToCart: (item: DiscoveryItem) => void; loading: boolean;
}) {
  const [open, setOpen] = useState(false);
  // Default to the curated "Campus Favourites" tab, not "Browse all" -- opening
  // this to every available dish from every stall at once (can be 100+ cards)
  // is exactly the "so much" complaint. "Browse all" is still there as a tab
  // for anyone who does want the full catalog.
  const [tab, setTab] = useState("popular");
  const [filters, setFilters] = useState<MenuFilters>(EMPTY_FILTERS);
  const [sort, setSort] = useState("popular");
  const [visibleCount, setVisibleCount] = useState(6);
  const [popular, setPopular] = useState<{ id: string; quantity: number }[]>([]);
  const [pickupIds, setPickupIds] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [loadingRanks, setLoadingRanks] = useState(true);
  const [retry, setRetry] = useState(0);
  const [clock, setClock] = useState(() => Date.now());
  const [showFilters, setShowFilters] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    // Signed-in customers get a personalized ranking (the backend blends in
    // their own order history); logged-out visitors still get the plain
    // campus-popularity ranking exactly as before. The endpoint itself decides
    // -- this just passes the token along when one exists.
    const token = typeof window !== "undefined" ? localStorage.getItem("token") : null;
    Promise.all([
      fetch(`${BACKEND_URL}/recommendations/items?limit=100`, { signal: controller.signal, cache: "no-store", headers: token ? { Authorization: `Bearer ${token}` } : undefined }),
      fetch(`${BACKEND_URL}/recommendations/pickup-availability`, { signal: controller.signal, cache: "no-store" }),
    ]).then(async ([ranks, slots]) => {
      if (!ranks.ok || !slots.ok) throw new Error("Popularity or pickup filters could not refresh. Other menu filters are still available.");
      const [ranked, ids] = await Promise.all([ranks.json(), slots.json()]);
      if (!controller.signal.aborted) { setPopular(ranked); setPickupIds(ids); setError(""); }
    }).catch((e) => { if (!controller.signal.aborted) setError(e.message); })
      .finally(() => { if (!controller.signal.aborted) setLoadingRanks(false); });
    const timer = setInterval(() => setClock(Date.now()), 15000);
    const refresh = setInterval(() => { if (!document.hidden) setRetry((r) => r + 1); }, 60000);
    return () => { controller.abort(); clearInterval(timer); clearInterval(refresh); };
  }, [open, retry]);

  useEffect(() => {
    if (!showFilters) return;
    const node = dialog.current;
    node?.showModal();
    const previous = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => { node?.close(); document.body.style.overflow = previous; };
  }, [showFilters]);

  const available = useMemo(() => items.filter((item) => item.is_available && isDisplayableFood(item)).map((item) => customerPrice(item, clock)), [items, clock]);
  const categories = [...new Set(available.map((item) => metadata(item, "Category")).filter(Boolean))].sort();
  const locations = [...new Set(merchants.map((m) => m.location || "").filter(Boolean))].sort();
  const ranked = new Map(popular.map((item) => [item.id, item.quantity]));
  // Drinks are priced on a totally different scale from food (a RM4 drink and a
  // RM4 main aren't comparable), so they'd otherwise skew "cheapest food" math
  // and quietly pad out "Under RM10" with drinks instead of actual meals.
  const isBeverageItem = (item: DiscoveryItem) => getMenuCustomizationPolicy(item.name, item.description).isBeverage;
  const isComboItem = (item: DiscoveryItem) => metadata(item, "Category") === "Set Meals / Combos" || /\bcombo\b/i.test(`${item.name} ${item.description || ""}`);
  const foodPrices = available.filter((item) => !isBeverageItem(item)).map((item) => Number(item.price)).sort((a, b) => a - b);
  // Stricter cutoff (15th percentile, not 25th) and food-only, so "Best Value"
  // doesn't fill up with everyday-priced dishes just because they're cheaper
  // than an unrelated drink. Combo/set-meal items also qualify up to the median
  // food price -- a RM5 roti + egg combo is a legitimate deal even if it's not
  // in the cheapest 15% outright.
  const valueCutoff = foodPrices[Math.max(0, Math.ceil(foodPrices.length * .15) - 1)] || 0;
  const medianFoodPrice = foodPrices[Math.floor(foodPrices.length / 2)] || 0;
  const filtered = available.filter((item) => {
    const spice = metadata(item, "Spiciness").toLowerCase();
    const beverage = isBeverageItem(item);
    const tabMatches = tab === "all" || tab === "deals" && offerIsActive(item.promotion)
      || tab === "value" && !beverage && (item.price <= valueCutoff || isComboItem(item) && item.price <= medianFoodPrice)
      || tab === "budget" && !beverage && item.price < 10
      || tab === "popular" && ranked.has(item.id)
      || tab === "not-spicy" && ["non-spicy", "non spicy", "not spicy"].includes(spice);
    return tabMatches && matchesFilters(item, filters, merchants, pickupIds);
  }).sort((a, b) => {
    if (sort === "low") return a.price - b.price || a.name.localeCompare(b.name);
    if (sort === "high") return b.price - a.price || a.name.localeCompare(b.name);
    if (sort === "discount") {
      const saving = (i: DiscoveryItem) => offerIsActive(i.promotion) ? 1 - i.price / (i.original_price || i.price) : 0;
      return saving(b) - saving(a) || a.price - b.price;
    }
    return (ranked.get(b.id) || 0) - (ranked.get(a.id) || 0) || a.price - b.price || a.name.localeCompare(b.name);
  });
  const update = <K extends keyof MenuFilters>(key: K, value: MenuFilters[K]) => { setVisibleCount(6); setFilters((f) => ({ ...f, [key]: value })); };
  const toggle = (key: "categories" | "merchants" | "dietary", value: string) => update(key, filters[key].includes(value) ? filters[key].filter((v) => v !== value) : [...filters[key], value]);
  const chips: { label: string; remove: () => void }[] = [];
  if (filters.query) chips.push({ label: `Search: ${filters.query}`, remove: () => update("query", "") });
  if (filters.min) chips.push({ label: `From RM${filters.min}`, remove: () => update("min", "") });
  if (filters.max) chips.push({ label: `Up to RM${filters.max}`, remove: () => update("max", "") });
  for (const key of ["categories", "merchants", "dietary"] as const) for (const value of filters[key]) chips.push({ label: key === "merchants" ? merchants.find((m) => m.id === value)?.name || value : value, remove: () => toggle(key, value) });
  if (filters.location) chips.push({ label: filters.location, remove: () => update("location", "") });
  if (filters.spice) chips.push({ label: { not: "Not spicy", mild: "Mild", spicy: "Spicy" }[filters.spice] || filters.spice, remove: () => update("spice", "") });
  for (const [key, label] of [["deals", "Discounts only"], ["customizable", "Spice choices"], ["pickup", "Pickup available"]] as const) if (filters[key]) chips.push({ label, remove: () => update(key, false) });
  const checkGroup = (label: string, key: "categories" | "merchants" | "dietary", entries: { value: string; label: string }[]) => <fieldset className="space-y-2"><legend className="mb-2 text-sm font-bold">{label}</legend><div className="flex flex-wrap gap-2">{entries.map((entry) => <label key={entry.value} className={`flex items-center gap-2 rounded-lg border px-3 py-2 text-xs ${filters[key].includes(entry.value) ? "border-orange-300 bg-orange-50 text-orange-800" : "border-slate-200"}`}><input type="checkbox" checked={filters[key].includes(entry.value)} onChange={() => toggle(key, entry.value)} />{entry.label}</label>)}</div></fieldset>;

  return <section className="overflow-hidden rounded-2xl border border-orange-200 bg-white shadow-sm">
    <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} className="flex w-full items-center justify-between gap-4 bg-gradient-to-r from-orange-600 to-amber-500 px-5 py-5 text-left text-white sm:px-6">
      <span><span className="block text-lg font-bold">Recommended For You</span><span className="mt-1 block text-sm text-orange-50">Find your next meal, your way</span></span>
      <span className="rounded-xl border border-white/30 bg-white/20 px-4 py-2 text-sm font-bold">{open ? "Close ▲" : "Explore ▼"}</span>
    </button>
    {open && <div className="space-y-4 p-4 sm:p-6">
      <div className="flex gap-2 overflow-x-auto pb-2" aria-label="Meal discovery categories">{TABS.map(([key, icon, label]) => <button key={key} type="button" aria-pressed={tab === key} onClick={() => { setTab(key); setVisibleCount(6); }} className={`shrink-0 rounded-full border px-4 py-2.5 text-sm font-semibold ${tab === key ? "border-orange-600 bg-orange-600 text-white shadow-sm" : "border-slate-200 text-slate-600 hover:bg-orange-50"}`}>{icon} {label}</button>)}</div>
      <div className="flex flex-wrap gap-2">
        <label className="min-w-40 flex-1"><span className="sr-only">Search dishes or stalls</span><input type="search" value={filters.query} onChange={(e) => update("query", e.target.value)} placeholder="Search dishes or stalls…" className={`${control} w-full`} /></label>
        <button type="button" className={`${control} font-semibold`} onClick={() => setShowFilters(true)}>Filters{chips.length ? ` (${chips.length})` : ""}</button>
        <label><span className="sr-only">Sort dishes</span><select value={sort} onChange={(e) => { setSort(e.target.value); setVisibleCount(6); }} className={control}><option value="popular">Most popular</option><option value="low">Price: low to high</option><option value="high">Price: high to low</option><option value="discount">Largest % discount</option></select></label>
      </div>
      {chips.length > 0 && <div className="flex flex-wrap items-center gap-2">{chips.map((chip, i) => <button key={`${chip.label}:${i}`} type="button" onClick={chip.remove} aria-label={`Remove ${chip.label} filter`} className="rounded-full bg-orange-50 px-3 py-1.5 text-xs font-semibold text-orange-800">{chip.label} ×</button>)}<button type="button" onClick={() => { setFilters(EMPTY_FILTERS); setVisibleCount(6); }} className="text-xs font-semibold text-slate-600 underline">Clear filters</button></div>}
      {error && <p role="status" className="rounded-lg bg-amber-50 p-3 text-xs text-amber-800">{error} <button type="button" onClick={() => setRetry((r) => r + 1)} className="font-bold underline">Retry</button></p>}
      <p className="text-xs text-slate-500">{tab === "value" ? `Best Value: food dishes at or below RM${valueCutoff.toFixed(2)} (the cheapest 15%), plus combo/set deals priced at or below the median. Drinks aren't counted.` : tab === "budget" ? "Food dishes under RM10. Drinks are priced separately and aren't counted here." : tab === "popular" ? "Ranked by how many students actually ordered each dish in the last 30 days, plus your own order history if you're signed in." : tab === "deals" ? "Active merchant discounts. Final prices are checked again at checkout." : "Filter available dishes by what matters to you."}</p>
      <p role="status" className="text-sm font-semibold text-slate-700">{loading || tab === "popular" && loadingRanks ? "Loading dishes…" : `${Math.min(filtered.length, visibleCount)} of ${filtered.length} dishes shown`}</p>
      {!loading && !filtered.length && <div className="rounded-2xl bg-orange-50/60 p-8 text-center"><p className="font-bold">No matching dishes yet</p><p className="mt-2 text-sm text-slate-500">Try another category or widen your filters.</p><button type="button" className="mt-4 rounded-xl bg-orange-600 px-4 py-2 text-sm font-semibold text-white" onClick={() => { setFilters(EMPTY_FILTERS); setVisibleCount(6); setTab("all"); }}>Show all dishes</button></div>}
      {!loading && filtered.length > 0 && <>
        <p className="text-xs text-slate-500">Swipe or scroll sideways to explore dishes.</p>
        <div role="region" aria-label="Recommended dishes" tabIndex={0} className="menu-scrollbar flex snap-x snap-proximity gap-3 overflow-x-auto overscroll-x-contain px-1 pb-4 pt-1 focus-visible:outline-2 focus-visible:outline-orange-600">
          {filtered.slice(0, visibleCount).map((item) => <article key={item.id} className="flex w-[min(440px,92%)] shrink-0 snap-start overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
            <button type="button" onClick={() => onViewItem?.(item)} aria-label={`View ${item.name}`} className="w-[30%] shrink-0 bg-orange-50 focus-visible:outline-2 focus-visible:outline-orange-600">
              {item.image_url ? <img src={item.image_url.startsWith("/") ? BACKEND_URL + item.image_url : item.image_url} alt={item.name} loading="lazy" className="h-full min-h-40 w-full object-cover" /> : <span className="px-2 text-xs text-orange-800">View dish</span>}
            </button>
            <div className="flex min-w-0 flex-1 flex-col p-3 sm:p-4">
              <button type="button" onClick={() => onViewItem?.(item)} className="text-left focus-visible:outline-2 focus-visible:outline-orange-600">
                <span className="block truncate text-xs font-semibold text-orange-700">{merchants.find((m) => m.id === item.merchant_id)?.name || "Campus stall"}</span>
                <span className="mt-1 block text-sm font-bold text-slate-900">{item.name}</span>
                <span className="mt-1 block line-clamp-2 text-xs leading-relaxed text-slate-500">{parseMenuDescription(item.description).description || "View dish details and options."}</span>
              </button>
              <div className="mt-2 flex flex-wrap gap-1">
                {offerIsActive(item.promotion) && <span className="max-w-full truncate rounded-md bg-orange-50 px-2 py-1 text-[10px] font-semibold text-orange-800">{item.promotion!.name}</span>}
                {ranked.has(item.id) && <span className="rounded-md bg-slate-50 px-2 py-1 text-[10px] text-slate-600">{ranked.get(item.id)} ordered recently</span>}
              </div>
              <div className="mt-auto flex flex-wrap items-center justify-between gap-2 pt-3"><OfferPrice item={item} /><button type="button" onClick={() => onAddToCart(item)} aria-label={`Customise ${item.name}`} className="min-h-11 rounded-xl bg-orange-600 px-3 py-2 text-xs font-bold text-white hover:bg-orange-700">Customise</button></div>
            </div>
          </article>)}
        </div>
      </>}
      {!loading && filtered.length > visibleCount && <button type="button" onClick={() => setVisibleCount((count) => count + 6)} className="mx-auto block rounded-xl border border-orange-200 bg-orange-50 px-6 py-3 text-sm font-semibold text-orange-800 hover:bg-orange-100">Show more</button>}
    </div>}
    {showFilters && <dialog ref={dialog} aria-labelledby="discovery-filter-title" onCancel={() => setShowFilters(false)} onClose={() => setShowFilters(false)} onClick={(e) => { if (e.target === e.currentTarget) setShowFilters(false); }} className="fixed inset-x-0 bottom-0 top-auto m-0 max-h-[90dvh] w-full max-w-none overflow-y-auto rounded-t-3xl border-0 bg-white p-0 text-slate-900 shadow-2xl backdrop:bg-black/50 md:inset-y-0 md:left-auto md:right-0 md:max-h-screen md:w-[440px] md:rounded-none">
      <div className="sticky top-0 z-10 flex items-center justify-between border-b bg-white p-5"><h2 id="discovery-filter-title" className="text-lg font-bold">Find your meal</h2><button autoFocus type="button" aria-label="Close filters" onClick={() => setShowFilters(false)} className="rounded-full bg-slate-100 px-3 py-1.5 text-xl">×</button></div>
      <div className="space-y-6 p-5">
        <fieldset><legend className="mb-2 text-sm font-bold">Budget (RM)</legend><div className="grid grid-cols-2 gap-2"><label className="text-xs">Minimum<input type="number" min="0" step="0.5" value={filters.min} onChange={(e) => update("min", e.target.value)} className={`${control} mt-1 w-full`} /></label><label className="text-xs">Maximum<input type="number" min="0" step="0.5" value={filters.max} onChange={(e) => update("max", e.target.value)} className={`${control} mt-1 w-full`} /></label></div>{filters.min && filters.max && Number(filters.min) > Number(filters.max) && <p role="alert" className="mt-2 text-xs text-red-600">Maximum must be at least the minimum.</p>}</fieldset>
        {checkGroup("Food categories", "categories", categories.map((v) => ({ value: v, label: v })))}
        {checkGroup("Stalls", "merchants", merchants.map((m) => ({ value: m.id, label: m.name })))}
        <label className="block text-sm font-bold">Location<select value={filters.location} onChange={(e) => update("location", e.target.value)} className={`${control} mt-2 w-full`}><option value="">All locations</option>{locations.map((v) => <option key={v}>{v}</option>)}</select></label>
        <label className="block text-sm font-bold">Dish spiciness<select value={filters.spice} onChange={(e) => update("spice", e.target.value)} className={`${control} mt-2 w-full`}><option value="">Any spiciness</option><option value="not">Not spicy</option><option value="mild">Mild</option><option value="spicy">Spicy</option></select></label>
        {checkGroup("Dietary preferences", "dietary", ["Halal", "Vegetarian", "Vegan", "Gluten-Free"].map((v) => ({ value: v, label: v })))}
        <p className="text-xs text-slate-500">Dietary and spice filters use merchant-declared menu attributes. Items without that information won’t match.</p>
        <div className="space-y-3">{([["deals", "Active discounts only"], ["customizable", "Spice customisation available"], ["pickup", "Upcoming pickup slots available"]] as const).map(([key, label]) => <label key={key} className="flex items-center gap-2 text-sm"><input type="checkbox" checked={filters[key]} onChange={(e) => update(key, e.target.checked)} />{label}</label>)}</div>
      </div>
      <div className="sticky bottom-0 flex items-center gap-3 border-t bg-white p-5"><button type="button" onClick={() => { setFilters(EMPTY_FILTERS); setVisibleCount(6); }} className="rounded-xl border px-4 py-3 text-sm font-semibold">Reset</button><button type="button" onClick={() => setShowFilters(false)} className="flex-1 rounded-xl bg-orange-600 px-4 py-3 text-sm font-bold text-white">Show {filtered.length} dishes</button></div>
    </dialog>}
  </section>;
}
