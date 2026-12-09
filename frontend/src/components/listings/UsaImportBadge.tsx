"use client";

import {
  LISTING_USA_IMPORT_LABEL,
  LISTING_USA_IMPORT_SHORT_LABEL,
  listingAuctionLocationLabel,
} from "@/lib/listing-usa-import";
import { cn } from "@/lib/utils";
import type { Listing } from "@/types/api";

type Props = {
  /** Компактний оверлей на фото картки. */
  variant?: "overlay" | "pill" | "label";
  className?: string;
  /** Для «Авто в США / Канаді» за локацією лота. */
  listing?: Listing | null;
};

/** Позначка локації аукціону / імпорту США. */
export function UsaImportBadge({ variant = "pill", className, listing }: Props) {
  const label = listing
    ? listingAuctionLocationLabel(listing, { short: variant === "overlay" })
    : variant === "overlay"
      ? LISTING_USA_IMPORT_SHORT_LABEL
      : LISTING_USA_IMPORT_LABEL;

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
