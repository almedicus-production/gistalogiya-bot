"""
Pure rules for the values the admin changes from the bot (payment card, contact, PRO price,
forced-subscription channel, free limits) and for deciding which items a free user may open.

No bot / database imports here, so these rules can be tested on their own (tests/test_admin_settings.py).
"""
import re

CARD_LENGTH = 16
_USERNAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{4,31}")
_USERNAME_PREFIXES = ("https://t.me/", "http://t.me/", "t.me/", "@")
PRICE_MIN = 1_000
PRICE_MAX = 10_000_000
_PRICE_SUFFIX = re.compile(r"\s*(so['‘’`ʻ]?m|sum)\s*$", re.IGNORECASE)

KINDS = ("q", "c", "p", "s")   # questions, cases, preparations, schemes
DEFAULT_FREE_LIMITS = {"q": 10, "c": 15, "p": 7, "s": 7}
KIND_ALIASES = {
    "q": "q", "savol": "q", "savollar": "q",
    "c": "c", "masala": "c", "masalalar": "c",
    "p": "p", "preparat": "p", "preparatlar": "p",
    "s": "s", "sxema": "s", "sxemalar": "s",
}


def normalize_card(text) -> str:
    """'9860 0801-2848 3288' -> '9860080128483288'; '' if it is not a 16-digit card number."""
    if not isinstance(text, str):
        return ""
    digits = re.sub(r"[\s\-]", "", text.strip())
    return digits if digits.isdigit() and len(digits) == CARD_LENGTH else ""


def format_card(digits: str) -> str:
    """'9860080128483288' -> '9860 0801 2848 3288'."""
    return " ".join(digits[i:i + 4] for i in range(0, len(digits), 4))


def normalize_username(text) -> str:
    """'@Almedicus' / 'https://t.me/Almedicus' -> 'Almedicus'; '' if it is not a Telegram username."""
    if not isinstance(text, str):
        return ""
    name = text.strip()
    lowered = name.lower()
    for prefix in _USERNAME_PREFIXES:
        if lowered.startswith(prefix):
            name = name[len(prefix):]
            break
    name = name.strip().rstrip("/")
    return name if _USERNAME.fullmatch(name) else ""


def normalize_price(text) -> str:
    """'19 990' / "19.990 so'm" / '19990' -> '19990'; '' if it is not a price within the allowed range."""
    if not isinstance(text, str):
        return ""
    value = _PRICE_SUFFIX.sub("", text.strip())
    value = re.sub(r"[\s., ]", "", value)
    if not value.isdigit():
        return ""
    amount = int(value)
    return str(amount) if PRICE_MIN <= amount <= PRICE_MAX else ""


def format_price(digits: str) -> str:
    """'19990' -> "19 990 so'm"."""
    return f"{int(digits):,}".replace(",", " ") + " so'm"


def normalize_channel(text) -> str:
    """'@almedicus', 'almedicus', 't.me/almedicus', 'https://t.me/almedicus' -> 'almedicus'."""
    t = str(text or "").strip()
    t = re.sub(r"^(https?://)?(www\.)?(t|telegram)\.me/", "", t, flags=re.I)
    t = t.lstrip("@").split("/")[0].split("?")[0]
    return t if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,31}", t) else ""


def free_limits(saved) -> dict:
    """The saved limits merged over the defaults; anything malformed falls back to the default."""
    out = dict(DEFAULT_FREE_LIMITS)
    if isinstance(saved, dict):
        for k in KINDS:
            v = saved.get(k)
            if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
                out[k] = v
    return out


def is_free_item(kind: str, item_id, limits: dict) -> bool:
    """In paid mode a free user may open items 1..limit of each section."""
    try:
        return 1 <= int(item_id) <= int(limits.get(kind, 0))
    except (TypeError, ValueError):
        return False


def parse_limit_args(args: list) -> tuple:
    """['savol', '30'] -> ('q', 30); (None, None) when the arguments are not a section and a number."""
    if len(args) != 2:
        return None, None
    kind = KIND_ALIASES.get(args[0].strip().lower())
    num = args[1].strip()
    if not kind or not num.isdigit() or int(num) > 10_000:
        return None, None
    return kind, int(num)


def parse_target(text: str) -> str:
    """First argument after a command: '/grant 123' -> '123', '/grant @name' -> '@name', '/grant' -> ''."""
    parts = (text or "").split(maxsplit=1)
    return parts[1].strip().split()[0] if len(parts) > 1 and parts[1].strip() else ""


def id_from_text(text: str):
    """A Telegram user id quoted in an admin notice ('ID: 123456789'), or None."""
    m = re.search(r"ID:?\s*(\d{5,15})", text or "")
    return int(m.group(1)) if m else None


def verify_init_data(init_data: str, bot_token: str, max_age: int = 7 * 24 * 3600, now: float = None):
    """Telegram Mini App initData -> the user dict when Telegram's signature is valid and fresh, else None.
    https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app"""
    import hashlib
    import hmac
    import json
    import time
    from urllib.parse import parse_qsl

    if not init_data or not bot_token or len(init_data) > 8192:
        return None
    try:
        pairs = dict(parse_qsl(init_data, keep_blank_values=True, strict_parsing=True))
    except ValueError:
        return None
    received = pairs.pop("hash", "")
    if not received:
        return None
    check = "\n".join(f"{k}={pairs[k]}" for k in sorted(pairs))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received):
        return None
    try:
        auth_date = int(pairs.get("auth_date", "0"))
        user = json.loads(pairs.get("user", "null"))
    except ValueError:
        return None
    if (now if now is not None else time.time()) - auth_date > max_age:
        return None
    return user if isinstance(user, dict) and isinstance(user.get("id"), int) else None
