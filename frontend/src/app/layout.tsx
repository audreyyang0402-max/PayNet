import type { Metadata, Viewport } from "next";
import { Inter } from "next/font/google";
import "./globals.css";
import { CartProvider } from "@/context/CartContext";
import CartSummary from "@/components/CartSummary";
import PwaSupport from "@/components/PwaSupport";

const inter = Inter({ subsets: ["latin"] });

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  maximumScale: 1,
  themeColor: "#F04B14",
};

const APP_URL = process.env.NEXT_PUBLIC_APP_URL || "https://sunway-express-lane.vercel.app";
const DESC = "Browse campus stalls, order ahead, and pay with DuitNow. Skip the queue — collect your food when it's ready.";

export const metadata: Metadata = {
  title: {
    default: "Sunway Express Lane",
    template: "%s · Sunway Express Lane",
  },
  description: DESC,
  applicationName: "Sunway Express Lane",
  metadataBase: new URL(APP_URL),
  // Open Graph — controls link previews in WhatsApp, Telegram, iMessage, etc.
  openGraph: {
    type: "website",
    siteName: "Sunway Express Lane",
    title: "Sunway Express Lane",
    description: DESC,
    url: APP_URL,
    images: [{
      url: "/icons/icon-512.png",
      width: 512,
      height: 512,
      alt: "Sunway Express Lane logo",
    }],
  },
  // Twitter / X card
  twitter: {
    card: "summary",
    title: "Sunway Express Lane",
    description: DESC,
    images: ["/icons/icon-512.png"],
  },
  // iOS ignores most of the web app manifest, so it needs these to open the
  // home-screen app full screen with the right name and icon.
  appleWebApp: {
    capable: true,
    title: "Express Lane",
    statusBarStyle: "default",
  },
  icons: {
    icon: [
      { url: "/icons/icon-192.png", sizes: "192x192", type: "image/png" },
      { url: "/icons/icon-512.png", sizes: "512x512", type: "image/png" },
    ],
    apple: [{ url: "/apple-touch-icon.png", sizes: "180x180", type: "image/png" }],
  },
  formatDetection: { telephone: false },
  robots: { index: false, follow: false }, // campus-only app — keep search engines out
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en">
      <body className={inter.className}>
        <CartProvider>
          {children}
          <CartSummary />
          <PwaSupport />
        </CartProvider>
      </body>
    </html>
  );
}
