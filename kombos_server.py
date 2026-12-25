#!/usr/bin/env python3
"""Κόμβος Server: τρέχει μοντέλα AI σε δικό σου server και τα δίνει στον Κόμβο.

    python kombos_server.py                 ξεκινάει τον server
    python kombos_server.py number          δείχνει τον αριθμό σύνδεσης αυτού του server
    python kombos_server.py new-admin       βγάζει καινούριο αριθμό, ο παλιός σταματάει
    python kombos_server.py status          δείχνει αν τρέχει

Θέλει μόνο Python 3.9+ και το Ollama. Δεν χρειάζεται καμία άλλη βιβλιοθήκη.
"""
import argparse
import collections
import hashlib
import hmac
import json
import os
import queue
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http.server import ThreadingHTTPServer
from pathlib import Path

import core
from core import OLLAMA, Problem, call, direct, remote, spaced

VERSION = "2.0"
HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("KOMBOS_DATA") or HERE / "data")
DEFAULTS = {"parallel": 2, "programs": False, "program_minutes": 0, "keep_alive": 10, "max_context": 0,
            "name": "", "address": ""}
LIMITS = {"parallel": (1, 32), "program_minutes": (0, 525600), "keep_alive": (0, 1440), "max_context": (0, 1048576)}
lock = threading.RLock()
STATE = {"id": "", "users": [], "groups": [], "settings": dict(DEFAULTS)}
AT = {"scheme": "http", "host": "0.0.0.0", "port": 8090, "url": ""}
USAGE = collections.deque(maxlen=20000)
TOKENS = collections.Counter()  # (χρήστης, μέρα) -> tokens
START = time.time()


# ---------------------------------------------------------------- αποθήκευση

def write_file(path, text):
    """Γράφει ολόκληρο το αρχείο ή τίποτα, και το διαβάζει μόνο αυτός που τρέχει τον server."""
    DATA.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=DATA)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def save():
    with lock:
        write_file(DATA / "server.json", json.dumps(STATE, ensure_ascii=False, indent=2))


def load():
    f = DATA / "server.json"
    if f.exists():
        d = json.loads(f.read_text("utf-8"))
        STATE["id"], STATE["users"], STATE["groups"] = d.get("id", ""), d.get("users") or [], d.get("groups") or []
        STATE["settings"] = {**DEFAULTS, **(d.get("settings") or {})}
    log = DATA / "usage.jsonl"
    if log.exists():
        with open(log, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    e = json.loads(line)
                    USAGE.append(e)
                    TOKENS[e["u"], day(e["t"])] += e.get("in", 0) + e.get("out", 0)
                except (ValueError, KeyError, TypeError):
                    continue


def day(t=None):
    return datetime.fromtimestamp(time.time() if t is None else t).strftime("%Y-%m-%d")


# ---------------------------------------------------------------- χρήστες

def digest(code):
    return hashlib.sha256(str(code).encode()).hexdigest()


def new_code():
    return secrets.randbits(56)  # τυχαίο μυστικό, 72 τετράκις εκατομμύρια πιθανότητες


def base():
    """Η διεύθυνση που βλέπουν οι άλλοι. Ξαναϋπολογίζεται, γιατί το router την αλλάζει πού και πού."""
    u = STATE["settings"]["address"] or AT["url"]
    return u or f"{AT['scheme']}://{core.lan_ip() if AT['host'] == '0.0.0.0' else AT['host']}:{AT['port']}"


def label():
    return STATE["settings"]["name"] or socket.gethostname().split(".")[0] or "Server"


def number_for(secret):
    return core.number_encode(base(), int(STATE["id"][-4:], 16), int(secret))


def device():
    """Ο κύριος αριθμός του μηχανήματος. Το μυστικό του μένει εδώ, ώστε ο server να τον ξαναδείχνει."""
    return next((u for u in STATE["users"] if u.get("secret")), None)


def set_up():
    """Ταυτότητα και αριθμός, την πρώτη φορά ή όταν έρχεται από παλιότερη έκδοση. True αν έφτιαξε αριθμό."""
    if not STATE["id"]:
        STATE["id"] = secrets.token_hex(5)
        save()
    if device():
        return False
    names, name, n = {u["name"] for u in STATE["users"]}, "Διαχειριστής", 1
    while name in names:
        n += 1
        name = f"Διαχειριστής {n}"
    u, number = add_user(name, "admin", True)
    u["secret"] = str(core.number_decode(number)[2])
    save()
    return True


def renew(u):
    secret = new_code()
    u["hash"] = digest(secret)
    if u.get("secret"):
        u["secret"] = str(secret)
    save()
    return number_for(secret)


def add_user(name, role="user", programs=False, daily=0, guest=False):
    secret = new_code()
    u = {"id": secrets.token_hex(5), "name": clean_name(name), "role": role, "hash": digest(secret), "on": True,
         "programs": bool(programs), "daily": int(daily), "models": [], "made": int(time.time())}
    if guest:
        u["guest"] = True
    with lock:
        if any(x["name"] == u["name"] for x in STATE["users"]):
            raise Problem("Υπάρχει ήδη χρήστης με αυτό το όνομα.")
        STATE["users"].append(u)
        save()
    return u, number_for(secret)


def clean_name(n):
    n = re.sub(r"\s+", " ", str(n or "")).strip()[:40]
    if not n:
        raise Problem("Δώσε ένα όνομα.")
    return n


def find_user(code):
    """Ο χρήστης που έχει αυτόν τον κωδικό. Συγκρίνει με όλους, ώστε ο χρόνος να μη μαρτυράει τίποτα."""
    plain = re.sub(r"[\s.\-]", "", code)
    if plain.isdigit() and len(plain) >= core.NUMBER_DIGITS:
        try:
            code = core.number_decode(plain)[2]
        except Problem:
            return None
    h, found = digest(code), None
    for u in list(STATE["users"]):
        if hmac.compare_digest(h, u["hash"]) and u["on"]:
            found = u
    for g in list(STATE["groups"]):
        if hmac.compare_digest(h, digest(g["secret"])):
            found = {"id": g["id"], "name": g["name"], "role": "group", "models": [], "daily": 0, "programs": False, "group": g}
    return found


class Gate:
    """Κόβει για λίγο όποιον δοκιμάζει κωδικούς."""

    def __init__(self, tries=10, window=600):
        self.tries, self.window, self.bad = tries, window, {}

    def blocked(self, ip):
        with lock:
            at = [t for t in self.bad.get(ip, ()) if t > time.time() - self.window]
            if at:
                self.bad[ip] = at
            else:
                self.bad.pop(ip, None)
            return len(at) >= self.tries

    def fail(self, ip):
        with lock:
            if len(self.bad) > 5000:
                self.bad.clear()
            self.bad.setdefault(ip, []).append(time.time())


gate = Gate()


# ---------------------------------------------------------------- σειρά αναμονής

class Line:
    """Αφήνει λίγες απαντήσεις μαζί. Οι υπόλοιποι περιμένουν με τη σειρά τους."""

    def __init__(self):
        self.cond, self.waiting, self.active = threading.Condition(), collections.deque(), {}

    def enter(self, who, model):
        """Δίνει τη θέση στην ουρά όσο περιμένει, και τελειώνει όταν έρθει η σειρά του."""
        me = {"u": who, "m": model, "t": time.time()}
        with self.cond:
            if len(self.waiting) >= 100:
                raise Problem("Ο server έχει πάρα πολλή δουλειά. Δοκίμασε σε λίγο.")
            self.waiting.append(me)
        try:
            while True:
                with self.cond:
                    if self.waiting[0] is me and len(self.active) < STATE["settings"]["parallel"]:
                        self.waiting.popleft()
                        self.active[id(me)] = me
                        me["t"] = time.time()
                        self.cond.notify_all()
                        return me
                    self.cond.wait(4)
                    place = self.waiting.index(me) + 1
                yield place
        except BaseException:
            with self.cond:
                if me in self.waiting:
                    self.waiting.remove(me)
                self.active.pop(id(me), None)
                self.cond.notify_all()
            raise

    def leave(self, me):
        with self.cond:
            self.active.pop(id(me), None)
            self.cond.notify_all()


queue_ = Line()


def record(user, model, t0, use, ok, kind="chat"):
    e = {"t": round(time.time(), 1), "u": user["id"], "n": user["name"], "m": model, "ms": int((time.time() - t0) * 1000),
         "in": int(use.get("in") or 0), "out": int(use.get("out") or 0), "ok": int(ok), "k": kind}
    with lock:
        USAGE.append(e)
        TOKENS[user["id"], day()] += e["in"] + e["out"]
        DATA.mkdir(parents=True, exist_ok=True)
        with open(DATA / "usage.jsonl", "a", encoding="utf-8") as f:  # νούμερα μόνο, ποτέ το κείμενο
            f.write(json.dumps(e, ensure_ascii=False) + "\n")


def allowed(user, model):
    if user["models"] and model not in user["models"]:
        raise Problem("Δεν έχεις πρόσβαση σε αυτό το μοντέλο.")
    if user["daily"] and TOKENS[user["id"], day()] >= user["daily"]:
        raise Problem("Έφτασες το ημερήσιο όριό σου σε αυτόν τον server. Συνεχίζεις αύριο.")


def options():
    s = STATE["settings"]
    return {"keep_alive": f"{s['keep_alive']}m", **({"options": {"num_ctx": s["max_context"]}} if s["max_context"] else {})}


def chat(user, d):
    """Συνομιλία για τον Κόμβο, με σειρά αναμονής και μέτρημα."""
    model, msgs = str(d.get("model") or ""), core.clean_messages(d.get("messages"))
    if d.get("provider") != "local":
        raise Problem("Αυτός ο server τρέχει μόνο τα δικά του μοντέλα.")
    if user.get("group"):
        yield from group_chat(user, model, msgs)
        return
    yield from own_chat(user, model, msgs)


def own_chat(user, model, msgs):
    allowed(user, model)
    turn = queue_.enter(user["name"], model)
    me = None
    while me is None:
        try:
            next(turn)
            yield {"think": 1}
        except StopIteration as e:
            me = e.value
        except GeneratorExit:
            turn.close()
            raise
    t0, use, ok = time.time(), {}, False
    try:
        with call(direct, OLLAMA + "/api/chat", {"model": model, "messages": msgs, "stream": True, **options()}, timeout=900) as r:
            for line in r:
                x = json.loads(line)
                if x.get("error"):
                    raise Problem(x["error"])
                m = x.get("message") or {}
                if m.get("content"):
                    ok = True
                    yield {"t": m["content"]}
                elif m.get("thinking"):
                    yield {"think": 1}
                if x.get("done"):
                    use = {"in": x.get("prompt_eval_count", 0), "out": x.get("eval_count", 0)}
                    yield {"usage": use}
                if x.get("done_reason") == "length":
                    yield {"note": "Η απάντηση κόπηκε γιατί έφτασε το όριο μήκους."}
    finally:
        queue_.leave(me)
        record(user, model, t0, use, ok)


# ---------------------------------------------------------------- ομάδες: πολλοί server σαν ένας
#
# Η ομάδα ζει σε έναν server, την έδρα. Έχει δικό της αριθμό, και οι server της κρατάνε τους δικούς τους.
# Ένα μοντέλο πάει στον server που το έχει και έχει τη λιγότερη δουλειά. Το ALL το κάνουν όλοι μαζί:
# απαντάει ένα μοντέλο από κάθε server, και το μεγαλύτερο ενώνει τις απαντήσεις σε μία.

ALL = "Όλοι μαζί"
SEEN = {}  # (ομάδα, μέλος) -> (πότε, κατάσταση)
LOAD = collections.Counter()  # πόσες απαντήσεις της ομάδας γράφει τώρα ο κάθε server
pool = ThreadPoolExecutor(32)


def look_at(g, m):
    """Ζει ο server; Ποια μοντέλα έχει;"""
    try:
        if m.get("self"):
            rows = core.local_models()
        else:
            with remote(m, "/api/status", timeout=5, moved=save) as r:
                d = json.load(r)
            if not d.get("ollama"):
                raise Problem("Δεν τρέχει το Ollama εκεί.")
            rows = [{"id": str(x["id"]), "name": str(x["name"]), "size": x.get("size") or 0} for x in d["local"]]
        now = {"ok": True, "err": "", "models": rows}
    except (Problem, ValueError, KeyError, TypeError, OSError) as e:
        now = {"ok": False, "err": str(e) if isinstance(e, Problem) else "Δεν απαντάει σωστά.", "models": []}
    SEEN[g["id"], m["id"]] = time.time(), now
    return now


def members(g, wait=True):
    """[(server, κατάσταση)]. Ρωτάει όλους μαζί και θυμάται την απάντηση για λίγο."""
    def state(m):
        t, now = SEEN.get((g["id"], m["id"]), (0, None))
        if now and time.time() - t < (8 if now["ok"] else 20):
            return None, now
        return pool.submit(look_at, g, m), now
    rows = [(m, *state(m)) for m in list(g["members"])]
    return [(m, job.result() if job and (wait or not now) else now) for m, job, now in rows]


def group_models(g):
    rows, live = {}, 0
    for m, now in members(g):
        live += bool(now["models"])
        for x in now["models"]:
            rows.setdefault(x["id"], {**x, "on": []})["on"].append(m["name"])
    rows = sorted(rows.values(), key=lambda x: x["name"])
    return ([{"id": ALL, "name": ALL, "size": 0, "team": live}] if live > 1 else []) + rows


def ask_member(user, m, model, msgs):
    """Η απάντηση ενός server της ομάδας, κομμάτι κομμάτι."""
    LOAD[m["id"]] += 1
    try:
        if m.get("self"):
            yield from own_chat(user, model, msgs)
            return
        body = json.dumps({"provider": "local", "model": model, "messages": msgs}).encode()
        try:
            with remote(m, "/api/chat", body, 900, moved=save) as r:
                for line in r:
                    x = json.loads(line)
                    if x.get("error"):
                        raise Problem(str(x["error"]))
                    if x.get("end"):
                        return
                    yield x
        except (OSError, ValueError):
            pass
        raise Problem("Κόπηκε η σύνδεση με τον server.")
    finally:
        LOAD[m["id"]] -= 1


def group_chat(user, model, msgs):
    if model == ALL:
        yield from together(user, msgs)
        return
    have = [m for m, now in members(user["group"]) if any(x["id"] == model for x in now["models"])]
    if not have:
        raise Problem("Κανένας server της ομάδας δεν έχει τώρα αυτό το μοντέλο.")
    have.sort(key=lambda m: LOAD[m["id"]])
    for m in have:
        t0, use, said, gen = time.time(), {}, False, ask_member(user, m, model, msgs)
        try:
            for x in gen:
                said = said or "t" in x
                use = x.get("usage") or use
                yield x
            if not m.get("self"):
                record(user, f"{model} @ {m['name']}", t0, use, said)
            return
        except Problem:
            SEEN.pop((user["group"]["id"], m["id"]), None)
            if said or m is have[-1]:  # αν δεν πρόλαβε να πει τίποτα, το παίρνει ο επόμενος
                raise
        finally:
            gen.close()


def together(user, msgs):
    """Όλοι οι server απαντάνε στην ίδια ερώτηση και βγαίνει μία κοινή απάντηση."""
    g, picks, out = user["group"], [], []
    for m, now in members(g):
        rows = {x["id"]: x["size"] for x in now["models"]}
        if rows:
            model = m["model"] if m.get("model") in rows else max(rows, key=rows.get)
            picks.append({"m": m, "model": model, "size": rows[model], "text": "", "use": {}, "err": ""})
        else:
            out.append(m["name"])
    if not picks:
        raise Problem("Κανένας server της ομάδας δεν απαντάει τώρα.")
    t0, stop, done = time.time(), threading.Event(), queue.Queue()

    def work(p):
        gen = ask_member(user, p["m"], p["model"], msgs)
        try:
            for x in gen:
                if stop.is_set():
                    return
                p["text"] += x.get("t", "")
                p["use"] = x.get("usage") or p["use"]
        except Exception as e:
            p["err"] = str(e) or "σφάλμα"
        finally:
            gen.close()
            done.put(p)
    ok = False
    try:
        for p in picks:
            threading.Thread(target=work, args=(p,), daemon=True).start()
        left = len(picks)
        while left:
            try:
                done.get(timeout=2)
                left -= 1
            except queue.Empty:
                pass
            yield {"think": 1}
        good = [p for p in picks if p["text"].strip()]
        out += [p["m"]["name"] for p in picks if p not in good]
        if not good:
            raise Problem("Κανένας server δεν έδωσε απάντηση. " + next((p["err"] for p in picks if p["err"]), ""))
        use = {k: sum(p["use"].get(k) or 0 for p in good) for k in ("in", "out")}
        said = False
        if len(good) > 1:
            notes = "\n\n".join(f"### Answer {i}\n{p['text'].strip()[:12000]}" for i, p in enumerate(good, 1))
            ask = ("Several assistants answered my last message above. Their answers are below.\n\n" + notes +
                   "\n\nWrite the one best final answer to my last message. Keep what is correct, fix mistakes, settle "
                   "disagreements, and do not mention the assistants or that there were several answers. "
                   "Write in the same language as my last message.")
            for p in sorted(good, key=lambda p: (p["m"]["id"] != g.get("chef"), -p["size"])):
                gen = ask_member(user, p["m"], p["model"], [*msgs, {"role": "assistant", "content": "…"}, {"role": "user", "content": ask}])
                try:
                    for x in gen:
                        if "t" in x:
                            said = True
                            yield x
                        elif "usage" in x:
                            use = {k: use[k] + (x["usage"].get(k) or 0) for k in use}
                        elif "think" in x:
                            yield x
                    if said:
                        break
                except Problem:
                    if said:
                        raise
                finally:
                    gen.close()
        if not said:
            yield {"t": max(good, key=lambda p: p["size"])["text"]}
        ok = True
        yield {"usage": use}
        yield {"note": "Συνεργάστηκαν: " + ", ".join(f"{p['m']['name']} ({p['model']})" for p in good) +
               (". Δεν απάντησαν: " + ", ".join(out) if out else "") + "."}
    finally:
        stop.set()
        record(user, ALL, t0, {}, ok)


def group_view(g):
    return {"id": g["id"], "name": g["name"], "number": spaced(number_for(g["secret"])), "chef": g.get("chef", ""), "members": [
        {"id": m["id"], "name": m["name"], "self": bool(m.get("self")), "model": m.get("model", ""), "ok": now["ok"], "err": now["err"],
         "models": [x["id"] for x in now["models"]]} for m, now in members(g, wait=False)]}


def invite(g, spec):
    """Βάζει έναν server στην ομάδα. Αν μπορεί, του ζητάει δικό της κωδικό αντί να κρατήσει του διαχειριστή."""
    if len(g["members"]) >= 64:
        raise Problem("Η ομάδα έχει ήδη 64 server.")
    if spec.get("number"):
        url, sid, secret = core.number_decode(spec["number"])
        code = str(secret)
    else:
        url, sid, code = str(spec.get("url") or "").rstrip("/"), None, str(spec.get("code") or "")
    mine = find_user(code)
    if mine and (sid is None or sid == int(STATE["id"][-4:], 16)):
        if mine.get("group"):
            raise Problem("Αυτός ο αριθμός είναι ομάδας. Βάλε τους αριθμούς των server έναν έναν.")
        m = {"id": secrets.token_hex(4), "host": STATE["id"], "self": True, "name": label()}
    else:
        at, st = core.meet({"number": spec["number"]} if spec.get("number") else {"url": url, "code": code})
        if not at["host"]:
            raise Problem("Εκεί τρέχει παλιότερη έκδοση. Βάλε τον καινούριο Κόμβο Server.")
        if st.get("group"):
            raise Problem("Αυτός ο αριθμός είναι ομάδας. Βάλε τους αριθμούς των server έναν έναν.")
        m = {"id": secrets.token_hex(4), **at, "name": str(st.get("label") or "Server")[:40]}
    if any(x["host"] == m["host"] for x in g["members"]):
        raise Problem(f"Ο server «{m['name']}» είναι ήδη στην ομάδα.")
    if not m.get("self") and st.get("role") == "admin":
        body = {"op": "add", "guest": True, "name": f"Ομάδα {g['name'][:24]} {m['id'][:4]}"}
        with remote(m, "/api/admin/user", json.dumps(body).encode()) as r:
            m["code"], m["guest"] = json.load(r)["code"], True
    names = {x["name"] for x in g["members"]}
    first, n = m["name"], 1
    while m["name"] in names:
        n += 1
        m["name"] = f"{first} {n}"
    g["members"].append(m)


def let_go(m):
    """Σβήνει τον κωδικό που είχε φτιάξει η ομάδα στον άλλον server."""
    if m.get("guest"):
        try:
            remote(m, "/api/leave", b"{}", 8).close()
        except (Problem, OSError):
            pass


# ---------------------------------------------------------------- υγεία του μηχανήματος

class Health:
    """CPU, μνήμη, δίσκος και κάρτα γραφικών, χωρίς βιβλιοθήκες."""

    def __init__(self):
        self.points, self.last, self.now = collections.deque(maxlen=180), None, {}

    @staticmethod
    def cpu_times():
        if os.name == "nt":
            import ctypes
            i, k, u = (ctypes.c_ulonglong() for _ in range(3))
            ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(i), ctypes.byref(k), ctypes.byref(u))
            return i.value, k.value + u.value
        with open("/proc/stat") as f:
            v = list(map(int, f.readline().split()[1:9]))
        return v[3] + v[4], sum(v)

    @staticmethod
    def memory():
        if os.name == "nt":
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                    (n, ctypes.c_ulonglong) for n in ("total", "avail", "a", "b", "c", "d", "e")]
            s = Status(length=ctypes.sizeof(Status))
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s))
            return s.total - s.avail, s.total
        if sys.platform == "darwin":
            total = int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True).stdout)
            vm = subprocess.run(["vm_stat"], capture_output=True, text=True).stdout
            size = int(re.search(r"page size of (\d+)", vm)[1])
            free = sum(int(re.search(rf"Pages {n}:\s+(\d+)", vm)[1]) for n in ("free", "inactive", "speculative"))
            return total - free * size, total
        with open("/proc/meminfo") as f:
            m = {ln.split(":")[0]: int(ln.split()[1]) * 1024 for ln in f}
        return m["MemTotal"] - m["MemAvailable"], m["MemTotal"]

    @staticmethod
    def gpus():
        exe = shutil.which("nvidia-smi")
        if not exe:
            return []
        r = subprocess.run([exe, "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
                            "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=10,
                           **({"creationflags": 0x08000000} if os.name == "nt" else {}))
        out = []
        for ln in r.stdout.splitlines():
            p = [x.strip() for x in ln.split(",")]
            if len(p) == 5:
                n = [float(x) if re.fullmatch(r"[\d.]+", x) else 0 for x in p[1:]]
                out.append({"name": p[0], "load": n[0], "used": n[1] * 2 ** 20, "total": n[2] * 2 ** 20, "temp": n[3]})
        return out

    def sample(self):
        now = {"t": round(time.time())}
        try:
            idle, total = self.cpu_times()
            if self.last and total > self.last[1]:
                now["cpu"] = round(100 * (1 - (idle - self.last[0]) / (total - self.last[1])), 1)
            self.last = idle, total
        except (OSError, ValueError, IndexError, AttributeError):
            pass
        try:
            now["used"], now["total"] = self.memory()
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        try:
            now["gpu"] = self.gpus()
        except (OSError, subprocess.SubprocessError):
            now["gpu"] = []
        try:
            d = shutil.disk_usage(DATA if DATA.exists() else HERE)
            now["disk"] = [d.used, d.total]
        except OSError:
            pass
        now["busy"], now["wait"] = len(queue_.active), len(queue_.waiting)
        self.now = now
        g = now["gpu"][0] if now["gpu"] else None
        self.points.append([now["t"], now.get("cpu"), round(100 * now["used"] / now["total"], 1) if now.get("total") else None,
                            g and g["load"], now["busy"]])

    def loop(self):
        while True:
            try:
                self.sample()
            except Exception as e:  # ο server δεν σταματάει επειδή δεν μετρήθηκε κάτι
                print("Μέτρηση:", e, file=sys.stderr)
            time.sleep(5)


health = Health()


def loaded_models():
    try:
        with call(direct, OLLAMA + "/api/ps", timeout=4) as r:
            return {m["name"]: m.get("size_vram") or m.get("size", 0) for m in json.load(r).get("models") or []}
    except (Problem, ValueError):
        return {}


# ---------------------------------------------------------------- web

ADMIN = {"/api/add", "/api/remove", "/api/upload", "/api/admin/state", "/api/admin/user", "/api/admin/settings", "/api/admin/load",
         "/api/admin/group", "/api/admin/stop"}


class Handler(core.Handler):
    server_version = "KombosServer"
    timeout = 300
    user = None

    def ip(self):
        """Πίσω από HTTPS proxy στο ίδιο μηχάνημα, η πραγματική διεύθυνση είναι στο header."""
        ip = self.client_address[0]
        if ip in ("127.0.0.1", "::1"):
            ip = self.headers.get("X-Forwarded-For", ip).split(",")[-1].strip()[:60]
        return ip

    def role(self):
        return self.user["role"] if self.user else None

    def code(self):
        a = self.headers.get("Authorization", "")
        return (a[7:] if a.startswith("Bearer ") else self.headers.get("X-Code", "")).strip()

    def enter(self, admin=False, v1=False):
        """Ποιος είναι και αν επιτρέπεται. Απαντάει μόνος του όταν όχι."""
        def no(status, msg):
            self.reply({"error": {"message": msg, "type": "access"}} if v1 else {"error": msg, "code": status == 401}, status)
            return False
        if not v1 and self.headers.get("X-Kombos") != "1":
            return no(403, "Μη επιτρεπτό αίτημα.")
        self.user = find_user(self.code())  # σωστός κωδικός περνάει πάντα, ώστε ένας παλιός κωδικός να μην κλειδώνει όλο το σπίτι
        if not self.user:
            if gate.blocked(self.ip()):
                return no(429, "Πολλές λάθος προσπάθειες. Δοκίμασε ξανά σε 10 λεπτά.")
            if self.code():
                gate.fail(self.ip())
            return no(401, "Χρειάζεται κωδικός πρόσβασης.")
        if admin and self.user["role"] != "admin":
            return no(403, "Αυτό το κάνει μόνο ο διαχειριστής.")
        return True

    def do_OPTIONS(self):
        self.send_response(204)
        for k, v in (("Origin", "*"), ("Headers", "X-Kombos, X-Code, Content-Type, Authorization"), ("Methods", "GET, POST"),
                     ("Private-Network", "true")):
            self.send_header("Access-Control-Allow-" + k, v)
        self.send_header("Access-Control-Max-Age", "600")
        self.end_headers()

    def models(self):
        if self.user.get("group"):
            return group_models(self.user["group"])
        rows = core.local_models()
        return [m for m in rows if not self.user["models"] or m["id"] in self.user["models"]]

    def can_run(self):
        return bool(STATE["settings"]["programs"] and self.user["programs"])

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        try:
            if path == "/":
                page = (HERE / "web" / "admin.html").read_bytes()
                self.head(200, "text/html; charset=utf-8", len(page))
                self.wfile.write(page)
            elif path == "/health":
                self.reply({"ok": True, "version": VERSION, "id": STATE["id"]})
            elif path == "/v1/models":
                if self.enter(v1=True):
                    self.reply({"object": "list", "data": [{"id": m["id"], "object": "model", "owned_by": "kombos"} for m in self.models()]})
            elif path == "/api/status":
                if not self.enter():
                    return
                try:
                    local, up = self.models(), True
                except (Problem, ValueError):
                    local, up = [], False
                self.reply({"role": self.role(), "share": True, "ollama": up, "local": local, "providers": [], "nous": self.can_run(),
                            "server": "Κόμβος Server " + VERSION, "name": self.user["name"],
                            "label": self.user["name"] if self.user.get("group") else label(), "group": bool(self.user.get("group")),
                            "uid": self.user["id"] if self.user.get("group") else STATE["id"],
                            "members": [{"name": m["name"], "ok": now["ok"]} for m, now in members(self.user["group"])]
                            if self.user.get("group") else []})
            else:
                self.reply({"error": "Δεν βρέθηκε."}, 404)
        except Problem as e:
            self.reply({"error": str(e)}, 400)
        except OSError:
            pass

    def do_POST(self):
        u = urllib.parse.urlsplit(self.path)
        p = u.path
        v1 = p == "/v1/chat/completions"
        if not (v1 or p in ADMIN or p in ("/api/chat", "/api/models", "/api/leave", "/api/nous/run", "/api/nous/send", "/api/nous/check",
                                    "/api/nous/runs", "/api/nous/attach")):
            return self.reply({"error": "Δεν βρέθηκε."}, 404)
        if not self.enter(admin=p in ADMIN, v1=v1):
            return
        try:
            if p == "/api/upload":
                return self.upload(urllib.parse.parse_qs(u.query).get("name", ["model.gguf"])[0])
            d = self.body()
            if v1:
                return self.openai(d)
            if p == "/api/chat":
                return self.stream(chat(self.user, d))
            if p == "/api/leave":
                if not self.user.get("guest"):
                    raise Problem("Αυτόν τον χρήστη τον σβήνει ο διαχειριστής.")
                with lock:
                    STATE["users"] = [x for x in STATE["users"] if x["id"] != self.user["id"]]
                    save()
                return self.reply({"ok": True})
            if p == "/api/models":
                raise Problem("Αυτός ο server τρέχει μόνο τα δικά του μοντέλα.")
            if p == "/api/add":
                kind, value = core.classify(str(d.get("link") or ""))
                if kind == "server":
                    raise Problem("Εδώ μπαίνουν μοντέλα από το Ollama, το Hugging Face ή αρχεία .gguf.")
                return self.stream({"pull": core.pull, "file": core.add_file_link}[kind](value))
            if p == "/api/remove":
                core.remove("local", str(d.get("model") or ""))
                return self.reply({"ok": True})
            if p.startswith("/api/nous/"):
                return self.nous(p.rsplit("/", 1)[1], d)
            self.reply(getattr(self, "admin_" + p.rsplit("/", 1)[1])(d))
        except Problem as e:
            self.reply({"error": {"message": str(e), "type": "invalid_request_error"}} if v1 else {"error": str(e)}, 400)
        except OSError:
            pass

    # -- προγράμματα Νους
    def nous(self, what, d):
        if self.user.get("group"):
            raise Problem("Τα προγράμματα τρέχουν σε έναν server. Σύνδεσε και τον δικό του αριθμό.")
        if not self.can_run():
            raise Problem("Αυτός ο server δεν σου επιτρέπει να τρέχεις προγράμματα. Το αλλάζει ο διαχειριστής στον πίνακα ελέγχου.")
        keep = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "LANG", "HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "OLLAMA_URL",
                "OLLAMA_HOST", "HF_HOME", "CUDA_VISIBLE_DEVICES", "HIP_VISIBLE_DEVICES", "ROCR_VISIBLE_DEVICES")
        env = {k: v for k, v in os.environ.items() if k.upper() in keep}
        env.setdefault("OLLAMA_URL", OLLAMA)
        env["KOMBOS_SERVER"] = label()
        code, lib = str(d.get("code") or ""), d.get("library") or {}
        mine = {k: r for k, r in list(core.runs.items()) if r.owner == self.user["id"]}
        if what == "check":
            return self.reply(core.nous_check(code, lib, env))
        if what == "run":
            if sum(1 for r in mine.values() if not r.done) >= 4:
                raise Problem("Τρέχουν ήδη 4 προγράμματά σου. Σταμάτα ένα πρώτα.")
            record(self.user, "πρόγραμμα Νους", time.time(), {}, True, "nous")
            return self.stream(core.nous_run(code, lib, DATA / "projects" / self.user["id"], core.dist_env(d.get("dist"), env),
                                             STATE["settings"]["program_minutes"] * 60, keep=bool(d.get("keep")),
                                             name=d.get("name") or "", owner=self.user["id"], files=d.get("files"), safe=bool(d.get("safe"))))
        if what == "runs":
            return self.reply({"runs": [r.info(k) for k, r in mine.items() if r.keep]})
        run = mine.get(d.get("run"))
        if not run:
            raise Problem("Το πρόγραμμα έχει κλείσει.")
        if what == "attach":
            return self.stream(core.follow(d["run"]))
        if (d.get("msg") or {}).get("t") == "stop":
            core.nous_kill(run.p)
        elif not run.done:
            core.nous_say(run.p, d.get("msg") or {})
        self.reply({"ok": True})

    # -- συμβατό με OpenAI, για κάθε άλλο πρόγραμμα
    def openai(self, d):
        model = str(d.get("model") or "")
        allowed(self.user, model)
        if not isinstance(d.get("messages"), list) or not d["messages"]:
            raise Problem("Λείπουν τα messages.")
        live = bool(d.get("stream"))
        if self.user.get("group"):
            return self.group_openai(model, core.clean_messages(d["messages"]), live)
        body = {**d, "stream": live, **({"stream_options": {"include_usage": True}} if live else {})}
        started, me = False, None
        turn = queue_.enter(self.user["name"], model)
        try:
            while me is None:
                try:
                    next(turn)
                    if live:
                        if not started:
                            self.head(200, "text/event-stream; charset=utf-8")
                            started = True
                        self.wfile.write(b": waiting\n\n")
                        self.wfile.flush()
                except StopIteration as e:
                    me = e.value
        except OSError:
            turn.close()
            return
        t0, use, ok = time.time(), {}, False
        try:
            with call(direct, OLLAMA + "/v1/chat/completions", body, timeout=900) as r:
                if not live:
                    x = json.load(r)
                    g = x.get("usage") or {}
                    use, ok = {"in": g.get("prompt_tokens"), "out": g.get("completion_tokens")}, True
                    return self.reply(x)
                if not started:
                    self.head(200, "text/event-stream; charset=utf-8")
                    started = True
                for line in r:
                    if b'"usage"' in line:
                        try:
                            g = json.loads(line[5:]).get("usage") or {}
                            use = {"in": g.get("prompt_tokens"), "out": g.get("completion_tokens")} if g else use
                        except ValueError:
                            pass
                    ok = True
                    self.wfile.write(line)
                    self.wfile.flush()
        except Problem as e:
            if not started:
                raise
            self.wfile.write(b"data: " + json.dumps({"error": {"message": str(e)}}, ensure_ascii=False).encode() + b"\n\n")
        finally:
            queue_.leave(me)
            record(self.user, model, t0, use, ok, "api")

    def group_openai(self, model, msgs, live):
        """Η ομάδα στη μορφή της OpenAI."""
        base_ = {"id": "chatcmpl-" + secrets.token_hex(8), "created": int(time.time()), "model": model}
        text, use, gen = "", {}, group_chat(self.user, model, msgs)

        def send(x):
            self.wfile.write(b"data: " + json.dumps(x, ensure_ascii=False).encode() + b"\n\n")
            self.wfile.flush()
        if live:
            self.head(200, "text/event-stream; charset=utf-8")
        try:
            for x in gen:
                use = x.get("usage") or use
                text += x.get("t", "")
                if live and "t" in x:
                    send({**base_, "object": "chat.completion.chunk",
                          "choices": [{"index": 0, "delta": {"role": "assistant", "content": x["t"]}, "finish_reason": None}]})
                elif live and "think" in x:
                    self.wfile.write(b": waiting\n\n")
                    self.wfile.flush()
        except Problem as e:
            if not live:
                raise
            return send({"error": {"message": str(e)}})
        finally:
            gen.close()
        n = {"prompt_tokens": use.get("in") or 0, "completion_tokens": use.get("out") or 0}
        n["total_tokens"] = sum(n.values())
        if live:
            send({**base_, "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], "usage": n})
            self.wfile.write(b"data: [DONE]\n\n")
            return
        self.reply({**base_, "object": "chat.completion", "usage": n, "choices": [
            {"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}]})

    # -- πίνακας ελέγχου
    def admin_state(self, d):
        try:
            local, up = core.local_models(), True
        except (Problem, ValueError):
            local, up = [], False
        hot, today = loaded_models(), day()
        since = {"day": datetime.now().replace(hour=0, minute=0, second=0).timestamp(), "week": time.time() - 7 * 86400,
                 "month": time.time() - 30 * 86400}.get(d.get("period"), time.time() - 7 * 86400)
        with lock:
            rows = [e for e in USAGE if e["t"] >= since]
            recent = list(USAGE)[-40:][::-1]
            users = [{k: v for k, v in u.items() if k not in ("hash", "secret")} | {"today": TOKENS[u["id"], today], "device": bool(u.get("secret"))} for u in STATE["users"]]
        per_user, per_model, per_day = collections.Counter(), {}, collections.Counter()
        for e in rows:
            per_user[e["u"]] += 1
            per_day[day(e["t"])] += e["in"] + e["out"]
            if e["k"] != "nous":
                m = per_model.setdefault(e["m"], [0, 0, 0, 0])
                m[0] += 1
                m[1] += e["in"] + e["out"]
                m[2] += e["out"]
                m[3] += e["ms"]
        with queue_.cond:
            jobs = [{**j, "s": 1} for j in queue_.active.values()] + [{**j, "s": 0} for j in queue_.waiting]
        return {"version": VERSION, "up": int(time.time() - START), "ollama": up, "now": health.now, "points": list(health.points),
                "models": [{**m, "hot": hot.get(m["id"], 0)} for m in local], "users": users, "me": self.user["id"],
                "label": label(), "base": base(), "number": spaced(number_for(device()["secret"])) if device() else "",
                "groups": [group_view(g) for g in list(STATE["groups"])],
                "settings": STATE["settings"], "jobs": jobs, "recent": recent, "requests": len(rows),
                "tokens": sum(e["in"] + e["out"] for e in rows), "errors": sum(not e["ok"] for e in rows),
                "perUser": per_user, "perModel": per_model, "perDay": per_day, "programs": sum(1 for r in list(core.runs.values()) if not r.done),
                "runs": [{**r.info(k), "who": (next((u for u in STATE["users"] if u["id"] == r.owner), {}) or {}).get("name", "")}
                         for k, r in list(core.runs.items()) if not r.done],
                "secure": isinstance(self.connection, ssl.SSLSocket) or self.headers.get("X-Forwarded-Proto") == "https"}

    def admin_user(self, d):
        op = d.get("op")
        if op == "add":
            u, code = add_user(d.get("name"), "admin" if d.get("role") == "admin" else "user", d.get("programs"), limit(d.get("daily")),
                               bool(d.get("guest")))
            return {"id": u["id"], "code": code}
        with lock:
            u = next((x for x in STATE["users"] if x["id"] == d.get("id")), None)
            if not u:
                raise Problem("Δεν υπάρχει αυτός ο χρήστης.")
            code = None
            last = u["role"] == "admin" and sum(x["role"] == "admin" and x["on"] for x in STATE["users"]) < 2
            if op == "delete":
                if last:
                    raise Problem("Πρέπει να μένει τουλάχιστον ένας διαχειριστής.")
                if u.get("secret"):
                    raise Problem("Αυτός είναι ο αριθμός του ίδιου του server. Αν θες να πάψει ο παλιός, βγάλε νέο αριθμό.")
                STATE["users"].remove(u)
            elif op == "code":
                code = renew(u)
            elif op == "save":
                if last and d.get("on") is False:
                    raise Problem("Πρέπει να μένει τουλάχιστον ένας διαχειριστής.")
                if "daily" in d:
                    u["daily"] = limit(d["daily"])
                for k in ("on", "programs"):
                    if k in d:
                        u[k] = bool(d[k])
                if isinstance(d.get("models"), list):
                    u["models"] = [str(m)[:200] for m in d["models"]][:200]
            else:
                raise Problem("Λάθος αίτημα.")
            save()
        return {"id": u["id"], "code": code}

    def admin_settings(self, d):
        with lock:
            for k, (lo, hi) in LIMITS.items():
                if k in d:
                    try:
                        STATE["settings"][k] = min(hi, max(lo, int(d[k])))
                    except (TypeError, ValueError):
                        raise Problem("Βάλε αριθμό.") from None
            if "name" in d:
                STATE["settings"]["name"] = re.sub(r"\s*[@\s]\s*", " ", str(d["name"] or "")).strip()[:40]
            if "address" in d:
                a = str(d["address"] or "").strip().rstrip("/")
                if a and not re.fullmatch(r"https?://[A-Za-z0-9.\-]+(:\d{1,5})?", a):
                    raise Problem("Η διεύθυνση γράφεται έτσι: https://ai.to-site-sou.gr ή http://192.168.1.10:8090")
                STATE["settings"]["address"] = a
            if "programs" in d:
                STATE["settings"]["programs"] = bool(d["programs"])
            save()
        with queue_.cond:
            queue_.cond.notify_all()
        return STATE["settings"]

    def admin_group(self, d):
        op = d.get("op")
        if op == "create":
            specs = [x for x in d.get("members") or [] if isinstance(x, dict)]
            if len(specs) < 2:
                raise Problem("Βάλε τουλάχιστον δύο server.")
            g = {"id": secrets.token_hex(5), "name": clean_name(d.get("name") or "Η ομάδα μου").replace("@", " "),
                 "secret": str(new_code()), "members": [], "made": int(time.time())}
            try:
                for x in specs:
                    invite(g, x)
            except Problem:
                for m in g["members"]:
                    let_go(m)
                raise
            with lock:
                STATE["groups"].append(g)
                save()
            return group_view(g)
        g = next((x for x in STATE["groups"] if x["id"] == d.get("id")), None)
        if not g:
            raise Problem("Δεν υπάρχει αυτή η ομάδα.")
        m = next((x for x in g["members"] if x["id"] == d.get("member")), None)
        if op == "add":
            invite(g, {"number": d.get("number")})
        elif op == "drop" and m:
            if len(g["members"]) < 3:
                raise Problem("Μια ομάδα θέλει τουλάχιστον δύο server. Σβήσε την ομάδα αν δεν τη χρειάζεσαι.")
            g["members"].remove(m)
            let_go(m)
        elif op == "delete":
            with lock:
                STATE["groups"].remove(g)
                save()
            for m in g["members"]:
                let_go(m)
            return {"ok": True}
        elif op == "code":
            g["secret"] = str(new_code())
        elif op == "set":
            if m:
                m["model"] = str(d.get("model") or "")[:200]
            if "chef" in d:
                g["chef"] = str(d["chef"] or "")[:20]
        else:
            raise Problem("Λάθος αίτημα.")
        save()
        return group_view(g)

    def admin_stop(self, d):
        run = core.runs.get(d.get("run"))
        if run and not run.done:
            core.nous_kill(run.p)
        return {"ok": True}

    def admin_load(self, d):
        """Φορτώνει ένα μοντέλο στη μνήμη για να απαντάει αμέσως, ή το βγάζει."""
        keep = options()["keep_alive"] if d.get("on") else 0
        call(direct, OLLAMA + "/api/generate", {"model": str(d.get("model") or ""), "keep_alive": keep}, timeout=600).close()
        return {"ok": True}


def limit(v):
    try:
        return max(0, min(10 ** 12, int(v or 0)))
    except (TypeError, ValueError):
        raise Problem("Το όριο είναι αριθμός.") from None


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128

    def __init__(self, at, tls=None):
        super().__init__(at, Handler)
        self.tls = tls

    def get_request(self):
        s, a = super().get_request()
        if self.tls:  # η χειραψία γίνεται στο νήμα του καθενός, ώστε ένας αργός να μη σταματάει τους άλλους
            s = self.tls.wrap_socket(s, server_side=True, do_handshake_on_connect=False)
        return s, a

    def handle_error(self, request, client_address):
        e = sys.exc_info()[1]
        if not isinstance(e, (OSError, ssl.SSLError)):
            print(f"Σφάλμα από {client_address[0]}: {type(e).__name__}: {e}", file=sys.stderr)


def main():
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Κόμβος Server", formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", nargs="?", default="run", choices=["run", "number", "new-admin", "status"])
    ap.add_argument("--host", default=os.environ.get("KOMBOS_HOST", "0.0.0.0"), help="127.0.0.1 όταν υπάρχει HTTPS proxy μπροστά")
    ap.add_argument("--port", type=int, default=int(os.environ.get("KOMBOS_PORT", 8090)))
    ap.add_argument("--url", default=os.environ.get("KOMBOS_URL", ""), help="η διεύθυνση που βλέπουν οι άλλοι, π.χ. https://ai.example.gr")
    ap.add_argument("--cert", help="αρχείο πιστοποιητικού για HTTPS")
    ap.add_argument("--key", help="κλειδί του πιστοποιητικού")
    a = ap.parse_args()
    scheme = "https" if a.cert else "http"
    if a.command == "status":
        try:
            ctx = ssl._create_unverified_context() if a.cert else None  # μόνο για τον ίδιο υπολογιστή
            with urllib.request.urlopen(f"{scheme}://127.0.0.1:{a.port}/health", timeout=5, context=ctx) as r:
                print("Τρέχει, έκδοση", json.load(r)["version"])
            return 0
        except (OSError, ValueError):
            print("Δεν τρέχει.")
            return 1
    load()
    AT.update(scheme=scheme, host=a.host, port=a.port, url=a.url.rstrip("/"))
    first = set_up()
    if a.command in ("number", "new-admin"):
        u = device()
        if a.command == "new-admin":
            u["on"] = True
            renew(u)
        print(f"Αριθμός σύνδεσης:\n{spaced(number_for(u['secret']))}")
        if a.command == "new-admin":
            print("Αν ο server τρέχει ήδη, ξεκίνα τον ξανά για να ισχύσει.")
        return 0
    core.SHARE, core.CODE, core.CFG = True, True, {"servers": {}}
    core.CONFIG, core.PROJECTS = DATA / "core.json", DATA / "projects" / "check"
    tls = None
    if a.cert:
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(a.cert, a.key)
    try:
        srv = Server((a.host, a.port), tls)
    except OSError as e:
        print(f"Η θύρα {a.port} δεν ανοίγει ({e.strerror}). Δοκίμασε: --port {a.port + 1}", file=sys.stderr)
        return 1
    print("\n  ΚΟΜΒΟΣ SERVER", VERSION, "\n  " + "-" * 56)
    print("  Ollama:            ", core.start_ollama())
    print("  Πίνακας ελέγχου:   ", base())
    if first or sys.stdout.isatty():
        print("\n  Ο ΑΡΙΘΜΟΣ ΑΥΤΟΥ ΤΟΥ SERVER\n")
        print("      " + spaced(number_for(device()["secret"])) + "\n")
        print("  Στον Κόμβο πάτα «Κόμβος Server» και βάλε αυτόν τον αριθμό. Με τον ίδιο μπαίνεις\n  και στον πίνακα ελέγχου. "
              "Όποιος τον έχει, διαχειρίζεται τον server.")
    else:
        print("  Ο αριθμός σύνδεσης: python kombos_server.py number")
    if scheme == "http" and not a.url.startswith("https"):
        print("\n  Χωρίς HTTPS μόνο για το δίκτυο του σπιτιού. Δες README για internet.")
    print("  Κλείσιμο:           Ctrl+C\n", flush=True)
    threading.Thread(target=health.loop, daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    for p in list(core.running.values()):
        core.nous_kill(p)
    print("  Έκλεισε.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
