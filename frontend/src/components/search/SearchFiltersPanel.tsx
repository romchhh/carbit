"use client";

import { useCallback, useRef, useState, type ReactNode } from "react";
import { AdvancedSearchPanel } from "@/components/search/AdvancedSearchPanel";
import { AuctionSearchFilters } from "@/components/search/AuctionSearchFilters";
import { UpgradeOffer } from "@/components/billing/UpgradeOffer";
import { FilterOptionsPopover } from "@/components/search/FilterOptionsPopover";
import { FilterRangePopover } from "@/components/search/FilterRangePopover";
import { FilterYearRangePopover } from "@/components/search/FilterYearRangePopover";
import { SaveSearchCTA } from "@/components/search/SaveSearchCTA";
import { VoiceSearchCabinetOnlyOverlay } from "@/components/search/VoiceSearchCabinetOnlyOverlay";
import { VoiceSearchOverlay } from "@/components/search/VoiceSearchOverlay";
import { VoiceSearchTrigger } from "@/components/search/VoiceSearchTrigger";
import {
  SearchRateLimitNotice,
  isSearchRateLimitMessage,
} from "@/components/search/SearchRateLimitNotice";
import { cn } from "@/lib/utils";
import { getBrandIconUrl } from "@/lib/search-data/brand-icons";
import { BRANDS, getModelsForBrand } from "@/lib/search-data/brands-models";
import {
  filterBrandOptions,
  filterModelOptions,
  findBrandInText,
  findModelInText,
  resolveBrandQuery,
  resolveModelQuery,
} from "@/lib/search-data/brand-model-resolve";
import { UKRAINE_REGIONS } from "@/lib/search-data/regions";
import {
  DEFAULT_AUCTION_SOURCES,
  DEFAULT_PRICE_BY_CURRENCY,
  PRICE_CURRENCY_OPTIONS,
  UA_CATEGORY_OPTIONS,
  USA_AUCTION_CATEGORY,
  VEHICLE_TYPE_OPTIONS,
  formatPriceInput,
  isUsaAuctionCategory,
  normalizePriceRange,
  normalizeYearRange,
  type SearchFilterState,
  type SortOption,
} from "@/lib/search-catalog";
import type { SearchFreshness } from "@/lib/search-preview";
import { resolveDisplayCurrency, type DisplayCurrency } from "@/lib/display-currency";
import {
  applyVoiceSearchFilters,
  toBackendSearchFilters,
} from "@/lib/search-filters-api";
import { syncSearchFilterArrays } from "@/lib/search-filter-multi";
import { isMarketDiscoveryResult } from "@/lib/voice-search-summary";
import { searches as searchesApi, type AiParseSearchResult } from "@/lib/api";

type Props = {
  filters: SearchFilterState;
  onChange: (filters: SearchFilterState) => void;
  onReset: () => void;
  searchButtonLabel?: string;
  searchingButtonLabel?: string;
  searchError?: string | null;
  searchErrorRetryAfter?: number | null;
  onSearch: (overrideFilters?: SearchFilterState, overrideSort?: SortOption) => void;
  onSave?: () => void;
  searching?: boolean;
  saving?: boolean;
  saveSuccess?: string | null;
  saveError?: string | null;
  saveLimitReached?: boolean;
  telegramConnected?: boolean;
  monitorConnected?: boolean;
  connectedMonitorId?: string | null;
  wide?: boolean;
  /** Компактна ліва колонка на desktop (як AUTO.RIA). */
  variant?: "default" | "sidebar";
  freshness?: SearchFreshness;
  onFreshnessChange?: (freshness: SearchFreshness) => void;
  /** Плейсхолдери поля ціни (на лендінгу — без заготовленого діапазону). */
  pricePlaceholderFrom?: string;
  pricePlaceholderTo?: string;
  /** На лендінгу — кнопка «Голосом» лише показує підказку про кабінет. */
  voiceSearchCabinetOnly?: boolean;
  onSortChange?: (sort: SortOption) => void;
  /** Закріплений CTA моніторингу в desktop-sidebar (під кнопкою «Шукати»). */
  monitorSlot?: ReactNode;
  /** Повноекранна мобільна модалка з фільтрами. */
  inModal?: boolean;
};

/** Тимчасово приховано — увімкнути, коли голосовий пошук знову в UI. */
const VOICE_SEARCH_UI_ENABLED = false;

export function SearchFiltersPanel({
  filters,
  onChange,
  onReset,
  onSearch,
  onSave,
  searching,
  searchButtonLabel = "Шукати",
  searchingButtonLabel = "На ринку…",
  saving,
  saveSuccess,
  saveError,
  saveLimitReached,
  searchError,
  searchErrorRetryAfter,
  telegramConnected,
  monitorConnected,
  connectedMonitorId,
  wide,
  variant = "default",
  freshness = "all",
  onFreshnessChange,
  pricePlaceholderFrom,
  pricePlaceholderTo,
  voiceSearchCabinetOnly,
  onSortChange,
  monitorSlot,
  inModal,
}: Props) {
  const priceDefaults = DEFAULT_PRICE_BY_CURRENCY[filters.currency];
  const priceFromPlaceholder = pricePlaceholderFrom ?? priceDefaults.from;
  const priceToPlaceholder = pricePlaceholderTo ?? priceDefaults.to;
  const [advanced, setAdvanced] = useState(false);
  const [voiceOpen, setVoiceOpen] = useState(false);
  const [voiceCabinetOnlyOpen, setVoiceCabinetOnlyOpen] = useState(false);
  const [voiceHint, setVoiceHint] = useState<string | null>(null);
  const searchActionsRef = useRef<HTMLDivElement>(null);
  const syncedFilters = syncSearchFilterArrays(filters);
  const rateLimited = isSearchRateLimitMessage(searchError);
  const sidebar = variant === "sidebar";
  const compactFilters = sidebar;

  const applyFilters = (next: SearchFilterState) => {
    onChange(syncSearchFilterArrays(next));
  };

  const update = (patch: Partial<SearchFilterState>) => {
    const nextPatch = { ...patch };
    if (patch.category === "usa") {
      nextPatch.auctionSources = filters.auctionSources?.length
        ? filters.auctionSources
        : [...DEFAULT_AUCTION_SOURCES];
      nextPatch.currency = "USD";
      // Не тягнути UA грн-діапазон у ACV/$ фільтри аукціонів.
      if (filters.currency !== "USD") {
        nextPatch.priceFrom = "";
        nextPatch.priceTo = "";
      }
      nextPatch.auctionBidFrom = filters.auctionBidFrom || "";
      nextPatch.auctionBidTo = filters.auctionBidTo || "";
      if (!filters.auctionTiming) {
        nextPatch.auctionTiming = "upcoming";
      }
      if (typeof filters.notifyBiddingStart !== "boolean") {
        nextPatch.notifyBiddingStart = true;
      }
    }
    applyFilters({ ...syncSearchFilterArrays(filters), ...nextPatch });
  };

  const usaMode = isUsaAuctionCategory(filters.category);
  /** У редакторі збереженого моніторингу чекбокс теж потрібен. */
  const showBiddingNotify = Boolean(monitorConnected || connectedMonitorId);

  const persistBiddingNotify = useCallback(
    (notifyBiddingStart: boolean) => {
      if (!connectedMonitorId) return;
      const next = syncSearchFilterArrays({ ...filters, notifyBiddingStart });
      void searchesApi
        .update(connectedMonitorId, { filters: toBackendSearchFilters(next) })
        .catch(() => {
          /* локальний стан уже оновлено; наступне збереження підхопить */
        });
    },
    [connectedMonitorId, filters],
  );

  const updateAuctionFilters = (patch: Partial<SearchFilterState>) => {
    update(patch);
    if (typeof patch.notifyBiddingStart === "boolean" && showBiddingNotify) {
      persistBiddingNotify(patch.notifyBiddingStart);
    }
  };

  const scrollToSearch = () => {
    window.requestAnimationFrame(() => {
      window.setTimeout(() => {
        searchActionsRef.current?.scrollIntoView({
          behavior: "smooth",
          block: "center",
        });
      }, 150);
    });
  };

  const handleVoiceClick = () => {
    if (voiceSearchCabinetOnly) {
      setVoiceCabinetOnlyOpen(true);
      return;
    }
    setVoiceOpen(true);
  };

  const handleVoiceApplied = (
    raw: Record<string, unknown>,
    result: AiParseSearchResult,
    searchNow = false,
  ) => {
    const merged = applyVoiceSearchFilters(filters, raw, {
      transcript: result.transcript,
      marketDiscovery: isMarketDiscoveryResult(result),
      resolveBrand: query => resolveBrandQuery(query, BRANDS),
      resolveModel: (brand, query) =>
        resolveModelQuery(brand, query, getModelsForBrand(brand)),
      findBrandInText: text => findBrandInText(text, BRANDS),
      findModelInText: (brand, text) =>
        findModelInText(brand, text, getModelsForBrand(brand)),
    });
    const years = normalizeYearRange(merged.yearFrom, merged.yearTo);
    const prices = normalizePriceRange(merged.priceFrom, merged.priceTo);
    const marketDiscovery = isMarketDiscoveryResult(result);
    const nextFilters = {
      ...merged,
      yearFrom: years.from,
      yearTo: years.to,
      priceFrom: prices.from,
      priceTo: prices.to,
    };
    onChange(syncSearchFilterArrays(nextFilters));

    if (result.sort) {
      onSortChange?.(result.sort);
    }

    setVoiceHint(
      result.message ||
        (marketDiscovery
          ? "Шукаю найкращі варіанти по ринку…"
          : "Фільтри заповнено — натисніть «Шукати»."),
    );
    window.setTimeout(() => setVoiceHint(null), 6000);
    scrollToSearch();

    if (searchNow) {
      window.setTimeout(
        () => onSearch(nextFilters, result.sort ?? undefined),
        100,
      );
    }
  };

  return (
    <>
      <div
        className={cn(
          "w-full",
          wide ? "max-w-none" : "max-w-[640px]",
          variant === "sidebar" && "lg:max-w-none",
        )}
        data-tour="search-filters"
      >
        <div
          className={cn(
            sidebar &&
              "lg:flex lg:max-h-[calc(100dvh-10rem)] lg:flex-col lg:overflow-hidden",
          )}
        >
          <div
            className={cn(
              sidebar && "lg:min-h-0 lg:flex-1 lg:overflow-y-auto lg:overscroll-contain lg:pr-0.5",
            )}
          >
        <div
          className={cn(
            "overflow-hidden rounded-[1.5rem] border border-border/70 bg-white shadow-[0_12px_40px_-18px_rgba(10,12,14,0.22)] ring-1 ring-black/[0.03] transition-shadow duration-300",
            variant === "sidebar" &&
              "lg:rounded-2xl lg:rounded-b-none lg:shadow-[0_6px_24px_-14px_rgba(10,12,14,0.16)]",
            inModal && "rounded-2xl shadow-none ring-0",
          )}
        >
          <div
            className={cn(
              "border-b border-border/40 bg-gradient-to-b from-surface/80 to-white px-3 py-3 sm:px-5",
              sidebar && "lg:px-3 lg:py-2.5",
            )}
          >
            <div
              className={cn(
                "flex flex-col gap-2",
                "sm:flex-row sm:items-stretch sm:gap-2",
              )}
            >
              <div className="flex min-w-0 flex-1 items-stretch gap-2">
                <div
                  role="tablist"
                  aria-label="Категорія авто в Україні"
                  className={cn(
                    "grid min-w-0 flex-1 grid-cols-4 gap-0.5 rounded-2xl bg-[#EEF0F3] p-1",
                    "ring-1 ring-black/[0.04] transition-opacity duration-300",
                    "ease-[cubic-bezier(0.32,0.72,0,1)]",
                    sidebar && "lg:rounded-xl lg:p-[3px]",
                    usaMode && "opacity-55",
                  )}
                >
                  {UA_CATEGORY_OPTIONS.map(({ value, label, shortLabel }) => {
                    const active = filters.category === value;
                    return (
                      <button
                        key={value}
                        type="button"
                        role="tab"
                        aria-selected={active}
                        title={label}
                        onClick={() => update({ category: value })}
                        className={cn(
                          "relative min-w-0 rounded-[0.7rem] font-semibold tracking-[-0.01em]",
                          "transition-[color,background-color,box-shadow,transform] duration-300",
                          "ease-[cubic-bezier(0.32,0.72,0,1)]",
                          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald/35",
                          "active:scale-[0.98]",
                          sidebar
                            ? "px-0.5 py-1.5 text-[10px] leading-tight lg:rounded-lg lg:py-[7px] lg:text-[10px]"
                            : "px-1 py-2.5 text-[11px] leading-tight sm:text-[12px] md:text-[13px]",
                          active
                            ? "bg-white text-ink shadow-[0_1px_2px_rgba(10,12,14,0.06),0_4px_12px_-6px_rgba(10,12,14,0.18)]"
                            : "text-muted/85 hover:text-ink",
                        )}
                      >
                        <span className="block truncate">
                          <span className="sm:hidden">{shortLabel || label}</span>
                          <span className="hidden sm:inline">{label}</span>
                        </span>
                      </button>
                    );
                  })}
                </div>
                {VOICE_SEARCH_UI_ENABLED && (
                  <div className="flex shrink-0 items-center">
                    <VoiceSearchTrigger onClick={handleVoiceClick} iconOnly />
                  </div>
                )}
              </div>

              <button
                type="button"
                aria-pressed={usaMode}
                aria-label="Аукціони США · Copart і IAAI"
                title="Аукціони США · Copart / IAAI"
                onClick={() => {
                  if (!usaMode) update({ category: USA_AUCTION_CATEGORY.value });
                }}
                className={cn(
                  "group relative inline-flex shrink-0 items-center justify-center gap-2 overflow-hidden",
                  "rounded-2xl font-semibold tracking-[-0.015em]",
                  "transition-[color,background-color,box-shadow,transform,border-color] duration-300",
                  "ease-[cubic-bezier(0.32,0.72,0,1)]",
                  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#3C3B6E]/45",
                  "active:scale-[0.98]",
                  sidebar
                    ? "min-h-[34px] px-2.5 py-1.5 text-[11px] lg:min-h-[32px] lg:text-[10px]"
                    : "min-h-[42px] w-full px-3.5 py-2 text-[12px] sm:w-auto sm:px-3.5 sm:text-[13px]",
                  usaMode
                    ? "bg-ink text-white shadow-[0_1px_2px_rgba(10,12,14,0.14),0_10px_24px_-10px_rgba(10,12,14,0.45)]"
                    : "border border-[#3C3B6E]/18 bg-[linear-gradient(180deg,#FBFCFF_0%,#EEF1F8_100%)] text-ink shadow-[inset_0_1px_0_rgba(255,255,255,0.9)] ring-1 ring-[#3C3B6E]/06 hover:border-[#3C3B6E]/28 hover:bg-white",
                )}
              >
                <span
                  className={cn(
                    "pointer-events-none absolute inset-y-0 left-0 w-1",
                    usaMode
                      ? "bg-[linear-gradient(180deg,#B22234_0%,#B22234_38%,#fff_38%,#fff_46%,#3C3B6E_46%,#3C3B6E_100%)]"
                      : "bg-[linear-gradient(180deg,#B22234_0%,#B22234_38%,#E8EAF2_38%,#E8EAF2_46%,#3C3B6E_46%,#3C3B6E_100%)] opacity-80",
                  )}
                  aria-hidden
                />
                <span
                  className={cn(
                    "relative flex h-7 w-7 shrink-0 items-center justify-center rounded-xl text-[15px] leading-none",
                    "ring-1 transition-colors duration-300",
                    usaMode
                      ? "bg-white/12 ring-white/15"
                      : "bg-white ring-black/[0.06] shadow-sm",
                    sidebar && "h-6 w-6 text-[13px] rounded-lg",
                  )}
                  aria-hidden
                >
                  {USA_AUCTION_CATEGORY.hint}
                </span>
                <span className="relative flex min-w-0 flex-col items-start gap-0.5 text-left leading-none">
                  <span className="whitespace-nowrap">{USA_AUCTION_CATEGORY.label}</span>
                  <span
                    className={cn(
                      "whitespace-nowrap text-[9px] font-medium tracking-[0.02em]",
                      usaMode ? "text-white/65" : "text-muted",
                      sidebar && "lg:hidden",
                    )}
                  >
                    США · Copart / IAAI
                  </span>
                </span>
              </button>
            </div>
          </div>

          <div
            className={cn(
              "relative z-20 space-y-2.5 bg-white px-3 py-4 sm:px-5 sm:py-5",
              sidebar && "lg:space-y-2 lg:px-3 lg:py-3",
              usaMode && "rounded-b-[1.5rem]",
              usaMode && sidebar && "lg:rounded-b-none",
            )}
          >
            {voiceHint && (
              <div className="flex items-start gap-3 rounded-2xl border border-emerald/20 bg-gradient-to-r from-emerald/10 to-cyan-500/5 px-3.5 py-3">
                <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-emerald/15 text-emerald-dark">
                  ✓
                </span>
                <p className="text-[13px] leading-relaxed text-emerald-dark">{voiceHint}</p>
              </div>
            )}

            {usaMode ? (
              <AuctionSearchFilters
                filters={filters}
                onChange={updateAuctionFilters}
                compact={compactFilters}
                sidebar={sidebar}
                monitorConnected={showBiddingNotify}
              />
            ) : (
              <>
                <FilterOptionsPopover
                  label="Тип транспорту"
                  value={filters.vehicleType}
                  options={[...VEHICLE_TYPE_OPTIONS]}
                  onChange={vehicleType => update({ vehicleType })}
                  compact={compactFilters}
                />

                <div
                  className={cn(
                    "grid grid-cols-1 gap-2 sm:grid-cols-2",
                    sidebar && "lg:grid-cols-1 lg:gap-1.5",
                  )}
                >
                  <FilterOptionsPopover
                    label="Марка"
                    value={syncedFilters.brand}
                    options={BRANDS}
                    onChange={brand =>
                      applyFilters({
                        ...syncedFilters,
                        brand,
                        model: "",
                        brands: brand ? [brand] : [],
                        models: [],
                      })
                    }
                    searchable
                    emptyLabel="Будь-яка марка"
                    getOptionIcon={getBrandIconUrl}
                    filterOptionsFn={(opts, q) => filterBrandOptions(opts, q)}
                    resolveQueryFn={q => resolveBrandQuery(q, BRANDS)}
                    compact={compactFilters}
                  />
                  <FilterOptionsPopover
                    label="Модель"
                    value={syncedFilters.model}
                    options={syncedFilters.brand ? getModelsForBrand(syncedFilters.brand) : []}
                    onChange={model =>
                      applyFilters({
                        ...syncedFilters,
                        model,
                        models: model ? [model] : [],
                      })
                    }
                    searchable
                    emptyLabel="Будь-яка модель"
                    disabled={!syncedFilters.brand}
                    filterOptionsFn={(opts, q) =>
                      filterModelOptions(syncedFilters.brand, opts, q)
                    }
                    resolveQueryFn={q =>
                      resolveModelQuery(syncedFilters.brand, q, getModelsForBrand(syncedFilters.brand))
                    }
                    compact={compactFilters}
                  />
                </div>

                <div
                  className={cn(
                    "grid grid-cols-1 gap-2 sm:grid-cols-2",
                    sidebar && "lg:grid-cols-1 lg:gap-1.5",
                  )}
                >
                  <FilterYearRangePopover
                    from={filters.yearFrom}
                    to={filters.yearTo}
                    onChange={(yearFrom, yearTo) => update({ yearFrom, yearTo })}
                    compact={compactFilters}
                  />
                  <FilterRangePopover
                    label="Ціна"
                    from={filters.priceFrom}
                    to={filters.priceTo}
                    onChange={(priceFrom, priceTo) => update({ priceFrom, priceTo })}
                    format={formatPriceInput}
                    normalize={normalizePriceRange}
                    placeholderFrom={priceFromPlaceholder}
                    placeholderTo={priceToPlaceholder}
                    suffix={
                      filters.currency === "USD" ? "$" : filters.currency === "EUR" ? "€" : "грн"
                    }
                    currency={filters.currency}
                    currencyOptions={PRICE_CURRENCY_OPTIONS.map(option => ({
                      value: option.value,
                      label: option.label,
                    }))}
                    onCurrencyChange={value => {
                      const next = resolveDisplayCurrency(value) as DisplayCurrency;
                      update({
                        currency: next,
                        priceFrom: "",
                        priceTo: "",
                      });
                    }}
                    compact={compactFilters}
                  />
                </div>

                <FilterOptionsPopover
                  label="Регіон"
                  value={syncedFilters.region === "Вся Україна" ? "" : syncedFilters.region}
                  options={[...UKRAINE_REGIONS.filter(r => r !== "Вся Україна")]}
                  onChange={region =>
                    applyFilters({
                      ...syncedFilters,
                      region: region || "Вся Україна",
                      regions: region ? [region] : [],
                    })
                  }
                  searchable
                  emptyLabel="Вся Україна"
                  compact={compactFilters}
                />
              </>
            )}

          </div>

          {!usaMode && (
            <div
              className={cn(
                "border-t border-border/40 px-3 py-2.5 sm:px-5",
                sidebar && "lg:px-3 lg:py-2",
              )}
            >
              <button
                type="button"
                onClick={() => setAdvanced(v => !v)}
                className={cn(
                  "inline-flex w-full items-center justify-between gap-2 rounded-xl px-1 py-2 font-semibold text-ink transition-colors hover:text-emerald-dark",
                  sidebar ? "text-[13px]" : "text-[14px]",
                )}
              >
                <span>{advanced ? "Сховати розширений пошук" : "Розширений пошук"}</span>
                <svg
                  width="12"
                  height="12"
                  viewBox="0 0 12 12"
                  fill="none"
                  className={cn(
                    "shrink-0 text-muted transition-transform duration-200",
                    advanced && "rotate-180",
                  )}
                  aria-hidden
                >
                  <path
                    d="M2.5 4.25L6 7.75l3.5-3.5"
                    stroke="currentColor"
                    strokeWidth="1.5"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                </svg>
              </button>
            </div>
          )}
        </div>

        {!usaMode && advanced && (
          <div className="mt-2">
            <AdvancedSearchPanel
              filters={filters}
              onChange={onChange}
              onReset={onReset}
              freshness={freshness}
              onFreshnessChange={onFreshnessChange}
            />
          </div>
        )}
          </div>

        <div
          ref={searchActionsRef}
          className={cn(
            "mt-3 scroll-mt-28 space-y-3 rounded-[1.5rem] border border-border/70 bg-white px-3 py-3.5 shadow-[0_12px_40px_-18px_rgba(10,12,14,0.18)] ring-1 ring-black/[0.03] sm:mt-3.5 sm:scroll-mt-8 sm:px-5 lg:scroll-mt-6",
            sidebar &&
              "lg:mt-0 lg:shrink-0 lg:space-y-2.5 lg:rounded-b-2xl lg:border lg:border-t-0 lg:border-border/70 lg:bg-gradient-to-b lg:from-white lg:via-white lg:to-emerald/[0.05] lg:px-3 lg:py-3 lg:shadow-none lg:ring-0",
            inModal && "mt-3 rounded-2xl shadow-none ring-0",
          )}
        >
          {rateLimited ? (
            <SearchRateLimitNotice
              message={searchError}
              retryAfterSeconds={searchErrorRetryAfter}
            />
          ) : searchError ? (
            <div
              role="alert"
              className="rounded-xl border border-border/70 bg-surface/60 px-3.5 py-3 text-[13px] leading-relaxed text-muted"
            >
              <span className="font-medium text-ink/80">{searchError}</span>
            </div>
          ) : null}

          <button
            type="button"
            onClick={() => onSearch()}
            disabled={searching}
            className={cn(
              "relative w-full overflow-hidden rounded-2xl bg-emerald font-semibold text-white shadow-[0_10px_24px_-12px_rgba(16,185,129,0.65)] transition-[transform,background-color,box-shadow] duration-200 hover:bg-emerald-dark active:scale-[0.99] disabled:cursor-wait",
              sidebar ? "py-3 text-[14px]" : "py-3.5 text-[15px] sm:text-[16px]",
              searching && "animate-pulse",
            )}
          >
            <span className={cn("inline-flex items-center justify-center gap-2", searching && "opacity-90")}>
              {searching && (
                <span className="h-4 w-4 animate-spin rounded-full border-2 border-white/30 border-t-white" />
              )}
              {searching
                ? usaMode
                  ? "На аукціонах…"
                  : searchingButtonLabel
                : usaMode
                  ? "Шукати на аукціонах"
                  : searchButtonLabel}
            </span>
          </button>

          {monitorSlot ? (
            <div className="space-y-3">
              {!saveLimitReached && monitorSlot}
              {saveSuccess && !monitorConnected && !saveLimitReached && (
                <p className="text-[12px] font-medium text-emerald-dark">{saveSuccess}</p>
              )}
              {saveError && !saveLimitReached && (
                <p className="text-[12px] font-medium text-red-600">{saveError}</p>
              )}
              {saveLimitReached && (
                <UpgradeOffer title="Ліміт моніторингів вичерпано" />
              )}
            </div>
          ) : null}

          {onSave && !monitorSlot && (
            <SaveSearchCTA
              onSave={onSave}
              saving={saving}
              successMessage={saveSuccess}
              errorMessage={saveError}
              limitReached={saveLimitReached}
              telegramConnected={telegramConnected}
              monitorConnected={monitorConnected}
              connectedMonitorId={connectedMonitorId}
              hideSubscriptionPitch={rateLimited}
            />
          )}
        </div>
        </div>
      </div>

      {VOICE_SEARCH_UI_ENABLED &&
        (voiceSearchCabinetOnly ? (
          <VoiceSearchCabinetOnlyOverlay
            open={voiceCabinetOnlyOpen}
            onClose={() => setVoiceCabinetOnlyOpen(false)}
          />
        ) : (
          <VoiceSearchOverlay
            open={voiceOpen}
            onClose={() => setVoiceOpen(false)}
            onApplied={handleVoiceApplied}
          />
        ))}
    </>
  );
}
