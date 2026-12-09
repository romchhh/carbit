"use client";

import { cn } from "@/lib/utils";

type Props = {
  /** Компактний оверлей на фото картки. */
  variant?: "overlay" | "pill" | "label";
  className?: string;
};

/** Позначка «був у ДТП» для карток і сторінки оголошення. */
export function AccidentBadge({ variant = "pill", className }: Props) {
  const label = "Був у ДТП";

  if (variant === "overlay") {
    return (
      <span
        className={cn(
          "rounded-md bg-ink/70 px-2 py-0.5 text-[10px] font-medium tracking-wide text-white backdrop-blur-sm",
          className,
        )}
      >
        {label}
      </span>
    );
  }

  if (variant === "label") {
    return (
      <span
        className={cn(
          "inline-flex rounded-md bg-surface px-2 py-0.5 text-[11px] font-medium text-ink/70",
          className,
        )}
      >
        {label}
      </span>
    );
  }

  return (
    <span
      className={cn(
        "rounded-md bg-surface px-2 py-0.5 text-[11px] font-medium text-ink/70",
        className,
      )}
    >
      {label}
    </span>
  );
}
