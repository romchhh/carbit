/** UA-підписи полів аукціонів Copart/IAAI. */

export const AUCTION_DAMAGE_OPTIONS: { value: string; label: string }[] = [
  { value: "FRONT END", label: "Передня частина" },
  { value: "REAR END", label: "Задня частина" },
  { value: "SIDE", label: "Бік" },
  { value: "ALL OVER", label: "По всьому кузову" },
  { value: "WATER/FLOOD", label: "Потоп (Flood)" },
  { value: "HAIL", label: "Град" },
  { value: "VANDALISM", label: "Вандалізм" },
  { value: "NORMAL WEAR", label: "Знос / нормальний" },
  { value: "MECHANICAL", label: "Механіка" },
  { value: "UNDERCARRIAGE", label: "Днище / ходова" },
  { value: "ROLLOVER", label: "Переворот" },
  { value: "BURN", label: "Пожежа" },
  { value: "MINOR DENT/SCRATCHES", label: "Дрібні вмʼятини" },
  { value: "FRAME DAMAGE", label: "Рама" },
];

export const AUCTION_EXCLUDE_DAMAGE_PRESETS: { value: string; label: string }[] = [
  { value: "WATER/FLOOD", label: "Без потопу" },
  { value: "BURN", label: "Без пожежі" },
  { value: "ROLLOVER", label: "Без перевороту" },
  { value: "FRAME DAMAGE", label: "Без пошкодження рами" },
];

const DAMAGE_UA: Record<string, string> = Object.fromEntries(
  AUCTION_DAMAGE_OPTIONS.map(o => [o.value, o.label]),
);

const DAMAGE_ALIASES: [string, string][] = [
  ["water/flood", "WATER/FLOOD"],
  ["flood water", "WATER/FLOOD"],
  ["flood all over", "WATER/FLOOD"],
  ["flood", "WATER/FLOOD"],
  ["front end", "FRONT END"],
  ["rear end", "REAR END"],
  ["left side", "SIDE"],
  ["right side", "SIDE"],
  ["side", "SIDE"],
  ["all over", "ALL OVER"],
  ["ao", "ALL OVER"],
  ["hail", "HAIL"],
  ["vandalism", "VANDALISM"],
  ["normal wear & tear", "NORMAL WEAR"],
  ["normal wear", "NORMAL WEAR"],
  ["mechanical", "MECHANICAL"],
  ["undercarriage", "UNDERCARRIAGE"],
  ["rollover", "ROLLOVER"],
  ["burn - engine", "BURN"],
  ["burn - interior", "BURN"],
  ["burn", "BURN"],
  ["minor dent/scratches", "MINOR DENT/SCRATCHES"],
  ["minor dent", "MINOR DENT/SCRATCHES"],
  ["frame damage", "FRAME DAMAGE"],
  ["electrical", "MECHANICAL"],
];

const LOSS_UA: Record<string, string> = {
  collision: "ДТП / зіткнення",
  other: "Інше",
  theft: "Крадіжка",
  flood: "Потоп",
  fire: "Пожежа",
  vandalism: "Вандалізм",
  repossession: "Вилучення",
  donation: "Донація",
};

const BODY_UA: Record<string, string> = {
  SEDAN: "Седан",
  COUPE: "Купе",
  CONVERTIBLE: "Кабріолет",
  HATCHBACK: "Хетчбек",
  SUV: "Позашляховик",
  CROSSOVER: "Кросовер",
  PICKUP: "Пікап",
  VAN: "Фургон",
  WAGON: "Універсал",
  TRUCK: "Вантажівка",
};

const COLOR_UA: Record<string, string> = {
  BLACK: "Чорний",
  WHITE: "Білий",
  SILVER: "Сріблястий",
  GRAY: "Сірий",
  GREY: "Сірий",
  RED: "Червоний",
  BLUE: "Синій",
  GREEN: "Зелений",
  YELLOW: "Жовтий",
  ORANGE: "Помаранчевий",
  BROWN: "Коричневий",
  GOLD: "Золотий",
  BEIGE: "Бежевий",
  PURPLE: "Фіолетовий",
  TEAL: "Бірюзовий",
  MAROON: "Бордовий",
  TAN: "Бежевий",
};

export function normalizeAuctionDamageCode(raw: string | null | undefined): string | null {
  const text = String(raw || "").trim();
  if (!text) return null;
  const upper = text.toUpperCase();
  if (DAMAGE_UA[upper]) return upper;
  const low = text.toLowerCase();
  for (const [alias, code] of DAMAGE_ALIASES) {
    if (low === alias || low.includes(alias)) return code;
  }
  return upper;
}

export function formatAuctionDamage(raw: unknown): string {
  const code = normalizeAuctionDamageCode(raw == null ? "" : String(raw));
  if (!code) return "";
  return DAMAGE_UA[code] || String(raw).trim().replace(/\b\w/g, c => c.toUpperCase());
}

export function formatAuctionLossType(raw: unknown): string {
  const text = String(raw || "").trim();
  if (!text) return "";
  return LOSS_UA[text.toLowerCase()] || text.replace(/\b\w/g, c => c.toUpperCase());
}

export function formatAuctionKeys(raw: unknown): string {
  if (raw == null || raw === "") return "";
  const text = String(raw).trim().toLowerCase();
  if (["true", "yes", "y", "1", "present", "available"].includes(text)) return "Є";
  if (["false", "no", "n", "0", "missing", "absent"].includes(text)) return "Немає";
  return String(raw).trim();
}

export function formatAuctionStarts(raw: unknown): string {
  if (raw == null || raw === "") return "";
  const text = String(raw).trim().toLowerCase();
  if (text.includes("no") && text.includes("start")) return "Не заводиться";
  if (["starts", "start", "yes", "true", "y", "1"].includes(text)) return "Заводиться";
  if (["no", "false", "n", "0"].includes(text)) return "Не заводиться";
  return String(raw).trim();
}

export function formatAuctionDrive(raw: unknown): string {
  const text = String(raw || "").trim().toUpperCase();
  if (!text) return "";
  if (["FWD", "FRONT WHEEL DRIVE", "FRONT-WHEEL DRIVE"].includes(text)) return "Передній (FWD)";
  if (["RWD", "REAR WHEEL DRIVE", "REAR-WHEEL DRIVE"].includes(text)) return "Задній (RWD)";
  if (["AWD", "4WD", "4X4", "ALL WHEEL DRIVE", "ALL-WHEEL DRIVE"].includes(text)) {
    return "Повний (AWD/4WD)";
  }
  return String(raw).trim();
}

export function formatAuctionBody(raw: unknown): string {
  const text = String(raw || "").trim().toUpperCase();
  if (!text) return "";
  return BODY_UA[text] || String(raw).trim().replace(/\b\w/g, c => c.toUpperCase());
}

export function formatAuctionColor(raw: unknown): string {
  const text = String(raw || "").trim().toUpperCase();
  if (!text) return "";
  return COLOR_UA[text] || String(raw).trim().replace(/\b\w/g, c => c.toUpperCase());
}

const TITLE_UA: Record<string, string> = {
  "CERT OF TITLE-SALVAGE": "Salvage title",
  "CERTIFICATE OF TITLE": "Certificate of title",
  "SALVAGE TITLE": "Salvage title",
  "CLEAN TITLE": "Clean title",
  "CLEAR TITLE": "Clear title",
  "NON-REPAIRABLE": "Non-repairable",
  "JUNK": "Junk title",
};

export function formatAuctionTitle(raw: unknown): string {
  const text = String(raw || "")
    .trim()
    .replace(/^[A-Z]{2}\s*[-–—]\s*/i, "")
    .replace(/^[A-Z]{2}\s+(?=CERT|CERTIFICATE|SALVAGE|CLEAN|CLEAR|TITLE)/i, "")
    .trim();
  if (!text) return "";
  const upper = text.toUpperCase();
  if (TITLE_UA[upper]) return TITLE_UA[upper];
  for (const [key, label] of Object.entries(TITLE_UA)) {
    if (upper.includes(key)) return label;
  }
  if (/non[- ]?repairable|junk/i.test(text)) return "Non-repairable";
  if (/salvage/i.test(text)) return "Salvage title";
  if (/clean|clear/i.test(text)) return "Clean title";
  if (/certificate of title|cert of title/i.test(text)) return "Certificate of title";
  return text.replace(/\b\w/g, c => c.toUpperCase());
}

export function formatAuctionOdometerBrand(raw: unknown): string {
  const text = String(raw || "").trim().toLowerCase();
  if (!text) return "";
  if (text.includes("exceeds")) return "Перевищує ліміт";
  if (text === "exempt" || text.includes("exempt")) return "Exempt";
  if (text.includes("not actual") || text.includes("not-actual")) return "Не фактичний";
  if (text === "actual" || (text.includes("actual") && !text.includes("not"))) {
    return "Фактичний";
  }
  if (text.includes("inoperable")) return "Несправний";
  if (text.includes("digital")) return "Цифровий";
  return String(raw).trim();
}

export function isMaskedAuctionVin(raw: unknown): boolean {
  const text = String(raw || "").trim().toUpperCase();
  return Boolean(text) && text.includes("*");
}

export function formatAuctionEngine(raw: unknown): string {
  let text = String(raw || "")
    .replace(/\s+/g, " ")
    .trim();
  if (!text) return "";
  text = text
    .replace(/I-4/gi, "I4")
    .replace(/I-6/gi, "I6")
    .replace(/V-6/gi, "V6")
    .replace(/V-8/gi, "V8")
    .replace(/\s*,\s*/g, " · ")
    .replace(/\bregular\b/gi, "")
    .replace(/(\d+)\s*HP\b/gi, "$1 к.с.")
    .replace(/(?:\s*·\s*)+/g, " · ")
    .replace(/\s{2,}/g, " ")
    .replace(/^[\s·]+|[\s·]+$/g, "");
  return text;
}

export function formatAuctionDate(raw: unknown): string {
  const text = String(raw || "").trim();
  if (!text) return "";
  const d = new Date(text);
  if (Number.isNaN(d.getTime())) return text;
  return d.toLocaleString("uk-UA", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "Europe/Kyiv",
  });
}

const SALE_STATUS_UA: Record<string, string> = {
  PURE_SALE: "Чистий продаж",
  MINIMUM_BID: "Мін. ставка",
  ON_APPROVAL: "На затвердженні",
};

export function formatAuctionSaleStatus(raw: unknown): string {
  const code = String(raw || "").trim().toUpperCase();
  if (!code) return "";
  return SALE_STATUS_UA[code] || code.replace(/_/g, " ").toLowerCase();
}

function startOfLocalDay(d: Date): number {
  return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
}

function formatClock(d: Date): string {
  return d.toLocaleTimeString("uk-UA", {
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "Europe/Kyiv",
  });
}

/** Час торгів коротко: «Сьогодні 17:00», «Завтра 10:00», «Зараз». */
export function formatAuctionWhen(
  raw: unknown,
  opts?: { short?: boolean; now?: number },
): string {
  const text = String(raw || "").trim();
  if (!text) return "";
  const d = new Date(text);
  if (Number.isNaN(d.getTime())) return text;
  const nowMs = opts?.now ?? Date.now();
  const short = Boolean(opts?.short);
  const diffMin = Math.round((d.getTime() - nowMs) / 60000);
  const clock = formatClock(d);

  if (diffMin >= -90 && diffMin <= 90) return "Зараз";
  if (diffMin < -90 && diffMin > -24 * 60) {
    return short ? clock : `Було ${clock}`;
  }
  if (diffMin <= -24 * 60) {
    return short ? "Завершено" : formatAuctionDate(text);
  }

  const today = startOfLocalDay(new Date(nowMs));
  const day = startOfLocalDay(d);
  const dayDiff = Math.round((day - today) / 86_400_000);

  if (dayDiff === 0) return `Сьогодні ${clock}`;
  if (dayDiff === 1) return `Завтра ${clock}`;
  if (dayDiff > 1 && dayDiff < 7) {
    const weekday = d.toLocaleDateString("uk-UA", {
      weekday: "short",
      timeZone: "Europe/Kyiv",
    });
    return `${weekday} ${clock}`;
  }
  const datePart = d.toLocaleDateString("uk-UA", {
    day: "numeric",
    month: "short",
    timeZone: "Europe/Kyiv",
  });
  return `${datePart} ${clock}`;
}

export function auctionDamageLabel(code: string): string {
  return DAMAGE_UA[code] || code;
}
