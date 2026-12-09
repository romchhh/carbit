import type { Listing } from "@/types/api";

/** Підпис типу продавця для карток/модалки. */
export function listingSellerLabel(listing: Pick<Listing, "seller_type" | "seller_name" | "source">): string {
  const type = String(listing.seller_type || "").toLowerCase();
  const source = String(listing.source || "").toLowerCase();
  if (type === "auction" || source === "copart" || source === "iaai") {
    return listing.seller_name?.trim() || "Аукціон";
  }
  if (type === "dealer") return "Автосалон";
  return "Приват";
}

export function isAuctionListing(listing: Pick<Listing, "source" | "seller_type" | "source_data">): boolean {
  const source = String(listing.source || "").toLowerCase();
  if (source === "copart" || source === "iaai") return true;
  if (String(listing.seller_type || "").toLowerCase() === "auction") return true;
  const sd = listing.source_data;
  return Boolean(sd && typeof sd === "object" && (sd as { auction?: string }).auction);
}
