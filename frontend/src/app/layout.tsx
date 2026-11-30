import type { Metadata, Viewport } from "next";
import { Inter } from "next/font/google";
import "./globals.css";
import { CartProvider } from "@/context/CartContext";
import CartSummary from "@/components/CartSummary";
import AssistantWidget from "@/components/AssistantWidget";

const inter = Inter({ subsets: ["latin"] });

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  maximumScale: 1,
};

export const metadata: Metadata = {
  title: "Sunway Express Lane",
  description:
    "Browse campus stalls, order ahead, and pay with DuitNow.",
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
          <AssistantWidget />
        </CartProvider>
      </body>
    </html>
  );
}
