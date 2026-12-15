"use client";

import Image from "next/image";
import { FilterAccordionSection } from "@/components/search/FilterAccordionSection";
import { FilterOptionsPopover } from "@/components/search/FilterOptionsPopover";
import { FilterRangePopover } from "@/components/search/FilterRangePopover";
import { FilterYearRangePopover } from "@/components/search/FilterYearRangePopover";
import { FormattedNumberInput } from "@/components/search/FormattedNumberInput";
import {
  AUCTION_DAMAGE_OPTIONS,
  AUCTION_EXCLUDE_DAMAGE_PRESETS,
  auctionDamageLabel,
} from "@/lib/auction-labels";
import { SOURCE_LOGOS } from "@/lib/brand-assets";
import { getBrandIconUrl } from "@/lib/search-data/brand-icons";
import { BRANDS, getModelsForBrand } from "@/lib/search-data/brands-models";
import {
  filterBrandOptions,
  filterModelOptions,
  resolveBrandQuery,
  resolveModelQuery,
} from "@/lib/search-data/brand-model-resolve";
import {
  AUCTION_SOURCE_OPTIONS,
  AUCTION_TIMING_OPTIONS,
  DEFAULT_AUCTION_SOURCES,
  formatPriceInput,
  normalizePriceRange,
  type AuctionSourceValue,
  type AuctionTimingValue,
  type SearchFilterState,
} from "@/lib/search-catalog";
import { cn } from "@/lib/utils";

const AUCTION_SOURCE_ICONS: Record<AuctionSourceValue, string> = {
  copart: SOURCE_LOGOS.copart,
  iaai: SOURCE_LOGOS.iaai,
};

type Props = {
  filters: SearchFilterState;
  onChange: (patch: Partial<SearchFilterState>) => void;
  compact?: boolean;
  sidebar?: boolean;
  /** Сповіщення про старт торгів — лише для підключеного моніторингу. */
  monitorConnected?: boolean;
};

const MILEAGE_PRESETS = [
  { label: "до 25 000 mi", value: "25000" },
  { label: "до 50 000 mi", value: "50000" },
  { label: "до 75 000 mi", value: "75000" },
  { label: "до 100 000 mi", value: "100000" },
  { label: "до 150 000 mi", value: "150000" },
  { label: "до 200 000 mi", value: "200000" },
] as const;

const MILEAGE_LABELS = MILEAGE_PRESETS.map(p => p.label);
const MILEAGE_BY_LABEL = Object.fromEntries(MILEAGE_PRESETS.map(p => [p.label, p.value]));
const MILEAGE_BY_VALUE = Object.fromEntries(MILEAGE_PRESETS.map(p => [p.value, p.label]));

const DAMAGE_LABELS = AUCTION_DAMAGE_OPTIONS.map(o => o.label);
const DAMAGE_BY_LABEL = Object.fromEntries(AUCTION_DAMAGE_OPTIONS.map(o => [o.label, o.value]));
const DAMAGE_BY_VALUE = Object.fromEntries(AUCTION_DAMAGE_OPTIONS.map(o => [o.value, o.label]));

function toggleAuctionSource(
  current: AuctionSourceValue[],
  value: AuctionSourceValue,
): AuctionSourceValue[] {
  const set = new Set(current);
  if (set.has(value)) set.delete(value);
  else set.add(value);
  const next = AUCTION_SOURCE_OPTIONS.map(o => o.value).filter(v => set.has(v));
  return next.length ? next : [...DEFAULT_AUCTION_SOURCES];
}

function clampMilesInput(raw: string): string {
  const digits = raw.replace(/\D/g, "");
  if (!digits) return "";
  const n = Number.parseInt(digits, 10);
  if (!Number.isFinite(n) || n <= 0) return "";
  return formatPriceInput(String(Math.min(n, 500_000)));
}

function toggleCode(list: string[], code: string): string[] {
  const set = new Set(list);
  if (set.has(code)) set.delete(code);
  else set.add(code);
  return AUCTION_DAMAGE_OPTIONS.map(o => o.value).filter(v => set.has(v));
}

function parseMoney(raw: string): number | null {
  const n = Number.parseInt(String(raw || "").replace(/\s/g, ""), 10);
  return Number.isFinite(n) && n > 0 ? n : null;
}

/** Фільтри «🇺🇸 З США»: компактні секції, як розширений пошук UA. */
export function AuctionSearchFilters({
  filters,
  onChange,
  compact,
  sidebar,
  monitorConnected = false,
}: Props) {
  const sources = filters.auctionSources?.length
    ? filters.auctionSources
    : [...DEFAULT_AUCTION_SOURCES];
  const modelOptions = filters.brand ? getModelsForBrand(filters.brand) : [];
  const milesDigits = (filters.maxOdometerMiles || "").replace(/\s/g, "");
  const milesPresetLabel = MILEAGE_BY_VALUE[milesDigits] || "";
  const damages = filters.auctionDamages || [];
  const exclude = filters.auctionExcludeDamages || [];
  const damageLabels = damages.map(code => DAMAGE_BY_VALUE[code] || code);

  const moneyBadge =
    (parseMoney(filters.priceFrom) || parseMoney(filters.priceTo) ? 1 : 0) +
    (parseMoney(filters.auctionBidFrom) || parseMoney(filters.auctionBidTo) ? 1 : 0);
  const damageBadge = exclude.length + damages.length;
  const extraBadge = (filters.name || "").trim() ? 1 : 0;

  const activeChips: { key: string; label: string; clear: () => void }[] = [];
  if (filters.brand) {
    activeChips.push({
      key: "brand",
      label: filters.model ? `${filters.brand} ${filters.model}` : filters.brand,
      clear: () => onChange({ brand: "", brands: [], model: "", models: [] }),
    });
  }
  if (filters.yearFrom || filters.yearTo) {
    activeChips.push({
      key: "year",
      label: [filters.yearFrom && `від ${filters.yearFrom}`, filters.yearTo && `до ${filters.yearTo}`]
        .filter(Boolean)
        .join(" "),
      clear: () => onChange({ yearFrom: "", yearTo: "" }),
    });
  }
  if (milesDigits) {
    activeChips.push({
      key: "mi",
      label: milesPresetLabel || `≤ ${filters.maxOdometerMiles} mi`,
      clear: () => onChange({ maxOdometerMiles: "" }),
    });
  }
  if (parseMoney(filters.priceFrom) || parseMoney(filters.priceTo)) {
    activeChips.push({
      key: "acv",
      label: `ACV ${[filters.priceFrom && `від ${filters.priceFrom}`, filters.priceTo && `до ${filters.priceTo}`].filter(Boolean).join(" ")}$`,
      clear: () => onChange({ priceFrom: "", priceTo: "" }),
    });
  }
  if (parseMoney(filters.auctionBidFrom) || parseMoney(filters.auctionBidTo)) {
    activeChips.push({
      key: "bid",
      label: `Ставка ${[filters.auctionBidFrom && `від ${filters.auctionBidFrom}`, filters.auctionBidTo && `до ${filters.auctionBidTo}`].filter(Boolean).join(" ")}$`,
      clear: () => onChange({ auctionBidFrom: "", auctionBidTo: "" }),
    });
  }
  for (const code of exclude) {
    activeChips.push({
      key: `ex-${code}`,
      label: AUCTION_EXCLUDE_DAMAGE_PRESETS.find(p => p.value === code)?.label || code,
      clear: () => onChange({ auctionExcludeDamages: exclude.filter(x => x !== code) }),
    });
  }
  for (const code of damages) {
    activeChips.push({
      key: `dmg-${code}`,
      label: auctionDamageLabel(code),
      clear: () => onChange({ auctionDamages: damages.filter(x => x !== code) }),
    });
  }
  if (filters.auctionTiming) {
    const timingLabel =
      AUCTION_TIMING_OPTIONS.find(o => o.value === filters.auctionTiming)?.label ||
      filters.auctionTiming;
    activeChips.push({
      key: "timing",
      label: `Торги: ${timingLabel.toLowerCase()}`,
      clear: () => onChange({ auctionTiming: "" }),
    });
  }

  const clearAuctionExtras = () =>
    onChange({
      priceFrom: "",
      priceTo: "",
      auctionBidFrom: "",
      auctionBidTo: "",
      auctionTiming: "upcoming",
      maxOdometerMiles: "",
      auctionDamages: [],
      auctionExcludeDamages: [],
      name: "",
      yearFrom: "",
      yearTo: "",
      brand: "",
      brands: [],
      model: "",
      models: [],
      auctionSources: [...DEFAULT_AUCTION_SOURCES],
    });

  const grid2 = cn(
    "grid grid-cols-1 gap-2 sm:grid-cols-2",
    sidebar && "lg:grid-cols-1 lg:gap-1.5",
  );

  return (
    <div className={cn("space-y-2.5", sidebar && "lg:space-y-2")}>
      <div
        className={cn(
          "flex items-center gap-3 overflow-hidden rounded-2xl border border-[#3C3B6E]/12",
          "bg-[linear-gradient(135deg,#FBFCFF_0%,#F0F3FA_55%,#EEF1F8_100%)]",
          "px-3.5 py-3 ring-1 ring-[#3C3B6E]/05",
          compact && "gap-2.5 px-3 py-2.5",
          sidebar && "lg:px-2.5 lg:py-2",
        )}
      >
        <span
          className={cn(
            "flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl bg-white text-[20px]",
            "shadow-sm ring-1 ring-black/[0.05]",
            compact && "h-9 w-9 text-[18px] rounded-xl",
            sidebar && "lg:h-8 lg:w-8 lg:rounded-lg lg:text-[16px]",
          )}
          aria-hidden
        >
          🇺🇸
        </span>
        <div className="min-w-0">
          <p
            className={cn(
              "font-semibold tracking-[-0.02em] text-ink",
              compact ? "text-[13px]" : "text-[14px]",
              sidebar && "lg:text-[12px]",
            )}
          >
            Аукціони США
          </p>
          <p
            className={cn(
              "mt-0.5 text-muted",
              compact ? "text-[11px]" : "text-[12px]",
              sidebar && "lg:text-[10px]",
            )}
          >
            Copart і IAAI · ціни в USD · пробіг у милях
          </p>
        </div>
      </div>

      {/* Джерела — сегмент на всю ширину */}
      <div
        className={cn(
          "grid grid-cols-2 gap-1.5 rounded-2xl border border-border/80 bg-white p-1.5",
          compact && "gap-1 p-1",
        )}
      >
        {AUCTION_SOURCE_OPTIONS.map(({ value, label }) => {
          const active = sources.includes(value);
          const icon = AUCTION_SOURCE_ICONS[value];
          return (
            <button
              key={value}
              type="button"
              onClick={() => onChange({ auctionSources: toggleAuctionSource(sources, value) })}
              className={cn(
                "inline-flex items-center justify-center gap-2 rounded-xl font-semibold transition-colors",
                compact ? "px-2 py-2 text-[12px]" : "px-3 py-2.5 text-[13px]",
                active
                  ? "bg-ink text-white shadow-sm"
                  : "bg-transparent text-muted hover:bg-surface hover:text-ink",
              )}
            >
              <span className="relative inline-flex h-5 w-5 shrink-0 overflow-hidden rounded-md bg-white">
                <Image
                  src={icon}
                  alt=""
                  width={20}
                  height={20}
                  className="h-full w-full object-contain"
                  unoptimized
                />
              </span>
              {label}
            </button>
          );
        })}
      </div>

      <div
        className={cn(
          "rounded-2xl border border-border/80 bg-white p-1.5",
          compact && "p-1",
        )}
      >
        <p className={cn("px-1.5 pb-1 font-medium text-muted", compact ? "text-[11px]" : "text-[12px]")}>
          Торги
        </p>
        <div className="grid grid-cols-2 gap-1 sm:grid-cols-4">
          {AUCTION_TIMING_OPTIONS.map(({ value, label, hint }) => {
            const active = (filters.auctionTiming || "") === value;
            return (
              <button
                key={value || "all"}
                type="button"
                title={hint}
                onClick={() =>
                  onChange({
                    auctionTiming: value as AuctionTimingValue | "",
                  })
                }
                className={cn(
                  "rounded-xl font-semibold transition-colors",
                  compact ? "px-1.5 py-1.5 text-[11px]" : "px-2 py-2 text-[12px]",
                  active
                    ? value === "live"
                      ? "bg-emerald text-white shadow-sm"
                      : value === "ended"
                        ? "bg-ink/80 text-white shadow-sm"
                        : "bg-ink text-white shadow-sm"
                    : "bg-transparent text-muted hover:bg-surface hover:text-ink",
                )}
              >
                {label}
              </button>
            );
          })}
        </div>
      </div>

      {activeChips.length > 0 ? (
        <div className="flex flex-wrap items-center gap-1.5">
          {activeChips.map(chip => (
            <button
              key={chip.key}
              type="button"
              onClick={chip.clear}
              className="inline-flex max-w-full items-center gap-1 rounded-full border border-emerald/25 bg-emerald/10 px-2.5 py-1 text-[11px] font-medium text-emerald-dark transition-colors hover:border-emerald/40"
              title="Прибрати"
            >
              <span className="truncate">{chip.label}</span>
              <span className="shrink-0 opacity-60" aria-hidden>
                ×
              </span>
            </button>
          ))}
          <button
            type="button"
            onClick={clearAuctionExtras}
            className="px-1.5 text-[11px] font-medium text-muted underline-offset-2 hover:text-ink hover:underline"
          >
            Скинути
          </button>
        </div>
      ) : null}

      {/* Основне */}
      <div className={grid2}>
        <FilterOptionsPopover
          label="Марка"
          value={filters.brand}
          options={BRANDS}
          onChange={brand =>
            onChange({
              brand,
              brands: brand ? [brand] : [],
              model: "",
              models: [],
            })
          }
          searchable
          emptyLabel="Будь-яка марка"
          getOptionIcon={getBrandIconUrl}
          filterOptionsFn={(opts, q) => filterBrandOptions(opts, q)}
          resolveQueryFn={q => resolveBrandQuery(q, BRANDS)}
          compact={compact}
        />
        <FilterOptionsPopover
          label="Модель"
          value={filters.model}
          options={modelOptions}
          onChange={model =>
            onChange({
              model,
              models: model ? [model] : [],
            })
          }
          searchable
          emptyLabel="Будь-яка модель"
          disabled={!filters.brand}
          filterOptionsFn={(opts, q) => filterModelOptions(filters.brand, opts, q)}
          resolveQueryFn={q => resolveModelQuery(filters.brand, q, modelOptions)}
          compact={compact}
        />
      </div>

      <div className={grid2}>
        <FilterYearRangePopover
          from={filters.yearFrom}
          to={filters.yearTo}
          onChange={(yearFrom, yearTo) => onChange({ yearFrom, yearTo })}
          compact={compact}
        />
        <div className="space-y-1.5">
          <FilterOptionsPopover
            label="Пробіг"
            value={milesPresetLabel}
            options={[...MILEAGE_LABELS]}
            onChange={label => {
              const value = MILEAGE_BY_LABEL[label] || "";
              onChange({ maxOdometerMiles: value ? formatPriceInput(value) : "" });
            }}
            emptyLabel="Будь-який пробіг"
            compact={compact}
          />
          {!milesPresetLabel ? (
            <FormattedNumberInput
              value={filters.maxOdometerMiles}
              onChange={value => onChange({ maxOdometerMiles: clampMilesInput(value) })}
              format={formatPriceInput}
              placeholder="Свій ліміт, mi"
              className={cn(
                "w-full rounded-xl border border-border bg-white px-3 text-ink outline-none transition-colors placeholder:text-muted/70 focus:border-emerald/50",
                compact ? "py-1.5 text-[12px]" : "py-2 text-[13px]",
              )}
            />
          ) : null}
        </div>
      </div>

      {!filters.brand ? (
        <p className="px-0.5 text-[11px] leading-snug text-muted">
          Без марки пошук ширший і повільніший — краще обрати Toyota, BMW тощо.
        </p>
      ) : null}

      <FilterAccordionSection title="Ціна і ставка" badge={moneyBadge || undefined} defaultOpen={moneyBadge > 0}>
        <div className={cn(grid2, "pt-1")}>
          <FilterRangePopover
            label="ACV (орієнтир)"
            from={filters.priceFrom}
            to={filters.priceTo}
            onChange={(priceFrom, priceTo) => onChange({ priceFrom, priceTo, currency: "USD" })}
            format={formatPriceInput}
            normalize={normalizePriceRange}
            placeholderFrom="5 000"
            placeholderTo="20 000"
            suffix="$"
            hint="Оцінка страхової, не фінальна ціна лота"
            compact={compact}
          />
          <FilterRangePopover
            label="Поточна ставка"
            from={filters.auctionBidFrom}
            to={filters.auctionBidTo}
            onChange={(auctionBidFrom, auctionBidTo) => onChange({ auctionBidFrom, auctionBidTo })}
            format={formatPriceInput}
            normalize={normalizePriceRange}
            placeholderFrom="500"
            placeholderTo="5 000"
            suffix="$"
            hint="Лише лоти, де вже є ставка"
            compact={compact}
          />
        </div>
      </FilterAccordionSection>

      <FilterAccordionSection
        title="Пошкодження"
        badge={damageBadge || undefined}
        defaultOpen={damageBadge > 0}
      >
        <div className="space-y-2.5 pt-1">
          <div>
            <p className="mb-1.5 text-[12px] font-medium text-muted">Уникати</p>
            <div className="flex flex-wrap gap-1.5">
              {AUCTION_EXCLUDE_DAMAGE_PRESETS.map(({ value, label }) => {
                const active = exclude.includes(value);
                return (
                  <button
                    key={value}
                    type="button"
                    onClick={() =>
                      onChange({
                        auctionExcludeDamages: toggleCode(exclude, value),
                        auctionDamages: damages.filter(d => d !== value),
                      })
                    }
                    className={cn(
                      "rounded-full border px-3 py-1.5 text-[12px] font-medium transition-colors",
                      active
                        ? "border-emerald bg-emerald text-white"
                        : "border-border bg-white text-ink hover:border-emerald/40",
                    )}
                  >
                    {label}
                  </button>
                );
              })}
            </div>
          </div>

          <div>
            <p className="mb-1.5 text-[12px] font-medium text-muted">Шукати типи</p>
            <FilterOptionsPopover
              label="Тип пошкодження"
              value=""
              values={damageLabels}
              options={DAMAGE_LABELS}
              multiple
              onChange={() => undefined}
              onToggle={label => {
                const code = DAMAGE_BY_LABEL[label];
                if (!code) return;
                const next = toggleCode(damages, code);
                onChange({
                  auctionDamages: next,
                  auctionExcludeDamages: exclude.filter(d => !next.includes(d)),
                });
              }}
              onClearAll={() => onChange({ auctionDamages: [] })}
              formatMultiDisplay={vals =>
                vals.length <= 2
                  ? vals.join(", ")
                  : `${vals.slice(0, 2).join(", ")} +${vals.length - 2}`
              }
              emptyLabel="Усі типи"
              compact={compact}
            />
          </div>
        </div>
      </FilterAccordionSection>

      <FilterAccordionSection title="VIN / ключове слово" badge={extraBadge || undefined} defaultOpen={extraBadge > 0}>
        <label className="block pt-1">
          <input
            type="text"
            value={filters.name}
            onChange={e => onChange({ name: e.target.value })}
            placeholder="Camry SE, lot # або VIN"
            className={cn(
              "w-full rounded-xl border border-border bg-white px-3.5 text-ink outline-none transition-colors placeholder:text-muted/70 focus:border-emerald/50",
              compact ? "py-2 text-[13px]" : "py-2.5 text-[14px]",
            )}
          />
        </label>
      </FilterAccordionSection>

      {monitorConnected ? (
        <label
          className={cn(
            "flex cursor-pointer items-start gap-3 rounded-2xl border border-border bg-white p-3.5",
            compact && "p-3",
          )}
        >
          <input
            type="checkbox"
            checked={filters.notifyBiddingStart !== false}
            onChange={e => onChange({ notifyBiddingStart: e.target.checked })}
            className="mt-0.5 h-4 w-4 shrink-0 rounded border-border text-emerald accent-emerald focus:ring-emerald/40"
          />
          <span className="min-w-0 text-[13px] font-medium leading-snug text-ink">
            Сповістити в Telegram, коли почнуться торги
          </span>
        </label>
      ) : null}
    </div>
  );
}
