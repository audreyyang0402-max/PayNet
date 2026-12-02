"use client";

import { usePathname } from "next/navigation";
import { useEffect, useState, useSyncExternalStore } from "react";

// Chromium-only event that lets us show our own "Install app" button.
interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed" }>;
}

const DISMISS_KEY = "pwaInstallDismissedAt";
const DISMISS_DAYS = 14;

function recentlyDismissed() {
  const at = Number(localStorage.getItem(DISMISS_KEY) || 0);
  return at > 0 && Date.now() - at < DISMISS_DAYS * 24 * 60 * 60 * 1000;
}

function isStandalone() {
  return (
    window.matchMedia("(display-mode: standalone)").matches ||
    // iOS Safari exposes this instead of the display-mode media query.
    (navigator as Navigator & { standalone?: boolean }).standalone === true
  );
}

function isIos() {
  const ua = navigator.userAgent;
  // iPadOS 13+ reports itself as a Mac, so also check for touch support.
  return /iPad|iPhone|iPod/.test(ua) || (ua.includes("Macintosh") && navigator.maxTouchPoints > 1);
}

const noopSubscribe = () => () => {};

/**
 * Registers the service worker (public/sw.js) and, on the home page only,
 * shows a small dismissible "Install app" card:
 *   - Android / desktop Chrome & Edge: a real install button.
 *   - iPhone / iPad Safari: instructions, since iOS has no install API.
 * Renders nothing once the app is already installed.
 */
export default function PwaSupport() {
  const pathname = usePathname();
  const [installEvent, setInstallEvent] = useState<BeforeInstallPromptEvent | null>(null);
  const [dismissed, setDismissed] = useState(false);
  // Read browser-only facts after hydration (server snapshot is always false),
  // so the server HTML and the first client render match.
  const showIosHint = useSyncExternalStore(
    noopSubscribe,
    () => isIos() && !isStandalone() && !recentlyDismissed(),
    () => false,
  );

  useEffect(() => {
    if (!("serviceWorker" in navigator)) return;

    if (process.env.NODE_ENV !== "production") {
      // A worker left over from testing a production build would serve stale
      // build files during `next dev`, so remove it in development.
      navigator.serviceWorker.getRegistrations().then((regs) => regs.forEach((r) => r.unregister()));
      return;
    }

    const register = () => {
      navigator.serviceWorker
        .register("/sw.js", { scope: "/", updateViaCache: "none" })
        .catch((err) => console.warn("Service worker registration failed:", err));
    };
    if (document.readyState === "complete") register();
    else window.addEventListener("load", register, { once: true });
  }, []);

  useEffect(() => {
    const onBeforeInstall = (e: Event) => {
      // Without preventDefault the browser shows its own mini-infobar, which
      // is fine, so only take over when we're actually going to show ours.
      if (isStandalone() || recentlyDismissed()) return;
      e.preventDefault();
      setInstallEvent(e as BeforeInstallPromptEvent);
    };
    const onInstalled = () => {
      setInstallEvent(null);
      setDismissed(true);
    };
    window.addEventListener("beforeinstallprompt", onBeforeInstall);
    window.addEventListener("appinstalled", onInstalled);
    return () => {
      window.removeEventListener("beforeinstallprompt", onBeforeInstall);
      window.removeEventListener("appinstalled", onInstalled);
    };
  }, []);

  const dismiss = () => {
    localStorage.setItem(DISMISS_KEY, String(Date.now()));
    setDismissed(true);
  };

  const install = async () => {
    if (!installEvent) return;
    await installEvent.prompt();
    const { outcome } = await installEvent.userChoice;
    setInstallEvent(null);
    if (outcome === "dismissed") dismiss();
    else setDismissed(true);
  };

  if (dismissed || pathname !== "/" || (!installEvent && !showIosHint)) return null;

  return (
    <div
      role="region"
      aria-label="Install app"
      className="fixed bottom-4 left-4 z-40 w-[min(22rem,calc(100vw-6.5rem))] rounded-2xl border border-stone-200 bg-white p-4 shadow-xl sm:bottom-6 sm:left-6"
    >
      <div className="flex items-start gap-3">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src="/icons/icon-192.png" alt="" width={40} height={40} className="h-10 w-10 shrink-0 rounded-xl" />
        <div className="min-w-0 flex-1">
          <p className="text-sm font-bold text-stone-900">Get the Express Lane app</p>
          {installEvent ? (
            <p className="mt-0.5 text-xs text-stone-600">Order faster from your home screen.</p>
          ) : (
            <p className="mt-0.5 text-xs text-stone-600">
              Tap the Share button in Safari, then <span className="font-semibold">Add to Home Screen</span>.
            </p>
          )}
        </div>
      </div>
      <div className="mt-3 flex justify-end gap-2">
        <button
          type="button"
          onClick={dismiss}
          className="min-h-[40px] rounded-xl px-3 text-sm font-semibold text-stone-600 hover:bg-stone-100 focus-visible:outline-2 focus-visible:outline-orange-600"
        >
          Not now
        </button>
        {installEvent && (
          <button
            type="button"
            onClick={install}
            className="min-h-[40px] rounded-xl bg-[#F04B14] px-4 text-sm font-bold text-white hover:bg-[#C73A0D] focus-visible:outline-2 focus-visible:outline-orange-600"
          >
            Install
          </button>
        )}
      </div>
    </div>
  );
}
