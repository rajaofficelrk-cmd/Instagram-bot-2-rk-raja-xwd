import sqlite3
import json
import threading
import os
from datetime import datetime, timedelta

DB_PATH = os.getenv("DB_PATH", "rk_raja_xwd.db")
LOCK = threading.Lock()


def conn():
    c = sqlite3.connect(DB_PATH, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


def init_db():
    with LOCK, conn() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            ig_uid TEXT PRIMARY KEY,
            username TEXT DEFAULT '',
            full_name TEXT DEFAULT '',
            ai_used_today INTEGER DEFAULT 0,
            last_ai_reset TEXT DEFAULT '',
            is_vip INTEGER DEFAULT 0,
            vip_expiry TEXT DEFAULT '',
            is_banned INTEGER DEFAULT 0,
            joined_at TEXT DEFAULT '',
            last_seen TEXT DEFAULT '',
            conversation TEXT DEFAULT '[]',
            personality TEXT DEFAULT 'friendly',
            language TEXT DEFAULT 'hinglish'
        );
        CREATE TABLE IF NOT EXISTS admin_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            admin_uid TEXT,
            action TEXT,
            target TEXT,
            created_at TEXT
        );
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        );
        CREATE TABLE IF NOT EXISTS vip_codes (
            code TEXT PRIMARY KEY,
            days INTEGER DEFAULT 30,
            used INTEGER DEFAULT 0,
            used_by TEXT DEFAULT '',
            used_at TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS broadcast_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            admin_uid TEXT,
            sent INTEGER DEFAULT 0,
            failed INTEGER DEFAULT 0,
            message TEXT,
            created_at TEXT
        );
        CREATE TABLE IF NOT EXISTS keyword_stats (
            keyword TEXT PRIMARY KEY,
            hits INTEGER DEFAULT 0
        );
        """)
        c.commit()


# ---------- USERS ----------
def ensure_user(ig_uid, username, full_name):
    now = datetime.utcnow().isoformat()
    with LOCK, conn() as c:
        row = c.execute("SELECT ig_uid FROM users WHERE ig_uid=?", (ig_uid,)).fetchone()
        if not row:
            c.execute(
                "INSERT INTO users (ig_uid, username, full_name, joined_at, last_seen) VALUES (?,?,?,?,?)",
                (ig_uid, username or "", full_name or "", now, now),
            )
        else:
            c.execute(
                "UPDATE users SET username=?, full_name=?, last_seen=? WHERE ig_uid=?",
                (username or "", full_name or "", now, ig_uid),
            )
        c.commit()


def get_user(ig_uid):
    with conn() as c:
        return c.execute("SELECT * FROM users WHERE ig_uid=?", (ig_uid,)).fetchone()


def update_user(ig_uid, **fields):
    if not fields:
        return
    cols = ", ".join(f"{k}=?" for k in fields)
    vals = list(fields.values()) + [ig_uid]
    with LOCK, conn() as c:
        c.execute(f"UPDATE users SET {cols} WHERE ig_uid=?", vals)
        c.commit()


def is_banned(ig_uid):
    u = get_user(ig_uid)
    return bool(u and u["is_banned"])


def is_vip(ig_uid):
    u = get_user(ig_uid)
    if not u or not u["is_vip"]:
        return False
    if not u["vip_expiry"]:
        return True
    try:
        return datetime.fromisoformat(u["vip_expiry"]) > datetime.utcnow()
    except Exception:
        return False


def set_vip(ig_uid, days):
    expiry = (datetime.utcnow() + timedelta(days=days)).isoformat()
    update_user(ig_uid, is_vip=1, vip_expiry=expiry)


def remove_vip(ig_uid):
    update_user(ig_uid, is_vip=0, vip_expiry="")


def ban_user(ig_uid, flag):
    update_user(ig_uid, is_banned=1 if flag else 0)


# ---------- AI USAGE ----------
def ai_reset_if_needed(ig_uid):
    u = get_user(ig_uid)
    today = datetime.utcnow().date().isoformat()
    if not u:
        return
    if not u["last_ai_reset"] or u["last_ai_reset"] != today:
        update_user(ig_uid, ai_used_today=0, last_ai_reset=today)


def ai_remaining(ig_uid):
    ai_reset_if_needed(ig_uid)
    u = get_user(ig_uid)
    if not u:
        return 0
    limit = int(os.getenv("VIP_DAILY_AI", "200")) if is_vip(ig_uid) else int(os.getenv("FREE_DAILY_AI", "20"))
    return max(0, limit - (u["ai_used_today"] or 0))


def ai_bump(ig_uid):
    ai_reset_if_needed(ig_uid)
    u = get_user(ig_uid)
    if not u:
        return
    update_user(ig_uid, ai_used_today=(u["ai_used_today"] or 0) + 1)


# ---------- CONVERSATION ----------
def get_conversation(ig_uid):
    u = get_user(ig_uid)
    if not u:
        return []
    try:
        return json.loads(u["conversation"] or "[]")
    except Exception:
        return []


def set_conversation(ig_uid, conv):
    update_user(ig_uid, conversation=json.dumps(conv[-20:]))


def clear_conversation(ig_uid):
    update_user(ig_uid, conversation="[]")


# ---------- STATS ----------
def count_users():
    with conn() as c:
        return c.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]


def count_vip():
    with conn() as c:
        return c.execute("SELECT COUNT(*) AS n FROM users WHERE is_vip=1").fetchone()["n"]


def count_banned():
    with conn() as c:
        return c.execute("SELECT COUNT(*) AS n FROM users WHERE is_banned=1").fetchone()["n"]


def count_active_today():
    today = datetime.utcnow().date().isoformat()
    with conn() as c:
        return c.execute(
            "SELECT COUNT(*) AS n FROM users WHERE substr(last_seen,1,10)=?", (today,)
        ).fetchone()["n"]


def count_new_today():
    today = datetime.utcnow().date().isoformat()
    with conn() as c:
        return c.execute(
            "SELECT COUNT(*) AS n FROM users WHERE substr(joined_at,1,10)=?", (today,)
        ).fetchone()["n"]


def get_all_users(limit=100):
    with conn() as c:
        return c.execute(
            "SELECT * FROM users ORDER BY last_seen DESC LIMIT ?", (limit,)
        ).fetchall()


# ---------- ADMIN LOGS ----------
def add_log(admin_uid, action, target=""):
    with LOCK, conn() as c:
        c.execute(
            "INSERT INTO admin_logs (admin_uid, action, target, created_at) VALUES (?,?,?,?)",
            (admin_uid, action, target, datetime.utcnow().isoformat()),
        )
        c.commit()


def get_logs(limit=50):
    with conn() as c:
        return c.execute(
            "SELECT * FROM admin_logs ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()


# ---------- SETTINGS ----------
def get_setting(key, default=""):
    with conn() as c:
        row = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default


def set_setting(key, value):
    with LOCK, conn() as c:
        c.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (key, value)
        )
        c.commit()


def is_maintenance():
    return get_setting("maintenance", "0") == "1"


# ---------- VIP CODES ----------
def create_vip_code(code, days):
    with LOCK, conn() as c:
        c.execute(
            "INSERT OR REPLACE INTO vip_codes (code, days, used) VALUES (?,?,0)",
            (code.upper().strip(), days),
        )
        c.commit()


def redeem_vip_code(ig_uid, code):
    code = code.upper().strip()
    with LOCK, conn() as c:
        row = c.execute("SELECT * FROM vip_codes WHERE code=?", (code,)).fetchone()
        if not row or row["used"]:
            return None
        c.execute(
            "UPDATE vip_codes SET used=1, used_by=?, used_at=? WHERE code=?",
            (ig_uid, datetime.utcnow().isoformat(), code),
        )
        c.commit()
    set_vip(ig_uid, row["days"])
    return row["days"]


def list_vip_codes():
    with conn() as c:
        return c.execute("SELECT * FROM vip_codes ORDER BY used, code").fetchall()


def delete_vip_code(code):
    with LOCK, conn() as c:
        c.execute("DELETE FROM vip_codes WHERE code=?", (code.upper().strip(),))
        c.commit()


# ---------- KEYWORD STATS ----------
def bump_keyword(keyword):
    with LOCK, conn() as c:
        c.execute(
            "INSERT INTO keyword_stats (keyword, hits) VALUES (?, 1) "
            "ON CONFLICT(keyword) DO UPDATE SET hits = hits + 1",
            (keyword,),
        )
        c.commit()


def get_keyword_stats():
    with conn() as c:
        return c.execute(
            "SELECT * FROM keyword_stats ORDER BY hits DESC LIMIT 20"
        ).fetchall()


# ---------- BROADCAST LOG ----------
def add_broadcast_log(admin_uid, sent, failed, message):
    with LOCK, conn() as c:
        c.execute(
            "INSERT INTO broadcast_log (admin_uid, sent, failed, message, created_at) VALUES (?,?,?,?,?)",
            (admin_uid, sent, failed, message[:200], datetime.utcnow().isoformat()),
        )
        c.commit()


def get_broadcast_logs(limit=20):
    with conn() as c:
        return c.execute(
            "SELECT * FROM broadcast_log ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
