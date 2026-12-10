"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { auctionSearch, listings as listingsApi, favorites as favoritesApi } from "@/lib/api";
import type { Listing } from "@/types/api";
import { ListingActions } from "@/components/listings/ListingActions";
import {
  keepListingMirrors,
  SourceAttributionLinks,
} from "@/components/listings/SourceLinks";
import { Button } from "@/components/ui/Button";
import { IconArrowLeft, IconArrowRight, IconHeart } from "@/components/icons";
import { ListingShareButton } from "@/components/listings/ListingShareButton";
import { useAuth } from "@/contexts/AuthProvider";
import {
  formatEngineVolume,
  resolveListingEngineVolume,
  resolveListingMileage,
} from "@/lib/listing-specs";
import {
  formatMileage,
  cn,
  publishedAgoLabel,
} from "@/lib/utils";
import { ListingPriceDisplay } from "@/components/listings/ListingPriceDisplay";
import { ListingSpecChips } from "@/components/listings/ListingSpecChips";
import { AuctionListingDetails } from "@/components/listings/AuctionListingDetails";
import { ListingPhoto } from "@/components/listings/ListingPhoto";
import { ListingPlateBadge } from "@/components/listings/ListingPlateBadge";
import { PublishedTimeBadge } from "@/components/listings/PublishedTimeBadge";
import { AuctionTimeBadge } from "@/components/listings/AuctionTimeBadge";
import { AutoRiaListingDetails } from "@/components/listings/AutoRiaListingDetails";
import { AccidentBadge } from "@/components/listings/AccidentBadge";
import { UsaImportBadge } from "@/components/listings/UsaImportBadge";
import { resolveListingAccidentHad } from "@/lib/listing-accident";
import { resolveListingUsaImport } from "@/lib/listing-usa-import";
import { resolveDisplayCurrency } from "@/lib/display-currency";
import { loadRecentListings, saveRecentListing } from "@/lib/recent-listings";
import { normalizeListingIdParam } from "@/lib/listing-share";
import { listingHasAutoRiaDetails } from "@/lib/auto-ria-details";
import { ensureListingGallery, listingShouldFetchGallery } from "@/lib/listing-gallery";
import { SellerContactBlock } from "@/components/listings/SellerContactBlock";
import { hasSellerContact } from "@/lib/seller-contact";
import {
  auctionMetaLine,
  resolveAuctionDatetime,
} from "@/lib/auction-listing";
import { isAuctionListing } from "@/lib/listing-seller";

export default function ListingDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const router = useRouter();
  const pathname = usePathname();
  const { user } = useAuth();
  const [listing, setListing] = useState<Listing | null>(null);
  const [loading, setLoading] = useState(true);
  const [notFound, setNotFound] = useState(false);
  const [isFavorite, setIsFavorite] = useState(false);
  const [photoIndex, setPhotoIndex] = useState(0);
  const galleryRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let cancelled = false;
    const enrichAbort = new AbortController();

    params.then(p => {
      const listingId = normalizeListingIdParam(p.id);
      if (!listingId) {
        setListing(null);
        setNotFound(true);
        setLoading(false);
        return;
      }

      // Месенджери інколи склеюють title до path — чистимо URL.
      let decodedRaw = p.id;
      try {
        decodedRaw = decodeURIComponent(p.id);
      } catch {
        /* ignore */
      }
      if (decodedRaw !== listingId) {
        router.replace(`/app/listing/${encodeURIComponent(listingId)}`);
        return;
      }

      setLoading(true);
      setNotFound(false);
      listingsApi
        .get(listingId)
        .then(data => {
          if (cancelled) return;
          const cached = loadRecentListings().find(item => item.id === data.id);
          const merged = keepListingMirrors(data, cached);
          setListing(merged);
          saveRecentListing(merged);
          setNotFound(false);
          if (isAuctionListing(merged)) {
            const sd =
              merged.source_data && typeof merged.source_data === "object"
                ? (merged.source_data as Record<string, unknown>)
                : {};
            const alreadyEnriched =
              sd.details_enriched === true &&
              (sd.gallery_enriched === true || (merged.images?.length ?? 0) > 1);
            if (!alreadyEnriched) {
              auctionSearch
                .enrich(merged, enrichAbort.signal)
                .then(fresh => {
                  if (cancelled) return;
                  setListing(prev => keepListingMirrors(fresh, prev, cached));
                })
                .catch(() => {});
            }
          } else if (listingShouldFetchGallery(merged)) {
            ensureListingGallery(merged)
              .then(fresh => {
                if (cancelled) return;
                setListing(prev => keepListingMirrors(fresh, prev, cached));
              })
              .catch(() => {});
          } else if (
            data.source === "auto_ria" &&
            (data.images?.length ?? 0) < 2
          ) {
            listingsApi
              .ensurePhotos(data.id)
              .then(fresh => {
                if (cancelled) return;
                setListing(prev => keepListingMirrors(fresh, prev, cached));
              })
              .catch(() => {});
          }
        })
        .catch(() => {
          if (cancelled) return;
          const cached = loadRecentListings().find(item => item.id === listingId);
          if (cached) {
            setListing(cached);
            saveRecentListing(cached);
            setNotFound(false);
            return;
          }
          setListing(null);
          setNotFound(true);
        })
        .finally(() => {
          if (!cancelled) setLoading(false);
        });
      if (user) {
        favoritesApi.check(listingId).then(r => {
          if (!cancelled) setIsFavorite(r.is_favorite);
        }).catch(() => {});
      }
    });

    return () => {
      cancelled = true;
      enrichAbort.abort();
    };
  }, [params, user, router]);

  const scrollToPhoto = useCallback((index: number) => {
    const container = galleryRef.current;
    if (!container) return;
    const slide = container.children[index] as HTMLElement | undefined;
    if (!slide) return;
    container.scrollTo({ left: slide.offsetLeft, behavior: "smooth" });
    setPhotoIndex(index);
  }, []);

  const toggleFavorite = async () => {
    if (!listing) return;
    if (!user) {
      router.push(`/auth/login?redirect=${encodeURIComponent(pathname)}`);
      return;
    }
    if (isFavorite) {
      await favoritesApi.remove(listing.id);
      setIsFavorite(false);
    } else {
      await favoritesApi.add(listing.id, listing);
      setIsFavorite(true);
    }
  };

  if (loading) {
    return (
      <div className="flex justify-center py-20">
        <div className="h-8 w-8 animate-spin rounded-full border-2 border-emerald border-t-transparent" />
      </div>
    );
  }

  if (notFound || !listing) {
    return (
      <div className="flex flex-col items-center justify-center gap-4 py-16 text-center">
        <p className="text-[15px] font-semibold text-ink">Оголошення не знайдено</p>
        <p className="max-w-xs text-[13px] text-muted">
          Можливо, воно вже зняте з публікації або посилання застаріло.
        </p>
        <Link href={user ? "/app/dashboard" : "/"} className="mt-6 flex justify-center">
          <Button variant="secondary" size="xl" className="w-full min-w-[min(100%,300px)] sm:w-auto sm:min-w-0">
            {user ? "До пошуків" : "На головну"}
          </Button>
        </Link>
      </div>
    );
  }

  const images = Array.isArray(listing.images) ? listing.images : [];
  const publishedLabel = publishedAgoLabel(listing.published_at);
  const hasAutoRiaDetails = listingHasAutoRiaDetails(listing);
  const isAuction = isAuctionListing(listing);
  const descriptionText = isAuction
    ? ""
    : (() => {
        const fromListing = (listing.description || "").trim();
        if (fromListing) return fromListing;
        const fromSource = listing.source_data?.description;
        return typeof fromSource === "string" ? fromSource.trim() : "";
      })();

  const mileageKm = resolveListingMileage(listing);
  const engineVolume = resolveListingEngineVolume(listing);
  const plateLabel = listing.plate?.trim() || "";
  const hadAccident = resolveListingAccidentHad(listing) === true;
  const isUsaImport = resolveListingUsaImport(listing);
  const auctionMeta = isAuction ? auctionMetaLine(listing) : "";
  const auctionDatetime = isAuction ? resolveAuctionDatetime(listing) : null;

  const specs = isAuction
    ? []
    : [
        { label: "Рік", value: listing.year > 0 ? String(listing.year) : null },
        {
          label: "Пробіг",
          value: mileageKm != null && mileageKm > 0 ? formatMileage(mileageKm) : null,
        },
        {
          label: "Обʼєм двигуна",
          value: engineVolume != null ? formatEngineVolume(engineVolume) : null,
        },
        { label: "Паливо", value: listing.fuel?.split(",")[0]?.trim() || null },
        { label: "КПП", value: listing.transmission || null },
        { label: "Регіон", value: listing.region?.split(",")[0]?.trim() || null },
        {
          label: "Продавець",
          value: (() => {
            const type = String(listing.seller_type || "").toLowerCase();
            return type === "dealer" ? "Автосалон" : "Приват";
          })(),
        },
      ].filter(item => item.value);

  return (
    <div className="w-full pb-4 lg:pb-0">
      <div className="mb-3 flex items-center justify-between gap-3 lg:mb-6">
        <button
          type="button"
          onClick={() => router.back()}
          className="inline-flex items-center gap-1.5 rounded-full border border-border/80 bg-white px-3 py-1.5 text-[13px] font-medium text-ink shadow-sm lg:hidden"
        >
          <IconArrowLeft size={14} />
          Назад
        </button>
        <nav className="hidden min-w-0 flex-1 items-center gap-2 text-[12px] text-muted lg:flex">
          <Link href={user ? "/app/dashboard" : "/"} className="shrink-0 hover:text-ink">
            {user ? "Пошуки" : "Головна"}
          </Link>
          <span>/</span>
          <span className="truncate font-medium text-ink">{listing.title}</span>
        </nav>
        <div className="flex shrink-0 items-center gap-2">
          <ListingShareButton listing={listing} size="md" />
          <button
            type="button"
            aria-label={isFavorite ? "Прибрати з обраного" : "Додати в обране"}
            onClick={() => void toggleFavorite()}
            className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full border border-border/80 bg-white shadow-sm lg:hidden"
          >
            <IconHeart
              size={16}
              className={cn("transition-colors", isFavorite ? "fill-current text-emerald" : "text-muted/75")}
            />
          </button>
        </div>
      </div>

      <div className="flex flex-col gap-4 lg:grid lg:grid-cols-[minmax(0,1fr)_300px] lg:items-start lg:gap-6">
        {/* Left: gallery + details */}
        <div className="flex min-w-0 flex-col gap-4">
          <section className="-mx-4 overflow-hidden bg-white sm:mx-0 sm:rounded-2xl sm:border sm:border-border/80">
            <div className="relative aspect-[16/10] w-full bg-surface sm:aspect-[4/3]">
              {images.length > 0 ? (
                <div
                  ref={galleryRef}
                  className="flex h-full w-full snap-x snap-mandatory overflow-x-auto scroll-smooth scrollbar-hide touch-pan-x"
                  onScroll={e => {
                    const el = e.currentTarget;
                    const width = el.clientWidth || 1;
                    const index = Math.round(el.scrollLeft / width);
                    if (index !== photoIndex) setPhotoIndex(index);
                  }}
                >
                  {images.map((src, index) => (
                    <div
                      key={`${src}-${index}`}
                      className="relative h-full w-full shrink-0 snap-start snap-always"
                    >
                      <ListingPhoto
                        src={src}
                        alt={`${listing.title} — фото ${index + 1}`}
                        sizes="(max-width: 1024px) 100vw, 640px"
                        priority={index === 0}
                        logoClassName="h-12 sm:h-14"
                      />
                    </div>
                  ))}
                </div>
              ) : (
                <ListingPhoto
                  src={null}
                  alt={listing.title}
                  className="h-full"
                  logoClassName="h-12 sm:h-14"
                />
              )}

              {images.length > 1 && (
                <>
                  <button
                    type="button"
                    aria-label="Попереднє фото"
                    onClick={() =>
                      scrollToPhoto((photoIndex - 1 + images.length) % images.length)
                    }
                    className={cn(
                      "absolute left-2 top-1/2 z-[1] flex h-9 w-9 -translate-y-1/2 items-center justify-center",
                      "rounded-full bg-ink/70 text-white shadow-sm backdrop-blur-sm",
                      "active:bg-ink/85 focus:outline-none focus-visible:ring-2 focus-visible:ring-white/70",
                    )}
                  >
                    <IconArrowLeft size={16} />
                  </button>
                  <button
                    type="button"
                    aria-label="Наступне фото"
                    onClick={() => scrollToPhoto((photoIndex + 1) % images.length)}
                    className={cn(
                      "absolute right-2 top-1/2 z-[1] flex h-9 w-9 -translate-y-1/2 items-center justify-center",
                      "rounded-full bg-ink/70 text-white shadow-sm backdrop-blur-sm",
                      "active:bg-ink/85 focus:outline-none focus-visible:ring-2 focus-visible:ring-white/70",
                    )}
                  >
                    <IconArrowRight size={16} />
                  </button>
                  <div className="pointer-events-none absolute bottom-3 left-1/2 -translate-x-1/2 rounded-full bg-black/55 px-2.5 py-1 text-[11px] font-semibold tabular-nums text-white backdrop-blur-sm">
                    {photoIndex + 1} / {images.length}
                  </div>
                </>
              )}
              <div className="pointer-events-none absolute bottom-3 left-3">
                {auctionDatetime ? (
                  <AuctionTimeBadge datetime={auctionDatetime} short />
                ) : (
                  <PublishedTimeBadge date={listing.published_at} short />
                )}
              </div>
              {plateLabel ? (
                <div className="pointer-events-none absolute bottom-3 left-1/2 z-[1] -translate-x-1/2">
                  <ListingPlateBadge plate={plateLabel} size="md" elevated />
                </div>
              ) : null}
            </div>

            {images.length > 1 && (
              <div className="flex gap-2 overflow-x-auto border-t border-border/70 px-3 py-3 scrollbar-hide sm:px-4">
                {images.map((src, index) => (
                  <button
                    key={`${src}-${index}-thumb`}
                    type="button"
                    onClick={() => scrollToPhoto(index)}
                    className={cn(
                      "relative h-14 w-20 shrink-0 overflow-hidden rounded-lg border-2 transition-colors",
                      index === photoIndex ? "border-emerald" : "border-transparent opacity-70",
                    )}
                  >
                    <ListingPhoto src={src} alt="" sizes="80px" logoClassName="h-4" />
                  </button>
                ))}
              </div>
            )}
          </section>

          {/* Mobile summary */}
          <section className="rounded-2xl border border-border/80 bg-white p-4 shadow-sm lg:hidden">
            <h1 className="text-[18px] font-semibold leading-snug tracking-tight text-ink">
              {listing.title}
            </h1>
            {isAuction ? (
              auctionMeta ? (
                <p className="mt-1.5 text-[13px] text-muted">{auctionMeta}</p>
              ) : null
            ) : (
              <>
                {(hadAccident || isUsaImport) && (
                  <div className="mt-2 flex flex-wrap gap-2">
                    {hadAccident && <AccidentBadge variant="label" />}
                    {isUsaImport && <UsaImportBadge variant="label" listing={listing} />}
                  </div>
                )}
                <p className="mt-1 text-[12px] text-muted">
                  {listing.brand} {listing.model}
                </p>
                {publishedLabel ? (
                  <p className="mt-1 text-[12px] text-muted/80">{publishedLabel}</p>
                ) : null}
              </>
            )}
            {plateLabel ? (
              <div className="mt-3">
                <ListingPlateBadge plate={plateLabel} size="md" />
              </div>
            ) : null}
            <div className="mt-3">
              <ListingPriceDisplay
                listing={listing}
                displayCurrency={resolveDisplayCurrency(user?.preferred_currency)}
                priceClassName="text-[26px] leading-none"
              />
            </div>
            <ListingSpecChips
              listing={listing}
              className="mt-3"
              showLocation={isAuction}
              showSeller={isAuction}
            />
            {descriptionText ? (
              <div className="mt-3">
                <p className="text-[12px] font-medium text-muted">Опис</p>
                <p className="mt-1 text-[12px] leading-relaxed text-muted whitespace-pre-wrap">
                  {descriptionText}
                </p>
              </div>
            ) : null}
            <div className="mt-4">
              <ListingActions
                listing={listing}
                displayCurrency={resolveDisplayCurrency(user?.preferred_currency)}
                showOpenLinks
                showCredit={!isAuction}
                openCtaClassName="w-full"
                vinShowSummary
              />
            </div>
          </section>

          {descriptionText && !isAuction ? (
            <section className="rounded-2xl border border-border/80 bg-white p-4 sm:p-6">
              <h2 className="mb-3 text-[15px] font-bold text-ink">Опис</h2>
              <p className="text-[13px] leading-relaxed text-muted whitespace-pre-wrap">
                {descriptionText}
              </p>
            </section>
          ) : null}

          {isAuction ? (
            <section className="rounded-2xl border border-border/80 bg-white p-4 sm:p-5">
              <AuctionListingDetails listing={listing} />
            </section>
          ) : specs.length > 0 ? (
            <section className="rounded-2xl border border-border/80 bg-white p-4 sm:p-5">
              <h2 className="mb-3 text-[13px] font-bold text-ink">Характеристики</h2>
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
                {specs.map(({ label, value }) => (
                  <div
                    key={label}
                    className="rounded-xl border border-border/70 bg-surface/60 px-3 py-2.5"
                  >
                    <div className="text-[11px] font-medium text-muted">{label}</div>
                    <div className="mt-1 text-[13px] font-semibold text-ink">{value}</div>
                  </div>
                ))}
              </div>
            </section>
          ) : null}

          {hasSellerContact(listing) && <SellerContactBlock listing={listing} />}

          {hasAutoRiaDetails && (
            <section className="rounded-2xl border border-border/80 bg-white p-4 sm:p-6">
              <AutoRiaListingDetails listing={listing} omitDescription={Boolean(descriptionText)} />
            </section>
          )}

          <p className="flex flex-wrap items-center justify-center gap-2 px-1 pb-2 text-center text-[11px] text-muted lg:pb-0">
            <span>Дані надано</span>
            <SourceAttributionLinks listing={listing} size="md" />
          </p>
        </div>

        {/* Right: desktop sidebar */}
        <aside className="hidden lg:block lg:sticky lg:top-6">
          <div className="flex min-h-[28rem] flex-col rounded-2xl border border-border/80 bg-white p-6 shadow-[0_2px_12px_-6px_rgba(10,12,14,0.12)]">
            <div className="mb-1 flex items-start justify-between gap-3">
              <div className="min-w-0 flex-1">
                <h1 className="text-[18px] font-semibold leading-snug tracking-tight text-ink">
                  {listing.title}
                </h1>
                {isAuction ? (
                  auctionMeta ? (
                    <p className="mt-1.5 text-[13px] text-muted">{auctionMeta}</p>
                  ) : null
                ) : (
                  (hadAccident || isUsaImport) && (
                    <div className="mt-2 flex flex-wrap gap-2">
                      {hadAccident && <AccidentBadge variant="label" />}
                      {isUsaImport && <UsaImportBadge variant="label" listing={listing} />}
                    </div>
                  )
                )}
              </div>
              <div className="flex shrink-0 items-center gap-0.5">
                <ListingShareButton listing={listing} size="md" />
                <button
                  type="button"
                  aria-label={isFavorite ? "Прибрати з обраного" : "Додати в обране"}
                  onClick={() => void toggleFavorite()}
                  className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full"
                >
                  <IconHeart
                    size={16}
                    className={cn("transition-colors", isFavorite ? "fill-current text-emerald" : "text-muted/75")}
                  />
                </button>
              </div>
            </div>
            {!isAuction ? (
              <p className="text-[12px] text-muted">
                {listing.brand} {listing.model}
              </p>
            ) : null}
            {plateLabel ? (
              <div className="mt-3">
                <ListingPlateBadge plate={plateLabel} size="md" />
              </div>
            ) : null}
            {!isAuction && publishedLabel ? (
              <p className="mt-1 text-[12px] text-muted/80">{publishedLabel}</p>
            ) : null}
            <div className="mt-4">
              <ListingPriceDisplay
                listing={listing}
                displayCurrency={resolveDisplayCurrency(user?.preferred_currency)}
                priceClassName="text-[28px] leading-none"
              />
            </div>
            <ListingSpecChips
              listing={listing}
              className="mt-4"
              showLocation={isAuction}
              showSeller={isAuction}
            />
            <div className="mt-5">
              <ListingActions
                listing={listing}
                displayCurrency={resolveDisplayCurrency(user?.preferred_currency)}
                showOpenLinks
                showCredit={!isAuction}
                openCtaClassName="w-full"
                vinShowSummary
              />
            </div>
            {hasSellerContact(listing) && (
              <SellerContactBlock listing={listing} compact className="mt-4 shadow-sm" />
            )}
            {descriptionText ? (
              <div className="mt-auto border-t border-border/50 pt-3">
                <p className="text-[12px] font-medium text-muted">Опис</p>
                <p className="mt-1 text-[12px] leading-relaxed text-muted whitespace-pre-wrap">
                  {descriptionText}
                </p>
              </div>
            ) : null}
          </div>
        </aside>
      </div>
    </div>
  );
}
