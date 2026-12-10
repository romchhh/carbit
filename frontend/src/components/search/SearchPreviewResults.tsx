"use client";

import { useMemo, useState } from "react";
import { ListingCard } from "@/components/listings/ListingCard";
import { ListingDetailModal } from "@/components/listings/ListingDetailModal";
import {
  SearchGatheringCards,
  type SearchGatheringVariant,
} from "@/components/search/SearchGatheringCards";
import { SearchProgressBar } from "@/components/search/SearchProgressBar";
import { SearchResultsToolbar } from "@/components/search/SearchResultsToolbar";
import { useListingFavorites } from "@/hooks/useListingFavorite";
import { useCompareOnListingCard } from "@/hooks/useCompareOnListingCard";
import { saveRecentListing } from "@/lib/recent-listings";
import type { SortOption } from "@/lib/search-catalog";
import { listingsToExportItems } from "@/lib/export-listings";
import { listingOfferCount } from "@/components/listings/SourceLinks";
import { SEARCH_PAGE_SIZE, type SearchFreshness } from "@/lib/search-preview";
import { flavorForLoadMore } from "@/lib/search-flavor";
import { isSearchRateLimitMessage } from "@/components/search/SearchRateLimitNotice";
import type { Listing } from "@/types/api";
import { cn } from "@/lib/utils";

type Props = {
  resultsRef: React.RefObject<HTMLDivElement | null>;
  running: boolean;
  searching: boolean;
  loadingMore?: boolean;
  hasMore?: boolean;
  total: number;
  marketTotal?: number | null;
  results: Listing[];
  sort: SortOption;
  freshness: SearchFreshness;
  error?: string | null;
  onSortChange: (sort: SortOption) => void;
  onFreshnessChange: (freshness: SearchFreshness) => void;
  onLoadMore?: () => void;
  gatheringVariant?: SearchGatheringVariant;
};

export function SearchPreviewResults({
  resultsRef,
  running,
  searching,
  loadingMore,
  hasMore,
  total,
  results,
  sort,
  freshness,
  error,
  onSortChange,
  onLoadMore,
  gatheringVariant = "market",
}: Props) {
  const { favoriteIds, loadingIds, error: favoriteError, clearError, toggleFavorite } = useListingFavorites(
    results.map(item => item.id),
  );
  const { cardCompareProps, compareHint } = useCompareOnListingCard();
  const [selectedListing, setSelectedListing] = useState<Listing | null>(null);
  const exportItems = useMemo(() => listingsToExportItems(results), [results]);
  const remaining = Math.max(0, total - results.length);
  const nextBatch = Math.min(SEARCH_PAGE_SIZE, remaining);
  const canLoadMore = Boolean(hasMore && onLoadMore && remaining > 0);

  const offerStats = useMemo(() => {
    const fromCards = results.reduce((sum, item) => sum + listingOfferCount(item), 0);
    const duplicatesFromCards = Math.max(0, fromCards - results.length);
    return {
      offers: fromCards,
      duplicates: duplicatesFromCards,
    };
  }, [results]);

  const loadMoreLabel = useMemo(() => flavorForLoadMore(results.length), [results.length]);

  const openListing = (listing: Listing) => {
    saveRecentListing(listing);
    setSelectedListing(listing);
  };

  return (
    <>
      <div ref={resultsRef} id="search-results" className="mt-0 scroll-mt-24 sm:mt-4 sm:scroll-mt-24 lg:mt-0 lg:scroll-mt-6">
        {running && (
          <SearchResultsToolbar
            running={running}
            total={total}
            shown={results.length}
            sort={sort}
            onSortChange={onSortChange}
            exportItems={exportItems}
            exportName="search"
            offerCount={offerStats.offers}
            duplicateCount={offerStats.duplicates}
            hasMore={canLoadMore}
          />
        )}

        {error && !isSearchRateLimitMessage(error) && (
          <div
            role="alert"
            className="mb-4 rounded-2xl border border-border/80 bg-surface/70 px-4 py-3 text-[13px] leading-relaxed text-muted"
          >
            <span className="font-medium text-ink/80">{error}</span>
          </div>
        )}

        {compareHint && (
          <div
            role="status"
            className="mb-4 rounded-2xl border border-border/80 bg-surface/70 px-4 py-3 text-[13px] text-muted"
          >
            {compareHint}
          </div>
        )}

        {loadingMore && (
          <SearchProgressBar
            active
            compact
            label={loadMoreLabel}
            hint={null}
            className="mb-4"
          />
        )}

        {searching && !running ? (
          <SearchGatheringCards variant={gatheringVariant} mode="full" />
        ) : !running ? (
          <div className="rounded-2xl border border-dashed border-border bg-surface/40 px-4 py-6 text-center sm:bg-white sm:px-6 sm:py-12">
            <p className="text-[14px] font-semibold text-ink sm:text-[15px]">Авторинок ще порожній</p>
            <p className="mx-auto mt-1.5 max-w-md text-[12px] leading-relaxed text-muted sm:mt-2 sm:text-[13px]">
              Оберіть фільтри і тисніть «Шукати» — обійдемо AUTO.RIA, OLX і Telegram,
              ніби це один великий автобазар.
            </p>
            <p className="mt-2 text-[10px] text-muted sm:mt-3 sm:text-[11px]">
              На підписці — більше пошуків на годину, ніж на безкоштовному тарифі
            </p>
          </div>
        ) : results.length === 0 ? (
          <div className="rounded-2xl border border-border bg-white px-5 py-10 text-center sm:px-6 sm:py-12">
            <p className="text-[15px] font-semibold text-ink">На цьому ряду порожньо</p>
            <p className="mt-2 text-[13px] text-muted">
              {freshness === "new"
                ? "Зніміть «Тільки свіжі» або змініть фільтри."
                : "Спробуйте розширити фільтри — рік, ціну чи регіон."}
            </p>
          </div>
        ) : (
          <>
            <div
              className={cn(
                "relative -mx-1 flex flex-col gap-3 px-1 sm:mx-0 sm:gap-3 sm:px-0 lg:gap-4",
                searching && "min-h-[240px]",
              )}
              aria-busy={searching || loadingMore}
            >
              {searching && (
                <div className="pointer-events-none absolute inset-0 z-10 flex items-start justify-center pt-2">
                  <div className="w-full max-w-lg px-1">
                    <SearchGatheringCards variant={gatheringVariant} mode="overlay" />
                  </div>
                </div>
              )}
              <div
                className={cn(
                  "flex flex-col gap-3 transition-opacity duration-500 lg:gap-4",
                  searching && "opacity-35 saturate-[0.92]",
                )}
              >
              {results.map(item => (
                <ListingCard
                  key={item.id}
                  listing={item}
                  onClick={() => openListing(item)}
                  isFavorite={favoriteIds.has(item.id)}
                  favoriteLoading={loadingIds.has(item.id)}
                  onToggleFavorite={() => toggleFavorite(item)}
                  {...cardCompareProps(item)}
                />
              ))}
              </div>
            </div>

            {loadingMore && (
              <div className="mt-4">
                <SearchGatheringCards variant={gatheringVariant} mode="compact" />
              </div>
            )}

            {canLoadMore && (
              <button
                type="button"
                onClick={onLoadMore}
                disabled={loadingMore || searching}
                className="mt-6 w-full rounded-2xl bg-emerald py-3.5 text-[14px] font-semibold text-white shadow-md shadow-emerald/25 transition-colors hover:bg-emerald-dark disabled:opacity-60"
              >
                {loadingMore ? (
                  <span className="inline-flex items-center gap-2">
                    <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-white" aria-hidden />
                    Тягнемо ще лоти…
                  </span>
                ) : (
                  <span className="inline-flex items-center justify-center gap-1.5">
                    <span>Показати ще</span>
                    {nextBatch > 0 && (
                      <span className="font-bold text-white">+{nextBatch}</span>
                    )}
                    {total > 0 && (
                      <span className="font-medium text-white/80">
                        · {results.length} з {total.toLocaleString("uk-UA")}
                      </span>
                    )}
                  </span>
                )}
              </button>
            )}
          </>
        )}
      </div>

      <ListingDetailModal
        listing={selectedListing}
        onClose={() => {
          clearError();
          setSelectedListing(null);
        }}
        isFavorite={selectedListing ? favoriteIds.has(selectedListing.id) : false}
        favoriteLoading={selectedListing ? loadingIds.has(selectedListing.id) : false}
        onToggleFavorite={selectedListing ? () => toggleFavorite(selectedListing) : undefined}
        favoriteError={favoriteError}
      />
    </>
  );
}
