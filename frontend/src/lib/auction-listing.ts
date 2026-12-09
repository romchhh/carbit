import type { Listing } from "@/types/api";
import {
  formatAuctionBody,
  formatAuctionColor,
  formatAuctionDamage,
  formatAuctionDate,
  formatAuctionDrive,
  formatAuctionEngine,
  formatAuctionKeys,
  formatAuctionLossType,
  formatAuctionOdometerBrand,
  formatAuctionSaleStatus,
  formatAuctionStarts,
  formatAuctionTitle,
  formatAuctionWhen,
  isMaskedAuctionVin,
} from "@/lib/auction-labels";
import { isAuctionListing } from "@/lib/listing-seller";
import { resolveAuctionLotCountry } from "@/lib/listing-usa-import";

function sd(listing: Listing): Record<string, unknown> {
  return listing.source_data && typeof listing.source_data === "object"
    ? (listing.source_data as Record<string, unknown>)
    : {};
}

function asText(value: unknown): string {
  if (value == null) return "";
  const text = String(value).trim();
  return text && text !== "-" ? text : "";
}

function asMoney(value: unknown): string {
  const n = Number(value);
  if (!Number.isFinite(n) || n <= 0) return "";
  return `$${Math.round(n).toLocaleString("en-US")}`;
}

function runAndDriveUa(value: unknown): string {
  if (value === true) return "Так";
  if (value === false) return "Ні";
  const text = String(value || "").trim().toLowerCase();
  if (!text) return "";
  if (["true", "yes", "y", "1"].includes(text)) return "Так";
  if (["false", "no", "n", "0"].includes(text)) return "Ні";
  return "";
}

export function resolveAuctionDatetime(listing: Pick<Listing, "source_data">): string | null {
  const data = sd(listing as Listing);
  const raw = data.auction_datetime;
  if (typeof raw === "string" && raw.trim()) return raw.trim();
  return null;
}

export function resolveAuctionMiles(listing: Pick<Listing, "source_data" | "mileage">): number | null {
  const data = sd(listing as Listing);
  const miles = Number(data.odometer_miles);
  if (Number.isFinite(miles) && miles > 0) return Math.round(miles);
  return null;
}

export function resolveAuctionLiveBid(listing: Pick<Listing, "source_data" | "price">): number | null {
  const data = sd(listing as Listing);
  if (data.price_is_acv === true) return null;
  for (const key of ["current_bid", "high_bid"] as const) {
    const n = Number(data[key]);
    if (Number.isFinite(n) && n > 0) return Math.round(n);
  }
  const price = Number(listing.price);
  if (Number.isFinite(price) && price > 0 && data.price_is_acv !== true) {
    return Math.round(price);
  }
  return null;
}

export function resolveAuctionAcv(listing: Pick<Listing, "source_data" | "price">): number | null {
  const data = sd(listing as Listing);
  const acv = Number(data.acv);
  if (Number.isFinite(acv) && acv > 0) return Math.round(acv);
  if (data.price_is_acv === true) {
    const price = Number(listing.price);
    if (Number.isFinite(price) && price > 0) return Math.round(price);
  }
  return null;
}

export function auctionTimeFooterLabel(listing: Pick<Listing, "source_data">): string {
  const iso = resolveAuctionDatetime(listing);
  return iso ? formatAuctionWhen(iso) : "";
}

/** Тиха мета-стрічка під заголовком лота. */
export function auctionMetaLine(listing: Listing): string {
  const data = sd(listing);
  const when = auctionTimeFooterLabel(listing);
  const country = resolveAuctionLotCountry(listing) === "ca" ? "Канада" : "США";
  const lot = asText(data.lot_number) || asText(data.stock_number);
  const lotPart = lot ? `#${lot}` : "";
  return [country, lotPart, when].filter(Boolean).join(" · ");
}

export type AuctionSpecRow = { label: string; value: string; hint?: string };
export type AuctionSpecGroup = { title: string; rows: AuctionSpecRow[] };

function filterRows(rows: AuctionSpecRow[]): AuctionSpecRow[] {
  return rows.filter(row => row.value);
}

/** Згруповані спеки аукціону для чистого UI. */
export function auctionListingSpecGroups(
  listing: Listing,
  opts?: { compact?: boolean },
): AuctionSpecGroup[] {
  if (!isAuctionListing(listing)) return [];
  const data = sd(listing);
  const miles = Number(data.odometer_miles);
  const when = formatAuctionWhen(data.auction_datetime);
  const compact = Boolean(opts?.compact);

  const trade = filterRows([
    {
      label: "Дата",
      value: when || formatAuctionDate(data.auction_datetime),
    },
    { label: "Ставка", value: asMoney(data.current_bid || data.high_bid) },
    { label: "Buy Now", value: asMoney(data.buy_now_price || data.buy_today_bid) },
    { label: "ACV", value: asMoney(data.acv) },
    { label: "Статус", value: formatAuctionSaleStatus(data.sale_status) },
  ]);

  const milesLabel =
    Number.isFinite(miles) && miles > 0
      ? `${Math.round(miles).toLocaleString("uk-UA")} mi`
      : listing.mileage > 0
        ? `${Math.round(listing.mileage).toLocaleString("uk-UA")} км`
        : "";
  const odoBrand = formatAuctionOdometerBrand(data.odometer_brand);
  const vehicle = filterRows([
    { label: "Рік", value: listing.year ? String(listing.year) : "" },
    {
      label: "Пробіг",
      value: milesLabel && odoBrand ? `${milesLabel} · ${odoBrand}` : milesLabel,
    },
    { label: "Паливо", value: listing.fuel || "" },
    { label: "КПП", value: listing.transmission || "" },
    { label: "Двигун", value: formatAuctionEngine(data.engine) },
    {
      label: "Привід",
      value: formatAuctionDrive(data.drive) || formatAuctionDrive(data.drivetrain),
    },
    {
      label: "Кузов",
      value: formatAuctionBody(data.body) || formatAuctionBody(data.body_style),
    },
    {
      label: "Колір",
      value: formatAuctionColor(data.color) || formatAuctionColor(data.exterior_color),
    },
    { label: "Локація", value: listing.region || "" },
    { label: "Аукціон", value: listing.seller_name || listing.source.toUpperCase() },
  ]);

  const condition = filterRows([
    { label: "Пошкодження", value: formatAuctionDamage(data.damage) },
    { label: "Додатково", value: formatAuctionDamage(data.secondary_damage) },
    { label: "Тип втрати", value: formatAuctionLossType(data.loss_type) },
    { label: "Ключі", value: formatAuctionKeys(data.keys) },
    { label: "Заводиться", value: formatAuctionStarts(data.starts) },
    { label: "Run & Drive", value: runAndDriveUa(data.run_and_drive) },
  ]);

  const docs = filterRows([
    { label: "Лот", value: asText(data.lot_number) || asText(data.stock_number) },
    {
      label: "Title",
      value: formatAuctionTitle(data.title_code) || formatAuctionTitle(data.title_group),
    },
    ...(listing.vin
      ? [
          {
            label: "VIN",
            value: listing.vin,
            hint: isMaskedAuctionVin(listing.vin)
              ? "Повний VIN лише для учасників аукціону"
              : undefined,
          },
        ]
      : []),
  ]);

  // У compact не дублюємо те, що вже в шапці/чіпах.
  const headerDupes = new Set([
    "Дата",
    "Ставка",
    "ACV",
    "Рік",
    "Пробіг",
    "Паливо",
    "КПП",
    "Локація",
    "Аукціон",
    "Пошкодження",
  ]);

  const groups: AuctionSpecGroup[] = [];
  if (trade.length) {
    groups.push({
      title: "Торги",
      rows: compact ? trade.filter(r => !headerDupes.has(r.label) || r.label === "Статус" || r.label === "Buy Now") : trade,
    });
  }
  if (vehicle.length) {
    groups.push({
      title: "Авто",
      rows: compact
        ? vehicle.filter(r => !headerDupes.has(r.label))
        : vehicle,
    });
  }
  if (condition.length) {
    groups.push({
      title: "Стан",
      rows: compact
        ? condition.filter(r => !headerDupes.has(r.label))
        : condition,
    });
  }
  if (docs.length) {
    groups.push({ title: "Документи", rows: docs });
  }

  return groups.filter(g => g.rows.length > 0);
}

/** Плоский список (для сумісності). */
export function auctionListingSpecs(listing: Listing): AuctionSpecRow[] {
  return auctionListingSpecGroups(listing).flatMap(group => group.rows);
}
