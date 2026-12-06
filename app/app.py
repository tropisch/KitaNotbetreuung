import os, sqlite3, secrets, threading, time
from datetime import datetime, timedelta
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
  pw_hash TEXT, is_admin INTEGER DEFAULT 0, can_close INTEGER DEFAULT 0, can_set_time INTEGER DEFAULT 0, points INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS children(id INTEGER PRIMARY KEY, user_id INTEGER, name TEXT, grp TEXT);
CREATE TABLE IF NOT EXISTS rounds(id INTEGER PRIMARY KEY, status TEXT DEFAULT 'open',
  created_at TEXT, closed_at TEXT, closed_by TEXT,
  needed_places INTEGER DEFAULT 0, end_time TEXT DEFAULT '', auto_close INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS offers(id INTEGER PRIMARY KEY, round_id INTEGER, child_id INTEGER, user_id INTEGER,
  child_name TEXT, grp TEXT, user_name TEXT, created_at TEXT, awarded INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS requests(id INTEGER PRIMARY KEY, round_id INTEGER, child_id INTEGER, user_id INTEGER,
  child_name TEXT, grp TEXT, user_name TEXT, bid INTEGER, created_at TEXT, status TEXT DEFAULT 'open');
CREATE TABLE IF NOT EXISTS assignments(id INTEGER PRIMARY KEY, round_id INTEGER, offer_id INTEGER, request_id INTEGER);
CREATE TABLE IF NOT EXISTS ledger(id INTEGER PRIMARY KEY, user_id INTEGER, delta INTEGER, reason TEXT,
  round_id INTEGER, created_at TEXT, partner TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
"""

def pts(n, dat=False):
    return f"{n} Punkt" if n == 1 else (f"{n} Punkten" if dat else f"{n} Punkte")

app.jinja_env.filters["pt"] = pts

def default_end():  # jede Runde endet standardmäßig um 07:45 Uhr (nächstes Vorkommen)
    n = datetime.now(); e = n.replace(hour=7, minute=45, second=0, microsecond=0)
    if e <= n: e += timedelta(days=1)
    return e.strftime("%Y-%m-%dT%H:%M")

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

def add_points(uid, delta, reason, rid=None, partner=""):
    db().execute("UPDATE users SET points=points+? WHERE id=?", (delta, uid))
    db().execute("INSERT INTO ledger(user_id,delta,reason,round_id,created_at,partner) VALUES(?,?,?,?,?,?)",
                 (uid, delta, reason, rid, now(), partner))

def who(child, user, grp):
    return f"{child} von {user} ({'Krippe' if grp == 'krippe' else 'Kita'})"

def cur_round():
    r = q("SELECT * FROM rounds WHERE status='open' ORDER BY id DESC LIMIT 1", one=True)
    if not r:
        x("INSERT INTO rounds(status,created_at,end_time) VALUES('open',?,?)", (now(), default_end()))
        r = q("SELECT * FROM rounds WHERE status='open' ORDER BY id DESC LIMIT 1", one=True)
    elif not r["end_time"]:
        x("UPDATE rounds SET end_time=? WHERE id=?", (default_end(), r["id"]))
        r = q("SELECT * FROM rounds WHERE id=?", (r["id"],), True)
    return r

def check_auto_close():
    rd = cur_round()
    if rd["auto_close"] and rd["end_time"]:
        try: end = datetime.fromisoformat(rd["end_time"])
        except ValueError: return
        if datetime.now() >= end: do_close({"name": "automatisch (Endzeit)"}, rd["id"])

def _auto_loop():
    while True:
        time.sleep(15)
        try:
            with app.app_context(): check_auto_close()
        except Exception as e: print("auto-close:", e)

def init_db():
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    with app.app_context():
        db().executescript(SCHEMA)
        for t, c, d in (("rounds", "needed_places", "INTEGER DEFAULT 0"), ("rounds", "end_time", "TEXT DEFAULT ''"),
                        ("rounds", "auto_close", "INTEGER DEFAULT 0"), ("users", "can_set_time", "INTEGER DEFAULT 0"), ("ledger", "partner", "TEXT DEFAULT ''")):
            if c not in [r["name"] for r in db().execute(f"PRAGMA table_info({t})")]:
                db().execute(f"ALTER TABLE {t} ADD COLUMN {c} {d}")
        db().commit()
        for k, v in (("krippe_double", "0"), ("start_points", "2")):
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
                can_close=bool(g.get("user") and (g.user["is_admin"] or g.user["can_close"])),
                can_settings=bool(g.get("user") and (g.user["is_admin"] or g.user["can_set_time"])))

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
    return redirect(url_for("my_settings"))

@app.route("/meine-daten/name", methods=["POST"])
@login_required
def rename_me():
    n = request.form.get("name", "").strip()[:60]
    if not n: flash("Der Anzeigename darf nicht leer sein.")
    else:
        rid = cur_round()["id"]
        db().execute("UPDATE users SET name=? WHERE id=?", (n, g.user["id"]))
        for t in ("offers", "requests"):
            db().execute(f"UPDATE {t} SET user_name=? WHERE user_id=? AND round_id=?", (n, g.user["id"], rid))
        db().commit(); flash("Anzeigename gespeichert.")
    return redirect(url_for("my_settings"))

@app.route("/children/<int:cid>/rename", methods=["POST"])
@login_required
def child_rename(cid):
    own_child(cid); n = request.form.get("name", "").strip()[:60]
    if not n: flash("Der Name des Kindes darf nicht leer sein.")
    else:
        rid = cur_round()["id"]
        db().execute("UPDATE children SET name=? WHERE id=?", (n, cid))
        for t in ("offers", "requests"):
            db().execute(f"UPDATE {t} SET child_name=? WHERE child_id=? AND round_id=?", (n, cid, rid))
        db().commit(); flash("Name des Kindes gespeichert.")
    return redirect(url_for("my_settings"))

@app.route("/meine-daten")
@login_required
def my_settings():
    rid = cur_round()["id"]
    active = {}
    for r in q("SELECT child_id FROM offers WHERE round_id=?", (rid,)): active[r["child_id"]] = "offer"
    for r in q("SELECT child_id FROM requests WHERE round_id=?", (rid,)): active[r["child_id"]] = "request"
    return render_template("settings.html", active=active,
                           children=q("SELECT * FROM children WHERE user_id=? ORDER BY name", (g.user["id"],)),
                           ledger=q("SELECT * FROM ledger WHERE user_id=? ORDER BY id DESC LIMIT 50", (g.user["id"],)))

# ---------- Dashboard ----------
def reserved(uid, rid):
    r = q("SELECT COALESCE(SUM(bid),0) s FROM requests WHERE user_id=? AND round_id=?", (uid, rid), True)
    return r["s"]

@app.route("/")
@login_required
def index():
    check_auto_close(); rd = cur_round(); uid = g.user["id"]
    offers = {o["child_id"]: o for o in q("SELECT * FROM offers WHERE round_id=? AND user_id=?", (rd["id"], uid))}
    reqs = {r["child_id"]: r for r in q("SELECT * FROM requests WHERE round_id=? AND user_id=?", (rd["id"], uid))}
    children = q("SELECT * FROM children WHERE user_id=? ORDER BY name", (uid,))
    return render_template("index.html", rd=rd, double=setting("krippe_double") == "1",
                           children=children, offers=offers, reqs=reqs,
                           available=g.user["points"] - reserved(uid, rd["id"]))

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
    return redirect(url_for("my_settings"))

def purge_child(cid):
    rid = cur_round()["id"]
    db().execute("DELETE FROM offers WHERE child_id=? AND round_id=?", (cid, rid))
    db().execute("DELETE FROM requests WHERE child_id=? AND round_id=?", (cid, rid))
    db().execute("DELETE FROM children WHERE id=?", (cid,)); db().commit()

@app.route("/children/<int:cid>/delete", methods=["POST"])
@login_required
def child_delete(cid):
    own_child(cid); purge_child(cid); return redirect(url_for("my_settings"))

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
    except ValueError: bid = -1
    if bid < 0: flash("Bitte ein gültiges Gebot eingeben (0 oder mehr Punkte).")
    elif busy(rd["id"], c["id"]): flash("Für dieses Kind gibt es schon ein Angebot oder Gesuch.")
    elif bid > max(0, g.user["points"] - reserved(g.user["id"], rd["id"])): flash("Nicht genug freie Punkte.")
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
def allocate(offers, reqs, bal):
    """Vergabe: höchstes Gebot zuerst, bei Gleichstand gewinnt das früher abgegebene Gebot."""
    slots = [dict(o=dict(o), kind=o["grp"], reqs=[]) for o in offers]
    bal = dict(bal); status = {}
    def pick(r):
        ok = [s for s in slots if s["o"]["user_id"] != r["user_id"]]
        kr = [s for s in ok if s["kind"] == "krippe"]
        if r["grp"] == "krippe":
            return next((s for s in kr if not s["reqs"]), None)
        return (next((s for s in kr if len(s["reqs"]) == 1 and s["reqs"][0]["grp"] == "kita"), None)
                or next((s for s in ok if s["kind"] == "kita" and not s["reqs"]), None)
                or next((s for s in kr if not s["reqs"]), None))
    for r in sorted((dict(r) for r in reqs), key=lambda r: (-r["bid"], r["id"])):
        s = pick(r) if bal.get(r["user_id"], 0) >= r["bid"] else None
        if not s: status[r["id"]] = "lost"; continue
        s["reqs"].append(r); bal[r["user_id"]] -= r["bid"]; status[r["id"]] = "won"
    return slots, status

def round_status(rd):
    rid = rd["id"]
    offers = q("SELECT * FROM offers WHERE round_id=? ORDER BY id", (rid,))
    reqs = q("SELECT * FROM requests WHERE round_id=? ORDER BY bid DESC, id", (rid,))
    bal = {u["id"]: u["points"] for u in q("SELECT id, points FROM users")}
    slots, status = allocate(offers, reqs, bal)
    o = [dict(c=i["child_name"], g=i["grp"], u=i["user_name"]) for i in offers]
    r = [dict(c=i["child_name"], g=i["grp"], u=i["user_name"], b=i["bid"]) for i in reqs]
    warns = []
    by = {}
    for i in reqs: by.setdefault(i["bid"], []).append(i)
    for bid, grp in sorted(by.items(), reverse=True):
        if len(grp) < 2: continue
        names = ", ".join(i["child_name"] for i in grp)
        won = [status.get(i["id"]) == "won" for i in grp]
        if all(won): continue
        if any(won):
            warns.append(dict(level="warn", text=f"Gleichstand bei einem Gebot von {pts(bid, True)} ({names}): Es gewinnt, wer zuerst geboten hat. Erhöhe dein Gebot, um sicher einen Platz zu bekommen."))
    return o, r, warns

@app.route("/api/live")
@login_required
def live():
    check_auto_close(); rd = cur_round(); o, r, warns = round_status(rd)
    end_text, left = "", None
    if rd["end_time"]:
        try:
            end = datetime.fromisoformat(rd["end_time"])
            end_text = end.strftime("%H:%M"); left = int((end - datetime.now()).total_seconds())
        except ValueError: pass
    return jsonify(round=rd["id"], needed=len(r), auto=bool(rd["auto_close"]),
                   end=end_text, left=left, offers=o, requests=r, warnings=warns)

@app.route("/round/settings", methods=["POST"])
@login_required
def round_settings():
    if not (g.user["is_admin"] or g.user["can_set_time"]): abort(403)
    rd = cur_round(); t = request.form.get("end_time", "").strip()
    if t:
        try:
            h, m = (int(v) for v in t.split(":")[:2])
            end = datetime.now().replace(hour=h, minute=m, second=0, microsecond=0)
            if end <= datetime.now(): end += timedelta(days=1)   # nächste Uhrzeit, ggf. morgen
            end = end.strftime("%Y-%m-%dT%H:%M")
        except ValueError:
            flash("Ungültige Uhrzeit."); return redirect(url_for("index"))
    else: end = default_end()
    auto = 1 if request.form.get("auto_close") == "1" else 0
    x("UPDATE rounds SET end_time=?, auto_close=? WHERE id=? AND status='open'", (end, auto, rd["id"]))
    flash("Rundenende gespeichert."); return redirect(url_for("index"))

def wa_text(rd, offers, lost):
    w = lambda x: who(x["child_name"], x["user_name"], x["grp"])
    L = [f"{w(e['o'])} gibt den Platz ab an " + " und ".join(w(r) for r in e["reqs"]) + "."
         for e in offers if e["reqs"]]
    return "\n".join(L) or "In dieser Runde wurde kein Platz getauscht."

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
    needed = q("SELECT COUNT(*) n FROM requests WHERE round_id=?", (rid,), True)["n"]
    return render_template("round.html", rd=rd, offers=offers, lost=lost, needed=needed, wa=(wa := wa_text(rd, offers, lost)), wa_rows=wa.count("\n") + 2)

# ---------- Abschluss ----------
def do_close(user, rid):
    rd = q("SELECT * FROM rounds WHERE id=?", (rid,), True)
    if not rd: return rid
    c = db().execute("UPDATE rounds SET status='closed', closed_at=?, closed_by=? WHERE id=? AND status='open'",
                     (now(), user["name"], rid))
    if c.rowcount != 1: db().rollback(); return rid
    bal = {u["id"]: u["points"] for u in q("SELECT id, points FROM users")}
    offers = q("SELECT * FROM offers WHERE round_id=? ORDER BY id", (rid,))
    reqs = q("SELECT * FROM requests WHERE round_id=? ORDER BY bid DESC, id", (rid,))
    slots, status = allocate(offers, reqs, bal)
    for r in reqs:
        db().execute("UPDATE requests SET status=? WHERE id=?", (status.get(r["id"], "lost"), r["id"]))
    for s in slots:
        for r in s["reqs"]:
            db().execute("INSERT INTO assignments(round_id,offer_id,request_id) VALUES(?,?,?)", (rid, s["o"]["id"], r["id"]))
            add_points(r["user_id"], -r["bid"], f"Platz bekommen für {r['child_name']}", rid,
                       who(s["o"]["child_name"], s["o"]["user_name"], s["o"]["grp"]))
    double = setting("krippe_double") == "1"
    for s_ in slots:   # jeder erfolgreich abgegebene Platz: 1 Punkt, unabhängig vom Gebot
        if not s_["reqs"]: continue
        pts_ = 2 if (double and s_["kind"] == "krippe" and len(s_["reqs"]) == 2) else 1
        db().execute("UPDATE offers SET awarded=? WHERE id=?", (pts_, s_["o"]["id"]))
        add_points(s_["o"]["user_id"], pts_, f"Platz abgegeben für {s_['o']['child_name']}", rid,
                   " und ".join(who(r["child_name"], r["user_name"], r["grp"]) for r in s_["reqs"]))
    db().execute("INSERT INTO rounds(status,created_at,auto_close,end_time) VALUES('open',?,?,?)", (now(), rd["auto_close"], default_end()))
    db().commit()
    return rid

@app.route("/close", methods=["POST"])
@login_required
def close():
    if not (g.user["is_admin"] or g.user["can_close"]): abort(403)
    try: rid = int(request.form.get("round_id", "0"))
    except ValueError: abort(400)
    return redirect(url_for("round_view", rid=do_close(g.user, rid)))

# ---------- Admin ----------
@app.route("/admin")
@admin_required
def admin():
    return render_template("admin.html", users=q("SELECT * FROM users ORDER BY name"),
                           double=setting("krippe_double") == "1", start=setting("start_points", "2"))

@app.route("/admin/settings", methods=["POST"])
@admin_required
def admin_settings():
    set_setting("krippe_double", "1" if request.form.get("krippe_double") else "0")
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
        c = db().execute("INSERT INTO users(username,name,pw_hash,can_close,can_set_time) VALUES(?,?,?,?,?)",
                         (u, n, generate_password_hash(p), 1 if request.form.get("can_close") else 0,
                          1 if request.form.get("can_set_time") else 0))
        if sp: add_points(c.lastrowid, sp, "Startpunkte")
        db().commit(); flash("Benutzer angelegt.")
    return redirect(url_for("admin"))

@app.route("/admin/users/<int:uid>/<action>", methods=["POST"])
@admin_required
def admin_user(uid, action):
    u = q("SELECT * FROM users WHERE id=?", (uid,), True) or abort(404)
    if action == "toggle_close":
        x("UPDATE users SET can_close=1-can_close WHERE id=?", (uid,))
    elif action == "toggle_time":
        x("UPDATE users SET can_set_time=1-can_set_time WHERE id=?", (uid,))
    elif action == "points":
        try: new = int(request.form.get("points", ""))
        except ValueError: new = -1
        if new < 0: flash("Bitte eine gültige Punktzahl (0 oder mehr) eingeben.")
        elif new != u["points"]:
            add_points(uid, new - u["points"], f"Punktestand vom Admin auf {new} gesetzt"); db().commit()
            flash(f"Punktestand von {u['name']} ist jetzt {new}.")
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
threading.Thread(target=_auto_loop, daemon=True).start()
