"use client";

import { useMemo } from "react";
import { ChevronDown, Folder } from "lucide-react";
import { cn } from "@/lib/utils";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectIcon,
  SelectItem,
  SelectLabel,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { popoverSurfaceClassName } from "./popover-surface";
import type { ProjectInfo } from "./types";

export const projectTriggerClassName =
  "inline-flex min-w-0 max-w-48 sm:max-w-60 items-center gap-1.5 rounded-md text-xs font-medium text-zinc-500 focus:outline-none focus-visible:ring-2 focus-visible:ring-accent-500/60 disabled:cursor-not-allowed disabled:opacity-50 dark:text-zinc-400";

export interface ProjectMenuProps {
  project?: ProjectInfo;
  projects: readonly ProjectInfo[];
  onProjectChange: (projectId: string) => void;
  placeholder?: string;
  disabled?: boolean;
}

export function ProjectMenu({
  project,
  projects,
  onProjectChange,
  placeholder = "Select a project",
  disabled = false,
}: ProjectMenuProps) {
  const items = useMemo(
    () => projects.map((item) => ({ value: item.id, label: item.name })),
    [projects],
  );

  return (
    <Select
      value={project?.id ?? null}
      items={items}
      disabled={disabled}
      onValueChange={(nextValue) => {
        if (typeof nextValue === "string" && nextValue !== project?.id) {
          onProjectChange(nextValue);
        }
      }}
    >
      <SelectTrigger
        variant="inline"
        aria-label={project ? `Project: ${project.name}` : placeholder}
        title={project?.name ?? placeholder}
        className={projectTriggerClassName}
      >
        <Folder
          className="size-3.5 shrink-0 text-zinc-400"
          aria-hidden="true"
        />
        <SelectValue
          placeholder={placeholder}
          className="block min-w-0 flex-1 truncate text-left"
        />
        <SelectIcon>
          <ChevronDown
            aria-hidden="true"
            className="size-3 shrink-0 text-zinc-400 transition-transform duration-200 group-data-popup-open:rotate-180"
          />
        </SelectIcon>
      </SelectTrigger>

      <SelectContent
        side="top"
        align="start"
        sideOffset={12}
        alignItemWithTrigger={false}
        className={cn(
          popoverSurfaceClassName,
          "w-64 max-w-[calc(100vw-2rem)] ring-0",
        )}
        listClassName="shell-scroll max-h-60 overflow-y-auto"
      >
        <SelectGroup>
          <SelectLabel className="px-3 pt-1.5 pb-1.5 text-xs font-medium text-zinc-500 dark:text-zinc-400">
            Projects
          </SelectLabel>
          {projects.map((item) => (
            <SelectItem
              key={item.id}
              value={item.id}
              label={item.name}
              showIndicator={false}
              className="cursor-pointer gap-2.5 rounded-xl px-3 py-2 text-sm text-zinc-900 focus:bg-transparent data-highlighted:bg-zinc-100 data-selected:bg-zinc-100 data-selected:font-medium dark:text-zinc-100 dark:data-highlighted:bg-zinc-800/70 dark:data-selected:bg-zinc-800/80"
            >
              <Folder
                className="size-4 shrink-0 text-zinc-500 dark:text-zinc-400"
                aria-hidden="true"
              />
              <span className="truncate" title={item.name}>
                {item.name}
              </span>
            </SelectItem>
          ))}
        </SelectGroup>
      </SelectContent>
    </Select>
  );
}
