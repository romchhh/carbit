/** Підзаголовок під назвою моніторингу: рік і ціна (без дубля brand/model/region). */
export function formatSearchDesc(filters: Record<string, unknown>): string {
  const parts: string[] = [];
  const categoryLabels: Record<string, string> = {
    used: "Вживані",
    new: "Нові",
    import: "Під пригон",
    usa: "Аукціони 🇺🇸",
  };
  if (filters.category && filters.category !== "all") {
    const label = categoryLabels[String(filters.category)];
    if (label) parts.push(label);
  }
  if (String(filters.category) === "usa") {
    const auctions = Array.isArray(filters.auctions)
      ? filters.auctions.map(a => String(a).toUpperCase())
      : [];
    if (auctions.length) parts.push(auctions.join("+"));
    if (filters.max_odometer_miles) {
      parts.push(`≤ ${Number(filters.max_odometer_miles).toLocaleString("uk-UA")} mi`);
    }
    const timing = String(filters.auction_timing || "").toLowerCase();
    if (timing === "upcoming") parts.push("ще будуть");
    else if (timing === "live") parts.push("торги зараз");
    else if (timing === "ended") parts.push("вже були");
    if (
      filters.notify_bidding_start !== false &&
      filters.notify_bidding_start !== "false"
    ) {
      parts.push("торги → Telegram");
    }
  }
  if (filters.year_from || filters.year_to) {
    parts.push(`${filters.year_from ?? "…"}–${filters.year_to ?? "…"}`);
  }
  const priceFrom = filters.acv_from ?? filters.price_from;
  const priceTo = filters.acv_to ?? filters.price_to;
  if (priceFrom || priceTo) {
    const from = priceFrom ? Number(priceFrom).toLocaleString("uk-UA") : "…";
    const to = priceTo ? Number(priceTo).toLocaleString("uk-UA") : "…";
    const currency =
      filters.currency === "USD" || String(filters.category) === "usa"
        ? "$"
        : filters.currency === "EUR"
          ? "€"
          : "грн";
    parts.push(`${from}–${to} ${currency}`);
  }
  return parts.length > 0 ? parts.join(" · ") : "Без додаткових фільтрів";
}
