// src/app/admin/layout.tsx
"use client";

import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import Link from "next/link";
import { isAdminSessionLive, clearAdminSession } from "@/lib/admin-session";
import { BACKEND_URL } from "@/lib/backend-url";

const NAV_ITEMS = [
  { href: "/admin", label: "Overview", icon: "🏠", description: "What needs attention now" },
  { href: "/admin/users", label: "Users", icon: "👥", description: "Manage all platform accounts" },
  { href: "/admin/merchants", label: "Vendors", icon: "🏪", description: "Stalls, menus, slots & QR" },
  { href: "/admin/transactions", label: "Transactions", icon: "💳", description: "Site-wide orders & payments" },
  { href: "/admin/refunds", label: "Refunds", icon: "↩️", description: "Refund evidence & disputes" },
  { href: "/admin/events", label: "Events", icon: "🎉", description: "Campus events & announcements" },
  { href: "/admin/analytics", label: "Analytics", icon: "📊", description: "Orders & revenue insights" },
  { href: "/admin/sdg", label: "Impact", icon: "🌱", description: "SDG 11 food access & surplus impact" },
  { href: "/admin/conversations", label: "Messages", icon: "💬", description: "Customer, stall & support conversations" },
];

// Shown only to the two founder accounts (server-checked — see /admin/audit-log/access).
// Left out of NAV_ITEMS entirely so it never renders, not even disabled, for anyone else.
const ACTIVITY_NAV_ITEM = { href: "/admin/activity", label: "Activity", icon: "🔍", description: "Who changed what, and when" };

export default function AdminLayout({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [authed, setAuthed] = useState(false);
  const [showActivityTab, setShowActivityTab] = useState(false);
  const [unreadConversations, setUnreadConversations] = useState(0);

  // Skip layout for the login page
  const isLoginPage = pathname === "/admin/login";

  function forceLogout() {
    clearAdminSession();
    localStorage.removeItem("token");
    localStorage.removeItem("userRole");
    router.push("/admin/login");
  }

  // Admin sessions are deliberately short-lived: a real page reload always resets
  // the in-memory marker below (see @/lib/admin-session), so even a technically
  // still-valid token in localStorage won't get in past this check after a reload.
  useEffect(() => {
    if (isLoginPage) { setAuthed(true); return; }
    const role = localStorage.getItem("userRole");
    const token = localStorage.getItem("token");
    if (!token || role !== "admin") {
      router.push("/admin/login");
      return;
    }
    if (!isAdminSessionLive()) {
      forceLogout();
      return;
    }
    setAuthed(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isLoginPage, pathname]);

  // Quietly ask the backend whether this admin is one of the two founders.
  // Anyone else gets { allowed: false } and never sees this tab — the backend
  // never reveals the tab exists to them (see admin_audit.py).
  useEffect(() => {
    if (isLoginPage) return;
    const token = localStorage.getItem("token");
    if (!token) return;
    fetch(`${BACKEND_URL}/admin/audit-log/access`, { headers: { Authorization: `Bearer ${token}` } })
      .then((res) => (res.ok ? res.json() : { allowed: false }))
      .then((data) => setShowActivityTab(!!data.allowed))
      .catch(() => setShowActivityTab(false));
  }, [isLoginPage]);

  // Polling-refresh badge for the Messages tab -- shared across every admin
  // account, same as the admin read-marker itself (a team inbox).
  useEffect(() => {
    if (isLoginPage || !authed) return;
    let stopped = false;
    async function poll() {
      if (document.hidden) return;
      try {
        const token = localStorage.getItem("token");
        const res = await fetch(`${BACKEND_URL}/admin/conversations/unread-count`, { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" });
        if (!res.ok || stopped) return;
        const data = await res.json();
        if (!stopped) setUnreadConversations(data.unread || 0);
      } catch { /* keep the last known count on a transient failure */ }
    }
    void poll();
    const timer = window.setInterval(poll, 20000);
    return () => { stopped = true; window.clearInterval(timer); };
  }, [isLoginPage, authed]);

  // Hard 8-minute ceiling even if the admin never reloads or navigates again.
  useEffect(() => {
    if (isLoginPage) return;
    const timer = setInterval(() => {
      if (!isAdminSessionLive()) forceLogout();
    }, 15000);
    return () => clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isLoginPage]);

  if (!authed) return null;
  if (isLoginPage) return <>{children}</>;

  const handleLogout = () => { forceLogout(); };

  return (
    <div className="min-h-screen bg-gray-50 flex flex-col">
      {/* ── Top nav bar ── */}
      <header className="bg-white border-b border-gray-200 sticky top-0 z-40">
        <div className="max-w-7xl mx-auto px-6 h-14 flex items-center justify-between">
          <div className="flex items-center gap-6">
            {/* Brand */}
            <span className="text-sm font-bold text-gray-900 tracking-tight">
              <span className="text-orange-600">Payvolution</span> Admin
            </span>

            {/* Nav links */}
            <nav className="flex items-center gap-1">
              {(showActivityTab ? [NAV_ITEMS[0], NAV_ITEMS[1], ACTIVITY_NAV_ITEM, ...NAV_ITEMS.slice(2)] : NAV_ITEMS).map((item) => {
                const active = item.href === "/admin" ? pathname === "/admin" : pathname.startsWith(item.href);
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-sm font-medium transition-all ${
                      active
                        ? "bg-orange-50 text-orange-700"
                        : "text-gray-500 hover:text-gray-900 hover:bg-gray-100"
                    }`}
                  >
                    <span className="text-base leading-none">{item.icon}</span>
                    {item.label}
                    {item.href === "/admin/conversations" && unreadConversations > 0 && (
                      <span className="ml-0.5 rounded-full bg-orange-600 px-1.5 py-0.5 text-[10px] font-bold text-white">{unreadConversations}</span>
                    )}
                  </Link>
                );
              })}
            </nav>
          </div>

          {/* Right side */}
          <div className="flex items-center gap-3">
            <a
              href="/"
              target="_blank"
              rel="noopener noreferrer"
              className="text-xs font-semibold px-3 py-1.5 rounded-lg bg-stone-100 text-stone-600 hover:bg-stone-200 transition"
            >
              👁 View Marketplace
            </a>
            <span className="text-xs font-semibold px-2 py-0.5 rounded-full bg-orange-100 text-orange-800 uppercase tracking-wide">
              Admin
            </span>
            <button
              onClick={handleLogout}
              className="text-xs text-gray-400 hover:text-gray-700 transition font-medium"
            >
              Sign out
            </button>
          </div>
        </div>
      </header>

      {/* ── Page content ── */}
      <main className="flex-1">
        {children}
      </main>
    </div>
  );
}
