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

export const metadata: Metadata = {
  title: "Sunway Express Lane",
  description:
    "Browse campus stalls, order ahead, and pay with DuitNow.",
  applicationName: "Sunway Express Lane",
  // iOS ignores most of the web app manifest, so it needs these to open the
  // home-screen app full screen with the right name and icon.
  appleWebApp: {
    capable: true,
    title: "Express Lane",
    statusBarStyle: "default",
  },
  icons: {
    apple: [{ url: "/apple-touch-icon.png", sizes: "180x180", type: "image/png" }],
  },
  formatDetection: { telephone: false },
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
