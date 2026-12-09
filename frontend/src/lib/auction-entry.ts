import {
  DEFAULT_AUCTION_SOURCES,
  DEFAULT_FILTERS,
  type SearchFilterState,
} from "@/lib/search-catalog";

/** Кабінет: live-пошук Copart/IAAI. */
export const APP_AUCTIONS_HREF = "/app/search?category=usa";

/** Публічний пошук (гостьовий) з тим самим режимом. */
export const PUBLIC_AUCTIONS_HREF = "/search?category=usa";

export function isUsaAuctionsHref(href: string): boolean {
  return href.includes("category=usa");
}

/** Стартові фільтри для кнопки «Аукціони». */
export function usaAuctionSearchFilters(
  base: SearchFilterState = DEFAULT_FILTERS,
): SearchFilterState {
  return {
    ...base,
    category: "usa",
    currency: "USD",
    region: "Вся Україна",
    regions: [],
    auctionSources: base.auctionSources?.length
      ? base.auctionSources
      : [...DEFAULT_AUCTION_SOURCES],
    auctionTiming: base.auctionTiming || "upcoming",
    notifyBiddingStart:
      typeof base.notifyBiddingStart === "boolean" ? base.notifyBiddingStart : true,
    // Не тягнути UA грн-діапазон у ACV.
    priceFrom: base.currency === "USD" ? base.priceFrom : "",
    priceTo: base.currency === "USD" ? base.priceTo : "",
  };
}

export function wantsUsaAuctionsFromQuery(
  category: string | null | undefined,
): boolean {
  const raw = String(category || "")
    .trim()
    .toLowerCase();
  return raw === "usa" || raw === "auctions" || raw === "auction";
}
