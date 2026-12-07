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
  needed_places INTEGER DEFAULT 0, end_time TEXT DEFAULT '', auto_close INTEGER DEFAULT 0,
  phase INTEGER DEFAULT 1, end_time2 TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS offers(id INTEGER PRIMARY KEY, round_id INTEGER, child_id INTEGER, user_id INTEGER,
  child_name TEXT, grp TEXT, user_name TEXT, created_at TEXT, awarded INTEGER DEFAULT 0, phase INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS requests(id INTEGER PRIMARY KEY, round_id INTEGER, child_id INTEGER, user_id INTEGER,
  child_name TEXT, grp TEXT, user_name TEXT, bid INTEGER, created_at TEXT, status TEXT DEFAULT 'open', phase INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS assignments(id INTEGER PRIMARY KEY, round_id INTEGER, offer_id INTEGER, request_id INTEGER, phase INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS ledger(id INTEGER PRIMARY KEY, user_id INTEGER, delta INTEGER, reason TEXT,
  round_id INTEGER, created_at TEXT, partner TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
"""

def pts(n, dat=False):
    return f"{n} Punkt" if n == 1 else (f"{n} Punkten" if dat else f"{n} Punkte")

app.jinja_env.filters["pt"] = pts

D1 = os.environ.get("DEFAULT_END_1", "07:00")   # Standard-Ende Runde 1
D2 = os.environ.get("DEFAULT_END_2", "07:45")   # Standard-Ende Runde 2

def next_after(hhmm, after):
    h, m = (int(v) for v in hhmm.split(":")[:2])
    e = after.replace(hour=h, minute=m, second=0, microsecond=0)
    return e + timedelta(days=1) if e <= after else e

def iso(dt): return dt.strftime("%Y-%m-%dT%H:%M")

def default_ends():
    e1 = next_after(D1, datetime.now()); e2 = next_after(D2, e1)
    return iso(e1), iso(e2)

def phase_end(rd):
    v = rd["end_time"] if (rd["phase"] or 1) == 1 else rd["end_time2"]
    try: return datetime.fromisoformat(v) if v else None
    except ValueError: return None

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
        e1, e2 = default_ends()
        x("INSERT INTO rounds(status,created_at,end_time,end_time2,phase) VALUES('open',?,?,?,1)", (now(), e1, e2))
        r = q("SELECT * FROM rounds WHERE status='open' ORDER BY id DESC LIMIT 1", one=True)
    elif not r["end_time"] or not r["end_time2"]:
        e1d, e2d = default_ends()
        e1 = r["end_time"] or e1d
        e2 = r["end_time2"] or iso(next_after(D2, datetime.fromisoformat(e1)))
        x("UPDATE rounds SET end_time=?, end_time2=? WHERE id=?", (e1, e2, r["id"]))
        r = q("SELECT * FROM rounds WHERE id=?", (r["id"],), True)
    return r

def check_auto_close():
    rd = cur_round(); end = phase_end(rd)
    if rd["auto_close"] and end and datetime.now() >= end:
        finish_phase({"name": "automatisch (Endzeit)"}, rd["id"], rd["phase"] or 1)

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
                        ("rounds", "auto_close", "INTEGER DEFAULT 0"), ("users", "can_set_time", "INTEGER DEFAULT 0"), ("ledger", "partner", "TEXT DEFAULT ''"),
                        ("rounds", "phase", "INTEGER DEFAULT 1"), ("rounds", "end_time2", "TEXT DEFAULT ''"),
                        ("offers", "phase", "INTEGER DEFAULT 0"), ("requests", "phase", "INTEGER DEFAULT 0"),
                        ("assignments", "phase", "INTEGER DEFAULT 1")):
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
    r = q("SELECT COALESCE(SUM(bid),0) s FROM requests WHERE user_id=? AND round_id=? AND status='open'", (uid, rid), True)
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
    db().execute("DELETE FROM offers WHERE child_id=? AND round_id=? AND phase=0", (cid, rid))
    db().execute("DELETE FROM requests WHERE child_id=? AND round_id=? AND status='open'", (cid, rid))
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
    open_only = "phase=0" if kind == "offer" else "status='open'"   # bereits vergebene Plätze sind fix
    x(f"DELETE FROM {t} WHERE id=? AND user_id=? AND round_id=? AND {open_only}", (eid, g.user["id"], cur_round()["id"]))
    return redirect(url_for("index"))

# ---------- Vergabe / Live / Übersichten ----------
def load_state(rid):
    offers = q("SELECT * FROM offers WHERE round_id=? ORDER BY id", (rid,))
    fixed = {}
    for a in q("SELECT a.offer_id AS offer_id, r.* FROM assignments a JOIN requests r ON r.id=a.request_id WHERE a.round_id=? ORDER BY a.id", (rid,)):
        fixed.setdefault(a["offer_id"], []).append(dict(a))
    reqs = q("SELECT * FROM requests WHERE round_id=? AND status='open' ORDER BY bid DESC, id", (rid,))
    bal = {u["id"]: u["points"] for u in q("SELECT id, points FROM users")}
    return offers, fixed, reqs, bal

def allocate(offers, fixed, reqs, bal, double):
    """Vergabe der offenen Gesuche auf die Angebote.
    - Gesuche: höchstes Gebot zuerst, bei Gleichstand das früher abgegebene.
    - Angebote: es gibt zuerst ab, wer am wenigsten Punkte hat, danach wer zuerst angeboten hat.
    - double=aus: nur 1:1-Tausch (jeder Platz an genau ein Kind, unabhängig von Krippe/Kita).
      double=ein: Krippenplatz an 1 Krippenkind ODER 2 Kindergartenkinder, Kindergartenplatz an 1 Kindergartenkind."""
    slots = []
    for o in sorted(offers, key=lambda o: (bal.get(o["user_id"], 0), o["id"])):
        f = [dict(r) for r in fixed.get(o["id"], [])]
        slots.append(dict(o=dict(o), kind=o["grp"], reqs=list(f), fixed_n=len(f), new=[]))
    bal = dict(bal); status = {}
    free = lambda s: not s["reqs"]
    def pick(r):
        ok = [s for s in slots if s["o"]["user_id"] != r["user_id"]]
        if not double:
            return next((s for s in ok if free(s)), None)
        kr = [s for s in ok if s["kind"] == "krippe"]
        if r["grp"] == "krippe":
            return next((s for s in kr if free(s)), None)
        return (next((s for s in kr if len(s["reqs"]) == 1 and s["reqs"][0]["grp"] == "kita"), None)
                or next((s for s in ok if s["kind"] == "kita" and free(s)), None)
                or next((s for s in kr if free(s)), None))
    for r in sorted((dict(r) for r in reqs), key=lambda r: (-r["bid"], r["id"])):
        s = pick(r) if bal.get(r["user_id"], 0) >= r["bid"] else None
        if not s: status[r["id"]] = "lost"; continue
        s["reqs"].append(r); s["new"].append(r); bal[r["user_id"]] -= r["bid"]; status[r["id"]] = "won"
    return slots, status

def swaps(rid):
    """Alle fest vergebenen Plätze einer Tauschaktion, nach Runde und Angebot gruppiert."""
    grp = {}
    for a in q("SELECT a.phase AS ap, a.offer_id AS offer_id, r.* FROM assignments a JOIN requests r ON r.id=a.request_id WHERE a.round_id=? ORDER BY a.id", (rid,)):
        grp.setdefault((a["ap"] or 1, a["offer_id"]), []).append(a)
    out = []
    for (ph, oid), rs in grp.items():
        o = q("SELECT * FROM offers WHERE id=?", (oid,), True)
        out.append(dict(phase=ph, o=o, reqs=rs, pts=o["awarded"] if ph == (o["phase"] or 1) else 0))
    return sorted(out, key=lambda e: (e["phase"], e["o"]["id"]))

def swap_line(e):
    w = lambda x: who(x["child_name"], x["user_name"], x["grp"])
    return f"{w(e['o'])} gibt den Platz ab an " + " und ".join(w(r) for r in e["reqs"]) + "."

def round_status(rd):
    rid = rd["id"]; double = setting("krippe_double") == "1"
    offers, fixed, reqs, bal = load_state(rid)
    slots, status = allocate(offers, fixed, reqs, bal, double)
    o = []
    for i in offers:
        f = fixed.get(i["id"], [])
        if not f: o.append(dict(c=i["child_name"], g=i["grp"], u=i["user_name"], n=""))
        elif double and i["grp"] == "krippe" and len(f) == 1 and f[0]["grp"] == "kita":
            o.append(dict(c=i["child_name"], g=i["grp"], u=i["user_name"], n="noch ein Kindergartenplatz frei"))
    r = [dict(c=i["child_name"], g=i["grp"], u=i["user_name"], b=i["bid"]) for i in reqs]
    warns = []
    by = {}
    for i in reqs: by.setdefault(i["bid"], []).append(i)
    for bid, grp in sorted(by.items(), reverse=True):
        if len(grp) < 2: continue
        names = ", ".join(i["child_name"] for i in grp)
        won = [status.get(i["id"]) == "won" for i in grp]
        if any(won) and not all(won):
            warns.append(dict(level="warn", text=f"Gleichstand bei einem Gebot von {pts(bid, True)} ({names}): Es gewinnt, wer zuerst geboten hat. Erhöhe dein Gebot, um sicher einen Platz zu bekommen."))
    done = [dict(p=e["phase"], t=swap_line(e)) for e in swaps(rid)]
    return o, r, warns, done

@app.route("/api/live")
@login_required
def live():
    check_auto_close(); rd = cur_round(); o, r, warns, done = round_status(rd)
    end = phase_end(rd); left = int((end - datetime.now()).total_seconds()) if end else None
    return jsonify(round=rd["id"], phase=rd["phase"] or 1, needed=len(r), auto=bool(rd["auto_close"]),
                   end=end.strftime("%H:%M") if end else "", left=left,
                   end1=(rd["end_time"] or "")[11:16], end2=(rd["end_time2"] or "")[11:16],
                   offers=o, requests=r, warnings=warns, done=done)

@app.route("/round/settings", methods=["POST"])
@login_required
def round_settings():
    if not (g.user["is_admin"] or g.user["can_set_time"]): abort(403)
    rd = cur_round(); phase = rd["phase"] or 1; n = datetime.now()
    def hhmm(name, default):
        t = request.form.get(name, "").strip() or default
        h, m = (int(v) for v in t.split(":")[:2])
        if not (0 <= h < 24 and 0 <= m < 60): raise ValueError
        return f"{h:02d}:{m:02d}"
    try: t1 = hhmm("end1", D1); t2 = hhmm("end2", D2)
    except ValueError:
        flash("Ungültige Uhrzeit."); return redirect(url_for("index"))
    e1, e2 = rd["end_time"], rd["end_time2"]
    if phase == 1:
        if t2 <= t1:
            flash("Das Ende von Runde 2 muss nach dem Ende von Runde 1 liegen. Nichts wurde gespeichert.")
            return redirect(url_for("index"))
        d1 = next_after(t1, n); e1 = iso(d1); e2 = iso(next_after(t2, d1))
    else:
        e2 = iso(next_after(t2, n))
    auto = 1 if request.form.get("auto_close") == "1" else 0
    x("UPDATE rounds SET end_time=?, end_time2=?, auto_close=? WHERE id=? AND status='open'", (e1, e2, auto, rd["id"]))
    flash("Rundenenden gespeichert."); return redirect(url_for("index"))

def wa_text(rd):
    return "\n".join(swap_line(e) for e in swaps(rd["id"])) or "In dieser Tauschaktion wurde kein Platz getauscht."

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
    sw = swaps(rid)
    used = {e["o"]["id"] for e in sw}
    free = [o for o in q("SELECT * FROM offers WHERE round_id=? ORDER BY id", (rid,)) if o["id"] not in used]
    lost = q("SELECT * FROM requests WHERE round_id=? AND status!='won' ORDER BY bid DESC, id", (rid,))
    needed = q("SELECT COUNT(*) n FROM requests WHERE round_id=?", (rid,), True)["n"]
    wa = wa_text(rd)
    return render_template("round.html", rd=rd, swaps=sw, free=free, lost=lost, needed=needed, wa=wa, wa_rows=wa.count("\n") + 2)

@app.route("/rounds/<int:rid>/delete", methods=["POST"])
@admin_required
def round_delete(rid):
    rd = q("SELECT * FROM rounds WHERE id=?", (rid,), True) or abort(404)
    if rd["status"] != "closed": abort(400)
    for l in q("SELECT user_id, SUM(delta) s FROM ledger WHERE round_id=? GROUP BY user_id", (rid,)):
        db().execute("UPDATE users SET points=points-? WHERE id=?", (l["s"], l["user_id"]))   # Punkte rückgängig
    for t in ("ledger", "assignments", "offers", "requests"):
        db().execute(f"DELETE FROM {t} WHERE round_id=?", (rid,))
    db().execute("DELETE FROM rounds WHERE id=?", (rid,)); db().commit()
    flash(f"Tauschaktion #{rid} wurde gelöscht, die Punkte aus dieser Tauschaktion wurden rückgängig gemacht.")
    return redirect(url_for("rounds"))

# ---------- Abschluss ----------
def finish_phase(user, rid, phase):
    """Runde 1: passende Plätze fest vergeben, offene Gesuche laufen in Runde 2 weiter.
    Runde 2: restliche Plätze vergeben, Tauschaktion archivieren, neue Tauschaktion öffnen."""
    rd = q("SELECT * FROM rounds WHERE id=?", (rid,), True)
    if not rd or rd["status"] != "open" or (rd["phase"] or 1) != phase: return None
    if phase == 1:
        c = db().execute("UPDATE rounds SET phase=2 WHERE id=? AND status='open' AND phase=1", (rid,))
    else:
        c = db().execute("UPDATE rounds SET status='closed', closed_at=?, closed_by=? WHERE id=? AND status='open' AND phase=2",
                         (now(), user["name"], rid))
    if c.rowcount != 1: db().rollback(); return None
    offers, fixed, reqs, bal = load_state(rid)
    slots, status = allocate(offers, fixed, reqs, bal, setting("krippe_double") == "1")
    matched = 0
    for s in slots:
        if not s["new"]: continue
        o = s["o"]; giver = who(o["child_name"], o["user_name"], o["grp"])
        for r in s["new"]:
            db().execute("INSERT INTO assignments(round_id,offer_id,request_id,phase) VALUES(?,?,?,?)", (rid, o["id"], r["id"], phase))
            db().execute("UPDATE requests SET status='won', phase=? WHERE id=?", (phase, r["id"]))
            add_points(r["user_id"], -r["bid"], f"Platz bekommen für {r['child_name']}", rid, giver)
            matched += 1
        if not s["fixed_n"]:   # Der Anbieter erhält immer genau 1 Punkt, egal ob 1 oder 2 Kinder den Platz nutzen
            db().execute("UPDATE offers SET awarded=1, phase=? WHERE id=?", (phase, o["id"]))
            add_points(o["user_id"], 1, f"Platz abgegeben für {o['child_name']}", rid,
                       " und ".join(who(r["child_name"], r["user_name"], r["grp"]) for r in s["new"]))
    if phase == 1:
        try:
            e2 = datetime.fromisoformat(rd["end_time2"])
            if e2 <= datetime.now():   # Ende von Runde 2 schon vorbei: auf nächste gleiche Uhrzeit schieben
                db().execute("UPDATE rounds SET end_time2=? WHERE id=?", (iso(next_after(e2.strftime("%H:%M"), datetime.now())), rid))
        except ValueError: pass
    else:
        db().execute("UPDATE requests SET status='lost' WHERE round_id=? AND status='open'", (rid,))
        e1, e2 = default_ends()
        db().execute("INSERT INTO rounds(status,created_at,auto_close,end_time,end_time2,phase) VALUES('open',?,?,?,?,1)",
                     (now(), rd["auto_close"], e1, e2))
    db().commit()
    return dict(matched=matched, final=(phase == 2))

@app.route("/close", methods=["POST"])
@login_required
def close():
    if not (g.user["is_admin"] or g.user["can_close"]): abort(403)
    try: rid = int(request.form.get("round_id", "0")); phase = int(request.form.get("phase", "1"))
    except ValueError: abort(400)
    res = finish_phase(g.user, rid, phase)
    if res is None:
        rd = q("SELECT status FROM rounds WHERE id=?", (rid,), True)
        if rd and rd["status"] == "closed": return redirect(url_for("round_view", rid=rid))
        flash("Diese Runde wurde bereits abgeschlossen."); return redirect(url_for("index"))
    if res["final"]: return redirect(url_for("round_view", rid=rid))
    flash(f"Runde 1 abgeschlossen: {res['matched']} Plätze fest vergeben. Offene Gesuche laufen in Runde 2 weiter.")
    return redirect(url_for("index"))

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
