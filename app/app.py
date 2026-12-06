import os, sqlite3, secrets
from datetime import datetime
from functools import wraps
from flask import (Flask, g, render_template, request, redirect, url_for,
                   session, flash, jsonify, abort)
from werkzeug.security import generate_password_hash, check_password_hash

DB = os.environ.get("DB_PATH", "/data/kita.db")
app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-me")
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")
GRP = {"krippe": "Krippe", "kita": "Kindergarten"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE, name TEXT,
  pw_hash TEXT, is_admin INTEGER DEFAULT 0, can_close INTEGER DEFAULT 0, points INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS children(id INTEGER PRIMARY KEY, user_id INTEGER, name TEXT, grp TEXT);
CREATE TABLE IF NOT EXISTS rounds(id INTEGER PRIMARY KEY, status TEXT DEFAULT 'open',
  created_at TEXT, closed_at TEXT, closed_by TEXT);
CREATE TABLE IF NOT EXISTS offers(id INTEGER PRIMARY KEY, round_id INTEGER, child_id INTEGER, user_id INTEGER,
  child_name TEXT, grp TEXT, user_name TEXT, created_at TEXT, awarded INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS requests(id INTEGER PRIMARY KEY, round_id INTEGER, child_id INTEGER, user_id INTEGER,
  child_name TEXT, grp TEXT, user_name TEXT, bid INTEGER, created_at TEXT, status TEXT DEFAULT 'open');
CREATE TABLE IF NOT EXISTS assignments(id INTEGER PRIMARY KEY, round_id INTEGER, offer_id INTEGER, request_id INTEGER);
CREATE TABLE IF NOT EXISTS ledger(id INTEGER PRIMARY KEY, user_id INTEGER, delta INTEGER, reason TEXT,
  round_id INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
"""

def now(): return datetime.now().strftime("%d.%m.%Y %H:%M")

def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB, timeout=30)
        g.db.row_factory = sqlite3.Row
    return g.db

@app.teardown_appcontext
def _close(e):
    d = g.pop("db", None)
    if d: d.close()

def q(sql, a=(), one=False):
    c = db().execute(sql, a)
    return c.fetchone() if one else c.fetchall()

def x(sql, a=()):
    c = db().execute(sql, a); db().commit(); return c

def setting(k, default="0"):
    r = q("SELECT value FROM settings WHERE key=?", (k,), True)
    return r["value"] if r else default

def set_setting(k, v):
    x("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, str(v)))

def add_points(uid, delta, reason, rid=None):
    db().execute("UPDATE users SET points=points+? WHERE id=?", (delta, uid))
    db().execute("INSERT INTO ledger(user_id,delta,reason,round_id,created_at) VALUES(?,?,?,?,?)",
                 (uid, delta, reason, rid, now()))

def cur_round():
    r = q("SELECT * FROM rounds WHERE status='open' ORDER BY id DESC LIMIT 1", one=True)
    if not r:
        x("INSERT INTO rounds(status,created_at) VALUES('open',?)", (now(),))
        r = q("SELECT * FROM rounds WHERE status='open' ORDER BY id DESC LIMIT 1", one=True)
    return r

def init_db():
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    with app.app_context():
        db().executescript(SCHEMA)
        for k, v in (("krippe_double", "0"), ("start_points", "2"), ("payout_mode", "fixed")):
            db().execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", (k, v))
        db().commit()
        au, ap = os.environ.get("ADMIN_USERNAME", "admin"), os.environ.get("ADMIN_PASSWORD", "admin")
        if not q("SELECT 1 FROM users WHERE is_admin=1", one=True):
            x("INSERT INTO users(username,name,pw_hash,is_admin,can_close,points) VALUES(?,?,?,1,1,0)",
              (au, "Administrator", generate_password_hash(ap)))
        cur_round()

# ---------- Auth / CSRF ----------
@app.before_request
def pre():
    if "csrf" not in session: session["csrf"] = secrets.token_hex(16)
    g.user = q("SELECT * FROM users WHERE id=?", (session["uid"],), True) if session.get("uid") else None
    if request.method == "POST" and not secrets.compare_digest(request.form.get("csrf", ""), session["csrf"]):
        abort(400)

@app.context_processor
def ctx():
    return dict(csrf=session.get("csrf", ""), me=g.get("user"), GRP=GRP,
                can_close=bool(g.get("user") and (g.user["is_admin"] or g.user["can_close"])))

def login_required(f):
    @wraps(f)
    def w(*a, **k):
        if not g.user: return redirect(url_for("login"))
        return f(*a, **k)
    return w

def admin_required(f):
    @wraps(f)
    @login_required
    def w(*a, **k):
        if not g.user["is_admin"]: abort(403)
        return f(*a, **k)
    return w

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        u = q("SELECT * FROM users WHERE username=?", (request.form.get("username", "").strip(),), True)
        if u and check_password_hash(u["pw_hash"], request.form.get("password", "")):
            session["uid"] = u["id"]; return redirect(url_for("index"))
        flash("Login fehlgeschlagen.")
    return render_template("login.html")

@app.route("/logout", methods=["POST"])
def logout():
    session.pop("uid", None); return redirect(url_for("login"))

@app.route("/password", methods=["POST"])
@login_required
def password():
    p = request.form.get("password", "")
    if len(p) < 6: flash("Passwort mindestens 6 Zeichen.")
    else:
        x("UPDATE users SET pw_hash=? WHERE id=?", (generate_password_hash(p), g.user["id"]))
        flash("Passwort geändert.")
    return redirect(url_for("index"))

# ---------- Dashboard ----------
def reserved(uid, rid):
    r = q("SELECT COALESCE(SUM(bid),0) s FROM requests WHERE user_id=? AND round_id=?", (uid, rid), True)
    return r["s"]

@app.route("/")
@login_required
def index():
    rd = cur_round(); uid = g.user["id"]
    offers = {o["child_id"]: o for o in q("SELECT * FROM offers WHERE round_id=? AND user_id=?", (rd["id"], uid))}
    reqs = {r["child_id"]: r for r in q("SELECT * FROM requests WHERE round_id=? AND user_id=?", (rd["id"], uid))}
    children = q("SELECT * FROM children WHERE user_id=? ORDER BY name", (uid,))
    res = reserved(uid, rd["id"])
    ledger = q("SELECT * FROM ledger WHERE user_id=? ORDER BY id DESC LIMIT 10", (uid,))
    return render_template("index.html", rd=rd, payout=setting("payout_mode", "fixed"), double=setting("krippe_double") == "1", children=children, offers=offers, reqs=reqs,
                           reserved=res, available=g.user["points"] - res, ledger=ledger)

def own_child(cid):
    c = q("SELECT * FROM children WHERE id=? AND user_id=?", (cid, g.user["id"]), True)
    if not c: abort(404)
    return c

@app.route("/children/add", methods=["POST"])
@login_required
def child_add():
    n, grp = request.form.get("name", "").strip(), request.form.get("grp")
    if n and grp in GRP:
        x("INSERT INTO children(user_id,name,grp) VALUES(?,?,?)", (g.user["id"], n, grp))
    return redirect(url_for("index"))

def purge_child(cid):
    rid = cur_round()["id"]
    db().execute("DELETE FROM offers WHERE child_id=? AND round_id=?", (cid, rid))
    db().execute("DELETE FROM requests WHERE child_id=? AND round_id=?", (cid, rid))
    db().execute("DELETE FROM children WHERE id=?", (cid,)); db().commit()

@app.route("/children/<int:cid>/delete", methods=["POST"])
@login_required
def child_delete(cid):
    own_child(cid); purge_child(cid); return redirect(url_for("index"))

def busy(rid, cid):
    return q("SELECT 1 FROM offers WHERE round_id=? AND child_id=? UNION SELECT 1 FROM requests WHERE round_id=? AND child_id=?",
             (rid, cid, rid, cid), True)

@app.route("/offer", methods=["POST"])
@login_required
def offer():
    rid = cur_round()["id"]; c = own_child(request.form.get("child_id"))
    if busy(rid, c["id"]): flash("Für dieses Kind gibt es schon ein Angebot oder Gesuch.")
    else:
        x("INSERT INTO offers(round_id,child_id,user_id,child_name,grp,user_name,created_at) VALUES(?,?,?,?,?,?,?)",
          (rid, c["id"], g.user["id"], c["name"], c["grp"], g.user["name"], now()))
    return redirect(url_for("index"))

@app.route("/request", methods=["POST"])
@login_required
def request_spot():
    rd = cur_round(); c = own_child(request.form.get("child_id"))
    try: bid = int(request.form.get("bid", 1))
    except ValueError: bid = 0
    if bid < 1: flash("Das Gebot muss mindestens 1 Punkt betragen.")
    elif busy(rd["id"], c["id"]): flash("Für dieses Kind gibt es schon ein Angebot oder Gesuch.")
    elif bid > g.user["points"] - reserved(g.user["id"], rd["id"]): flash("Nicht genug freie Punkte.")
    else:
        x("INSERT INTO requests(round_id,child_id,user_id,child_name,grp,user_name,bid,created_at) VALUES(?,?,?,?,?,?,?,?)",
          (rd["id"], c["id"], g.user["id"], c["name"], c["grp"], g.user["name"], bid, now()))
    return redirect(url_for("index"))

@app.route("/withdraw/<kind>/<int:eid>", methods=["POST"])
@login_required
def withdraw(kind, eid):
    t = {"offer": "offers", "request": "requests"}.get(kind) or abort(404)
    x(f"DELETE FROM {t} WHERE id=? AND user_id=? AND round_id=?", (eid, g.user["id"], cur_round()["id"]))
    return redirect(url_for("index"))

# ---------- Live / Übersichten ----------
@app.route("/api/live")
@login_required
def live():
    rid = cur_round()["id"]
    o = q("SELECT child_name c, grp g, user_name u FROM offers WHERE round_id=? ORDER BY id", (rid,))
    r = q("SELECT child_name c, grp g, user_name u, bid b FROM requests WHERE round_id=? ORDER BY bid DESC, id", (rid,))
    return jsonify(round=rid, offers=[dict(i) for i in o], requests=[dict(i) for i in r])

@app.route("/users")
@login_required
def users():
    us = q("SELECT * FROM users ORDER BY points DESC, name")
    ch = {}
    for c in q("SELECT * FROM children ORDER BY name"): ch.setdefault(c["user_id"], []).append(c)
    return render_template("users.html", users=us, ch=ch)

@app.route("/rounds")
@login_required
def rounds():
    return render_template("rounds.html", rounds=q("SELECT * FROM rounds WHERE status='closed' ORDER BY id DESC"))

@app.route("/rounds/<int:rid>")
@login_required
def round_view(rid):
    rd = q("SELECT * FROM rounds WHERE id=?", (rid,), True) or abort(404)
    if rd["status"] == "open": return redirect(url_for("index"))
    offers = []
    for o in q("SELECT * FROM offers WHERE round_id=? ORDER BY id", (rid,)):
        rs = q("SELECT r.* FROM assignments a JOIN requests r ON r.id=a.request_id WHERE a.offer_id=?", (o["id"],))
        offers.append(dict(o=o, reqs=rs))
    lost = q("SELECT * FROM requests WHERE round_id=? AND status!='won' ORDER BY bid DESC", (rid,))
    return render_template("round.html", rd=rd, offers=offers, lost=lost)

# ---------- Abschluss ----------
def do_close(user):
    rid = cur_round()["id"]
    c = db().execute("UPDATE rounds SET status='closed', closed_at=?, closed_by=? WHERE id=? AND status='open'",
                     (now(), user["name"], rid))
    if c.rowcount != 1: db().rollback(); return rid
    bal = {u["id"]: u["points"] for u in q("SELECT id, points FROM users")}
    slots = [dict(o=o, kind=o["grp"], reqs=[]) for o in q("SELECT * FROM offers WHERE round_id=? ORDER BY id", (rid,))]
    reqs = q("SELECT * FROM requests WHERE round_id=? ORDER BY bid DESC, id", (rid,))
    def pick(r):
        ok = [s for s in slots if s["o"]["user_id"] != r["user_id"]]
        kr = [s for s in ok if s["kind"] == "krippe"]
        if r["grp"] == "krippe":
            return next((s for s in kr if not s["reqs"]), None)
        return (next((s for s in kr if len(s["reqs"]) == 1 and s["reqs"][0]["grp"] == "kita"), None)
                or next((s for s in ok if s["kind"] == "kita" and not s["reqs"]), None)
                or next((s for s in kr if not s["reqs"]), None))
    for r in reqs:
        s = pick(r) if bal.get(r["user_id"], 0) >= r["bid"] else None
        if not s:
            db().execute("UPDATE requests SET status='lost' WHERE id=?", (r["id"],)); continue
        s["reqs"].append(r); bal[r["user_id"]] -= r["bid"]
        db().execute("UPDATE requests SET status='won' WHERE id=?", (r["id"],))
        db().execute("INSERT INTO assignments(round_id,offer_id,request_id) VALUES(?,?,?)", (rid, s["o"]["id"], r["id"]))
        add_points(r["user_id"], -r["bid"], f"Platz gekauft für {r['child_name']}", rid)
    double = setting("krippe_double") == "1"
    bidmode = setting("payout_mode", "fixed") == "bid"
    for s in slots:
        if not s["reqs"]: continue
        if bidmode: pts = sum(r["bid"] for r in s["reqs"])
        else: pts = 2 if (double and s["kind"] == "krippe" and len(s["reqs"]) == 2) else 1
        db().execute("UPDATE offers SET awarded=? WHERE id=?", (pts, s["o"]["id"]))
        add_points(s["o"]["user_id"], pts, f"Platz angeboten für {s['o']['child_name']}", rid)
    db().execute("INSERT INTO rounds(status,created_at) VALUES('open',?)", (now(),))
    db().commit()
    return rid

@app.route("/close", methods=["POST"])
@login_required
def close():
    if not (g.user["is_admin"] or g.user["can_close"]): abort(403)
    return redirect(url_for("round_view", rid=do_close(g.user)))

# ---------- Admin ----------
@app.route("/admin")
@admin_required
def admin():
    return render_template("admin.html", users=q("SELECT * FROM users ORDER BY name"),
                           double=setting("krippe_double") == "1", start=setting("start_points", "2"),
                           payout=setting("payout_mode", "fixed"))

@app.route("/admin/settings", methods=["POST"])
@admin_required
def admin_settings():
    set_setting("krippe_double", "1" if request.form.get("krippe_double") else "0")
    set_setting("payout_mode", "bid" if request.form.get("payout_mode") == "bid" else "fixed")
    try: set_setting("start_points", max(0, int(request.form.get("start_points", 2))))
    except ValueError: pass
    flash("Einstellungen gespeichert."); return redirect(url_for("admin"))

@app.route("/admin/users/add", methods=["POST"])
@admin_required
def admin_user_add():
    u, n, p = (request.form.get(k, "").strip() for k in ("username", "name", "password"))
    if not (u and n and len(p) >= 6): flash("Alle Felder ausfüllen, Passwort mind. 6 Zeichen.")
    elif q("SELECT 1 FROM users WHERE username=?", (u,), True): flash("Benutzername existiert schon.")
    else:
        sp = int(setting("start_points", "2"))
        c = db().execute("INSERT INTO users(username,name,pw_hash,can_close) VALUES(?,?,?,?)",
                         (u, n, generate_password_hash(p), 1 if request.form.get("can_close") else 0))
        if sp: add_points(c.lastrowid, sp, "Startpunkte")
        db().commit(); flash("Benutzer angelegt.")
    return redirect(url_for("admin"))

@app.route("/admin/users/<int:uid>/<action>", methods=["POST"])
@admin_required
def admin_user(uid, action):
    u = q("SELECT * FROM users WHERE id=?", (uid,), True) or abort(404)
    if action == "toggle_close":
        x("UPDATE users SET can_close=1-can_close WHERE id=?", (uid,))
    elif action == "points":
        try:
            d = int(request.form.get("delta", 0))
            if d: add_points(uid, d, "Manuelle Anpassung durch Admin"); db().commit()
        except ValueError: pass
    elif action == "edit":
        nu, nn = request.form.get("username", "").strip(), request.form.get("name", "").strip()
        if not (nu and nn): flash("Benutzername und Beschreibung dürfen nicht leer sein.")
        elif q("SELECT 1 FROM users WHERE username=? AND id!=?", (nu, uid), True): flash("Benutzername existiert schon.")
        else:
            db().execute("UPDATE users SET username=?, name=? WHERE id=?", (nu, nn, uid))
            rid = cur_round()["id"]
            for t in ("offers", "requests"):
                db().execute(f"UPDATE {t} SET user_name=? WHERE user_id=? AND round_id=?", (nn, uid, rid))
            db().commit(); flash("Benutzerdaten gespeichert.")
    elif action == "password":
        p = request.form.get("password", "")
        if len(p) >= 6: x("UPDATE users SET pw_hash=? WHERE id=?", (generate_password_hash(p), uid)); flash("Passwort gesetzt.")
    elif action == "delete" and uid != g.user["id"]:
        for c in q("SELECT id FROM children WHERE user_id=?", (uid,)): purge_child(c["id"])
        x("DELETE FROM users WHERE id=?", (uid,))
    return redirect(url_for("admin"))

init_db()
