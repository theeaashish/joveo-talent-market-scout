"use client";

import {
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { IconCheckmark1Small } from "@central-icons-react/round-outlined-radius-2-stroke-2/IconCheckmark1Small";
import { IconChevronGrabberVertical } from "@central-icons-react/round-outlined-radius-2-stroke-2/IconChevronGrabberVertical";
import { IconCrossSmall } from "@central-icons-react/round-outlined-radius-2-stroke-2/IconCrossSmall";
import { IconEditBig } from "@central-icons-react/round-outlined-radius-2-stroke-2/IconEditBig";
import { IconHistory } from "@central-icons-react/round-outlined-radius-2-stroke-2/IconHistory";
import { IconMagnifyingGlass } from "@central-icons-react/round-outlined-radius-2-stroke-2/IconMagnifyingGlass";
import { IconSettingsSliderHor } from "@central-icons-react/round-outlined-radius-2-stroke-2/IconSettingsSliderHor";
import { IconSidebarSimpleLeftSquare } from "@central-icons-react/round-outlined-radius-2-stroke-2/IconSidebarSimpleLeftSquare";
import GlideMenu from "@/components/primitives/glide-menu";

/* ─────────────────────────────────────────────────────────
 * SIDEBAR NAV
 * Minimal top rail (brand mark, search, collapse), primary
 * workspace actions, time-grouped research history, and
 * workspace footer with upward menu.
 * ───────────────────────────────────────────────────────── */

export type SidebarWorkspace = {
  key: string;
  name: string;
  subtitle?: string;
  monogram: string;
};

export type SidebarNavItem = {
  key: string;
  label: string;
  icon: ReactNode;
  count?: string;
};

export type SidebarRecent = {
  id: string;
  label: string;
  activeDot?: boolean;
  prompt?: string;
};

export type SidebarRecentGroup = {
  label: string;
  items: SidebarRecent[];
};

const DEFAULT_WORKSPACE: SidebarWorkspace = {
  key: "market-scout",
  name: "Market Scout",
  subtitle: "Talent research",
  monogram: "MS",
};

const DEFAULT_NAV_ITEMS: SidebarNavItem[] = [
  { key: "new", label: "New research", icon: <IconEditBig size={18} /> },
  {
    key: "history",
    label: "Research history",
    icon: <IconHistory size={18} />,
  },
  {
    key: "preferences",
    label: "User preferences",
    icon: <IconSettingsSliderHor size={18} />,
  },
];

type SidebarNavProps = {
  activeId?: string | null;
  activeTitle?: string | null;
  activeNav?: string;
  className?: string;
  fill?: boolean;
  workspace?: SidebarWorkspace;
  navItems?: SidebarNavItem[];
  emptyRecentsLabel?: string;
  recents?: SidebarRecent[];
  recentGroups?: SidebarRecentGroup[];
  recentsLoading?: boolean;
  onNewChat?: () => void;
  onPick?: (id: string, label: string, prompt?: string) => void;
  onNavigate?: (key: string) => void;
  onCloseDrawer?: () => void;
};

const SIDEBAR_MOTION = {
  expandedWidth: 268,
  collapsedWidth: 52,
  rowInset: 16,
  duration: 280,
  copyDuration: 180,
  copyOffset: 8,
  easing: "cubic-bezier(0.16, 1, 0.3, 1)",
};

const SEARCH_MOTION = {
  duration: 180,
  closedWidth: 32,
  easing: "cubic-bezier(0.16, 1, 0.3, 1)",
};

function BrandMark() {
  return (
    <svg
      width="22"
      height="22"
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden="true"
      className="shrink-0"
    >
      <defs>
        <linearGradient
          id="scout-orb"
          x1="3"
          y1="3"
          x2="21"
          y2="21"
          gradientUnits="userSpaceOnUse"
        >
          <stop offset="0%" stopColor="#e2e8f0" />
          <stop offset="52%" stopColor="#6366f1" />
          <stop offset="100%" stopColor="#3b82f6" />
        </linearGradient>
        <clipPath id="scout-orb-clip">
          <circle cx="12" cy="12" r="9.5" />
        </clipPath>
      </defs>
      <circle cx="12" cy="12" r="9.5" fill="url(#scout-orb)" />
      <g
        clipPath="url(#scout-orb-clip)"
        stroke="#0b0b0d"
        strokeOpacity="0.48"
        strokeWidth="1.25"
      >
        <path d="M2 8L16 22" />
        <path d="M4 5L19 20" />
        <path d="M7 3L21 17" />
        <path d="M11 2L22 13" />
      </g>
    </svg>
  );
}

function GlideGroup({ children }: { children: ReactNode }) {
  return (
    <GlideMenu
      rowSelector="[data-row]"
      highlightClassName="sidebar-glide-highlight rounded-[8px] bg-hover-2"
      className="group/glide flex flex-col gap-0.5"
    >
      {children}
    </GlideMenu>
  );
}

function RailButton({
  icon,
  label,
  active = false,
  count,
  tabIndex = 0,
  onClick,
}: {
  icon: ReactNode;
  label: string;
  active?: boolean;
  count?: string;
  tabIndex?: number;
  onClick?: () => void;
}) {
  return (
    <button
      data-row
      type="button"
      tabIndex={tabIndex}
      aria-current={active ? "page" : undefined}
      onClick={onClick}
      className={`sidebar-row relative z-10 mx-2 flex h-9 items-center rounded-[8px] px-2 text-start
        transition-[width,background-color,color,transform] duration-150 active:scale-[0.98]
        ${active ? "bg-hover-2 group-hover/glide:bg-transparent" : ""}`}
    >
      <span
        className={`flex size-5 shrink-0 items-center justify-center ${active ? "text-ink" : "text-ink-2"}`}
      >
        {icon}
      </span>
      <span
        className={`sidebar-copy ms-2.5 min-w-0 flex-1 truncate text-[14px] font-medium leading-[1.4] ${active ? "text-ink" : "text-ink-2"}`}
      >
        {label}
      </span>
      {count && (
        <span className="sidebar-copy me-1 shrink-0 text-[12px] font-medium tabular-nums text-ink-3">
          {count}
        </span>
      )}
    </button>
  );
}

function FooterMenu({
  workspace,
  position,
  onNavigate,
  onClose,
}: {
  workspace: SidebarWorkspace;
  position: { bottom: number; left: number; width: number };
  onNavigate: (key: string) => void;
  onClose: () => void;
}) {
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  return createPortal(
    <div
      data-workspace-menu
      role="menu"
      aria-label="Workspace actions"
      className="fixed z-50 origin-bottom-left overscroll-contain rounded-[14px] border border-transparent bg-surface p-1.5 shadow-overlay rtl:origin-bottom-right"
      style={{
        bottom: position.bottom,
        left: position.left,
        width: position.width,
        animation: "pop-in 180ms cubic-bezier(0.23,1,0.32,1) both",
      }}
    >
      <GlideMenu
        className="flex flex-col gap-0.5"
        highlightClassName="inset-x-0 rounded-[8px] bg-hover-2"
      >
        <div className="flex h-10 w-full items-center gap-2.5 px-2 text-start">
          <span className="flex size-6 shrink-0 items-center justify-center rounded-full bg-hover-2 text-[10.5px] font-semibold text-ink">
            {workspace.monogram}
          </span>
          <span className="min-w-0 flex-1 truncate text-[13.5px] font-medium text-ink">
            {workspace.name}
          </span>
          <span className="shrink-0 text-ink-2">
            <IconCheckmark1Small size={16} />
          </span>
        </div>
        <div className="my-1 h-px bg-line" role="separator" />
        {[
          {
            key: "new",
            label: "New research",
            icon: <IconEditBig size={16} />,
          },
          {
            key: "history",
            label: "Research history",
            icon: <IconHistory size={16} />,
          },
          {
            key: "preferences",
            label: "User preferences",
            icon: <IconSettingsSliderHor size={16} />,
          },
        ].map((item) => (
          <button
            key={item.key}
            data-menu-row
            role="menuitem"
            type="button"
            onClick={() => {
              onNavigate(item.key);
              onClose();
            }}
            className="relative z-10 flex h-9 w-full items-center gap-2.5 rounded-[8px] px-2 text-start"
          >
            <span className="flex size-5 shrink-0 items-center justify-center text-ink-2">
              {item.icon}
            </span>
            <span className="min-w-0 flex-1 truncate text-[13.5px] text-ink">
              {item.label}
            </span>
          </button>
        ))}
      </GlideMenu>
    </div>,
    document.body,
  );
}

export default function SidebarNav({
  activeId,
  activeTitle,
  activeNav,
  className = "",
  fill = false,
  workspace = DEFAULT_WORKSPACE,
  navItems = DEFAULT_NAV_ITEMS,
  emptyRecentsLabel = "No research runs yet",
  recents = [],
  recentGroups,
  recentsLoading = false,
  onNewChat,
  onPick,
  onNavigate,
  onCloseDrawer,
}: SidebarNavProps) {
  const [collapsed, setCollapsed] = useState(false);
  const [internalNav, setInternalNav] = useState("new");
  const currentNav = activeNav ?? internalNav;
  const selectNav = (key: string) => {
    setInternalNav(key);
    onNavigate?.(key);
  };
  const [demoActiveTitle, setDemoActiveTitle] = useState<string | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [menuPosition, setMenuPosition] = useState({
    bottom: 0,
    left: 0,
    width: 252,
  });
  const [searchOpen, setSearchOpen] = useState(false);
  const [query, setQuery] = useState("");
  const footerButtonRef = useRef<HTMLButtonElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);

  const selectedTitle =
    activeTitle === undefined ? demoActiveTitle : activeTitle;
  const isCollapsed = onCloseDrawer ? false : collapsed;
  const normalizedQuery = query.trim().toLowerCase();

  const sourceGroups: SidebarRecentGroup[] =
    recentGroups ??
    (recents.length > 0 ? [{ label: "Recent", items: recents }] : []);

  const visibleGroups = sourceGroups
    .map((group) => ({
      label: group.label,
      items: normalizedQuery
        ? group.items.filter((item) =>
            item.label.toLowerCase().includes(normalizedQuery),
          )
        : group.items,
    }))
    .filter((group) => group.items.length > 0);

  const hasVisibleRecents = visibleGroups.length > 0;

  useEffect(() => {
    if (!menuOpen) return;
    const close = (event: PointerEvent) => {
      const target = event.target as Element;
      if (
        !target.closest("[data-workspace-trigger]") &&
        !target.closest("[data-workspace-menu]")
      ) {
        setMenuOpen(false);
      }
    };
    document.addEventListener("pointerdown", close);
    return () => document.removeEventListener("pointerdown", close);
  }, [menuOpen]);

  useEffect(() => {
    if (searchOpen) searchRef.current?.focus();
  }, [searchOpen]);

  const collapse = () => {
    if (onCloseDrawer) {
      onCloseDrawer();
      return;
    }
    setCollapsed(true);
    setMenuOpen(false);
    setSearchOpen(false);
    setQuery("");
  };

  const rowWidth = SIDEBAR_MOTION.expandedWidth - SIDEBAR_MOTION.rowInset;

  return (
    <aside
      data-sidebar-collapsed={isCollapsed}
      aria-label="Workspace navigation"
      className={`relative flex shrink-0 overflow-hidden transition-[width] ${fill ? "h-full" : "h-[600px]"} ${className}`}
      style={
        {
          width: isCollapsed
            ? SIDEBAR_MOTION.collapsedWidth
            : SIDEBAR_MOTION.expandedWidth,
          transitionDuration: `${SIDEBAR_MOTION.duration}ms`,
          transitionTimingFunction: SIDEBAR_MOTION.easing,
          "--sidebar-expanded-width": `${SIDEBAR_MOTION.expandedWidth}px`,
          "--sidebar-row-width": `${rowWidth}px`,
          "--sidebar-copy-duration": `${SIDEBAR_MOTION.copyDuration}ms`,
          "--sidebar-copy-offset": `${SIDEBAR_MOTION.copyOffset}px`,
          "--sidebar-easing": SIDEBAR_MOTION.easing,
        } as CSSProperties
      }
    >
      <div
        className="flex min-h-0 shrink-0 flex-col py-2.5"
        style={{ width: SIDEBAR_MOTION.expandedWidth }}
      >
        {/* Top bar: brand mark + search + sidebar toggle */}
        <div className="relative mx-2 mb-3 h-9 shrink-0">
          <button
            type="button"
            aria-label={workspace.name}
            aria-hidden={isCollapsed || searchOpen}
            tabIndex={isCollapsed || searchOpen ? -1 : 0}
            onClick={() => {
              selectNav("new");
              onNewChat?.();
            }}
            className={`sidebar-logo absolute start-0 top-0.5 flex size-8 items-center justify-center rounded-[8px] transition-opacity duration-150 hover:bg-hover-2 ${
              searchOpen ? "pointer-events-none opacity-0" : "opacity-100"
            }`}
          >
            <BrandMark />
          </button>

          {/* Right icon cluster: Search + Collapse */}
          <div
            className={`sidebar-collapse-control absolute end-0 top-0.5 flex items-center gap-1 transition-opacity duration-150 ${
              searchOpen ? "pointer-events-none opacity-0" : "opacity-100"
            }`}
          >
            <button
              type="button"
              aria-label="Search research history"
              aria-expanded={searchOpen}
              aria-hidden={isCollapsed || searchOpen}
              tabIndex={isCollapsed || searchOpen ? -1 : 0}
              onClick={() => setSearchOpen(true)}
              className="flex size-8 items-center justify-center rounded-[8px] text-ink-2 transition-colors duration-150 hover:bg-hover-2 hover:text-ink"
            >
              <IconMagnifyingGlass size={18} />
            </button>
            <button
              type="button"
              aria-label={
                onCloseDrawer ? "Close navigation" : "Collapse sidebar"
              }
              aria-hidden={isCollapsed || searchOpen}
              tabIndex={isCollapsed || searchOpen ? -1 : 0}
              onClick={collapse}
              className="flex size-8 items-center justify-center rounded-[8px] text-ink-2 transition-colors duration-150 hover:bg-hover-2 hover:text-ink"
            >
              {onCloseDrawer ? (
                <IconCrossSmall size={18} />
              ) : (
                <IconSidebarSimpleLeftSquare
                  size={18}
                  className="rtl:-scale-x-100"
                />
              )}
            </button>
          </div>

          {/* Inline top-bar search input */}
          <div
            className={`absolute end-0 top-0.5 z-20 flex h-8 items-center overflow-hidden rounded-[8px] border border-transparent bg-field text-ink-3 shadow-hairline transition-[width,opacity] focus-within:text-ink-2 ${
              searchOpen && !isCollapsed
                ? "pointer-events-auto opacity-100"
                : "pointer-events-none opacity-0"
            }`}
            style={{
              width:
                searchOpen && !isCollapsed ? "100%" : SEARCH_MOTION.closedWidth,
              transitionDuration: `${SEARCH_MOTION.duration}ms`,
              transitionTimingFunction: SEARCH_MOTION.easing,
            }}
          >
            <span className="ms-2.5 flex shrink-0 items-center justify-center">
              <IconMagnifyingGlass size={15} />
            </span>
            <input
              ref={searchRef}
              value={query}
              tabIndex={searchOpen && !isCollapsed ? 0 : -1}
              onChange={(event) => setQuery(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Escape") {
                  setSearchOpen(false);
                  setQuery("");
                }
              }}
              placeholder="Search research"
              aria-label="Search research history"
              className="ms-2 min-w-0 flex-1 bg-transparent text-[16px] font-normal text-ink outline-none placeholder:text-ink-3 md:text-[13px]"
            />
            <button
              type="button"
              aria-label="Close search"
              tabIndex={searchOpen && !isCollapsed ? 0 : -1}
              onClick={() => {
                setSearchOpen(false);
                setQuery("");
              }}
              className="flex size-8 shrink-0 items-center justify-center rounded-[8px] text-ink-3 transition-colors duration-150 hover:bg-hover-2 hover:text-ink"
            >
              <IconCrossSmall size={16} />
            </button>
          </div>

          {/* Expand icon when collapsed */}
          {!onCloseDrawer && (
            <button
              type="button"
              aria-label="Expand sidebar"
              aria-hidden={!isCollapsed}
              tabIndex={isCollapsed ? 0 : -1}
              onClick={() => setCollapsed(false)}
              className="sidebar-expand-control absolute start-0 top-0 flex size-9 items-center justify-center rounded-[8px] text-ink-2 transition-[opacity,background-color,color] duration-150 hover:bg-hover-2 hover:text-ink"
            >
              <IconSidebarSimpleLeftSquare
                size={18}
                className="rtl:-scale-x-100"
              />
            </button>
          )}
        </div>

        {/* Primary navigation buttons */}
        <GlideGroup>
          {navItems.map((item) => {
            const isActive = currentNav === item.key && !activeId;
            return (
              <RailButton
                key={item.key}
                icon={item.icon}
                label={item.label}
                count={item.count}
                active={isActive}
                onClick={() => {
                  if (item.key === "new") {
                    if (activeTitle === undefined) setDemoActiveTitle(null);
                    selectNav("new");
                    onNewChat?.();
                    return;
                  }
                  selectNav(item.key);
                }}
              />
            );
          })}
        </GlideGroup>

        {/* Time-grouped research history */}
        <div className="shell-scroll mt-5 min-h-0 flex-1 overflow-x-hidden overflow-y-auto overscroll-contain">
          {hasVisibleRecents ? (
            <GlideGroup>
              {visibleGroups.map((group, groupIndex) => (
                <div
                  key={group.label}
                  className={groupIndex > 0 ? "mt-5" : undefined}
                >
                  <div className="sidebar-copy px-4 pb-1.5 text-[12px] font-medium leading-[1.3] text-ink-3">
                    {group.label}
                  </div>
                  <div className="flex flex-col gap-0.5">
                    {group.items.map((item) => {
                      const active = activeId
                        ? item.id === activeId
                        : item.label === selectedTitle;
                      return (
                        <button
                          key={item.id}
                          data-row
                          type="button"
                          tabIndex={isCollapsed ? -1 : 0}
                          title={item.label}
                          aria-current={active ? "page" : undefined}
                          onClick={() => {
                            selectNav("research");
                            if (activeTitle === undefined)
                              setDemoActiveTitle(item.label);
                            onPick?.(item.id, item.label, item.prompt);
                          }}
                          className={`sidebar-row relative z-10 mx-2 flex h-8 items-center gap-2 rounded-[8px] px-2 text-start transition-[width,background-color,color,transform] duration-150 active:scale-[0.98] ${
                            active
                              ? "bg-hover-2 group-hover/glide:bg-transparent"
                              : ""
                          }`}
                        >
                          <span
                            className={`sidebar-copy min-w-0 flex-1 truncate text-[13.5px] leading-[1.4] ${
                              active
                                ? "font-medium text-ink"
                                : "font-normal text-ink-2"
                            }`}
                          >
                            {item.label}
                          </span>
                          {item.activeDot && (
                            <span
                              aria-label="In progress"
                              className="sidebar-copy size-1.5 shrink-0 rounded-full bg-ink"
                            />
                          )}
                        </button>
                      );
                    })}
                  </div>
                </div>
              ))}
            </GlideGroup>
          ) : (
            !recentsLoading && (
              <div className="sidebar-copy px-4 py-2 text-[12.5px] text-ink-3">
                {normalizedQuery ? "No matching research" : emptyRecentsLabel}
              </div>
            )
          )}
        </div>

        {/* Workspace footer */}
        <div
          className="sidebar-copy mx-2 mt-2 shrink-0 pt-2"
          style={{ width: rowWidth }}
        >
          <button
            ref={footerButtonRef}
            data-workspace-trigger
            type="button"
            aria-expanded={menuOpen}
            aria-haspopup="menu"
            tabIndex={isCollapsed ? -1 : 0}
            onClick={() => {
              if (!menuOpen && footerButtonRef.current) {
                const rect = footerButtonRef.current.getBoundingClientRect();
                setMenuPosition({
                  bottom: window.innerHeight - rect.top + 8,
                  left: rect.left,
                  width: rect.width,
                });
              }
              setMenuOpen((open) => !open);
            }}
            className="flex w-full items-center gap-2.5 rounded-[10px] px-1.5 py-1.5 text-start transition-colors duration-150 hover:bg-hover-2 active:scale-[0.99]"
          >
            <span className="flex size-8 shrink-0 items-center justify-center rounded-full bg-hover-2 text-[11.5px] font-semibold text-ink">
              {workspace.monogram}
            </span>
            <div className="min-w-0 flex-1">
              <p className="truncate text-[13.5px] font-medium leading-[1.3] text-ink">
                {workspace.name}
              </p>
              {workspace.subtitle && (
                <p className="truncate text-[12px] leading-[1.3] text-ink-3">
                  {workspace.subtitle}
                </p>
              )}
            </div>
            <span className="shrink-0 text-ink-3">
              <IconChevronGrabberVertical size={16} />
            </span>
          </button>

          {menuOpen && (
            <FooterMenu
              workspace={workspace}
              position={menuPosition}
              onNavigate={(key) => {
                if (key === "new") {
                  selectNav("new");
                  onNewChat?.();
                  return;
                }
                selectNav(key);
              }}
              onClose={() => setMenuOpen(false)}
            />
          )}
        </div>
      </div>
    </aside>
  );
}
