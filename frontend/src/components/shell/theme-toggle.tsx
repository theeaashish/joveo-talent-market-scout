"use client";

import { useSyncExternalStore } from "react";
import { IconMoon } from "@central-icons-react/round-outlined-radius-2-stroke-2/IconMoon";
import { IconSun } from "@central-icons-react/round-outlined-radius-2-stroke-2/IconSun";

const STORAGE_KEY = "theme";
const THEME_EVENT = "scout-theme-change";

function subscribe(callback: () => void) {
  window.addEventListener(THEME_EVENT, callback);
  window.addEventListener("storage", callback);
  return () => {
    window.removeEventListener(THEME_EVENT, callback);
    window.removeEventListener("storage", callback);
  };
}

function getSnapshot(): boolean {
  return document.documentElement.classList.contains("dark");
}

function getServerSnapshot(): boolean {
  return false;
}

export function ThemeToggle() {
  const isDark = useSyncExternalStore(
    subscribe,
    getSnapshot,
    getServerSnapshot,
  );

  const toggle = () => {
    const style = document.createElement("style");
    style.textContent =
      "*, *::before, *::after { transition: none !important; }";
    document.head.appendChild(style);
    const nextDark = !document.documentElement.classList.contains("dark");
    document.documentElement.classList.toggle("dark", nextDark);
    void getComputedStyle(document.documentElement).opacity;
    requestAnimationFrame(() => style.remove());
    try {
      localStorage.setItem(STORAGE_KEY, nextDark ? "dark" : "light");
    } catch {
      // Ignore storage errors in restricted contexts
    }
    window.dispatchEvent(new Event(THEME_EVENT));
  };

  return (
    <button
      type="button"
      onClick={toggle}
      aria-pressed={isDark}
      aria-label={isDark ? "Switch to light theme" : "Switch to dark theme"}
      title={isDark ? "Switch to light theme" : "Switch to dark theme"}
      className="button-press-motion flex size-8 shrink-0 items-center justify-center rounded-control text-ink-2 transition-colors hover:bg-hover-2 hover:text-ink"
    >
      <IconMoon size={18} className="block dark:hidden" />
      <IconSun size={18} className="hidden dark:block" />
    </button>
  );
}
