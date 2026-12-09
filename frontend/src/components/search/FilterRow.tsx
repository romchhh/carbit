"use client";

import { type ReactNode } from "react";
import { cn } from "@/lib/utils";

type Props = {
  label: string;
  value?: string;
  onClick?: () => void;
  className?: string;
  disabled?: boolean;
  leading?: ReactNode;
  /** Компактніший рядок для вузької лівої колонки. */
  compact?: boolean;
};

export function FilterRow({ label, value, onClick, className, disabled, leading, compact }: Props) {
  const filled = Boolean(value?.trim());

  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      className={cn(
        "group flex w-full items-center justify-between text-left transition-[border-color,background-color,box-shadow]",
        "border bg-white focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald/20",
        filled
          ? "border-emerald/30 bg-emerald/[0.04] hover:border-emerald/45"
          : "border-border/90 hover:border-ink/20 hover:bg-surface/40",
        compact
          ? "gap-2 rounded-xl px-3 py-2.5 lg:px-2.5 lg:py-2"
          : "gap-3 rounded-2xl px-4 py-3.5",
        disabled && "cursor-not-allowed opacity-50",
        className,
      )}
    >
      <span className={cn("flex min-w-0 flex-1 flex-col items-start", compact ? "gap-0.5" : "gap-0.5")}>
        {filled ? (
          <span
            className={cn(
              "font-medium uppercase tracking-[0.04em] text-muted",
              compact ? "text-[10px]" : "text-[11px]",
            )}
          >
            {label}
          </span>
        ) : null}
        <span className={cn("flex min-w-0 w-full items-center", compact ? "gap-2" : "gap-2.5")}>
          {leading}
          <span
            className={cn(
              "truncate",
              compact ? "text-[13px]" : "text-[15px]",
              filled ? "font-semibold text-ink" : "font-medium text-muted",
            )}
          >
            {filled ? value : label}
          </span>
        </span>
      </span>
      <svg
        width="8"
        height="14"
        viewBox="0 0 8 14"
        fill="none"
        className="shrink-0 text-muted/50 transition-colors group-hover:text-ink/50"
        aria-hidden
      >
        <path d="M1 1l6 6-6 6" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
    </button>
  );
}
