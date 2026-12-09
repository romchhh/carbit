"""Пошкодження Copart/IAAI: canonical коди, exclude, UA-підписи."""

from __future__ import annotations

import re
from typing import Any

# Canonical Copart damage_desc values (перевірені live API).
DAMAGE_OPTIONS: list[tuple[str, str]] = [
    ("FRONT END", "Передня частина"),
    ("REAR END", "Задня частина"),
    ("SIDE", "Бік"),
    ("ALL OVER", "По всьому кузову"),
    ("WATER/FLOOD", "Потоп (Flood)"),
    ("HAIL", "Град"),
    ("VANDALISM", "Вандалізм"),
    ("NORMAL WEAR", "Знос / нормальний"),
    ("MECHANICAL", "Механіка"),
    ("UNDERCARRIAGE", "Днище / ходова"),
    ("ROLLOVER", "Переворот"),
    ("BURN", "Пожежа"),
    ("MINOR DENT/SCRATCHES", "Дрібні вмʼятини"),
    ("FRAME DAMAGE", "Рама"),
]

DAMAGE_UA: dict[str, str] = {code: label for code, label in DAMAGE_OPTIONS}

# Аліаси IAAI / вільний текст → canonical
_DAMAGE_ALIASES: list[tuple[str, str]] = [
    ("water/flood", "WATER/FLOOD"),
    ("flood water", "WATER/FLOOD"),
    ("flood all over", "WATER/FLOOD"),
    ("flood", "WATER/FLOOD"),
    ("water", "WATER/FLOOD"),
    ("front end", "FRONT END"),
    ("rear end", "REAR END"),
    ("left side", "SIDE"),
    ("right side", "SIDE"),
    ("side", "SIDE"),
    ("all over", "ALL OVER"),
    ("ao", "ALL OVER"),
    ("hail", "HAIL"),
    ("vandalism", "VANDALISM"),
    ("normal wear & tear", "NORMAL WEAR"),
    ("normal wear", "NORMAL WEAR"),
    ("mechanical", "MECHANICAL"),
    ("undercarriage", "UNDERCARRIAGE"),
    ("rollover", "ROLLOVER"),
    ("burn - engine", "BURN"),
    ("burn - interior", "BURN"),
    ("burn", "BURN"),
    ("minor dent/scratches", "MINOR DENT/SCRATCHES"),
    ("minor dent", "MINOR DENT/SCRATCHES"),
    ("frame damage", "FRAME DAMAGE"),
    ("frame", "FRAME DAMAGE"),
    ("electrical", "MECHANICAL"),
    ("engine damage", "MECHANICAL"),
    ("transmission", "MECHANICAL"),
    ("stripped", "VANDALISM"),
]

_LOSS_UA = {
    "collision": "ДТП / зіткнення",
    "other": "Інше",
    "theft": "Крадіжка",
    "flood": "Потоп",
    "fire": "Пожежа",
    "vandalism": "Вандалізм",
    "repossession": "Вилучення",
    "donation": "Донація",
}


def normalize_damage_code(raw: str | None) -> str | None:
    text = (raw or "").strip()
    if not text:
        return None
    upper = text.upper()
    if upper in DAMAGE_UA:
        return upper
    low = text.lower().strip()
    for alias, code in _DAMAGE_ALIASES:
        if alias in low or low == alias:
            return code
    return upper


def damage_ua(raw: str | None) -> str:
    code = normalize_damage_code(raw)
    if not code:
        return ""
    if code in DAMAGE_UA:
        return DAMAGE_UA[code]
    # Невідомий код — Title Case з сирого тексту
    return (raw or "").strip().title()


def loss_type_ua(raw: str | None) -> str:
    text = (raw or "").strip()
    if not text:
        return ""
    return _LOSS_UA.get(text.lower(), text.title())


def boolish_ua(raw: Any, *, yes: str = "Так", no: str = "Ні") -> str:
    if raw is None or raw == "":
        return ""
    if isinstance(raw, bool):
        return yes if raw else no
    text = str(raw).strip().lower()
    if text in {"true", "yes", "y", "1", "present", "available", "есть", "є"}:
        return yes
    if text in {"false", "no", "n", "0", "missing", "absent", "нет", "немає"}:
        return no
    if text in {"starts", "start", "run", "runs"}:
        return "Заводиться"
    if "no start" in text or text == "does not start":
        return "Не заводиться"
    return str(raw).strip()


def keys_ua(raw: Any) -> str:
    if raw is None or raw == "":
        return ""
    text = str(raw).strip().lower()
    if text in {"true", "yes", "y", "1", "present", "available"}:
        return "Є"
    if text in {"false", "no", "n", "0", "missing", "absent"}:
        return "Немає"
    return boolish_ua(raw, yes="Є", no="Немає") or str(raw).strip()


def starts_ua(raw: Any) -> str:
    if raw is None or raw == "":
        return ""
    text = str(raw).strip().lower()
    if "no" in text and "start" in text:
        return "Не заводиться"
    if text in {"starts", "start", "yes", "true", "y", "1"}:
        return "Заводиться"
    if text in {"no", "false", "n", "0"}:
        return "Не заводиться"
    return str(raw).strip()


def drive_ua(raw: str | None) -> str:
    text = (raw or "").strip().upper()
    if not text:
        return ""
    if text in {"FWD", "FRONT WHEEL DRIVE", "FRONT-WHEEL DRIVE"}:
        return "Передній (FWD)"
    if text in {"RWD", "REAR WHEEL DRIVE", "REAR-WHEEL DRIVE"}:
        return "Задній (RWD)"
    if text in {"AWD", "4WD", "4X4", "ALL WHEEL DRIVE", "ALL-WHEEL DRIVE"}:
        return "Повний (AWD/4WD)"
    return (raw or "").strip()


def body_ua(raw: str | None) -> str:
    text = (raw or "").strip().upper()
    mapping = {
        "SEDAN": "Седан",
        "COUPE": "Купе",
        "CONVERTIBLE": "Кабріолет",
        "HATCHBACK": "Хетчбек",
        "SUV": "Позашляховик",
        "CROSSOVER": "Кросовер",
        "PICKUP": "Пікап",
        "VAN": "Фургон",
        "WAGON": "Універсал",
        "TRUCK": "Вантажівка",
        "MOTORCYCLE": "Мотоцикл",
    }
    return mapping.get(text, (raw or "").strip().title())


def color_ua(raw: str | None) -> str:
    text = (raw or "").strip().upper()
    mapping = {
        "BLACK": "Чорний",
        "WHITE": "Білий",
        "SILVER": "Сріблястий",
        "GRAY": "Сірий",
        "GREY": "Сірий",
        "RED": "Червоний",
        "BLUE": "Синій",
        "GREEN": "Зелений",
        "YELLOW": "Жовтий",
        "ORANGE": "Помаранчевий",
        "BROWN": "Коричневий",
        "GOLD": "Золотий",
        "BEIGE": "Бежевий",
        "PURPLE": "Фіолетовий",
        "TEAL": "Бірюзовий",
        "MAROON": "Бордовий",
        "TAN": "Бежевий",
    }
    return mapping.get(text, (raw or "").strip().title())


_ENGINE_HP_RE = re.compile(r"(\d+)\s*HP\b", re.I)


def engine_ua(raw: str | None) -> str:
    text = re.sub(r"\s+", " ", (raw or "").strip())
    if not text:
        return ""
    text = text.replace("I-4", "I4").replace("I-6", "I6").replace("V-6", "V6").replace("V-8", "V8")
    text = re.sub(r"\s*,\s*", " · ", text)
    hp = _ENGINE_HP_RE.search(text)
    if hp:
        text = _ENGINE_HP_RE.sub(f"{hp.group(1)} к.с.", text)
    text = re.sub(r"\bregular\b", "", text, flags=re.I)
    text = re.sub(r"\s*·\s*", " · ", text)
    text = re.sub(r"(?:\s*·\s*)+", " · ", text)
    text = re.sub(r"\s{2,}", " ", text).strip(" ·")
    return text


def build_copart_damage_expr(
    *,
    include: list[str] | None = None,
    exclude: list[str] | None = None,
) -> str | None:
    """Solr-вираз для Copart DAMAGE filter."""
    inc = [normalize_damage_code(x) for x in (include or [])]
    exc = [normalize_damage_code(x) for x in (exclude or [])]
    inc = [x for x in inc if x]
    exc = [x for x in exc if x]
    # Якщо include містить те саме, що exclude — прибрати з exclude
    exc = [x for x in exc if x not in set(inc)]
    parts: list[str] = []
    if inc:
        if len(inc) == 1:
            parts.append(f'damage_desc:"{inc[0]}"')
        else:
            ors = " OR ".join(f'damage_desc:"{c}"' for c in inc)
            parts.append(f"({ors})")
    for code in exc:
        parts.append(f'-damage_desc:"{code}"')
    if not parts:
        return None
    if len(parts) == 1:
        return parts[0]
    return "(" + " AND ".join(parts) + ")"


def _damage_blob(*parts: Any) -> str:
    return " ".join(str(p).strip() for p in parts if p).lower()


def lot_matches_damage(
    *,
    primary: str | None,
    secondary: str | None = None,
    loss_type: str | None = None,
    include: list[str] | None = None,
    exclude: list[str] | None = None,
) -> bool:
    """Пост-фільтр (IAAI / підстраховка)."""
    inc = [normalize_damage_code(x) for x in (include or []) if x]
    exc = [normalize_damage_code(x) for x in (exclude or []) if x]
    inc = [x for x in inc if x]
    exc = [x for x in exc if x and x not in set(inc)]

    primary_code = normalize_damage_code(primary)
    secondary_code = normalize_damage_code(secondary)
    blob = _damage_blob(primary, secondary, loss_type)
    codes = {c for c in (primary_code, secondary_code) if c}

    def _mentions(code: str) -> bool:
        if code in codes:
            return True
        # fuzzy via aliases present in blob
        for alias, canon in _DAMAGE_ALIASES:
            if canon == code and alias in blob:
                return True
        return code.lower().replace("/", " ") in blob

    if exc:
        for code in exc:
            if _mentions(code):
                return False
    if inc:
        return any(_mentions(code) for code in inc)
    return True
