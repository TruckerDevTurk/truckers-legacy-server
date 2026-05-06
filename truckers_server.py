"""
Truckers Legacy — Online Server
================================
Hosts company fleets, shared leaderboards, and player stats.

Setup:
    pip install flask
    python truckers_server.py

By default runs on http://localhost:5000
For online play, deploy to Railway / Render / any free Python host.
Set the SERVER_URL in truckers_online.py to match.
"""

from flask import Flask, request, jsonify
import sqlite3, os, random, string, time

app = Flask(__name__)
DB_PATH = "truckers_online.db"

# ─────────────────────────────────────────────
#  DATABASE SETUP
# ─────────────────────────────────────────────

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with get_db() as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS companies (
                code        TEXT PRIMARY KEY,
                name        TEXT NOT NULL,
                owner       TEXT NOT NULL,
                created_at  INTEGER NOT NULL,
                description TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS members (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                company_code    TEXT NOT NULL,
                player_name     TEXT NOT NULL,
                player_handle   TEXT NOT NULL,
                joined_at       INTEGER NOT NULL,
                FOREIGN KEY (company_code) REFERENCES companies(code),
                UNIQUE(company_code, player_handle)
            );

            CREATE TABLE IF NOT EXISTS stats (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                company_code    TEXT,
                player_handle   TEXT NOT NULL,
                player_name     TEXT NOT NULL,
                deliveries      INTEGER DEFAULT 0,
                miles           INTEGER DEFAULT 0,
                total_earned    INTEGER DEFAULT 0,
                days            INTEGER DEFAULT 0,
                achievements    INTEGER DEFAULT 0,
                csa_score       INTEGER DEFAULT 0,
                truck_prestige  INTEGER DEFAULT 0,
                last_updated    INTEGER NOT NULL,
                UNIQUE(company_code, player_handle)
            );

            CREATE TABLE IF NOT EXISTS global_leaderboard (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                player_handle   TEXT NOT NULL UNIQUE,
                player_name     TEXT NOT NULL,
                deliveries      INTEGER DEFAULT 0,
                miles           INTEGER DEFAULT 0,
                total_earned    INTEGER DEFAULT 0,
                days            INTEGER DEFAULT 0,
                achievements    INTEGER DEFAULT 0,
                last_updated    INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS cb_messages (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                handle      TEXT NOT NULL,
                message     TEXT NOT NULL,
                city        TEXT,
                posted_at   INTEGER NOT NULL
            );
        """)

def _generate_code(length=6):
    """Generate a unique company join code like 'TRK-A3F9'."""
    chars = string.ascii_uppercase + string.digits
    return "TRK-" + "".join(random.choices(chars, k=length))

# ─────────────────────────────────────────────
#  COMPANY ROUTES
# ─────────────────────────────────────────────

@app.route("/company/create", methods=["POST"])
def create_company():
    """
    Create a new company fleet.
    Body: { name, owner, player_handle, description? }
    Returns: { code, name, owner }
    """
    data = request.json or {}
    name   = (data.get("name", "") or "").strip()
    owner  = (data.get("owner", "") or "").strip()
    handle = (data.get("player_handle", "") or "").strip()
    desc   = (data.get("description", "") or "").strip()

    if not name or not owner or not handle:
        return jsonify({"error": "name, owner, and player_handle are required"}), 400

    with get_db() as db:
        # Generate a unique code
        for _ in range(10):
            code = _generate_code()
            exists = db.execute("SELECT 1 FROM companies WHERE code=?", (code,)).fetchone()
            if not exists:
                break
        else:
            return jsonify({"error": "Could not generate unique code. Try again."}), 500

        now = int(time.time())
        db.execute(
            "INSERT INTO companies (code, name, owner, created_at, description) VALUES (?,?,?,?,?)",
            (code, name, owner, now, desc)
        )
        # Auto-join the owner
        db.execute(
            "INSERT OR IGNORE INTO members (company_code, player_name, player_handle, joined_at) VALUES (?,?,?,?)",
            (code, owner, handle, now)
        )

    return jsonify({"code": code, "name": name, "owner": owner, "description": desc}), 201


@app.route("/company/join", methods=["POST"])
def join_company():
    """
    Join an existing company by code.
    Body: { code, player_name, player_handle }
    Returns: { company_name, owner, member_count }
    """
    data   = request.json or {}
    code   = (data.get("code", "") or "").strip().upper()
    name   = (data.get("player_name", "") or "").strip()
    handle = (data.get("player_handle", "") or "").strip()

    if not code or not name or not handle:
        return jsonify({"error": "code, player_name, and player_handle are required"}), 400

    with get_db() as db:
        company = db.execute("SELECT * FROM companies WHERE code=?", (code,)).fetchone()
        if not company:
            return jsonify({"error": "Company not found. Check your code."}), 404

        try:
            db.execute(
                "INSERT INTO members (company_code, player_name, player_handle, joined_at) VALUES (?,?,?,?)",
                (code, name, handle, int(time.time()))
            )
        except sqlite3.IntegrityError:
            # Already a member — that's fine, just return company info
            pass

        count = db.execute(
            "SELECT COUNT(*) as c FROM members WHERE company_code=?", (code,)
        ).fetchone()["c"]

    return jsonify({
        "company_name": company["name"],
        "owner":        company["owner"],
        "description":  company["description"],
        "member_count": count,
        "code":         code,
    }), 200


@app.route("/company/<code>/roster", methods=["GET"])
def get_roster(code):
    """
    Get all members and their stats for a company.
    Returns: { company, members: [...] }
    """
    code = code.upper()
    with get_db() as db:
        company = db.execute("SELECT * FROM companies WHERE code=?", (code,)).fetchone()
        if not company:
            return jsonify({"error": "Company not found"}), 404

        members = db.execute("""
            SELECT m.player_name, m.player_handle, m.joined_at,
                   s.deliveries, s.miles, s.total_earned, s.days,
                   s.achievements, s.csa_score, s.truck_prestige, s.last_updated
            FROM members m
            LEFT JOIN stats s ON s.company_code = m.company_code
                              AND s.player_handle = m.player_handle
            WHERE m.company_code = ?
            ORDER BY COALESCE(s.total_earned, 0) DESC
        """, (code,)).fetchall()

    return jsonify({
        "company": {
            "name":        company["name"],
            "owner":       company["owner"],
            "code":        company["code"],
            "description": company["description"],
        },
        "members": [dict(m) for m in members],
    }), 200


@app.route("/company/<code>/leaderboard", methods=["GET"])
def company_leaderboard(code):
    """
    Company leaderboard sorted by total_earned descending.
    """
    code = code.upper()
    with get_db() as db:
        company = db.execute("SELECT name FROM companies WHERE code=?", (code,)).fetchone()
        if not company:
            return jsonify({"error": "Company not found"}), 404

        rows = db.execute("""
            SELECT player_handle, player_name, deliveries, miles,
                   total_earned, days, achievements, csa_score, truck_prestige
            FROM stats
            WHERE company_code = ?
            ORDER BY total_earned DESC
            LIMIT 20
        """, (code,)).fetchall()

    return jsonify({
        "company_name": company["name"],
        "leaderboard":  [dict(r) for r in rows],
    }), 200


# ─────────────────────────────────────────────
#  STATS SUBMISSION
# ─────────────────────────────────────────────

@app.route("/stats/submit", methods=["POST"])
def submit_stats():
    """
    Push current player stats (call this after each delivery or on save).
    Body: { player_handle, player_name, company_code?, deliveries, miles,
            total_earned, days, achievements, csa_score, truck_prestige }
    """
    data = request.json or {}
    handle = (data.get("player_handle", "") or "").strip()
    name   = (data.get("player_name", "") or "").strip()
    if not handle or not name:
        return jsonify({"error": "player_handle and player_name required"}), 400

    now  = int(time.time())
    code = (data.get("company_code", "") or "").strip().upper() or None

    row = {
        "company_code":   code,
        "player_handle":  handle,
        "player_name":    name,
        "deliveries":     int(data.get("deliveries", 0)),
        "miles":          int(data.get("miles", 0)),
        "total_earned":   int(data.get("total_earned", 0)),
        "days":           int(data.get("days", 0)),
        "achievements":   int(data.get("achievements", 0)),
        "csa_score":      int(data.get("csa_score", 0)),
        "truck_prestige": int(data.get("truck_prestige", 0)),
        "last_updated":   now,
    }

    with get_db() as db:
        # Upsert into per-company stats
        db.execute("""
            INSERT INTO stats
                (company_code, player_handle, player_name, deliveries, miles,
                 total_earned, days, achievements, csa_score, truck_prestige, last_updated)
            VALUES
                (:company_code, :player_handle, :player_name, :deliveries, :miles,
                 :total_earned, :days, :achievements, :csa_score, :truck_prestige, :last_updated)
            ON CONFLICT(company_code, player_handle) DO UPDATE SET
                player_name    = excluded.player_name,
                deliveries     = excluded.deliveries,
                miles          = excluded.miles,
                total_earned   = excluded.total_earned,
                days           = excluded.days,
                achievements   = excluded.achievements,
                csa_score      = excluded.csa_score,
                truck_prestige = excluded.truck_prestige,
                last_updated   = excluded.last_updated
        """, row)

        # Also upsert into global leaderboard (no company_code)
        db.execute("""
            INSERT INTO global_leaderboard
                (player_handle, player_name, deliveries, miles, total_earned,
                 days, achievements, last_updated)
            VALUES (?,?,?,?,?,?,?,?)
            ON CONFLICT(player_handle) DO UPDATE SET
                player_name  = excluded.player_name,
                deliveries   = excluded.deliveries,
                miles        = excluded.miles,
                total_earned = excluded.total_earned,
                days         = excluded.days,
                achievements = excluded.achievements,
                last_updated = excluded.last_updated
        """, (handle, name, row["deliveries"], row["miles"], row["total_earned"],
              row["days"], row["achievements"], now))

    return jsonify({"status": "ok"}), 200


# ─────────────────────────────────────────────
#  GLOBAL LEADERBOARD
# ─────────────────────────────────────────────

@app.route("/leaderboard", methods=["GET"])
def global_leaderboard():
    """Top 25 drivers across all companies by total earned."""
    category = request.args.get("by", "total_earned")
    valid = {"total_earned", "miles", "deliveries", "days", "achievements"}
    if category not in valid:
        category = "total_earned"

    with get_db() as db:
        rows = db.execute(f"""
            SELECT player_handle, player_name, deliveries, miles,
                   total_earned, days, achievements, last_updated
            FROM global_leaderboard
            ORDER BY {category} DESC
            LIMIT 25
        """).fetchall()

    return jsonify({
        "sorted_by":   category,
        "leaderboard": [dict(r) for r in rows],
    }), 200


# ─────────────────────────────────────────────
#  CB MESSAGE BOARD (cross-player chatter)
# ─────────────────────────────────────────────

@app.route("/cb/post", methods=["POST"])
def post_cb():
    """
    Post a CB message visible to all players.
    Body: { handle, message, city? }
    """
    data    = request.json or {}
    handle  = (data.get("handle","") or "").strip()
    message = (data.get("message","") or "").strip()
    city    = (data.get("city","") or "").strip() or None

    if not handle or not message:
        return jsonify({"error": "handle and message required"}), 400
    if len(message) > 200:
        return jsonify({"error": "Message too long (max 200 chars)"}), 400

    with get_db() as db:
        db.execute(
            "INSERT INTO cb_messages (handle, message, city, posted_at) VALUES (?,?,?,?)",
            (handle, message, city, int(time.time()))
        )
        # Keep only the last 100 messages
        db.execute("""
            DELETE FROM cb_messages WHERE id NOT IN (
                SELECT id FROM cb_messages ORDER BY posted_at DESC LIMIT 100
            )
        """)

    return jsonify({"status": "ok"}), 201


@app.route("/cb/recent", methods=["GET"])
def recent_cb():
    """Get the last N CB messages. ?limit=10"""
    limit = min(int(request.args.get("limit", 8)), 25)
    with get_db() as db:
        rows = db.execute("""
            SELECT handle, message, city, posted_at
            FROM cb_messages
            ORDER BY posted_at DESC
            LIMIT ?
        """, (limit,)).fetchall()
    return jsonify({"messages": [dict(r) for r in reversed(rows)]}), 200


# ─────────────────────────────────────────────
#  RIVAL POOL (real players injected as rivals)
# ─────────────────────────────────────────────

@app.route("/rivals", methods=["GET"])
def get_rivals():
    """
    Return up to 6 real players (excluding caller) to use as CB rivals.
    ?exclude=MyHandle
    """
    exclude = request.args.get("exclude", "").strip()
    with get_db() as db:
        rows = db.execute("""
            SELECT player_handle, player_name, deliveries, miles,
                   total_earned, days
            FROM global_leaderboard
            WHERE player_handle != ?
            ORDER BY RANDOM()
            LIMIT 6
        """, (exclude,)).fetchall()
    return jsonify({"rivals": [dict(r) for r in rows]}), 200


# ─────────────────────────────────────────────
#  HEALTH CHECK
# ─────────────────────────────────────────────

@app.route("/ping", methods=["GET"])
def ping():
    return jsonify({"status": "online", "game": "Truckers Legacy"}), 200


# ─────────────────────────────────────────────
#  ENTRY POINT
# ─────────────────────────────────────────────

if __name__ == "__main__":
    init_db()
    print("🚛  Truckers Legacy Server — Online")
    print(f"    Database: {os.path.abspath(DB_PATH)}")
    print("    Running on http://0.0.0.0:5000\n")
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
