"use client";

import { useEffect, useState } from "react";
import { Badge } from "@/components/ui/Badge";
import { IconArrowLeft, IconArrowRight, IconEye, IconLocation } from "@/components/icons";
import { ListingActions } from "@/components/listings/ListingActions";
import { ListingCreditCalculatorTrigger } from "@/components/listings/ListingCreditCalculatorTrigger";
import { ListingFavoriteButton } from "@/components/listings/ListingFavoriteButton";
import { ListingCompareButton } from "@/components/listings/ListingCompareButton";
import { ListingShareButton } from "@/components/listings/ListingShareButton";
import { ListingPhoto } from "@/components/listings/ListingPhoto";
import { ListingPlateOverlay } from "@/components/listings/ListingPlateOverlay";
import { ListingPriceDisplay } from "@/components/listings/ListingPriceDisplay";
import { ListingSpecChips } from "@/components/listings/ListingSpecChips";
import { getAutoRiaHighlights } from "@/lib/auto-ria-details";
import { SourceBadge } from "@/components/listings/SourceBadge";
import { SourceLinks } from "@/components/listings/SourceLinks";
import { PublishedTimeBadge } from "@/components/listings/PublishedTimeBadge";
import { AccidentBadge } from "@/components/listings/AccidentBadge";
import { UsaImportBadge } from "@/components/listings/UsaImportBadge";
import { resolveListingPriceUah } from "@/lib/bisbank-credit-calculator";
import { resolveListingAccidentHad } from "@/lib/listing-accident";
import { resolveListingUsaImport } from "@/lib/listing-usa-import";
import { listingIsNewCar } from "@/lib/listing-source";
import { auctionMetaLine } from "@/lib/auction-listing";
import { isAuctionListing, listingSellerLabel } from "@/lib/listing-seller";
import { useListingVinCheck } from "@/hooks/useVinCheckCache";
import { useListingPhotoHydration } from "@/hooks/useListingPhotoHydration";
import { useListingViewed } from "@/hooks/useListingViewed";
import { hasVinCheck, resolveListingVin } from "@/lib/vin-check";
import { cn, publishedAgoLabel, refreshedAgoLabel } from "@/lib/utils";
import { resolveDisplayCurrency, type DisplayCurrency } from "@/lib/display-currency";
import { useAuth } from "@/contexts/AuthProvider";
import type { Listing } from "@/types/api";

type Props = {
  listing: Listing;
  onClick: () => void;
  className?: string;
  isFavorite?: boolean;
  favoriteLoading?: boolean;
  onToggleFavorite?: () => void;
  isCompared?: boolean;
  compareDisabled?: boolean;
  onToggleCompare?: () => void;
  /** Валюта відображення ($ за замовчуванням). */
  displayCurrency?: DisplayCurrency;
  /** Приховати бейджі зниження (напр. у сповіщеннях — вже є банер зверху). */
  hidePriceDrop?: boolean;
};

function shortRegion(region: string) {
  const city = region.split(",")[0]?.trim();
  return city || region;
}

export function ListingCard({
  listing,
  onClick,
  className,
  isFavorite = false,
  favoriteLoading = false,
  onToggleFavorite,
  isCompared = false,
  compareDisabled = false,
  onToggleCompare,
  displayCurrency: displayCurrencyProp,
  hidePriceDrop = false,
}: Props) {
  const { user } = useAuth();
  const displayCurrency = resolveDisplayCurrency(
    displayCurrencyProp ?? user?.preferred_currency,
  );
  const { images, rootRef, photosPending, listing: hydrated } = useListingPhotoHydration(listing);
  const display = hydrated;
  const isViewed = useListingViewed(listing.id);
  const region = typeof display.region === "string" ? display.region : "";
  const sellerLabel = listingSellerLabel(display);
  const resolvedVin = resolveListingVin(display);
  const cachedVinCheck = useListingVinCheck(display);
  const showVinBlock =
    Boolean(resolvedVin) || hasVinCheck(display) || Boolean(display.vin_checked);
  const highlights = getAutoRiaHighlights(display.source_data).slice(0, 3);
  const isAuction = isAuctionListing(display);
  const auctionMeta = isAuction ? auctionMetaLine(display) : "";
  const publishedLabel = publishedAgoLabel(display.published_at);
  const refreshedLabel =
    display.refreshed_at && display.refreshed_at !== display.published_at
      ? refreshedAgoLabel(display.refreshed_at)
      : "";
  // На фото — дата публікації, не lastRefresh (підняття на OLX).
  const timeBadgeDate = display.published_at;
  const hasMirrorSources = (display.alternate_sources?.length ?? 0) > 0;
  const isNewForMonitor = Boolean(display.is_new);
  const isNewCar = listingIsNewCar(display);
  const hadAccident = resolveListingAccidentHad(display) === true;
  const isUsaImport = resolveListingUsaImport(display);
  // Кредит для лотів у США нерелевантний як основна CTA.
  const showCreditCta = !isAuction && resolveListingPriceUah(display) > 0;
  const plateLabel = display.plate?.trim() || "";
  const [photoIndex, setPhotoIndex] = useState(0);
  const photoCount = images.length;
  const safeIndex = photoCount > 0 ? ((photoIndex % photoCount) + photoCount) % photoCount : 0;
  const currentPhoto = photoCount > 0 ? images[safeIndex] : null;
  const showGalleryNav = photoCount > 1;

  const goPhoto = (delta: number) => (e: React.MouseEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setPhotoIndex(prev => {
      const next = prev + delta;
      if (next < 0) return photoCount - 1;
      if (next >= photoCount) return 0;
      return next;
    });
  };

  useEffect(() => {
    setPhotoIndex(0);
  }, [listing.id, photoCount]);

  const handlePhotoAreaEnter = () => {
    if (photoCount <= 1) return;
    setPhotoIndex(prev => (prev + 1) % photoCount);
  };

  const handlePhotoAreaLeave = () => {
    setPhotoIndex(0);
  };

  return (
    <article
      ref={rootRef as React.RefObject<HTMLElement>}
      role="button"
      tabIndex={0}
      onClick={onClick}
      onKeyDown={e => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onClick();
        }
      }}
      className={cn(
        "group relative cursor-pointer overflow-hidden rounded-2xl border border-border/80 bg-white text-left shadow-[0_2px_12px_-6px_rgba(10,12,14,0.12)] transition-[border-color,box-shadow,opacity]",
        "hover:border-emerald/35 hover:shadow-[0_10px_28px_-12px_rgba(16,185,129,0.25)]",
        "focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald/40",
        "sm:flex sm:gap-5 sm:p-5 lg:gap-6 lg:p-6 lg:rounded-[1.35rem]",
        isNewForMonitor && "border-emerald/40 ring-1 ring-emerald/20",
        isViewed && "border-border/70 bg-surface/40 opacity-[0.92]",
        className,
      )}
      onMouseEnter={handlePhotoAreaEnter}
      onMouseLeave={handlePhotoAreaLeave}
    >
      {/* Mobile: full-width photo on top */}
      <div className="relative aspect-[16/10] w-full bg-surface sm:hidden">
        <ListingPhoto
          src={currentPhoto}
          alt={display.title}
          pending={photosPending && !currentPhoto}
          sizes="100vw"
          pendingLabel="Завантаження фото…"
        />
        <div className="absolute inset-x-0 top-0 z-[1] flex items-start justify-between gap-2 p-3">
          <div className="flex flex-wrap items-center gap-1.5">
            {isNewForMonitor && (
              <span className="rounded-full bg-emerald px-2.5 py-1 text-[10px] font-semibold text-white">
                Нове
              </span>
            )}
            {isNewCar && (
              <span className="rounded-full bg-blue-600 px-2.5 py-1 text-[10px] font-semibold text-white">
                Новий
              </span>
            )}
            {!isAuction && hadAccident && <AccidentBadge variant="overlay" />}
            {!isAuction && isUsaImport && (
              <UsaImportBadge variant="overlay" listing={display} />
            )}
          </div>
          <div className="flex items-center gap-1.5">
            <ListingShareButton listing={display} variant="overlay" />
            {onToggleCompare && (
              <ListingCompareButton
                active={isCompared}
                disabled={compareDisabled}
                onToggle={onToggleCompare}
                variant="overlay"
              />
            )}
            {onToggleFavorite && (
              <ListingFavoriteButton
                active={isFavorite}
                loading={favoriteLoading}
                onToggle={onToggleFavorite}
                variant="overlay"
              />
            )}
            {!isAuction ? (
              <span className="rounded-full bg-ink/75 px-2.5 py-1 text-[10px] font-medium text-white">
                {sellerLabel}
              </span>
            ) : null}
          </div>
        </div>
        {showGalleryNav && (
          <>
            <button
              type="button"
              aria-label="Попереднє фото"
              onClick={goPhoto(-1)}
              className={cn(
                "absolute left-2 top-1/2 z-[1] flex h-9 w-9 -translate-y-1/2 items-center justify-center",
                "rounded-full bg-ink/70 text-white shadow-sm backdrop-blur-sm",
                "active:bg-ink/85 focus:outline-none",
              )}
            >
              <IconArrowLeft size={16} />
            </button>
            <button
              type="button"
              aria-label="Наступне фото"
              onClick={goPhoto(1)}
              className={cn(
                "absolute right-2 top-1/2 z-[1] flex h-9 w-9 -translate-y-1/2 items-center justify-center",
                "rounded-full bg-ink/70 text-white shadow-sm backdrop-blur-sm",
                "active:bg-ink/85 focus:outline-none",
              )}
            >
              <IconArrowRight size={16} />
            </button>
            <span className="absolute bottom-2 right-2 z-[1] rounded-full bg-ink/70 px-1.5 py-0.5 text-[10px] font-medium tabular-nums text-white backdrop-blur-sm">
              {safeIndex + 1}/{photoCount}
            </span>
          </>
        )}
        {!isAuction ? (
          <div className="absolute bottom-2 left-2 z-[1]">
            <PublishedTimeBadge date={timeBadgeDate} short />
          </div>
        ) : null}
        {plateLabel ? (
          <div className="absolute bottom-2 left-1/2 z-[2] -translate-x-1/2">
            <ListingPlateOverlay plate={plateLabel} />
          </div>
        ) : null}
      </div>

      {/* Desktop: thumbnail left with photo arrows */}
      <div className="relative hidden h-44 w-64 shrink-0 overflow-hidden rounded-xl bg-surface sm:block lg:h-56 lg:w-[22rem] lg:rounded-2xl">
        <ListingPhoto
          src={currentPhoto}
          alt={display.title}
          pending={photosPending && !currentPhoto}
          sizes="(min-width: 1024px) 352px, 256px"
          imageClassName="transition-transform duration-300 group-hover:scale-[1.02]"
          pendingLabel="фото…"
          logoClassName="h-10 sm:h-11"
        />
        <div className="absolute right-2 top-2 z-[1] flex items-center gap-1.5">
          <ListingShareButton listing={display} variant="overlay" />
          {onToggleCompare && (
            <ListingCompareButton
              active={isCompared}
              disabled={compareDisabled}
              onToggle={onToggleCompare}
              variant="overlay"
            />
          )}
          {onToggleFavorite && (
            <ListingFavoriteButton
              active={isFavorite}
              loading={favoriteLoading}
              onToggle={onToggleFavorite}
              variant="overlay"
            />
          )}
        </div>
        {showGalleryNav && (
          <>
            <button
              type="button"
              aria-label="Попереднє фото"
              onClick={goPhoto(-1)}
              className={cn(
                "absolute left-1.5 top-1/2 z-[1] flex h-8 w-8 -translate-y-1/2 items-center justify-center lg:h-9 lg:w-9",
                "rounded-full bg-ink/70 text-white opacity-0 shadow-sm backdrop-blur-sm transition-opacity",
                "hover:bg-ink/85 group-hover:opacity-100 focus:opacity-100 focus:outline-none",
              )}
            >
              <IconArrowLeft size={14} />
            </button>
            <button
              type="button"
              aria-label="Наступне фото"
              onClick={goPhoto(1)}
              className={cn(
                "absolute right-1.5 top-1/2 z-[1] flex h-8 w-8 -translate-y-1/2 items-center justify-center lg:h-9 lg:w-9",
                "rounded-full bg-ink/70 text-white opacity-0 shadow-sm backdrop-blur-sm transition-opacity",
                "hover:bg-ink/85 group-hover:opacity-100 focus:opacity-100 focus:outline-none",
              )}
            >
              <IconArrowRight size={14} />
            </button>
            <span className="absolute bottom-2 right-2 z-[1] rounded-full bg-ink/70 px-1.5 py-0.5 text-[10px] font-medium tabular-nums text-white backdrop-blur-sm">
              {safeIndex + 1}/{photoCount}
            </span>
          </>
        )}
        {!isAuction ? (
          <div className="absolute bottom-2 left-2 z-[1]">
            <PublishedTimeBadge date={timeBadgeDate} short />
          </div>
        ) : null}
        {plateLabel ? (
          <div className="absolute bottom-2 left-1/2 z-[2] -translate-x-1/2">
            <ListingPlateOverlay plate={plateLabel} />
          </div>
        ) : null}
      </div>

      <div className="flex min-w-0 flex-1 flex-col p-4 pt-3.5 sm:justify-center sm:p-0">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0 flex-1">
            {isAuction && region.trim() ? (
              <p className="mb-1.5 flex items-center gap-1 truncate text-[12px] font-medium text-muted sm:mb-2 sm:text-[13px]">
                <IconLocation size={13} className="shrink-0 text-muted" aria-hidden />
                <span className="truncate">{region}</span>
              </p>
            ) : null}
            <div className="flex flex-wrap items-center gap-2">
              {isNewForMonitor && (
                <span className="hidden rounded-full bg-emerald px-2 py-0.5 text-[10px] font-semibold text-white sm:inline-flex">
                  Нове
                </span>
              )}
              {isNewCar && (
                <span className="hidden rounded-full bg-blue-600 px-2 py-0.5 text-[10px] font-semibold text-white sm:inline-flex">
                  Новий
                </span>
              )}
              {!isAuction && hadAccident && (
                <AccidentBadge variant="label" className="hidden sm:inline-flex" />
              )}
              {!isAuction && isUsaImport && (
                <UsaImportBadge
                  variant="label"
                  listing={display}
                  className="hidden sm:inline-flex"
                />
              )}
              <h3 className="line-clamp-2 text-[16px] font-semibold leading-snug tracking-tight text-ink sm:text-[16px] sm:line-clamp-2 lg:text-[18px]">
                {display.title}
              </h3>
            </div>
            <div className="mt-2 sm:hidden">
              <ListingPriceDisplay
                listing={display}
                displayCurrency={displayCurrency}
                priceClassName="text-[22px] leading-none"
                showBadge={!hidePriceDrop}
              />
            </div>
          </div>
          <div className="hidden shrink-0 text-right sm:block">
            <ListingPriceDisplay
              listing={display}
              displayCurrency={displayCurrency}
              priceClassName="text-[22px] leading-none lg:text-[24px]"
              className="items-end"
              showBadge={!hidePriceDrop}
            />
          </div>
        </div>

        <ListingSpecChips
          listing={display}
          className="mt-2.5 sm:mt-3"
          extras={highlights}
        />

        {showVinBlock && (
          <div
            className="mt-3 flex flex-col gap-2"
            onClick={e => e.stopPropagation()}
            onKeyDown={e => e.stopPropagation()}
          >
            <div className="flex flex-wrap items-center gap-2">
              {resolvedVin && (
                <span className="rounded-full bg-surface px-2.5 py-1 font-mono text-[11px] font-medium tracking-wide text-ink">
                  VIN: {resolvedVin}
                </span>
              )}
              {display.vin_checked && !cachedVinCheck && (
                <Badge variant="emerald" className="text-[10px]">
                  VIN перевірено
                </Badge>
              )}
            </div>
          </div>
        )}

        <div
          className="mt-3"
          onClick={e => e.stopPropagation()}
          onKeyDown={e => e.stopPropagation()}
        >
          <ListingActions
            listing={display}
            displayCurrency={displayCurrency}
            vinSize="sm"
            vinShowSummary
            showCredit={false}
          />
        </div>

        <div className="mt-3 border-t border-border/50 pt-3 sm:mt-auto sm:pt-3">
          <div className="flex items-center gap-2">
            <div className="min-w-0 flex-1">
              {isAuction ? (
                auctionMeta ? (
                  <p className="text-[12px] font-medium leading-snug text-muted">{auctionMeta}</p>
                ) : (
                  <p className="text-[12px] text-muted">{sellerLabel}</p>
                )
              ) : (
                <>
                  <p className="flex items-center gap-1 truncate text-[13px] font-medium text-ink">
                    {shortRegion(region) ? (
                      <>
                        <IconLocation size={13} className="shrink-0 text-muted" aria-hidden />
                        <span className="truncate">{shortRegion(region)}</span>
                      </>
                    ) : (
                      "—"
                    )}
                  </p>
                  <p className="mt-0.5 truncate text-[11px] text-muted">
                    {refreshedLabel ? (
                      <>
                        {refreshedLabel}
                        {publishedLabel ? ` · ${publishedLabel}` : ""}
                      </>
                    ) : (
                      publishedLabel || "—"
                    )}
                  </p>
                </>
              )}
            </div>
            <div
              className="flex shrink-0 items-center gap-1.5"
              onClick={e => e.stopPropagation()}
              onKeyDown={e => e.stopPropagation()}
            >
              {isAuction && display.url ? (
                <a
                  href={display.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex h-9 shrink-0 items-center justify-center rounded-full bg-ink px-3.5 text-[11px] font-semibold text-white shadow-sm transition-colors hover:bg-ink-2 sm:h-10 sm:px-4 sm:text-[12px]"
                >
                  Bid now
                </a>
              ) : null}
              {showCreditCta ? (
                <ListingCreditCalculatorTrigger
                  listing={display}
                  displayCurrency={displayCurrency}
                  compact
                  className="!h-8 shrink-0 !rounded-full !px-3 text-[11px] sm:!h-9 sm:!px-3.5 sm:text-[12px]"
                />
              ) : null}
              {hasMirrorSources && (
                <span className="hidden rounded-full bg-indigo-50 px-1.5 py-0.5 text-[10px] font-semibold text-indigo-700 sm:inline-flex">
                  VIN-дубль
                </span>
              )}
              {hasMirrorSources ? (
                <SourceLinks listing={display} iconOnly />
              ) : (
                <SourceBadge source={listing.source} variant="outline" showLabel={false} />
              )}
              {!isAuction ? (
                <span className="max-w-[5.5rem] truncate text-[11px] text-muted sm:max-w-none">
                  {sellerLabel}
                </span>
              ) : null}
              <span
                className={cn(
                  "flex h-9 w-9 shrink-0 items-center justify-center rounded-full transition duration-200 sm:h-10 sm:w-10",
                  isViewed
                    ? "bg-surface text-muted ring-1 ring-border/70"
                    : "bg-emerald text-white shadow-sm group-hover:bg-emerald-dark",
                )}
                aria-hidden
              >
                {isViewed ? <IconEye size={15} /> : <IconArrowRight size={17} />}
              </span>
            </div>
          </div>
        </div>
      </div>
    </article>
  );
}
