import type { Metadata } from "next";
import { Suspense } from "react";
import { Inter } from "next/font/google";
import "./globals.css";
import { cn } from "@/lib/utils";
import { HISTORY_PAGE_SIZE } from "@/modules/history/constants";
import { QueryProvider } from "@/providers/query-provider";
import { AppShell } from "@/components/shell/app-shell";

const inter = Inter({ subsets: ["latin"], variable: "--font-inter" });

export const metadata: Metadata = {
  title: "Talent Market Scout",
  description:
    "Inspectable talent market research briefs with pay, demand, and skill evidence.",
};

function ShellFallback() {
  return (
    <div role="status" className="flex h-dvh gap-2 bg-page p-2 text-ink">
      <div
        aria-hidden="true"
        className="hidden w-[252px] space-y-4 px-2 py-4 md:block"
      >
        <div className="mb-8 size-5 rounded-full bg-hover-2" />
        <div className="h-4 w-32 rounded bg-hover-2" />
        <div className="h-4 w-40 rounded bg-hover-2" />
        <div className="h-4 w-36 rounded bg-hover-2" />
      </div>
      <div className="flex-1 rounded-window border border-line bg-canvas p-4">
        <div aria-hidden="true" className="h-4 w-24 rounded bg-hover-2" />
        <p className="mx-auto max-w-3xl py-14 text-sm text-ink-2">
          Loading workspace…
        </p>
      </div>
    </div>
  );
}

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html
      lang="en"
      suppressHydrationWarning
      className={cn(
        "h-dvh overflow-hidden overscroll-none antialiased",
        inter.variable,
        "font-sans",
      )}
    >
      <head>
        <link
          rel="preload"
          as="fetch"
          href={`/api/v1/runs?limit=${HISTORY_PAGE_SIZE}`}
          crossOrigin="anonymous"
        />
      </head>
      <body className="h-dvh overflow-hidden overscroll-none bg-page text-ink">
        <script
          dangerouslySetInnerHTML={{
            __html: `(function(){try{if(localStorage.getItem("theme")==="dark"){document.documentElement.classList.add("dark");}}catch(e){}})();`,
          }}
        />
        <QueryProvider>
          <Suspense fallback={<ShellFallback />}>
            <AppShell>{children}</AppShell>
          </Suspense>
        </QueryProvider>
      </body>
    </html>
  );
}
