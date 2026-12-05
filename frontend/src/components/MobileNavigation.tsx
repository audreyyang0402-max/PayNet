"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";

export default function MobileNavigation({ signedIn, unread, cartCount, onCart, onLogout }: {
  signedIn: boolean; unread: number; cartCount: number; onCart: () => void; onLogout: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!open) return;
    const node = dialog.current;
    node?.showModal();
    const previous = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const media = window.matchMedia("(min-width: 1024px)");
    const resize = () => { if (media.matches) setOpen(false); };
    media.addEventListener("change", resize);
    return () => { node?.close(); document.body.style.overflow = previous; media.removeEventListener("change", resize); };
  }, [open]);
  const item = "flex min-h-12 items-center justify-between rounded-xl px-4 py-3 text-sm font-semibold text-slate-700 hover:bg-orange-50 focus-visible:outline-orange-600";
  return <div className="flex items-center gap-2 lg:hidden">
    <button type="button" onClick={onCart} className="min-h-11 rounded-xl border border-orange-200 bg-orange-50 px-3 text-sm font-semibold text-orange-800">Cart ({cartCount})</button>
    <button type="button" aria-label="Open navigation menu" aria-expanded={open} aria-controls="mobile-navigation" onClick={() => setOpen(true)} className="flex h-11 w-11 items-center justify-center rounded-xl border border-stone-200 bg-stone-50 text-slate-800">
      <svg aria-hidden="true" width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="M4 6h16M4 12h16M4 18h16" /></svg>
    </button>
    <dialog ref={dialog} id="mobile-navigation" aria-labelledby="mobile-navigation-title" onCancel={() => setOpen(false)} onClose={() => setOpen(false)} onClick={e => { if (e.target === e.currentTarget) setOpen(false); }} className="fixed inset-y-0 left-auto right-0 m-0 h-dvh max-h-none w-80 max-w-[90vw] border-0 bg-white p-0 shadow-xl backdrop:bg-slate-950/40 backdrop:backdrop-blur-sm">
      <div className="flex h-full flex-col p-5">
        <div className="mb-5 flex items-center justify-between"><h2 id="mobile-navigation-title" className="text-lg font-bold">Your campus</h2><button autoFocus type="button" aria-label="Close menu" onClick={() => setOpen(false)} className="h-11 w-11 rounded-xl bg-stone-100 text-xl">×</button></div>
        <nav aria-label="Mobile navigation" className="space-y-2">
          <Link onClick={() => setOpen(false)} href={signedIn ? "/profile" : "/login"} className={`${item} bg-orange-50`}>{signedIn ? "My account" : "Log in"}</Link>
          <Link onClick={() => setOpen(false)} href={signedIn ? "/messages" : "/login"} title={signedIn ? "View your messages" : "Sign in to view your messages"} className={item}>Messages{signedIn && unread > 0 && <span className="rounded-full bg-orange-600 px-2 py-1 text-xs text-white">{unread} unread</span>}</Link>
          <Link onClick={() => setOpen(false)} href="/events" className={item}>Events</Link>
          <Link onClick={() => setOpen(false)} href="/about" className={item}>About us</Link>
        </nav>
        {signedIn && <button type="button" onClick={() => { setOpen(false); onLogout(); }} className="mt-auto min-h-12 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm font-semibold text-red-700">Log out</button>}
      </div>
    </dialog>
  </div>;
}
