"use client";

import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import {
  usaAuctionSearchFilters,
  wantsUsaAuctionsFromQuery,
} from "@/lib/auction-entry";
import { FavoriteListingsSection } from "@/components/listings/FavoriteListingsSection";
import { FreshListingsCarousel } from "@/components/listings/FreshListingsCarousel";
import { RecentListingsSection } from "@/components/listings/RecentListingsSection";
import { DesktopSearchMonitorFab } from "@/components/search/DesktopSearchMonitorFab";
import { MobileSearchFiltersFab } from "@/components/search/MobileSearchFiltersFab";
import { RecentSearchesSection } from "@/components/search/RecentSearchesSection";
import { SearchDesktopSplit } from "@/components/search/SearchDesktopSplit";
import { SearchFiltersPanel } from "@/components/search/SearchFiltersPanel";
import { SearchPreviewResults } from "@/components/search/SearchPreviewResults";
import { TelegramConnectPrompt } from "@/components/search/TelegramConnectPrompt";
import { useAuth } from "@/contexts/AuthProvider";
import { useSearchSession } from "@/contexts/SearchSessionProvider";
import { useRecentSearches } from "@/hooks/useRecentSearches";
import { useSaveSearch } from "@/hooks/useSaveSearch";
import { searches as searchesApi } from "@/lib/api";
import { findMatchingSearch } from "@/lib/search-filters-api";
import { isUsaAuctionCategory } from "@/lib/search-catalog";
import {
  beginSearchDraftAutoRun,
  clearSearchDraft,
  peekSearchDraft,
} from "@/lib/search-draft";
import type { SearchQuery } from "@/types/api";

function SearchPageInner() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { user, loading: authLoading, initialized } = useAuth();
  const [searches, setSearches] = useState<SearchQuery[]>([]);
  const [tgPromptOpen, setTgPromptOpen] = useState(false);
  const usaEntryApplied = useRef(false);
  const { saveSearch, saving, saveSuccess, saveError, saveLimitReached, clearSaveMessages } =
    useSaveSearch(created => {
      setSearches(prev => [created, ...prev.filter(s => s.id !== created.id)]);
    });
  const {
    filters,
    setFilters,
    results,
    total,
    marketTotal,
    page,
    pages,
    sort,
    freshness,
    running,
    searching,
    loadingMore,
    hasMore,
    error,
    errorRetryAfter,
    resultsRef,
    runSearch,
    changeSort,
    changeFreshness,
    loadMore,
    reset,
    clearError,
    restoreFromRecentCache,
  } = useSearchSession();

  const filtersPanelRef = useRef<HTMLDivElement>(null);
  const { trackSearchStart, handleRecentSelect } = useRecentSearches({
    freshness,
    sort,
    setFilters,
    changeFreshness,
    runSearch,
    restoreFromRecentCache,
    scrollTargetRef: filtersPanelRef,
    onBeforeSelect: () => {
      clearSaveMessages();
      clearError();
    },
  });

  useEffect(() => {
    if (!initialized || authLoading || !user) return;
    searchesApi
      .list()
      .then(setSearches)
      .catch(() => setSearches([]));
  }, [initialized, authLoading, user]);

  const matchingMonitor = useMemo(
    () => findMatchingSearch(searches, filters),
    [searches, filters],
  );
  const gatheringVariant = useMemo(
    () => (isUsaAuctionCategory(filters.category) ? "auction" : "market"),
    [filters.category],
  );

  useEffect(() => {
    if (!initialized || authLoading || !user) return;
    const draft = peekSearchDraft();
    if (!draft || !beginSearchDraftAutoRun()) return;

    changeFreshness(draft.freshness);
    clearSearchDraft();
    trackSearchStart(draft.filters, draft.freshness);
    void runSearch(draft.filters, draft.freshness);
  }, [initialized, authLoading, user, runSearch, changeFreshness, trackSearchStart]);

  const usaQuery = searchParams.get("category");
  useEffect(() => {
    if (!initialized || authLoading || !user) return;
    if (!wantsUsaAuctionsFromQuery(usaQuery)) {
      usaEntryApplied.current = false;
      return;
    }
    if (usaEntryApplied.current) return;
    usaEntryApplied.current = true;
    clearSaveMessages();
    clearError();
    setFilters(prev => usaAuctionSearchFilters(prev));
  }, [
    initialized,
    authLoading,
    user,
    usaQuery,
    setFilters,
    clearSaveMessages,
    clearError,
  ]);

  const handleSearch = (
    overrideFilters?: typeof filters,
    overrideSort?: Parameters<typeof runSearch>[2],
  ) => {
    clearSaveMessages();
    clearError();
    trackSearchStart(overrideFilters ?? filters, freshness);
    void runSearch(overrideFilters ?? filters, freshness, overrideSort);
  };

  const handleReset = () => {
    clearSaveMessages();
    reset();
  };

  const handleSave = () => {
    void saveSearch(filters, results);
  };

  const handleMonitorClick = () => {
    if (saving || saveLimitReached) return;
    if (matchingMonitor) {
      router.push(`/app/monitors/${matchingMonitor.id}`);
      return;
    }
    if (!user?.telegram_connected) {
      setTgPromptOpen(true);
      return;
    }
    handleSave();
  };

  const renderFiltersPanel = (options?: { inModal?: boolean; onClose?: () => void }) => (
    <SearchFiltersPanel
      wide
      variant="sidebar"
      inModal={options?.inModal}
      filters={filters}
      onChange={setFilters}
      onReset={handleReset}
      onSearch={(overrideFilters, overrideSort) => {
        handleSearch(overrideFilters, overrideSort);
        options?.onClose?.();
      }}
      onSortChange={changeSort}
      onSave={handleSave}
      searching={searching}
      searchError={error}
      searchErrorRetryAfter={errorRetryAfter}
      saving={saving}
      saveSuccess={saveSuccess}
      saveError={saveError}
      saveLimitReached={saveLimitReached}
      telegramConnected={user?.telegram_connected}
      monitorConnected={Boolean(matchingMonitor)}
      connectedMonitorId={matchingMonitor?.id ?? null}
      freshness={freshness}
      onFreshnessChange={changeFreshness}
      monitorSlot={
        options?.inModal ? null : (
          <DesktopSearchMonitorFab
            connected={Boolean(matchingMonitor)}
            connectedMonitorId={matchingMonitor?.id ?? null}
            saving={saving}
            limitReached={saveLimitReached}
            onSave={handleMonitorClick}
          />
        )
      }
    />
  );

  const filtersPanel = renderFiltersPanel();

  const resultsPanel = (
    <SearchPreviewResults
      resultsRef={resultsRef}
      running={running}
      searching={searching}
      loadingMore={loadingMore}
      hasMore={hasMore}
      total={total}
      marketTotal={marketTotal}
      results={results}
      sort={sort}
      freshness={freshness}
      error={error}
      onSortChange={changeSort}
      onFreshnessChange={changeFreshness}
      onLoadMore={loadMore}
      gatheringVariant={gatheringVariant}
    />
  );

  return (
    <div className="lg:max-w-none">
      <div className="mb-3 flex flex-col gap-2 sm:mb-5 lg:mb-6">
        <div className="flex items-start justify-between gap-2 sm:gap-3">
          <div className="min-w-0 flex-1">
            <h1 className="text-[18px] font-black tracking-[-0.02em] text-ink sm:text-[22px] lg:text-[26px]">
              Пошук авто
            </h1>
            <p className="mt-1 hidden max-w-[560px] text-[12px] leading-relaxed text-muted sm:block sm:text-[13px]">
              AUTO.RIA, OLX і Telegram в одному пошуку — усі авто або лише свіжі за тиждень.
            </p>
          </div>
          <span className="hidden w-fit shrink-0 flex-col items-end gap-1 sm:flex">
            <span className="rounded-lg border border-border bg-surface px-3 py-1.5 text-[11px] text-muted sm:bg-white sm:text-[12px]">
              До <strong className="text-ink">{user?.searches_limit ?? "—"}</strong> збережених
              моніторингів
            </span>
            {user && (
              <Link
                href="/app/billing"
                className="text-[11px] font-semibold text-emerald-dark hover:underline"
              >
                {user.plan === "free" ? "Оформити підписку →" : "Змінити тариф →"}
              </Link>
            )}
          </span>
        </div>
        {user && (
          <div className="flex items-center justify-between gap-2 text-[11px] sm:hidden">
            <span className="text-muted">
              До <strong className="text-ink">{user.searches_limit}</strong> моніторингів
            </span>
            <Link href="/app/billing" className="shrink-0 font-semibold text-emerald-dark">
              {user.plan === "free" ? "Тариф →" : "Змінити →"}
            </Link>
          </div>
        )}
      </div>

      <div className="pb-[calc(4.25rem+env(safe-area-inset-bottom,0px))] lg:pb-0">
        <SearchDesktopSplit
          filtersRef={filtersPanelRef}
          filters={filtersPanel}
          results={resultsPanel}
          filtersMobileHidden
        />
      </div>

      <div
        className={
          running
            ? "hidden lg:mt-10 lg:block lg:space-y-10"
            : "mt-8 space-y-8 sm:mt-10 sm:space-y-10"
        }
      >
        <RecentSearchesSection onSelect={handleRecentSelect} />
        <RecentListingsSection />
        <FavoriteListingsSection />
        <FreshListingsCarousel variant="dashboard" />
      </div>

      <MobileSearchFiltersFab
        targetRef={filtersPanelRef}
        filtersMobileHidden
        visibleWhileSearching={running}
        renderFilters={close => renderFiltersPanel({ inModal: true, onClose: close })}
        monitor={{
          onClick: handleMonitorClick,
          saving,
          disabled: saveLimitReached,
          connected: Boolean(matchingMonitor),
          label: "Підключити моніторинг",
        }}
      />

      <TelegramConnectPrompt
        open={tgPromptOpen}
        onClose={() => setTgPromptOpen(false)}
        onContinueWithoutTelegram={handleSave}
        onConnected={handleSave}
      />
    </div>
  );
}

export default function SearchPage() {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-[40vh] items-center justify-center">
          <div className="h-8 w-8 animate-spin rounded-full border-2 border-emerald border-t-transparent" />
        </div>
      }
    >
      <SearchPageInner />
    </Suspense>
  );
}
