import "./globals.css";
import type { Metadata } from "next";
import { Nav } from "@/components/Nav";

export const metadata: Metadata = {
  title: "Trading Dashboard",
  description: "Overview of fund manager, HSI options, MT4 signals, stocks, news",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="min-h-screen">
        <Nav />
        <main className="px-4 py-3 max-w-[1800px] mx-auto">{children}</main>
      </body>
    </html>
  );
}
