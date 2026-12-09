"""
Persistent storage for the Gistologiya bot: users (language, PRO, ban), payment receipts,
bot settings and corrections sent by teachers.

With SUPABASE_URL + SUPABASE_SERVICE_KEY set, everything is written to Supabase (Postgres via
its REST API), so nothing is lost when Render redeploys or restarts the bot. The tables are in
supabase_schema.sql (all prefixed "histo_", so the Anatomiya bot's Supabase project can be reused).

Without those variables the module keeps the data in a local JSON file: for local testing only.

Reads come from an in-memory cache that is filled at start-up; writes go to the database at once
and report whether they were saved, so the admin can be warned when one was not.
"""
import asyncio
import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone

import aiohttp

logger = logging.getLogger("GistoBot.storage")

LOCAL_TZ = timezone(timedelta(hours=5))   # Asia/Tashkent, for times shown to the admin
PAGE_SIZE = 1000                          # PostgREST's default row limit per request
LAST_ACTIVE_EVERY = 600                   # write a user's last_active at most every 10 minutes
WRITE_ATTEMPTS = 3

T_USERS = "histo_users"
T_PAYMENTS = "histo_payments"
T_SETTINGS = "histo_settings"
T_CORRECTIONS = "histo_corrections"


class StorageError(RuntimeError):
    pass


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def show_time(value) -> str:
    """ISO timestamp -> 'YYYY-MM-DD HH:MM' in Tashkent time ('' when empty)."""
    if not value:
        return ""
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(LOCAL_TZ).strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return str(value)


class Storage:
    def __init__(self, base_dir: str):
        self.url = (os.getenv("SUPABASE_URL") or "").strip().rstrip("/")
        self.key = (os.getenv("SUPABASE_SERVICE_KEY") or "").strip()
        self.remote = bool(self.url and self.key)
        self.load_error = ""
        self._local_file = os.path.join(base_dir, "histo_local.json")
        self._users: dict[str, dict] = {}
        self._settings: dict[str, object] = {}
        self._payments: list[dict] = []        # local mode only
        self._corrections: list[dict] = []     # local mode only
        self._active_written: dict[str, float] = {}
        self._session: aiohttp.ClientSession | None = None

    # ------------------------------------------------------------------ HTTP

    def _headers(self, extra: dict | None = None) -> dict:
        h = {
            "apikey": self.key,
            "Authorization": f"Bearer {self.key}",
            "Content-Type": "application/json",
        }
        if extra:
            h.update(extra)
        return h

    async def _http(self, method: str, table: str, params: dict | None = None, body=None, prefer: str = ""):
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15))
        url = f"{self.url}/rest/v1/{table}"
        headers = self._headers({"Prefer": prefer} if prefer else None)
        async with self._session.request(method, url, params=params, json=body, headers=headers) as resp:
            text = await resp.text()
            if resp.status >= 400:
                raise StorageError(f"{method} {table}: HTTP {resp.status} {text[:200]}")
            return json.loads(text) if text.strip() else None

    async def _write(self, method: str, table: str, params: dict | None = None, body=None, prefer: str = "") -> bool:
        """One write with a few retries. Returns True once the database confirmed it."""
        if not self.remote:
            self._save_local()
            return True
        for attempt in range(1, WRITE_ATTEMPTS + 1):
            try:
                await self._http(method, table, params, body, prefer)
                return True
            except Exception as exc:  # network error or HTTP error
                logger.warning(f"Supabase write failed ({attempt}/{WRITE_ATTEMPTS}): {exc}")
                if attempt < WRITE_ATTEMPTS:
                    await asyncio.sleep(attempt * 1.5)
        return False

    async def _select_all(self, table: str, order: str) -> list:
        rows, start = [], 0
        while True:
            page = await self._http("GET", table, {"select": "*", "order": order, "limit": PAGE_SIZE, "offset": start})
            rows.extend(page or [])
            if not page or len(page) < PAGE_SIZE:
                return rows
            start += PAGE_SIZE

    # ------------------------------------------------------------------ start-up

    async def load(self):
        if not self.remote:
            logger.warning(
                "Supabase is NOT configured (SUPABASE_URL / SUPABASE_SERVICE_KEY): data is kept in "
                "histo_local.json and will be lost on every Render deploy."
            )
            try:
                with open(self._local_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, ValueError):
                data = {}
            self._users = data.get("users", {})
            self._settings = data.get("settings", {})
            self._payments = data.get("payments", [])
            self._corrections = data.get("corrections", [])
            return
        last = None
        for attempt in range(1, 4):
            try:
                users = await self._select_all(T_USERS, "telegram_id")
                settings = await self._select_all(T_SETTINGS, "key")
                self._users = {str(r["telegram_id"]): self._user_from_row(r) for r in users}
                self._settings = {r["key"]: r.get("value") for r in settings}
                logger.info(f"Loaded {len(self._users)} users from Supabase")
                return
            except Exception as exc:
                last = exc
                logger.warning(f"Supabase load attempt {attempt}/3 failed: {exc}")
                await asyncio.sleep(2 * attempt)
        # Keep the bot answering: fall back to the local file and tell the admin (see load_error).
        self.load_error = str(last)[:300]
        self.remote = False
        logger.error(
            f"Could not load data from Supabase ({last}). Check SUPABASE_URL / SUPABASE_SERVICE_KEY "
            "and that supabase_schema.sql has been run. Running on the local file for now."
        )

    async def close(self):
        if self._session is not None and not self._session.closed:
            await self._session.close()

    @staticmethod
    def _user_from_row(r: dict) -> dict:
        return {
            "username": r.get("username") or "",
            "full_name": r.get("full_name") or "",
            "lang": r.get("lang") or "uz",
            "is_pro": bool(r.get("is_pro")),
            "is_banned": bool(r.get("is_banned")),
            "created_at": r.get("created_at") or "",
            "last_active": r.get("last_active") or "",
        }

    def _save_local(self):
        try:
            with open(self._local_file, "w", encoding="utf-8") as f:
                json.dump({"users": self._users, "settings": self._settings,
                           "payments": self._payments, "corrections": self._corrections},
                          f, ensure_ascii=False, indent=1)
        except OSError as exc:
            logger.warning(f"Could not write {self._local_file}: {exc}")

    # ------------------------------------------------------------------ users

    def get_user(self, user_id) -> dict | None:
        return self._users.get(str(user_id))

    def all_users(self) -> dict:
        return dict(self._users)

    def lang(self, user_id) -> str:
        u = self._users.get(str(user_id))
        return "ru" if (u or {}).get("lang") == "ru" else "uz"   # only Uzbek (Latin) and Russian are offered

    async def touch_user(self, user_id, username: str = "", full_name: str = "") -> bool:
        """Register a new user or note activity. Returns True when the user is new."""
        uid = str(user_id)
        now = _now_iso()
        rec = self._users.get(uid)
        if rec is None:
            self._users[uid] = {"username": username or "", "full_name": full_name or "", "lang": "uz",
                                "is_pro": False, "is_banned": False, "created_at": now, "last_active": now}
            self._active_written[uid] = time.monotonic()
            body = {"telegram_id": int(user_id), "username": username or "", "full_name": full_name or "",
                    "created_at": now, "last_active": now}
            # ignore-duplicates: a row that already exists (stale cache) keeps its PRO / ban flags
            await self._write("POST", T_USERS, {"on_conflict": "telegram_id"}, body,
                              "resolution=ignore-duplicates,return=minimal")
            return True
        changes = {}
        if username and username != rec.get("username"):
            changes["username"] = username
        if full_name and full_name != rec.get("full_name"):
            changes["full_name"] = full_name
        mono = time.monotonic()
        if changes or mono - self._active_written.get(uid, 0) >= LAST_ACTIVE_EVERY:
            self._active_written[uid] = mono
            changes["last_active"] = now
            self._users[uid] = {**rec, **changes}
            await self._write("PATCH", T_USERS, {"telegram_id": f"eq.{int(user_id)}"},
                              {**changes, "updated_at": now}, "return=minimal")
        return False

    async def _set_user_fields(self, user_id, fields: dict) -> bool:
        uid = str(user_id)
        rec = self._users.get(uid) or {"username": "", "full_name": "", "lang": "uz", "is_pro": False,
                                       "is_banned": False, "created_at": _now_iso(), "last_active": ""}
        self._users[uid] = {**rec, **fields}
        body = {"telegram_id": int(user_id), **fields, "updated_at": _now_iso()}
        return await self._write("POST", T_USERS, {"on_conflict": "telegram_id"}, body,
                                 "resolution=merge-duplicates,return=minimal")

    async def set_lang(self, user_id, lang: str) -> bool:
        return await self._set_user_fields(user_id, {"lang": lang})

    async def set_pro(self, user_id, status: bool) -> bool:
        fields = {"is_pro": bool(status)}
        if status:
            fields["pro_granted_at"] = _now_iso()
        ok = await self._set_user_fields(user_id, fields)
        self._users[str(user_id)].pop("pro_granted_at", None)
        return ok

    async def set_banned(self, user_id, banned: bool) -> bool:
        fields = {"is_banned": bool(banned)}
        if banned:
            fields["is_pro"] = False
        return await self._set_user_fields(user_id, fields)

    # ------------------------------------------------------------------ settings

    def get_setting(self, key: str, default=None):
        return self._settings.get(key, default)

    async def set_setting(self, key: str, value) -> bool:
        self._settings[key] = value
        return await self._write("POST", T_SETTINGS, {"on_conflict": "key"},
                                 {"key": key, "value": value, "updated_at": _now_iso()},
                                 "resolution=merge-duplicates,return=minimal")

    # ------------------------------------------------------------------ payments

    async def add_payment(self, user_id, username: str, full_name: str, file_id: str) -> bool:
        row = {"telegram_id": int(user_id), "username": username or "", "full_name": full_name or "",
               "receipt_file_id": file_id, "status": "pending", "created_at": _now_iso()}
        if not self.remote:
            self._payments.append(row)
        return await self._write("POST", T_PAYMENTS, None, row, "return=minimal")

    async def decide_payment(self, user_id, approved: bool) -> bool:
        status = "approved" if approved else "rejected"
        if not self.remote:
            for p in self._payments:
                if p["telegram_id"] == int(user_id) and p["status"] == "pending":
                    p["status"] = status
        return await self._write("PATCH", T_PAYMENTS,
                                 {"telegram_id": f"eq.{int(user_id)}", "status": "eq.pending"},
                                 {"status": status, "decided_at": _now_iso()}, "return=minimal")

    # ------------------------------------------------------------------ corrections

    async def add_correction(self, user_id, user_name, item_type, item_id, item_title, text) -> bool:
        row = {"user_id": int(user_id or 0), "user_name": user_name or "", "item_type": item_type or "",
               "item_id": int(item_id or 0), "item_title": item_title or "", "correction_text": text or "",
               "status": "pending", "created_at": _now_iso()}
        if not self.remote:
            self._corrections.append(row)
        return await self._write("POST", T_CORRECTIONS, None, row, "return=minimal")

    async def recent_corrections(self, limit: int = 10) -> list:
        if not self.remote:
            return list(reversed(self._corrections))[:limit]
        try:
            return await self._http("GET", T_CORRECTIONS, {"select": "*", "order": "id.desc", "limit": limit}) or []
        except Exception as exc:
            logger.warning(f"Could not read corrections: {exc}")
            return []

    # ------------------------------------------------------------------ backup

    async def export_all(self) -> dict:
        """Everything, read fresh from the database (the cache when running locally)."""
        if not self.remote:
            return {"users": [{"telegram_id": int(k), **v} for k, v in self._users.items()],
                    "payments": self._payments, "settings": self._settings, "corrections": self._corrections}
        return {
            "users": await self._select_all(T_USERS, "telegram_id"),
            "payments": await self._select_all(T_PAYMENTS, "id"),
            "settings": {r["key"]: r.get("value") for r in await self._select_all(T_SETTINGS, "key")},
            "corrections": await self._select_all(T_CORRECTIONS, "id"),
        }
