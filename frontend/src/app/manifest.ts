import type { MetadataRoute } from "next";

// Web app manifest, served by Next.js at /manifest.webmanifest and linked from
// every page automatically. Together with the service worker in public/sw.js
// this is what lets phones "Install" / "Add to Home Screen" the app.
export default function manifest(): MetadataRoute.Manifest {
  return {
    id: "/",
    name: "Sunway Express Lane",
    short_name: "Express Lane",
    description: "Browse campus stalls, order ahead, and pay with DuitNow.",
    start_url: "/?source=pwa",
    scope: "/",
    display: "standalone",
    orientation: "portrait",
    background_color: "#fffcef",
    theme_color: "#F04B14",
    categories: ["food", "shopping"],
    lang: "en",
    icons: [
      { src: "/icons/icon-192.png", sizes: "192x192", type: "image/png", purpose: "any" },
      { src: "/icons/icon-512.png", sizes: "512x512", type: "image/png", purpose: "any" },
      { src: "/icons/icon-maskable-192.png", sizes: "192x192", type: "image/png", purpose: "maskable" },
      { src: "/icons/icon-maskable-512.png", sizes: "512x512", type: "image/png", purpose: "maskable" },
    ],
    shortcuts: [
      {
        name: "My orders",
        short_name: "Orders",
        url: "/orders",
        icons: [{ src: "/icons/icon-192.png", sizes: "192x192", type: "image/png" }],
      },
      {
        name: "Vendor dashboard",
        short_name: "Vendor",
        url: "/vendor/dashboard",
        icons: [{ src: "/icons/icon-192.png", sizes: "192x192", type: "image/png" }],
      },
    ],
  };
}
