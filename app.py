import os
import re
from pathlib import Path
from functools import wraps
from flask import Flask, render_template, request, jsonify, redirect, url_for, session
from dotenv import load_dotenv

load_dotenv()

import database as db
import bot_engine

BASE_DIR = Path(__file__).parent
IMAGES_DIR = BASE_DIR / "images"
SONGS_DIR = BASE_DIR / "songs"
IMAGES_DIR.mkdir(exist_ok=True)
SONGS_DIR.mkdir(exist_ok=True)

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "rk-raja-xwd-secret-2026-neon")

# ⭐ ADMIN PASSWORD — DEFAULT rkraja7065
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "rkraja7065")


def login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not session.get("admin"):
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return wrapper


# ---------------- AUTH ----------------
@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        pw = request.form.get("password", "")
        if pw == ADMIN_PASSWORD:
            session["admin"] = True
            return redirect(url_for("dashboard"))
        return render_template("login.html", error="❌ Galat password"), 401
    return render_template("login.html", error=None)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ---------------- PAGE ----------------
@app.route("/")
@login_required
def dashboard():
    return render_template("dashboard.html")


# ---------------- HEALTH ----------------
@app.route("/health")
def health():
    return "OK", 200


# ---------------- STATUS ----------------
@app.route("/api/status")
@login_required
def api_status():
    return jsonify({
        "is_running": bot_engine.STATE.is_running,
        "total_sent": bot_engine.STATE.total_sent,
        "total_failed": bot_engine.STATE.total_failed,
        "bot_username": bot_engine.STATE.bot_username,
        "bot_uid": bot_engine.STATE.bot_uid,
        "logs": bot_engine.STATE.logs[-100:],
        "stats": {
            "users": db.count_users(),
            "vip": db.count_vip(),
            "banned": db.count_banned(),
            "new_today": db.count_new_today(),
            "active_today": db.count_active_today(),
            "maintenance": db.is_maintenance(),
        },
    })


# ---------------- BOT CONTROL ----------------
@app.route("/api/start", methods=["POST"])
@login_required
def api_start():
    data = request.json or {}
    cookies = data.get("cookies", "").strip()
    if not cookies:
        cookies = os.getenv("IG_COOKIES", "")
    if not cookies:
        return jsonify({"status": "error", "message": "Cookies missing"}), 400

    ok, msg = bot_engine.start_bot(cookies)
    if ok:
        return jsonify({"status": "success", "message": msg})
    return jsonify({"status": "error", "message": msg}), 400


@app.route("/api/stop", methods=["POST"])
@login_required
def api_stop():
    bot_engine.stop_bot()
    return jsonify({"status": "success"})


# ---------------- MEDIA UPLOAD ----------------
@app.route("/api/upload", methods=["POST"])
@login_required
def api_upload():
    media_type = request.form.get("type", "image")
    files = request.files.getlist("files")
    if not files:
        return jsonify({"status": "error", "message": "No files"}), 400

    saved = []
    target_dir = IMAGES_DIR if media_type == "image" else SONGS_DIR

    for f in files:
        if not f.filename:
            continue
        safe = re.sub(r'[^a-zA-Z0-9._-]', '_', f.filename)
        path = target_dir / safe
        f.save(str(path))
        saved.append(safe)

    bot_engine.log(f"📤 Uploaded {len(saved)} {media_type}(s)")
    return jsonify({"status": "success", "saved": saved})


# ---------------- USERS ----------------
@app.route("/api/users")
@login_required
def api_users():
    users = db.get_all_users(limit=100)
    return jsonify({
        "users": [
            {
                "ig_uid": u["ig_uid"],
                "username": u["username"],
                "full_name": u["full_name"],
                "is_vip": bool(u["is_vip"]),
                "is_banned": bool(u["is_banned"]),
                "ai_used_today": u["ai_used_today"],
                "personality": u["personality"] or "friendly",
                "joined_at": u["joined_at"][:19] if u["joined_at"] else "",
                "last_seen": u["last_seen"][:19] if u["last_seen"] else "",
            }
            for u in users
        ],
    })


# ---------------- BAN / UNBAN ----------------
@app.route("/api/admin/ban", methods=["POST"])
@login_required
def api_ban():
    data = request.json or {}
    uid = str(data.get("uid", "")).strip()
    if not uid:
        return jsonify({"status": "error", "message": "uid required"}), 400
    db.ensure_user(uid, "", "")
    db.ban_user(uid, True)
    db.add_log("web", "ban", uid)
    bot_engine.log(f"🚫 Web ban: {uid}")
    return jsonify({"status": "success"})


@app.route("/api/admin/unban", methods=["POST"])
@login_required
def api_unban():
    data = request.json or {}
    uid = str(data.get("uid", "")).strip()
    if not uid:
        return jsonify({"status": "error", "message": "uid required"}), 400
    db.ban_user(uid, False)
    db.add_log("web", "unban", uid)
    bot_engine.log(f"✅ Web unban: {uid}")
    return jsonify({"status": "success"})


# ---------------- VIP ----------------
@app.route("/api/admin/addvip", methods=["POST"])
@login_required
def api_addvip():
    data = request.json or {}
    uid = str(data.get("uid", "")).strip()
    days = int(data.get("days", 30))
    if not uid:
        return jsonify({"status": "error", "message": "uid required"}), 400
    db.ensure_user(uid, "", "")
    db.set_vip(uid, days)
    db.add_log("web", "addvip", f"{uid}:{days}d")
    bot_engine.log(f"👑 Web VIP: {uid} for {days}d")
    return jsonify({"status": "success"})


@app.route("/api/admin/removevip", methods=["POST"])
@login_required
def api_removevip():
    data = request.json or {}
    uid = str(data.get("uid", "")).strip()
    if not uid:
        return jsonify({"status": "error", "message": "uid required"}), 400
    db.remove_vip(uid)
    db.add_log("web", "removevip", uid)
    return jsonify({"status": "success"})


# ---------------- VIP CODES ----------------
@app.route("/api/admin/createcode", methods=["POST"])
@login_required
def api_createcode():
    data = request.json or {}
    code = str(data.get("code", "")).strip().upper()
    days = int(data.get("days", 30))
    if not code:
        return jsonify({"status": "error", "message": "code required"}), 400
    db.create_vip_code(code, days)
    db.add_log("web", "createcode", f"{code}:{days}d")
    bot_engine.log(f"🎟️ Code created: {code} ({days}d)")
    return jsonify({"status": "success", "code": code})


@app.route("/api/admin/codes")
@login_required
def api_codes():
    codes = db.list_vip_codes()
    return jsonify({
        "codes": [
            {
                "code": c["code"],
                "days": c["days"],
                "used": bool(c["used"]),
                "used_by": c["used_by"],
                "used_at": c["used_at"][:19] if c["used_at"] else "",
            }
            for c in codes
        ],
    })


@app.route("/api/admin/deletecode", methods=["POST"])
@login_required
def api_deletecode():
    data = request.json or {}
    code = str(data.get("code", "")).strip().upper()
    if not code:
        return jsonify({"status": "error", "message": "code required"}), 400
    db.delete_vip_code(code)
    return jsonify({"status": "success"})


# ---------------- MAINTENANCE ----------------
@app.route("/api/admin/maintenance", methods=["POST"])
@login_required
def api_maintenance():
    data = request.json or {}
    on = bool(data.get("on", False))
    db.set_setting("maintenance", "1" if on else "0")
    db.add_log("web", "maintenance", "on" if on else "off")
    bot_engine.log(f"🔧 Maintenance: {'ON' if on else 'OFF'}")
    return jsonify({"status": "success", "maintenance": on})


# ---------------- LOGS ----------------
@app.route("/api/admin/logs")
@login_required
def api_logs():
    logs = db.get_logs(50)
    return jsonify({
        "logs": [
            {
                "admin_uid": l["admin_uid"],
                "action": l["action"],
                "target": l["target"],
                "created_at": l["created_at"][:19] if l["created_at"] else "",
            }
            for l in logs
        ],
    })


@app.route("/api/admin/keywords")
@login_required
def api_keywords():
    stats = db.get_keyword_stats()
    return jsonify({
        "keywords": [
            {"keyword": k["keyword"], "hits": k["hits"]}
            for k in stats
        ],
    })


# ---------------- KEEP ALIVE ----------------
def keep_alive():
    import time
    import requests
    url = os.getenv("RENDER_EXTERNAL_URL")
    if not url:
        return
    url = url.replace("http://", "https://") + "/health"
    while True:
        try:
            requests.get(url, timeout=15)
        except Exception:
            pass
        time.sleep(300)


if __name__ == "__main__":
    db.init_db()

    import threading
    threading.Thread(target=keep_alive, daemon=True).start()

    # Auto-start bot if IG_COOKIES present
    if os.getenv("IG_COOKIES"):
        ok, msg = bot_engine.start_bot(os.getenv("IG_COOKIES"))
        print(f"🤖 Auto-start: {msg}")

    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 5000)))
