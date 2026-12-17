import os
import re
import json
import time
import random
import threading
import gc
import asyncio
from pathlib import Path
import requests
from instagrapi import Client
from instagrapi.exceptions import (
    LoginRequired, PleaseWaitFewMinutes, ChallengeRequired,
    RateLimitError, ClientError, ClientForbiddenError
)

import database as db
from shayari_data import get_shayari, all_categories

BASE_DIR = Path(__file__).parent
IMAGES_DIR = BASE_DIR / "images"
SONGS_DIR = BASE_DIR / "songs"
SETTINGS_DIR = BASE_DIR / "ig_settings"
IMAGES_DIR.mkdir(exist_ok=True)
SONGS_DIR.mkdir(exist_ok=True)
SETTINGS_DIR.mkdir(exist_ok=True)

JOKES = [
    "Teacher: Beta, tumhari shaadi kab hogi?\nStudent: Sir, pehle padhai 😂",
    "Wife: Tum mujhe kitna pyaar karte ho?\nHusband: Utna hi jitna phone ka battery percentage 😅",
    "Mummy: Padh le beta!\nBeta: Mummy aap padh lo, mera syllabus same hai 😂",
    "Doctor: Aapko kya taklif hai?\nPatient: Doctor sahab, WhatsApp status pe 'active' nahi dikh raha 😂",
    "Aadmi: Boss, salary badha do!\nBoss: Tumhari performance badhao!\nAadmi: Kaam toh aap karte nahi ho... 😂",
]

QUOTES = [
    "Success is not final, failure is not fatal — courage to continue matters. 💪",
    "Khud pe vishwas rakho, duniya khud rasta degi. ✨",
    "Haar kar baithna mat, baar-baar uthna hi zindagi hai. 🔥",
    "Dream big, work hard, stay humble. 💫",
    "Every day is a new beginning. Take a deep breath and start again. 🌟",
]

FACTS = [
    "Octopuses have three hearts. 🐙",
    "Honey never spoils — it can last thousands of years. 🍯",
    "Your brain uses 20% of your body's total energy. 🧠",
    "Bananas are berries, but strawberries are not. 🍌",
    "A day on Venus is longer than a year on Venus. 🪐",
]


class BotState:
    def __init__(self):
        self.is_running = False
        self.stop_flag = False
        self.logs = []
        self.total_sent = 0
        self.total_failed = 0
        self.bot_username = ""
        self.bot_uid = ""
        self.lock = threading.Lock()
        self.last_send_time = 0
        self.started_at = 0


STATE = BotState()


def log(msg):
    ts = time.strftime("%H:%M:%S")
    line = f"[{ts}] > {msg}"
    with STATE.lock:
        STATE.logs.append(line)
        if len(STATE.logs) > 500:
            STATE.logs = STATE.logs[-500:]
    print(line)


def parse_cookies(raw):
    sid = re.findall(r'sessionid[="\':\s]+([a-zA-Z0-9%:_\-]+)', raw)
    duid = re.findall(r'ds_user_id[="\':\s]+([0-9]+)', raw)
    csrf = re.findall(r'csrftoken[="\':\s]+([a-zA-Z0-9_\-]+)', raw)
    if not sid:
        return ""
    s = f"sessionid={sid[0]}"
    if duid:
        s += f"; ds_user_id={duid[0]}"
    if csrf:
        s += f"; csrftoken={csrf[0]}"
    return s


def make_client(cookie_str):
    cl = Client()
    cl.request_timeout = 30
    cl.delay_range = [2, 5]
    settings_path = SETTINGS_DIR / "ig_settings.json"

    if settings_path.exists():
        try:
            cl.load_settings(str(settings_path))
            log("📂 Saved device loaded")
        except Exception:
            cl.generate_device()
            log("🆕 New device generated")
    else:
        cl.generate_device()
        log("🆕 New device generated (first run)")

    return cl, settings_path


def login_client(cl, cookie_str):
    m = re.search(r'sessionid=([^;]+)', cookie_str)
    if not m:
        raise RuntimeError("sessionid missing in cookies")
    sid = m.group(1)
    ok = cl.login_by_sessionid(sid)
    if not ok:
        raise RuntimeError("login_by_sessionid failed")
    return True


def cache_profile_pic(cl):
    try:
        me = cl.user_info(cl.user_id)
        url = str(me.profile_pic_url)
        path = IMAGES_DIR / "_my_profile.jpg"
        r = requests.get(url, timeout=20)
        if r.status_code == 200 and len(r.content) > 500:
            path.write_bytes(r.content)
            log("📸 Profile pic cached")
            return path
    except Exception as e:
        log(f"⚠️ Profile pic fail: {str(e)[:80]}")
    return None


def get_profile_pic(cl):
    path = IMAGES_DIR / "_my_profile.jpg"
    if path.exists():
        return path
    return cache_profile_pic(cl)


def random_file(directory, exts):
    files = [
        p for p in directory.iterdir()
        if p.suffix.lower() in exts and not p.name.startswith("_")
    ]
    if not files:
        return None
    return random.choice(files)


# ---------- KEYWORD DETECTORS ----------
def is_pic_request(text):
    return bool(re.search(
        r'\b(pic|photo|image|img|picture|dp|profile pic|apni pic|tumhari pic|selfie)\b',
        text.lower()
    ))


def is_shayari_request(text):
    return bool(re.search(
        r'\b(shayari|sayari|poetry|quote|sher|lines|kavita|status)\b',
        text.lower()
    ))


def is_song_request(text):
    return bool(re.search(
        r'\b(song|gana|gaana|music|audio|voice|sunao|gaana sunao)\b',
        text.lower()
    ))


def is_joke_request(text):
    return bool(re.search(r'\b(joke|funny|hasao|comedy|majak)\b', text.lower()))


def is_quote_request(text):
    return bool(re.search(r'\b(quote|motivation|motivate|inspire)\b', text.lower()))


def is_fact_request(text):
    return bool(re.search(r'\b(fact|facts|rochak|interesting)\b', text.lower()))


def is_menu_request(text):
    return text.strip().lower() in ("menu", "help", "/menu", "/help", "commands", "list")


def is_vip_request(text):
    return text.strip().lower() in ("vip", "/vip", "membership", "vip info")


def is_redeem_request(text):
    t = text.strip().lower()
    return t.startswith("redeem ") or t.startswith("code ") or t.startswith("activate ")


def is_reset_request(text):
    return text.strip().lower() in ("reset", "clear", "/reset", "clear chat", "clear history")


def is_admin_uid(uid):
    admin = os.getenv("ADMIN_IG_UID", "0")
    return bool(admin and admin != "0" and str(uid) == str(admin))


# ---------- ADMIN DM COMMANDS ----------
def handle_admin_command(cl, thread_id, sender_uid, text):
    t = text.strip()
    if not t.startswith("!"):
        return False

    if not is_admin_uid(sender_uid):
        log(f"🚫 Non-admin tried admin cmd: {t[:40]}")
        return True  # silent ignore

    parts = t.split(maxsplit=2)
    cmd = parts[0].lower()
    args = parts[1:] if len(parts) > 1 else []

    try:
        if cmd == "!stats":
            reply = (
                f"📊 RK RAJA XWD STATS\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"👥 Total Users: {db.count_users()}\n"
                f"👑 VIP Users: {db.count_vip()}\n"
                f"🚫 Banned: {db.count_banned()}\n"
                f"🆕 New Today: {db.count_new_today()}\n"
                f"🟢 Active Today: {db.count_active_today()}\n"
                f"💬 Replies Sent: {STATE.total_sent}\n"
                f"❌ Failed: {STATE.total_failed}\n"
                f"🔧 Maintenance: {'ON' if db.is_maintenance() else 'OFF'}"
            )
            cl.direct_send(reply, thread_ids=[thread_id])
            return True

        if cmd == "!ban" and len(args) >= 1:
            db.ban_user(args[0], True)
            db.add_log(sender_uid, "ban", args[0])
            cl.direct_send(f"🚫 Banned {args[0]}", thread_ids=[thread_id])
            return True

        if cmd == "!unban" and len(args) >= 1:
            db.ban_user(args[0], False)
            db.add_log(sender_uid, "unban", args[0])
            cl.direct_send(f"✅ Unbanned {args[0]}", thread_ids=[thread_id])
            return True

        if cmd == "!addvip" and len(args) >= 2:
            db.set_vip(args[0], int(args[1]))
            db.add_log(sender_uid, "addvip", f"{args[0]}:{args[1]}d")
            cl.direct_send(
                f"👑 VIP {args[0]} for {args[1]} days",
                thread_ids=[thread_id],
            )
            return True

        if cmd == "!removevip" and len(args) >= 1:
            db.remove_vip(args[0])
            db.add_log(sender_uid, "removevip", args[0])
            cl.direct_send(f"✅ VIP removed {args[0]}", thread_ids=[thread_id])
            return True

        if cmd == "!maint" and len(args) >= 1:
            val = "1" if args[0].lower() in ("on", "1", "true") else "0"
            db.set_setting("maintenance", val)
            db.add_log(sender_uid, "maint", val)
            cl.direct_send(
                f"🔧 Maintenance: {'ON' if val == '1' else 'OFF'}",
                thread_ids=[thread_id],
            )
            return True

        if cmd == "!userinfo" and len(args) >= 1:
            usr = db.get_user(args[0])
            if not usr:
                cl.direct_send("❌ User not found", thread_ids=[thread_id])
                return True
            txt = (
                f"👤 USER INFO\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"🆔 UID: {usr['ig_uid']}\n"
                f"🔤 @{usr['username'] or '—'}\n"
                f"📛 {usr['full_name'] or '—'}\n"
                f"👑 VIP: {'Yes' if usr['is_vip'] else 'No'}\n"
                f"🚫 Banned: {'Yes' if usr['is_banned'] else 'No'}\n"
                f"💬 AI Used Today: {usr['ai_used_today']}\n"
                f"📅 Joined: {usr['joined_at'][:10]}"
            )
            cl.direct_send(txt, thread_ids=[thread_id])
            return True

        if cmd == "!logs":
            logs = db.get_logs(15)
            lines = ["📜 ADMIN LOGS (last 15)"]
            for l in logs:
                lines.append(f"• {l['action']} | {l['target']} | {l['created_at'][:19]}")
            cl.direct_send("\n".join(lines), thread_ids=[thread_id])
            return True

        if cmd == "!code" and len(args) >= 2:
            db.create_vip_code(args[0], int(args[1]))
            db.add_log(sender_uid, "createcode", f"{args[0]}:{args[1]}d")
            cl.direct_send(
                f"🎟️ Code {args[0].upper()} created for {args[1]} days",
                thread_ids=[thread_id],
            )
            return True

        if cmd == "!help":
            cl.direct_send(
                "👑 ADMIN COMMANDS\n"
                "━━━━━━━━━━━━━━━━━━\n"
                "!stats — bot stats\n"
                "!ban <uid>\n"
                "!unban <uid>\n"
                "!addvip <uid> <days>\n"
                "!removevip <uid>\n"
                "!userinfo <uid>\n"
                "!maint on/off\n"
                "!logs\n"
                "!code <CODE> <days>\n"
                "!help",
                thread_ids=[thread_id],
            )
            return True

    except Exception as e:
        cl.direct_send(f"❌ Admin cmd error: {str(e)[:100]}", thread_ids=[thread_id])

    return True


# ---------- KEYWORD HANDLERS ----------
def build_menu_text():
    return (
        "👑 RK RAJA XWD — MENU\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "💬 Normal message → AI reply\n"
        "📝 shayari → random shayari\n"
        "📸 pic → meri profile pic\n"
        "🎵 song → voice note\n"
        "😂 joke → funny joke\n"
        "💭 quote → motivation\n"
        "💡 fact → interesting fact\n"
        "👑 vip → VIP info\n"
        "🎟️ redeem CODE → VIP activate\n"
        "🧹 reset → chat clear\n"
        "━━━━━━━━━━━━━━━━━━"
    )


def build_vip_text(uid):
    status = "👑 VIP Active" if db.is_vip(uid) else "🆓 Free User"
    return (
        f"👑 VIP MEMBERSHIP\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"Status: {status}\n"
        f"AI left today: {db.ai_remaining(uid)}\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🎟️ Redeem: bhejo 'redeem CODE'"
    )


def handle_keyword(cl, thread_id, sender_uid, text):
    t = text.strip().lower()

    # Admin commands first
    if text.strip().startswith("!"):
        return handle_admin_command(cl, thread_id, sender_uid, text)

    if is_menu_request(text):
        cl.direct_send(build_menu_text(), thread_ids=[thread_id])
        db.bump_keyword("menu")
        return True

    if is_vip_request(text):
        cl.direct_send(build_vip_text(sender_uid), thread_ids=[thread_id])
        db.bump_keyword("vip")
        return True

    if is_redeem_request(text):
        parts = text.strip().split(maxsplit=1)
        if len(parts) < 2:
            cl.direct_send("Usage: redeem CODE", thread_ids=[thread_id])
            return True
        days = db.redeem_vip_code(sender_uid, parts[1].strip())
        if days:
            cl.direct_send(f"🎉 VIP activated for {days} days!", thread_ids=[thread_id])
        else:
            cl.direct_send("❌ Invalid or already-used code.", thread_ids=[thread_id])
        return True

    if is_reset_request(text):
        db.clear_conversation(sender_uid)
        cl.direct_send("🧹 Chat clear ho gayi. Naye se baat karo!", thread_ids=[thread_id])
        return True

    if is_pic_request(text):
        pic = get_profile_pic(cl)
        if pic:
            pre = random.choice(["Ye lo 📸", "Ye meri pic 😊", "Lo dekh lo 😄"])
            cl.direct_send(pre, thread_ids=[thread_id])
            time.sleep(random.uniform(1, 2))
            cl.direct_send_photo(str(pic), thread_ids=[thread_id])
            db.bump_keyword("pic")
            return True
        cl.direct_send("Abhi pic available nahi hai 😅", thread_ids=[thread_id])
        return True

    if is_shayari_request(text):
        cat = "love"
        for c in all_categories():
            if c in t:
                cat = c
                break
        sh = random.choice(get_shayari(cat))
        cl.direct_send(sh, thread_ids=[thread_id])
        db.bump_keyword("shayari")
        return True

    if is_song_request(text):
        song = random_file(SONGS_DIR, {".m4a", ".mp4", ".aac"})
        if song:
            try:
                cl.direct_send_voice(str(song), thread_ids=[thread_id])
                db.bump_keyword("song")
                return True
            except Exception as e:
                log(f"⚠️ Song send fail: {str(e)[:80]}")
        cl.direct_send("Abhi koi song nahi hai mere paas 🎵", thread_ids=[thread_id])
        return True

    if is_joke_request(text):
        cl.direct_send(random.choice(JOKES), thread_ids=[thread_id])
        db.bump_keyword("joke")
        return True

    if is_quote_request(text):
        cl.direct_send(random.choice(QUOTES), thread_ids=[thread_id])
        db.bump_keyword("quote")
        return True

    if is_fact_request(text):
        cl.direct_send(random.choice(FACTS), thread_ids=[thread_id])
        db.bump_keyword("fact")
        return True

    # ---- AI fallback ----
    if db.ai_remaining(sender_uid) <= 0:
        cl.direct_send(
            "⚠️ Aaj ka AI limit khatam ho gaya.\n"
            "Kal wapas try karo ya VIP lo (vip likho).",
            thread_ids=[thread_id],
        )
        return True

    user = db.get_user(sender_uid)
    if not user:
        return False

    personality = user["personality"] or "friendly"
    from ai_client import personality_prompt

    system = personality_prompt(personality)
    conv = db.get_conversation(sender_uid)
    conv.append({"role": "user", "content": text})

    try:
        reply = _sync_chat(system, conv)
    except Exception as e:
        log(f"❌ AI error: {str(e)[:100]}")
        cl.direct_send("🤖 AI abhi thoda busy hai, thodi der mein try karo.", thread_ids=[thread_id])
        return True

    conv.append({"role": "assistant", "content": reply})
    db.set_conversation(sender_uid, conv)
    db.ai_bump(sender_uid)
    db.bump_keyword("ai_chat")

    cl.direct_send(reply, thread_ids=[thread_id])
    return True


def _sync_chat(system, conv):
    """Bridge async AI chat into sync context."""
    from ai_client import chat as async_chat

    try:
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(async_chat(system, conv))
        finally:
            loop.close()
    except Exception:
        # Fallback if loop already running
        try:
            loop = asyncio.get_event_loop()
            return loop.run_until_complete(async_chat(system, conv))
        except Exception as e:
            raise RuntimeError(f"AI call failed: {e}")


# ---------- MAIN POLLING LOOP ----------
def run_bot(cookie_str):
    cl = None
    try:
        cl, settings_path = make_client(cookie_str)
        log("🔐 Logging in to Instagram...")
        login_client(cl, cookie_str)
        try:
            cl.dump_settings(str(settings_path))
        except Exception:
            pass

        # Warm-up
        try:
            cl.account_info()
            log("✅ Session warmed up")
        except Exception as e:
            log(f"⚠️ Warm-up failed: {str(e)[:80]}")

        me = cl.user_info(cl.user_id)
        STATE.bot_username = me.username
        STATE.bot_uid = str(cl.user_id)
        STATE.started_at = time.time()
        log(f"👑 Logged in as @{me.username} (UID {cl.user_id})")

        cache_profile_pic(cl)

        processed_path = BASE_DIR / "processed.json"
        processed = set()
        if processed_path.exists():
            try:
                processed = set(json.loads(processed_path.read_text()))
            except Exception:
                pass

        log("👀 Auto-reply monitoring started...")

        while not STATE.stop_flag:
            try:
                if db.is_maintenance():
                    log("🔧 Maintenance ON — skipping poll")
                    time.sleep(30)
                    continue

                threads = cl.direct_threads(amount=15, selected_filter="unread")

                for thread in threads:
                    if STATE.stop_flag:
                        break
                    if not thread.messages:
                        continue
                    last_msg = thread.messages[0]

                    # Skip our own messages
                    if str(last_msg.user_id) == str(cl.user_id):
                        continue
                    if str(last_msg.id) in processed:
                        continue

                    processed.add(str(last_msg.id))
                    sender_uid = str(last_msg.user_id)
                    text = last_msg.text or ""

                    if not text:
                        continue

                    log(f"📩 [{thread.id}] {sender_uid}: {text[:50]}")

                    # Register user
                    try:
                        sender_info = cl.user_info(int(sender_uid))
                        db.ensure_user(sender_uid, sender_info.username, sender_info.full_name)
                    except Exception:
                        db.ensure_user(sender_uid, "", "")

                    if db.is_banned(sender_uid):
                        log(f"🚫 User {sender_uid} banned — skip")
                        continue

                    # React with emoji
                    try:
                        if random.random() < 0.7:
                            cl.direct_send_reaction(
                                thread.id, last_msg.id,
                                emoji=random.choice(["❤️", "😂", "🔥", "😍", "👏"])
                            )
                            time.sleep(random.uniform(1, 2))
                    except Exception:
                        pass

                    # Global rate limit: min 4s between outbound
                    delta = time.time() - STATE.last_send_time
                    if delta < 4:
                        time.sleep(4 - delta)

                    # Human typing delay
                    time.sleep(random.uniform(2, 5))

                    # Handle
                    try:
                        handled = handle_keyword(cl, thread.id, sender_uid, text)
                        if handled:
                            STATE.last_send_time = time.time()
                            STATE.total_sent += 1
                            log(f"✅ Replied to {sender_uid}")
                    except ClientForbiddenError:
                        log("⛔ 403 blocked. Stopping bot.")
                        STATE.stop_flag = True
                        break
                    except PleaseWaitFewMinutes:
                        log("⚠️ Rate limited. 90s wait...")
                        time.sleep(90)
                    except Exception as e:
                        STATE.total_failed += 1
                        log(f"❌ Reply error: {str(e)[:100]}")

                # Save processed IDs
                try:
                    processed_path.write_text(json.dumps(list(processed)[-5000:]))
                except Exception:
                    pass

                # Poll interval
                time.sleep(20 + random.uniform(0, 10))

            except PleaseWaitFewMinutes:
                log("⚠️ Poll rate limit. 120s wait...")
                time.sleep(120)
            except ClientForbiddenError:
                log("⛔ 403 on poll. Stopping.")
                break
            except (LoginRequired, ChallengeRequired):
                log("❌ Session expired. Stopping bot.")
                break
            except Exception as e:
                log(f"⚠️ Loop error: {str(e)[:120]}")
                time.sleep(30)

    except Exception as e:
        log(f"❌ Bot crashed: {str(e)[:200]}")
    finally:
        STATE.is_running = False
        STATE.stop_flag = False
        if cl:
            del cl
        gc.collect()
        log("🧹 Bot cleaned up")


def start_bot(cookie_raw):
    if STATE.is_running:
        return False, "Already running"

    cookie_str = parse_cookies(cookie_raw)
    if not cookie_str:
        return False, "Invalid cookies — sessionid nahi mila"

    STATE.is_running = True
    STATE.stop_flag = False
    STATE.total_sent = 0
    STATE.total_failed = 0
    STATE.logs = []

    t = threading.Thread(target=run_bot, args=(cookie_str,), daemon=True)
    t.start()
    return True, "Started"


def stop_bot():
    STATE.stop_flag = True
    log("🛑 Stop request...")
