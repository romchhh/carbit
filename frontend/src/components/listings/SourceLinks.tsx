"use client";

import Image from "next/image";
import {
  listingAttributionUrl,
  listingOpenLabel,
  listingSourceIcon,
  listingSourceLabel,
} from "@/lib/listing-source";
import { IconGlobe } from "@/components/icons";
import { openExternalUrl } from "@/lib/open-external";
import { cn } from "@/lib/utils";
import type { Listing, ListingSourceLink } from "@/types/api";

const SOURCE_ORDER = ["auto_ria", "olx", "car_market", "lubeavto", "reono", "imperiya", "udrive", "telegram", "copart", "iaai"] as const;

function rank(source: string): number {
  const i = SOURCE_ORDER.indexOf(source as (typeof SOURCE_ORDER)[number]);
  return i === -1 ? 9 : i;
}

/** Усі джерела оголошення: канонічне + дзеркала (AUTO.RIA першим). */
export function listingSourceLinks(
  listing: Listing,
  opts?: { alternatesOnly?: boolean },
): ListingSourceLink[] {
  const bySource = new Map<string, ListingSourceLink>();
  if (listing.url) {
    bySource.set(listing.source, {
      source: listing.source,
      url: listing.url,
      id: listing.id,
    });
  }
  for (const alt of listing.alternate_sources ?? []) {
    if (!alt?.url || !alt.source) continue;
    if (!bySource.has(alt.source)) {
      bySource.set(alt.source, {
        source: alt.source,
        url: alt.url,
        id: alt.id ?? undefined,
      });
    }
  }
  const links = [...bySource.values()].sort((a, b) => rank(a.source) - rank(b.source));
  if (opts?.alternatesOnly) {
    return links.filter(link => link.source !== listing.source);
  }
  return links;
}

/** Скільки майданчиків стоїть за карткою (канонічне + дзеркала). */
export function listingOfferCount(listing: Listing): number {
  return Math.max(1, listingSourceLinks(listing).length);
}

/** Об'єднує дзеркала з кількох копій оголошення, без дублікатів джерела. */
export function mergeSourceLinks(
  ...groups: Array<ListingSourceLink[] | null | undefined>
): ListingSourceLink[] {
  const bySource = new Map<string, ListingSourceLink>();
  for (const group of groups) {
    for (const link of group ?? []) {
      if (!link?.source || !link?.url) continue;
      if (!bySource.has(link.source)) {
        bySource.set(link.source, {
          source: link.source,
          url: link.url,
          id: link.id ?? undefined,
        });
      }
    }
  }
  return [...bySource.values()].sort((a, b) => rank(a.source) - rank(b.source));
}

/** Підвантаження з БД не повинно затирати дзеркала, знайдені в живому пошуку. */
export function keepListingMirrors(
  fresh: Listing,
  ...prior: Array<Listing | null | undefined>
): Listing {
  return {
    ...fresh,
    alternate_sources: mergeSourceLinks(
      fresh.alternate_sources,
      ...prior.map(item => item?.alternate_sources),
    ),
  };
}

type Props = {
  listing: Listing;
  className?: string;
  /** Лише іконки без підписів (картки). */
  iconOnly?: boolean;
  /** Лише дзеркала, без канонічного джерела («Також на …»). */
  alternatesOnly?: boolean;
  size?: "sm" | "md";
  stopPropagation?: boolean;
};

export function SourceLinks({
  listing,
  className,
  iconOnly = false,
  alternatesOnly = false,
  size = "sm",
  stopPropagation = true,
}: Props) {
  const links = listingSourceLinks(listing, { alternatesOnly });
  if (links.length === 0) return null;

  const iconPx = size === "md" ? 18 : 14;
  const pad = size === "md" ? "p-1.5" : "p-1";

  return (
    <div
      className={cn("inline-flex flex-wrap items-center gap-1.5", className)}
      onClick={stopPropagation ? e => e.stopPropagation() : undefined}
      onKeyDown={stopPropagation ? e => e.stopPropagation() : undefined}
    >
      {links.map(link => {
        const icon = listingSourceIcon(link.source);
        const label = listingSourceLabel(link.source);
        return (
          <a
            key={`${link.source}-${link.url}`}
            href={link.url}
            target="_blank"
            rel="noopener noreferrer"
            title={label}
            aria-label={`Відкрити на ${label}`}
            onClick={e => openExternalUrl(link.url, e)}
            className={cn(
              "inline-flex items-center gap-1 rounded-md border border-border/80 bg-white/95 shadow-sm transition-colors hover:border-emerald/40 hover:bg-white",
              pad,
              iconOnly ? "" : "pr-2",
            )}
          >
            {icon ? (
              <Image
                src={icon}
                alt=""
                width={iconPx}
                height={iconPx}
                className="rounded-sm object-contain"
                unoptimized
              />
            ) : null}
            {!iconOnly && (
              <span className="text-[10px] font-semibold text-ink">{label}</span>
            )}
          </a>
        );
      })}
    </div>
  );
}

/** Кнопки «Відкрити на …» для кожного майданчика (без дубля «Також на» зверху). */
export function ListingOpenCta({
  listing,
  className,
  iconOnly = false,
}: {
  listing: Listing;
  className?: string;
  /** Лише іконка (сторінка / картка оголошення). */
  iconOnly?: boolean;
}) {
  const links = listingSourceLinks(listing);
  if (links.length === 0) return null;
  return (
    <div className={cn(iconOnly ? "flex flex-wrap gap-2" : "flex flex-col gap-2", className)}>
      {links.map((link, index) => {
        const icon = listingSourceIcon(link.source);
        const label = listingOpenLabel(link.source);
        return (
          <a
            key={`${link.source}-${link.url}`}
            href={link.url}
            target="_blank"
            rel="noopener noreferrer"
            title={label}
            aria-label={label}
            onClick={e => openExternalUrl(link.url, e)}
            className={cn(
              iconOnly
                ? "inline-flex h-11 w-11 items-center justify-center rounded-full border border-border bg-white shadow-sm transition-colors hover:border-emerald/40 hover:bg-surface"
                : cn(
                    "group inline-flex w-full items-center justify-center gap-2 rounded-full px-3.5 py-3 text-[15px] font-bold transition-all duration-300 hover:-translate-y-0.5 active:translate-y-0 active:scale-[0.98]",
                    index === 0
                      ? "bg-emerald text-white shadow-md shadow-emerald/25 hover:bg-emerald-dark hover:shadow-lg hover:shadow-emerald/35"
                      : "border border-border bg-white text-ink shadow-sm hover:bg-surface",
                  ),
            )}
          >
            {icon ? (
              <Image
                src={icon}
                alt=""
                width={iconOnly ? 22 : 18}
                height={iconOnly ? 22 : 18}
                className="rounded-sm object-contain"
                unoptimized
              />
            ) : (
              <IconGlobe size={iconOnly ? 22 : 18} />
            )}
            {!iconOnly ? label : null}
          </a>
        );
      })}
    </div>
  );
}

/** «Дані надано» — іконки майданчиків без текстових назв. */
export function SourceAttributionLinks({
  listing,
  className,
  size = "sm",
}: {
  listing: Listing;
  className?: string;
  size?: "sm" | "md";
}) {
  const links = listingSourceLinks(listing);
  if (links.length === 0) return null;

  const iconPx = size === "md" ? 18 : 14;
  const pad = size === "md" ? "p-1.5" : "p-1";

  return (
    <span className={cn("inline-flex flex-wrap items-center gap-1.5 align-middle", className)}>
      {links.map(link => {
        const icon = listingSourceIcon(link.source);
        const label = listingSourceLabel(link.source);
        const href = listingAttributionUrl(link.source, link.url);
        return (
          <a
            key={`${link.source}-${link.url}-attr`}
            href={href}
            target="_blank"
            rel="noopener noreferrer"
            title={label}
            aria-label={label}
            onClick={e => openExternalUrl(href, e)}
            className={cn(
              "inline-flex items-center rounded-md border border-border/80 bg-white/95 shadow-sm transition-colors hover:border-emerald/40 hover:bg-white",
              pad,
            )}
          >
            {icon ? (
              <Image
                src={icon}
                alt=""
                width={iconPx}
                height={iconPx}
                className="rounded-sm object-contain"
                unoptimized
              />
            ) : (
              <IconGlobe size={iconPx} className="text-muted" />
            )}
          </a>
        );
      })}
    </span>
  );
}
