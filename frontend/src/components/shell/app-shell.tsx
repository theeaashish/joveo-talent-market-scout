"use client";

import { useEffect, useMemo, useState, type ReactNode } from "react";
import { usePathname, useRouter } from "next/navigation";
import { IconBarsThree2 } from "@central-icons-react/round-outlined-radius-2-stroke-2/IconBarsThree2";
import SidebarNav, {
  type SidebarRecent,
  type SidebarRecentGroup,
} from "@/components/primitives/sidebar-nav";
import { ThemeToggle } from "@/components/shell/theme-toggle";
import { useHistory } from "@/modules/history/use-history";
import { HISTORY_PAGE_SIZE } from "@/modules/history/constants";

function formatHistoryLabel(
  role: string | null,
  location: string | null,
): string {
  if (role && location) return `${role} · ${location}`;
  return role ?? location ?? "Untitled research";
}

function getTimeBucketLabel(isoDate: string, now: Date): string {
  const parsed = Date.parse(isoDate);
  if (Number.isNaN(parsed)) return "Recent";
  const date = new Date(parsed);

  const startOfToday = new Date(
    now.getFullYear(),
    now.getMonth(),
    now.getDate(),
  ).getTime();
  if (parsed >= startOfToday) return "Today";

  const thirtyDaysAgo = startOfToday - 30 * 24 * 60 * 60 * 1000;
  if (parsed >= thirtyDaysAgo) return "Previous 30 days";

  const sameYear = date.getFullYear() === now.getFullYear();
  return new Intl.DateTimeFormat("en-US", {
    month: "long",
    ...(sameYear ? {} : { year: "numeric" }),
  }).format(date);
}

function getHeaderTitle(pathname: string, recents: SidebarRecent[]): string {
  if (pathname === "/dashboard" || pathname === "/") return "Dashboard";
  if (pathname === "/history") return "Research history";
  if (pathname === "/preferences") return "User preferences";
  if (pathname.startsWith("/research/")) {
    const id = pathname.slice("/research/".length).split("/")[0];
    const match = recents.find((item) => item.id === id);
    return match?.label ?? "Research";
  }
  return "Market Scout";
}

function getActiveNav(pathname: string): string {
  if (pathname === "/history") return "history";
  if (pathname === "/preferences") return "preferences";
  if (pathname.startsWith("/research/")) return "research";
  return "new";
}

export function AppShell({ children }: { children: ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const [mobileOpen, setMobileOpen] = useState(false);

  const historyQuery = useHistory({ limit: HISTORY_PAGE_SIZE });

  const { recents, recentGroups } = useMemo(() => {
    const items = historyQuery.data?.pages.flatMap((page) => page.items) ?? [];
    // Keep the static shell independent of the clock until history arrives.
    if (!items.length) return { recents: [], recentGroups: [] };
    const now = new Date();
    const flat: SidebarRecent[] = [];
    const groupsMap = new Map<string, SidebarRecent[]>();

    for (const item of items) {
      const entry: SidebarRecent = {
        id: item.id,
        label: formatHistoryLabel(item.role, item.location),
        activeDot:
          item.status === "queued" ||
          item.status === "running" ||
          item.status === "awaiting_clarification",
      };
      flat.push(entry);
      const bucket = getTimeBucketLabel(item.created_at, now);
      const existing = groupsMap.get(bucket);
      if (existing) {
        existing.push(entry);
      } else {
        groupsMap.set(bucket, [entry]);
      }
    }

    const groups: SidebarRecentGroup[] = Array.from(
      groupsMap,
      ([label, groupItems]) => ({ label, items: groupItems }),
    );
    return { recents: flat, recentGroups: groups };
  }, [historyQuery.data]);

  const activeResearchId = pathname.startsWith("/research/")
    ? pathname.slice("/research/".length).split("/")[0] || null
    : null;

  const activeNav = getActiveNav(pathname);
  const headerTitle = getHeaderTitle(pathname, recents);

  useEffect(() => {
    if (!mobileOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMobileOpen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [mobileOpen]);

  const handleNavigate = (key: string) => {
    if (key === "new" || key === "dashboard") {
      router.push("/dashboard");
    } else if (key === "history") {
      router.push("/history");
    } else if (key === "preferences") {
      router.push("/preferences");
    }
    setMobileOpen(false);
  };

  const handlePickRecent = (id: string) => {
    router.push(`/research/${id}`);
    setMobileOpen(false);
  };

  return (
    <div className="flex h-dvh w-full overflow-hidden bg-page text-ink">
      {/* Desktop rail */}
      <div className="hidden md:flex">
        <SidebarNav
          fill
          activeId={activeResearchId}
          activeNav={activeNav}
          recentGroups={recentGroups}
          recentsLoading={historyQuery.isLoading}
          onNavigate={handleNavigate}
          onPick={handlePickRecent}
        />
      </div>

      {/* Mobile slide-over drawer */}
      {mobileOpen && (
        <div
          className="fixed inset-0 z-50 flex md:hidden"
          role="dialog"
          aria-modal="true"
          aria-label="Workspace navigation"
        >
          <div
            aria-hidden="true"
            onClick={() => setMobileOpen(false)}
            className="fixed inset-0 bg-black/60 backdrop-blur-[2px]"
          />
          <div className="relative z-10 flex h-full border-e border-line bg-page shadow-overlay">
            <SidebarNav
              fill
              activeId={activeResearchId}
              activeNav={activeNav}
              recentGroups={recentGroups}
              recentsLoading={historyQuery.isLoading}
              onNavigate={handleNavigate}
              onPick={handlePickRecent}
              onCloseDrawer={() => setMobileOpen(false)}
            />
          </div>
        </div>
      )}

      {/* Main elevated surface */}
      <div className="flex min-w-0 flex-1 flex-col p-2 md:ps-0">
        <div className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-window border border-line bg-canvas">
          <header className="flex min-h-12 shrink-0 items-center justify-between gap-3 px-4 py-2 sm:px-6">
            <div className="flex min-w-0 items-center gap-2.5">
              <button
                type="button"
                aria-label="Open navigation"
                onClick={() => setMobileOpen(true)}
                className="flex size-8 shrink-0 items-center justify-center rounded-control text-ink-2 transition-colors hover:bg-hover-2 hover:text-ink md:hidden"
              >
                <IconBarsThree2 size={18} />
              </button>
              <h1 className="min-w-0 truncate text-[13.5px] font-medium text-ink">
                {headerTitle}
              </h1>
            </div>

            <ThemeToggle />
          </header>

          <main className="shell-scroll relative min-h-0 flex-1 overflow-y-auto overscroll-contain scroll-pt-12">
            {children}
          </main>
        </div>
      </div>
    </div>
  );
}
