#!/usr/bin/env python3
"""Κόμβος - όλα τα μοντέλα AI σε ένα πρόγραμμα, από τον δικό σου υπολογιστή ή server.

    python server.py            μόνο για αυτόν τον υπολογιστή
    python server.py --share    και για άλλους (με κωδικούς πρόσβασης)
    python server.py --share --code   και να τρέχουν προγράμματα Νους εδώ, μόνο με τον κωδικό διαχειριστή

Δεν χρειάζεται καμία βιβλιοθήκη, μόνο Python 3.9+. Τα τοπικά μοντέλα τρέχουν με το Ollama.
"""
import argparse
import atexit
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "config.json"
OLLAMA = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
MAX_JSON = 64 * 1024 * 1024

# Οι λίστες μοντέλων ζητούνται ζωντανά από κάθε εταιρεία, άρα τα νέα μοντέλα εμφανίζονται μόνα τους.
PROVIDERS = {
    "anthropic": {"name": "Claude", "by": "Anthropic", "url": "https://api.anthropic.com/v1",
                  "keys": "https://platform.claude.com/settings/keys"},
    "openai": {"name": "ChatGPT", "by": "OpenAI", "url": "https://api.openai.com/v1",
               "keys": "https://platform.openai.com/api-keys"},
    "gemini": {"name": "Gemini", "by": "Google",
               "url": "https://generativelanguage.googleapis.com/v1beta/openai",
               "keys": "https://aistudio.google.com/apikey"},
    "xai": {"name": "Grok", "by": "xAI", "url": "https://api.x.ai/v1", "keys": "https://console.x.ai"},
    "mistral": {"name": "Mistral", "by": "Mistral AI", "url": "https://api.mistral.ai/v1",
                "keys": "https://console.mistral.ai/api-keys"},
    "deepseek": {"name": "DeepSeek", "by": "DeepSeek", "url": "https://api.deepseek.com/v1",
                 "keys": "https://platform.deepseek.com/api_keys"},
    "openrouter": {"name": "OpenRouter", "by": "εκατοντάδες μοντέλα με ένα κλειδί",
                   "url": "https://openrouter.ai/api/v1", "keys": "https://openrouter.ai/keys"},
}
# Μοντέλα που δεν κάνουν συνομιλία μέσω chat/completions.
NOT_CHAT = re.compile(r"embed|tts|whisper|dall-e|image|imagine|realtime|audio|moderation|transcri|sora|"
                      r"davinci|babbage|instruct|deep-research|codex|-pro(?:-\d|$)|live|video|veo|ocr|robotics", re.I)

SHARE = False
CODE = False
FAR_PATHS = {"/api/status", "/api/models", "/api/chat", "/api/add", "/api/remove", "/api/upload", "/api/nous/run",
             "/api/nous/send", "/api/nous/check", "/api/nous/runs", "/api/nous/attach"}
config_lock = threading.Lock()


class Problem(Exception):
    """Σφάλμα με μήνυμα που μπορεί να διαβάσει ο χρήστης."""


# ---------------------------------------------------------------- ρυθμίσεις

def load_config():
    if CONFIG.exists():
        cfg = json.loads(CONFIG.read_text("utf-8"))
    else:
        cfg = {}
    cfg.setdefault("servers", {})
    return cfg


def save_config(cfg):
    fd, tmp = tempfile.mkstemp(dir=HERE, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CONFIG)


CFG = {"servers": {}}


# ---------------------------------------------------------------- HTTP προς τα έξω

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # να μη σταλεί ποτέ κλειδί σε άλλη διεύθυνση
        return None


class Unreachable(Problem):
    """Δεν απαντάει κανείς σε αυτή τη διεύθυνση."""


cloud = urllib.request.build_opener(NoRedirect)
direct = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)
download = urllib.request.build_opener()


def call(opener, url, body=None, headers=None, timeout=30, method=None, length=None):
    h = {"User-Agent": "Kombos/1.0", **(headers or {})}
    if isinstance(body, (dict, list)):
        body = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    if length is not None:
        h["Content-Length"] = str(length)
        h.setdefault("Content-Type", "application/octet-stream")
    req = urllib.request.Request(url, data=body, headers=h, method=method)
    try:
        return opener.open(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        raise Problem(explain(e)) from None
    except (urllib.error.URLError, OSError) as e:
        if url.startswith(OLLAMA):
            raise Problem("Το Ollama δεν τρέχει. Άνοιξέ το (ή εγκατάστησέ το από ollama.com/download) "
                          "και δοκίμασε ξανά.") from None
        host = urllib.parse.urlsplit(url).netloc
        raise Unreachable(f"Δεν μπόρεσα να συνδεθώ με {host} ({getattr(e, 'reason', e)}).") from None


# ---------------------------------------------------------------- αριθμός σύνδεσης
#
# Ένας αριθμός έχει μέσα του τα πάντα: πού βρίσκεται ο server, ποιος είναι, και το μυστικό που ανοίγει την πόρτα.
# Bits από το τέλος: έλεγχος 10, μυστικό 56, ταυτότητα 16, είδος 2, διεύθυνση. Τα 50 bits πάνω από το μυστικό
# ανακατεύονται με αυτό, ώστε δύο αριθμοί του ίδιου server να μη μοιάζουν. Το ίδιο κάνει και το web/far.js.

NUMBER_DIGITS = 35


def _mix(x):
    x = (x * 6364136223846793005 + 1442695040888963407) % 2 ** 64
    x = (x ^ x >> 29) * 0xBF58476D1CE4E5B9 % 2 ** 64
    return x >> 14


def _check(v):
    h = 7
    while v:
        h, v = (h * 31 + (v & 0xFFFF)) % 1021, v >> 16
    return h


def number_encode(url, server_id, secret):
    u = urllib.parse.urlsplit(url)
    port, ip = u.port or {"http": 80, "https": 443}[u.scheme], 0
    if u.scheme == "http" and re.fullmatch(r"\d+(\.\d+){3}", u.hostname or ""):
        for part in u.hostname.split("."):
            ip = ip << 8 | int(part)
        kind, rest = (0, ip) if port == 8090 else (1, port << 32 | ip)
    else:
        kind, rest = (2 if u.scheme == "https" else 3), int.from_bytes(b"\x01" + u.netloc.encode("idna"), "big")
    top = (rest << 18 | kind << 16 | server_id) ^ _mix(secret)
    v = top << 56 | secret
    d = str(v << 10 | _check(v))
    return d.zfill(max(NUMBER_DIGITS, -(-len(d) // 5) * 5))


def number_decode(text):
    """Επιστρέφει (διεύθυνση, ταυτότητα, μυστικό)."""
    d = re.sub(r"[\s.\-]", "", str(text))
    if not re.fullmatch(r"[0-9]+", d) or not NUMBER_DIGITS <= len(d) <= 700:
        raise Problem(f"Ο αριθμός έχει τουλάχιστον {NUMBER_DIGITS} ψηφία. Δες αν τον έβαλες ολόκληρο.")
    v = int(d)
    v, check = v >> 10, v & 1023
    if _check(v) != check:
        raise Problem("Ο αριθμός έχει λάθος σε κάποιο ψηφίο. Κοίταξέ τον ξανά.")
    secret = v & (1 << 56) - 1
    top = (v >> 56) ^ _mix(secret)
    server_id, kind, rest = top & 0xFFFF, top >> 16 & 3, top >> 18
    if kind < 2:
        port, ip = (8090, rest) if kind == 0 else (rest >> 32, rest & 0xFFFFFFFF)
        return "http://%d.%d.%d.%d:%d" % (ip >> 24 & 255, ip >> 16 & 255, ip >> 8 & 255, ip & 255, port), server_id, secret
    host = rest.to_bytes((rest.bit_length() + 7) // 8, "big")[1:].decode("ascii", "replace")
    if not re.fullmatch(r"[A-Za-z0-9.\-:\[\]]+", host):
        raise Problem("Ο αριθμός δεν είναι σωστός.")
    return ("https://" if kind == 2 else "http://") + host, server_id, secret


def spaced(number):
    return " ".join(number[i:i + 5] for i in range(0, len(number), 5))


def who_is(url, timeout=6):
    """Η ταυτότητα του server σε μια διεύθυνση, ή κενό αν δεν είναι Κόμβος Server."""
    try:
        with call(direct, url + "/health", timeout=timeout) as r:
            return str(json.loads(r.read(4000)).get("id") or "")
    except Unreachable:
        raise
    except (Problem, ValueError, AttributeError):
        return ""


def find_moved(at):
    """Το router άλλαξε τη διεύθυνση του server; Τον ψάχνει στο ίδιο δίκτυο με την ταυτότητά του."""
    m = re.fullmatch(r"http://((?:10|192\.168|172\.(?:1[6-9]|2\d|3[01]))(?:\.\d+)+)\.\d+:(\d+)", at.get("url", ""))
    if not m or not at.get("host") or time.time() - moved_at.get(at["host"], 0) < 60:
        return False
    moved_at[at["host"]] = time.time()

    def look(n):
        url = f"http://{m[1]}.{n}:{m[2]}"
        try:
            return url if who_is(url, 1.5) == at["host"] else None
        except (Problem, OSError):
            return None
    with ThreadPoolExecutor(64) as pool:
        url = next(filter(None, pool.map(look, range(1, 255))), None)
    if url and url != at["url"]:
        at["url"] = url
        return True
    return False


moved_at = {}


def remote(at, path, body=None, timeout=30, length=None, moved=None):
    """Αίτημα σε άλλον server του χρήστη. at = {"url", "code", "host"}."""
    head = {"X-Kombos": "1", "X-Code": at.get("code", ""), "Content-Type": "application/json"}

    def go():
        return call(direct, at["url"] + path, body, head, timeout, "GET" if body is None else "POST", length)
    try:
        return go()
    except Unreachable:
        if length is None and find_moved(at):
            if moved:
                moved()
            return go()
        raise Unreachable("Δεν απαντάει. Δες αν είναι ανοιχτός και στο ίδιο δίκτυο.") from None


def meet(d):
    """Βρίσκει έναν server από τον αριθμό του, ή από διεύθυνση και κωδικό. Επιστρέφει (at, status)."""
    if d.get("number"):
        url, sid, _ = number_decode(d["number"])
        at = {"url": url, "code": re.sub(r"\D", "", str(d["number"])), "host": ""}
    else:
        url, sid = str(d.get("url") or "").strip().rstrip("/"), None
        if not re.fullmatch(r"https?://[^\s/?#@]+", url):
            raise Problem("Η διεύθυνση γράφεται έτσι: http://192.168.1.10:8080 ή https://to-domain-sou.gr")
        at = {"url": url, "code": str(d.get("code") or "").strip(), "host": ""}
        if not re.fullmatch(r"[!-~]*", at["code"]):
            raise Problem("Ο κωδικός έχει λάθος χαρακτήρες.")
    try:
        at["host"] = who_is(url)
        if sid is not None and (not at["host"] or int(at["host"][-4:], 16) != sid):
            raise Problem("Σε αυτή τη διεύθυνση είναι τώρα άλλο μηχάνημα. Πάρε τον καινούριο αριθμό από τον server.")
        with remote(at, "/api/status", timeout=30) as r:
            st = json.load(r)
        if not isinstance(st, dict) or "local" not in st:
            raise ValueError
    except Unreachable:
        raise Problem("Δεν βρίσκω τον server. Δες αν είναι ανοιχτός και αν είστε στο ίδιο δίκτυο.") from None
    except ValueError:
        raise Problem("Εκεί δεν τρέχει ο Κόμβος.") from None
    except Problem as e:
        if "κωδικός πρόσβασης" in str(e):
            raise Problem("Αυτός ο αριθμός δεν ισχύει πια." if d.get("number") else "Λάθος κωδικός.") from None
        raise
    return at, st


def far_list():
    """Οι server που έχει συνδέσει ο χρήστης. Μετατρέπει και την παλιά ρύθμιση με τον έναν server."""
    if "farms" not in CFG:
        old = CFG.get("far") or {}
        CFG["farms"] = [{"id": "f0", "name": "Ο server μου", "host": "", "uid": old["url"], **old}] if old.get("url") else []
    return CFG["farms"]


def far_pick(fid):
    f = next((x for x in far_list() if x["id"] == fid), None) or (far_list()[0] if fid == "1" and far_list() else None)
    if not f:
        raise Problem("Δεν έχεις συνδέσει αυτόν τον server.")
    return f


def far_save():
    with config_lock:
        save_config(CFG)


def far_edit(d):
    op = d.get("op") or "add"
    if op == "remove":
        CFG["farms"] = [f for f in far_list() if f["id"] != d.get("id")]
        far_save()
        return {"ok": True}
    if op == "join":  # ένας server που διαχειρίζεσαι γίνεται η έδρα της ομάδας
        picked = [far_pick(i) for i in d.get("ids") or []]
        body = {"op": "create", "name": d.get("name"), "members": [{"url": f["url"], "code": f["code"]} for f in picked]}
        with remote(far_pick(d.get("home")), "/api/admin/group", json.dumps(body).encode(), 120, moved=far_save) as r:
            return {"number": json.load(r)["number"]}
    at, st = meet(d)
    uid = st.get("uid") or at["url"]
    f = next((x for x in far_list() if x["uid"] == uid), None)
    if not f:
        f = {"id": secrets.token_hex(3), "uid": uid}
    name = base = re.sub(r"\s*@\s*", " ", str(st.get("label") or urllib.parse.urlsplit(at["url"]).hostname))[:40]
    n = 1
    while any(x["name"] == name and x is not f for x in CFG["farms"]):
        n += 1
        name = f"{base} {n}"
    f.update(at, name=name, group=bool(st.get("group")))
    if not any(x is f for x in CFG["farms"]):
        CFG["farms"].append(f)
    far_save()
    return {"id": f["id"], "name": name}


def explain(e):
    raw = e.read(4000).decode("utf-8", "replace")
    msg = raw
    try:
        d = json.loads(raw)
        if isinstance(d, list) and d:
            d = d[0]
        err = d.get("error", d)
        msg = err.get("message", raw) if isinstance(err, dict) else str(err)
    except (ValueError, AttributeError):
        pass
    msg = str(msg).strip()[:400] or e.reason
    hint = {401: "Το κλειδί δεν έγινε δεκτό.", 403: "Δεν επιτρέπεται η πρόσβαση με αυτό το κλειδί.",
            402: "Δεν υπάρχει υπόλοιπο στον λογαριασμό.",
            429: "Έφτασες το όριο χρήσης ή τελείωσε το υπόλοιπο στον λογαριασμό."}.get(e.code, f"Σφάλμα {e.code}.")
    return f"{hint} {msg}"


# ---------------------------------------------------------------- πάροχοι

def provider_info(pid):
    if pid in PROVIDERS:
        return PROVIDERS[pid], cloud
    if pid in CFG["servers"]:
        return CFG["servers"][pid], direct
    raise Problem("Άγνωστος πάροχος.")


def auth_headers(pid, key):
    key = (key or "").strip()
    if not key:
        if pid in PROVIDERS:
            raise Problem(f"Για {PROVIDERS[pid]['name']} χρειάζεται το δικό σου κλειδί API.")
        return {}
    if not key.isascii() or any(c.isspace() for c in key):
        raise Problem("Το κλειδί έχει χαρακτήρες που δεν ταιριάζουν. Αντέγραψέ το ξανά.")
    if pid == "anthropic":
        return {"x-api-key": key, "anthropic-version": "2023-06-01"}
    return {"Authorization": "Bearer " + key}


def prices(m):
    """Τιμή ανά token και όριο συνομιλίας, όπου τα δίνει ο πάροχος (OpenRouter)."""
    out = {}
    try:
        p = m.get("pricing") or {}
        if float(p.get("prompt", -1)) >= 0:
            out = {"pin": float(p["prompt"]), "pout": float(p.get("completion") or 0)}
    except (TypeError, ValueError, KeyError, AttributeError):
        pass
    if isinstance(m.get("context_length"), int):
        out["ctx"] = m["context_length"]
    return out


def key_limits(key):
    with call(cloud, PROVIDERS["openrouter"]["url"] + "/key", headers=auth_headers("openrouter", key)) as r:
        d = json.load(r).get("data") or {}
    return {k: d.get(k) for k in ("limit", "limit_remaining", "usage")}


# ---------------------------------------------------------------- στατιστικά

STATS = HERE / "stats.jsonl"
stats_lock = threading.Lock()


def add_stat(event):
    """Κάθε γραμμή είναι μια απάντηση, ή συμπλήρωμα (βαθμός, ψήφος) με το ίδιο id. Δεν γράφεται κείμενο."""
    keep = ("id", "t", "p", "m", "n", "k", "ms", "ft", "in", "out", "est", "cost", "ok", "stop", "score", "vote", "v")
    e = {k: event[k] for k in keep if isinstance(event.get(k), (str, int, float))}
    if not e.get("id") or len(json.dumps(e)) > 2000:
        raise Problem("Λάθος στατιστικό.")
    with stats_lock, open(STATS, "a", encoding="utf-8") as f:
        f.write(json.dumps(e, ensure_ascii=False) + "\n")


def read_stats():
    rows, budget = {}, 0
    with stats_lock:
        text = STATS.read_text("utf-8") if STATS.exists() else ""
    for line in text.splitlines():
        try:
            e = json.loads(line)
            if e["id"] == "budget":
                budget = e.get("v", 0)
            else:
                rows.setdefault(e["id"], {}).update(e)
        except (ValueError, KeyError, TypeError):
            continue
    return {"events": [e for e in rows.values() if e.get("m")][-5000:], "budget": budget}


def list_models(pid, key):
    info, opener = provider_info(pid)
    if pid == "openrouter":  # η λίστα του είναι δημόσια, άρα το κλειδί ελέγχεται χωριστά
        try:
            call(opener, info["url"] + "/key", headers=auth_headers(pid, key)).close()
        except Problem as e:
            if str(e).startswith("Το κλειδί"):
                raise
    url = info["url"] + "/models" + ("?limit=1000" if pid == "anthropic" else "")
    with call(opener, url, headers=auth_headers(pid, key)) as r:
        rows = json.load(r).get("data") or []
    out = []
    for m in rows:
        mid = str(m.get("id", "")).removeprefix("models/")
        if not mid or (pid in PROVIDERS and pid != "openrouter" and NOT_CHAT.search(mid)):
            continue
        out.append({"id": mid, "name": m.get("display_name") or m.get("name") or mid,
                    "created": m.get("created") if isinstance(m.get("created"), int) else 0, **prices(m)})
    if pid == "openai":
        out.sort(key=lambda m: -m["created"])
    for m in out:
        del m["created"]
    return out


def local_models():
    with call(direct, OLLAMA + "/api/tags", timeout=4) as r:
        rows = json.load(r).get("models") or []
    return sorted(({"id": m["name"], "name": m["name"], "size": m.get("size", 0)} for m in rows),
                  key=lambda m: m["id"])


def clean_messages(raw):
    msgs = []
    for m in raw if isinstance(raw, list) else []:
        if m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str) and m["content"].strip():
            msgs.append({"role": m["role"], "content": m["content"]})
    if not msgs or msgs[-1]["role"] != "user":
        raise Problem("Δεν υπάρχει μήνυμα για αποστολή.")
    return msgs


def sse(resp):
    for line in resp:
        line = line.strip()
        if line.startswith(b"data:"):
            data = line[5:].strip()
            if data == b"[DONE]":
                return
            if data:
                yield json.loads(data)


def chat(req):
    """Δίνει κομμάτια: {"t": κείμενο}, {"think": 1}, {"note": μήνυμα}, {"usage": {...}}."""
    pid, model, msgs = req.get("provider"), str(req.get("model") or ""), clean_messages(req.get("messages"))
    if not model:
        raise Problem("Διάλεξε πρώτα μοντέλο.")

    if pid == "local":
        with call(direct, OLLAMA + "/api/chat", {"model": model, "messages": msgs, "stream": True},
                  timeout=900) as r:
            for line in r:
                d = json.loads(line)
                if d.get("error"):
                    raise Problem(d["error"])
                m = d.get("message") or {}
                if m.get("content"):
                    yield {"t": m["content"]}
                elif m.get("thinking"):
                    yield {"think": 1}
                if d.get("done"):
                    yield {"usage": {"in": d.get("prompt_eval_count", 0), "out": d.get("eval_count", 0)}}
                if d.get("done_reason") == "length":
                    yield {"note": "Η απάντηση κόπηκε γιατί έφτασε το όριο μήκους."}
        return

    info, opener = provider_info(pid)
    headers = auth_headers(pid, req.get("key"))
    if pid == "anthropic":
        seen_in = 0
        body = {"model": model, "max_tokens": 8192, "messages": msgs, "stream": True}
        with call(opener, info["url"] + "/messages", body, headers, timeout=600) as r:
            for d in sse(r):
                kind = d.get("type")
                use = (d.get("message") or {}).get("usage") if kind == "message_start" else d.get("usage")
                if use:
                    seen_in = use.get("input_tokens") or seen_in
                    yield {"usage": {"in": seen_in, "out": use.get("output_tokens", 0)}}
                if kind == "error":
                    raise Problem(d.get("error", {}).get("message", "Άγνωστο σφάλμα."))
                delta = d.get("delta") or {}
                if delta.get("type") == "text_delta":
                    yield {"t": delta["text"]}
                elif delta.get("type") == "thinking_delta":
                    yield {"think": 1}
                if delta.get("stop_reason") == "max_tokens":
                    yield {"note": "Η απάντηση κόπηκε γιατί έφτασε το όριο μήκους."}
        return

    body = {"model": model, "messages": msgs, "stream": True}
    if pid == "openrouter":
        body["usage"] = {"include": True}
    elif pid in ("openai", "gemini", "xai", "deepseek"):
        body["stream_options"] = {"include_usage": True}
    with call(opener, info["url"] + "/chat/completions", body, headers, timeout=600) as r:
        for d in sse(r):
            if d.get("error"):
                err = d["error"]
                raise Problem(err.get("message", "Άγνωστο σφάλμα.") if isinstance(err, dict) else str(err))
            if d.get("usage"):
                u = d["usage"]
                use = {"in": u.get("prompt_tokens") or 0, "out": u.get("completion_tokens") or 0}
                if isinstance(u.get("cost"), (int, float)):
                    use["cost"] = u["cost"]
                yield {"usage": use}
            for c in d.get("choices") or []:
                delta = c.get("delta") or {}
                if delta.get("content"):
                    yield {"t": delta["content"]}
                elif delta.get("reasoning_content") or delta.get("reasoning"):
                    yield {"think": 1}
                if c.get("finish_reason") == "length":
                    yield {"note": "Η απάντηση κόπηκε γιατί έφτασε το όριο μήκους."}


# ---------------------------------------------------------------- προσθήκη μοντέλων

def classify(link):
    """Από ό,τι επικολλήσει ο χρήστης -> (είδος, τιμή)."""
    s = link.strip().strip("\"'")
    s = re.sub(r"^ollama\s+(run|pull)\s+", "", s).strip()
    if not s:
        raise Problem("Βάλε ένα link ή όνομα μοντέλου.")
    if re.match(r"^(www\.)?(huggingface\.co|hf\.co|ollama\.com)/", s):
        s = "https://" + s
    if not re.match(r"^https?://", s, re.I):
        if re.fullmatch(r"[\w.\-]+(/[\w.\-]+)*(:[\w.\-]+)?", s, re.A):
            return "pull", s
        raise Problem("Δεν αναγνωρίζω αυτό το link ή όνομα.")
    u = urllib.parse.urlsplit(s)
    host = (u.hostname or "").lower().removeprefix("www.")
    parts = [urllib.parse.unquote(p) for p in u.path.split("/") if p]
    if host in ("huggingface.co", "hf.co"):
        if len(parts) < 2 or parts[0] in ("datasets", "spaces", "models"):
            raise Problem("Χρειάζομαι το link ενός συγκεκριμένου μοντέλου, π.χ. huggingface.co/χρήστης/μοντέλο-GGUF.")
        name = f"hf.co/{parts[0]}/{parts[1]}"
        if parts[-1].lower().endswith(".gguf"):
            name += ":" + parts[-1]
        return "pull", name
    if host == "ollama.com":
        if len(parts) >= 2:
            return "pull", parts[1] if parts[0] == "library" else "/".join(parts[:2])
        raise Problem("Χρειάζομαι το link ενός συγκεκριμένου μοντέλου από το ollama.com/library.")
    if host in ("claude.ai", "chatgpt.com", "gemini.google.com", "grok.com", "x.ai"):
        raise Problem("Αυτό το μοντέλο δεν κατεβαίνει. Σύνδεσέ το με κλειδί API από τους «Λογαριασμούς».")
    if u.path.lower().endswith(".gguf"):
        return "file", s
    return "server", s


def pull(name):
    with call(direct, OLLAMA + "/api/pull", {"model": name, "stream": True}, timeout=1800) as r:
        for line in r:
            d = json.loads(line)
            if d.get("error"):
                raise Problem("Δεν κατέβηκε: " + d["error"])
            yield {"status": "Κατεβαίνει το " + name if d.get("total") else d.get("status", ""),
                   "done_bytes": d.get("completed", 0), "total": d.get("total", 0)}
    yield {"ok": f"Έτοιμο: {name}", "provider": "local", "model": name}


def model_name(filename):
    base = re.sub(r"\.gguf$", "", os.path.basename(filename.replace("\\", "/")), flags=re.I).lower()
    return re.sub(r"[^a-z0-9._-]+", "-", base).strip("-._")[:60] or "montelo"


class Part:
    """Διαβάζει ακριβώς τόσα bytes από μια σύνδεση που μένει ανοιχτή."""

    def __init__(self, src, left):
        self.src, self.left = src, left

    def read(self, n=-1):
        data = self.src.read(min(self.left, n if n and n > 0 else self.left))
        self.left -= len(data)
        return data


def spool(src, total, tick=None):
    """Γράφει το αρχείο στον δίσκο και υπολογίζει το sha256."""
    if total and shutil.disk_usage(tempfile.gettempdir()).free < total * 1.05:
        raise Problem("Δεν υπάρχει αρκετός χώρος στον δίσκο για αυτό το μοντέλο.")
    f = tempfile.NamedTemporaryFile(prefix="kombos-", suffix=".gguf", delete=False)
    sha, got = hashlib.sha256(), 0
    try:
        with f:
            while not total or got < total:
                chunk = src.read(min(1 << 20, total - got) if total else 1 << 20)
                if not chunk:
                    break
                if got == 0 and chunk[:4] != b"GGUF":
                    raise Problem("Αυτό δεν είναι αρχείο GGUF. Μόνο μοντέλα .gguf μπορούν να τρέξουν έτσι.")
                f.write(chunk)
                sha.update(chunk)
                got += len(chunk)
                if tick:
                    tick(got)
        if got == 0 or (total and got < total):
            raise Problem("Το αρχείο δεν έφτασε ολόκληρο.")
        return f.name, sha.hexdigest(), got
    except BaseException:
        os.unlink(f.name)
        raise


def register(path, digest, size, filename):
    """Δίνει ένα αρχείο GGUF στο Ollama."""
    name = model_name(filename)
    blob = f"{OLLAMA}/api/blobs/sha256:{digest}"
    try:
        direct.open(urllib.request.Request(blob, method="HEAD"), timeout=30).close()  # το έχει ήδη
    except (urllib.error.URLError, OSError):
        with open(path, "rb") as f:
            call(direct, blob, f, method="POST", length=size, timeout=1800).close()
    body = {"model": name, "files": {"model.gguf": "sha256:" + digest}, "stream": True}
    with call(direct, OLLAMA + "/api/create", body, timeout=1800) as r:
        for line in r:
            d = json.loads(line)
            if d.get("error"):
                raise Problem("Το Ollama δεν δέχτηκε το μοντέλο: " + d["error"])
    return {"ok": f"Έτοιμο: {name}", "provider": "local", "model": name + ":latest"}


def add_file_link(url):
    local_models()  # αν δεν τρέχει το Ollama, σταμάτα πριν το μεγάλο κατέβασμα
    with call(download, url, timeout=120) as r:
        total = int(r.headers.get("Content-Length") or 0)
        state, box = {"got": 0}, {}

        def work():
            try:
                box["file"] = spool(r, total, lambda n: state.update(got=n))
            except Exception as e:  # μεταφέρεται στο κύριο νήμα
                box["err"] = e

        t = threading.Thread(target=work, daemon=True)
        t.start()
        try:
            while t.is_alive():
                yield {"status": "Κατεβαίνει το αρχείο", "done_bytes": state["got"], "total": total}
                t.join(0.5)
        except GeneratorExit:
            r.close()
            t.join(5)
            if "file" in box:
                os.unlink(box["file"][0])
            raise
    if "err" in box:
        raise box["err"] if isinstance(box["err"], Problem) else Problem(f"Το κατέβασμα απέτυχε: {box['err']}")
    path, digest, size = box["file"]
    try:
        yield {"status": "Το ετοιμάζει το Ollama"}
        yield register(path, digest, size, urllib.parse.unquote(urllib.parse.urlsplit(url).path))
    finally:
        os.unlink(path)


def add_server(url):
    u = urllib.parse.urlsplit(url)
    base = urllib.parse.urlunsplit((u.scheme, u.netloc.rpartition("@")[2], u.path.rstrip("/"), "", ""))
    base = re.sub(r"/(chat/completions|models)$", "", base)
    yield {"status": f"Ψάχνω για μοντέλα στο {u.netloc}"}
    for cand in dict.fromkeys([base, base + "/v1"]):
        req = urllib.request.Request(cand + "/models", headers={"User-Agent": "Kombos/1.0"})
        try:
            with direct.open(req, timeout=8) as r:
                ok = isinstance(json.loads(r.read(5_000_000)).get("data"), list)
        except urllib.error.HTTPError as e:
            ok = e.code == 401 and cand.endswith("/v1")
        except (OSError, ValueError, AttributeError):
            ok = False
        if ok:
            pid = "srv-" + hashlib.sha256(cand.encode()).hexdigest()[:8]
            with config_lock:
                CFG["servers"][pid] = {"name": u.netloc, "by": "δικός σου server", "url": cand}
                save_config(CFG)
            yield {"ok": f"Συνδέθηκε ο server {u.netloc}", "provider": pid}
            return
    raise Problem("Δεν βρήκα μοντέλο σε αυτό το link. Δουλεύουν links από Hugging Face (GGUF), Ollama, "
                  "αρχεία .gguf και servers συμβατοί με OpenAI (LM Studio, vLLM, llama.cpp).")


def add_link(link):
    kind, value = classify(link)
    return {"pull": pull, "file": add_file_link, "server": add_server}[kind](value)


def remove(pid, model):
    if pid == "local":
        call(direct, OLLAMA + "/api/delete", {"model": model}, method="DELETE").close()
    elif pid in CFG["servers"]:
        with config_lock:
            CFG["servers"].pop(pid, None)
            save_config(CFG)
    else:
        raise Problem("Αυτό δεν μπορεί να αφαιρεθεί.")


# ---------------------------------------------------------------- γλώσσα Νους

PROJECTS, LIBRARY = HERE / "projects", HERE / "library"
running = {}


def nous_process(cwd=None, env=None):
    cwd = cwd or PROJECTS
    cwd.mkdir(parents=True, exist_ok=True)
    flags = {"creationflags": 0x08000000} if os.name == "nt" else {"start_new_session": True}
    return subprocess.Popen([sys.executable, "-X", "utf8", str(HERE / "nous.py"), "--bridge"], cwd=cwd, env=env, encoding="utf-8",
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **flags)


def nous_kill(p):
    """Κλείνει το πρόγραμμα μαζί με ό,τι άνοιξε, π.χ. το Claude Code."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, creationflags=0x08000000)
    else:
        try:
            os.killpg(p.pid, 9)
        except OSError:
            pass
    p.kill()


def library_name(name):
    name = str(name).strip()
    if not re.fullmatch(r"[\w][\w .-]{0,59}", name) or name.endswith("."):
        raise Problem("Το όνομα θέλει γράμματα, αριθμούς, παύλες ή κενά, ως 60 χαρακτήρες.")
    return name


def library_file(kind, name):
    if kind not in ("skills", "plugins"):
        raise Problem("Λάθος αίτημα.")
    return LIBRARY / kind / (library_name(name) + (".md" if kind == "skills" else ".nous"))


def library(d):
    op = d.get("op")
    if op == "save":
        text = str(d.get("text") or "")
        if len(text) > 1_000_000:
            raise Problem("Πολύ μεγάλο αρχείο.")
        f = library_file(d.get("kind"), d.get("name"))
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, "utf-8")
    elif op == "delete":
        library_file(d.get("kind"), d.get("name")).unlink(missing_ok=True)
    return {k: {unicodedata.normalize("NFC", p.stem): p.read_text("utf-8", "replace") for p in sorted((LIBRARY / k).glob("*" + e))}
            for k, e in (("skills", ".md"), ("plugins", ".nous"))}


def fetch_text(url):
    """Κατεβάζει ένα skill ή plugin από δημόσιο link, χωρίς να στέλνει τίποτα δικό σου."""
    u = urllib.parse.urlsplit(str(url))
    if u.scheme != "https" or not u.hostname or u.username:
        raise Problem("Το link πρέπει να αρχίζει με https.")
    with call(download, urllib.parse.quote(url, safe=":/?&=%#@+,;~!$'()*[]"), timeout=30) as r:
        data = r.read(2_000_001)
    if len(data) > 2_000_000:
        raise Problem("Πολύ μεγάλο αρχείο.")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise Problem("Αυτό το link δεν είναι αρχείο κειμένου. Κατέβασέ το και σύρε το εδώ.") from None


def nous_say(p, msg):
    try:
        p.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
        p.stdin.flush()
    except (OSError, ValueError):
        raise Problem("Το πρόγραμμα έχει κλείσει.") from None


class Run:
    """Ένα πρόγραμμα που τρέχει. Κρατάει ό,τι βγάζει, ώστε να μπορείς να φύγεις και να γυρίσεις να το δεις."""

    def __init__(self, p, owner="", name="", keep=False, seconds=0):
        self.p, self.owner, self.name, self.keep = p, owner, str(name)[:80], keep
        self.events, self.base, self.done, self.started = [], 0, False, time.time()
        self.cond, self.last = threading.Condition(), None
        threading.Thread(target=self.read, daemon=True).start()
        if seconds:
            threading.Thread(target=self.limit, args=(seconds,), daemon=True).start()

    def read(self):
        for line in self.p.stdout:  # noqa: B007
            try:
                m = json.loads(line)
            except ValueError:
                m = None
            self.add(m if isinstance(m, dict) and "t" in m else {"t": "print", "s": line})
        self.p.wait()
        with self.cond:
            self.done = True
            self.cond.notify_all()

    def add(self, m):
        with self.cond:
            if m.get("t") == "train":
                self.last = m
            self.events.append(m)
            if m.get("t") == "done":  # το πρόγραμμα τελείωσε, η διεργασία κλείνει σε λίγο
                self.done = True
            if len(self.events) > 6000:  # τα πολύ παλιά φεύγουν, η τελευταία πρόοδος μένει
                cut = len(self.events) - 4000
                self.events, self.base = self.events[cut:], self.base + cut
            self.cond.notify_all()

    def limit(self, seconds):
        time.sleep(seconds)
        if not self.done:
            self.add({"t": "error", "msg": f"Ο server σταμάτησε το πρόγραμμα μετά από {seconds // 60} λεπτά.", "line": 0})
            nous_kill(self.p)

    def info(self, rid):
        return {"run": rid, "name": self.name, "started": int(self.started), "done": self.done, "train": self.last,
                "keep": self.keep}


runs = {}


def dist_env(d, env=None):
    """Οι ρυθμίσεις για εκπαίδευση σε πολλά μηχανήματα μαζί, αν τις ζήτησε ο Κόμβος."""
    d = d if isinstance(d, dict) else {}
    if not d:
        return env
    try:
        v = {"NOUS_MASTER": str(d["master"]), "NOUS_PORT": int(d["port"]), "NOUS_WORLD": int(d["world"]),
             "NOUS_OFFSET": int(d["offset"]), "NOUS_NODE": int(d["node"]), "NOUS_NODES": int(d["nodes"])}
    except (KeyError, TypeError, ValueError):
        raise Problem("Λάθος ρυθμίσεις για πολλά μηχανήματα.") from None
    if not re.fullmatch(r"[\w.\-:\[\]]{1,100}", v["NOUS_MASTER"]) or not 1024 <= v["NOUS_PORT"] < 65000 or \
            not 0 <= v["NOUS_NODE"] < v["NOUS_NODES"] <= 1024 or not 0 <= v["NOUS_OFFSET"] < v["NOUS_WORLD"] <= 65536:
        raise Problem("Λάθος ρυθμίσεις για πολλά μηχανήματα.")
    return {**(env if env is not None else os.environ), **{k: str(x) for k, x in v.items()}}


def save_data_files(files, cwd):
    """Τα κείμενα που έριξες στο «Εκπαίδευσε» μπαίνουν στο δεδομένα_μου/Όνομα/, δίπλα στο πρόγραμμα."""
    if not files:
        return
    if not isinstance(files, dict) or len(files) > 500:
        raise Problem("Λάθος αίτημα.")
    for name, text in files.items():
        parts = str(name).replace("\\", "/").split("/")
        ok = (len(parts) == 3 and parts[0] in ("δεδομένα_μου", "my_data") and re.fullmatch(r"[\w]{1,40}", parts[1])
              and re.fullmatch(r"[\w][\w .()-]{0,120}\.(txt|md|jsonl|json|csv)", parts[2], re.I) and isinstance(text, str))
        if not ok:
            raise Problem(f"Δεν δέχομαι το αρχείο «{parts[-1][:60]}». Μόνο .txt, .md, .jsonl, .json και .csv.")
        folder = (cwd or PROJECTS) / parts[0] / parts[1]
        folder.mkdir(parents=True, exist_ok=True)
        (folder / parts[2]).write_text(text, "utf-8")


def nous_run(code, lib, cwd=None, env=None, seconds=0, keep=False, name="", owner="", files=None, safe=False):
    """Ξεκινάει ένα πρόγραμμα. Με keep συνεχίζει και όταν κλείσει η σελίδα, π.χ. για μια μεγάλη εκπαίδευση."""
    save_data_files(files, cwd)
    p, rid = nous_process(cwd, env), os.urandom(12).hex()
    run = Run(p, owner, name, keep, seconds)
    running[rid], runs[rid] = p, run
    nous_say(p, {"code": code, "library": lib, "safe": bool(safe)})
    finished = [k for k, r in runs.items() if r.done]
    for k in finished[:-20]:  # κρατάει τα 20 τελευταία που τελείωσαν
        runs.pop(k, None)
    return follow(rid)


def follow(rid, start=0):
    """Ό,τι βγάζει ένα πρόγραμμα, από την αρχή, και μετά ζωντανά. Αν κλείσει η σελίδα και δεν είναι keep, το σταματάει."""
    run = runs[rid]
    i = start
    try:
        yield {"run": rid, "name": run.name, "keep": run.keep}
        while True:
            with run.cond:
                if i >= run.base + len(run.events) and not run.done:
                    run.cond.wait(5)
                i = max(i, run.base)
                new = run.events[i - run.base:]
                over = run.done and not new
            if over:
                return
            if not new:
                yield {"t": "alive"}
            for m in new:
                i += 1
                yield m
    finally:
        if not run.keep or run.done:
            if not run.done:
                nous_kill(run.p)
            running.pop(rid, None)
            if not run.keep:
                runs.pop(rid, None)


def nous_check(code, lib, env=None):
    p = nous_process(None, env)
    try:
        out, _ = p.communicate(json.dumps({"code": code, "check": True, "library": lib}) + "\n", timeout=30)
        return json.loads(out.splitlines()[-1])
    except (subprocess.TimeoutExpired, ValueError, IndexError):
        raise Problem("Ο compiler δεν απάντησε.") from None
    finally:
        p.kill()


# ---------------------------------------------------------------- web server

class Handler(BaseHTTPRequestHandler):
    server_version = "Kombos"
    sys_version = ""

    def log_message(self, *a):  # τίποτα από συνομιλίες ή κλειδιά στην οθόνη
        pass

    def role(self):
        if not SHARE:
            return "admin"
        given = self.headers.get("X-Code", "").encode("latin-1", "replace")
        for who in ("admin", "user"):
            if hmac.compare_digest(given, CFG[who + "_code"].encode()):
                return who
        return None

    def guard(self, admin=False):
        """Έλεγχος πρόσβασης. Επιστρέφει True αν προχωράμε."""
        if not self.host_ok():
            self.reply({"error": "Μη επιτρεπτή διεύθυνση."}, 403)
        elif self.headers.get("X-Kombos") != "1":  # άλλες ιστοσελίδες δεν μπορούν να βάλουν αυτό το header
            self.reply({"error": "Μη επιτρεπτό αίτημα."}, 403)
        elif (who := self.role()) is None:
            time.sleep(0.5)
            self.reply({"error": "Χρειάζεται κωδικός πρόσβασης.", "code": True}, 401)
        elif admin and who != "admin":
            self.reply({"error": "Μόνο ο διαχειριστής μπορεί να προσθέσει ή να αφαιρέσει μοντέλα."}, 403)
        else:
            return True
        return False

    def host_ok(self):
        if SHARE:
            return True
        host = re.sub(r":\d+$", "", self.headers.get("Host", ""))
        return host in ("localhost", "127.0.0.1")

    def head(self, status, ctype, length=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        cdn = " https://cdn.jsdelivr.net" if SHARE else ""  # εκεί η Νους τρέχει με την Python του browser
        extra = f" 'unsafe-eval' blob:{cdn}" if SHARE else ""
        raw = " https://raw.githubusercontent.com" if SHARE else ""
        self.send_header("Content-Security-Policy",
                         f"default-src 'none'; script-src 'unsafe-inline'{extra}; style-src 'unsafe-inline'; "
                         f"worker-src blob:; connect-src 'self'{cdn}{raw}; img-src data:; base-uri 'none'; form-action 'none'")
        if SHARE and self.path.startswith(("/api/", "/v1/", "/health")):
            self.send_header("Access-Control-Allow-Origin", "*")
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.end_headers()

    def do_OPTIONS(self):
        """Ο Κόμβος ενός άλλου υπολογιστή ρωτάει αν μπορεί να συνδεθεί. Η πρόσβαση ελέγχεται με τον κωδικό."""
        self.send_response(204 if SHARE else 403)
        if SHARE:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "X-Kombos, X-Code, Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Access-Control-Max-Age", "600")
        self.end_headers()

    def far(self, path):
        """Προωθεί το αίτημα στον server που διάλεξε ο χρήστης."""
        at = far_pick(self.headers.get("X-Far"))
        n = int(self.headers.get("Content-Length") or 0)
        if self.command == "GET":
            r = remote(at, self.path, moved=far_save)
        elif path == "/api/upload":
            r = remote(at, self.path, Part(self.rfile, n), 3600, n)
        else:
            r = remote(at, self.path, self.rfile.read(min(n, MAX_JSON)), 3600, moved=far_save)
        with r:
            self.head(200, r.headers.get("Content-Type", "application/json"))
            try:
                while chunk := r.read1(65536):
                    self.wfile.write(chunk)
                    self.wfile.flush()
            except OSError:
                pass  # έκλεισε η σελίδα ή η σύνδεση

    def reply(self, obj, status=200):
        data = json.dumps(obj, ensure_ascii=False).encode()
        self.head(status, "application/json; charset=utf-8", len(data))
        self.wfile.write(data)

    def stream(self, gen):
        self.head(200, "application/x-ndjson; charset=utf-8")

        def send(obj):
            self.wfile.write(json.dumps(obj, ensure_ascii=False).encode() + b"\n")
            self.wfile.flush()
        try:
            try:
                for item in gen:
                    send(item)
                send({"end": 1})
            except Problem as e:
                send({"error": str(e)})
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                raise
            except Exception as e:
                send({"error": f"Διακόπηκε η σύνδεση ({type(e).__name__})."})
        except OSError:
            pass  # ο χρήστης πάτησε διακοπή ή έκλεισε τη σελίδα
        finally:
            if hasattr(gen, "close"):
                gen.close()

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_JSON:
            raise Problem("Πολύ μεγάλο αίτημα.")
        try:
            d = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            d = None
        if not isinstance(d, dict):
            raise Problem("Λάθος αίτημα.")
        return d

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if path == "/":
            if not self.host_ok():
                return self.reply({"error": "Μη επιτρεπτή διεύθυνση."}, 403)
            page = (HERE / "web" / "index.html").read_bytes()
            self.head(200, "text/html; charset=utf-8", len(page))
            self.wfile.write(page)
        elif path == "/api/status":
            if not self.guard():
                return
            if not SHARE and self.headers.get("X-Far"):
                try:
                    return self.far(path)
                except Problem as e:
                    return self.reply({"error": str(e)}, 400)
            try:
                models, up = local_models(), True
            except (Problem, ValueError):
                models, up = [], False
            provs = [{"id": k, "name": v["name"], "by": v["by"], "keys": v.get("keys", ""),
                      "custom": k not in PROVIDERS} for k, v in [*PROVIDERS.items(), *CFG["servers"].items()]]
            self.reply({"role": self.role(), "share": SHARE, "ollama": up, "local": models, "providers": provs,
                        "nous": not SHARE or (CODE and self.role() == "admin"), "farms": [] if SHARE else [{**{k: f.get(k) for k in ("id", "name", "group")},
                                                         "host_name": urllib.parse.urlsplit(f.get("url", "")).hostname or ""} for f in far_list()]})
        elif path == "/api/stats":
            if self.guard():
                # όταν μπαίνουν πολλοί, τα στατιστικά του καθενός μένουν στον browser του
                self.reply({"events": [], "budget": 0} if SHARE else read_stats())
        else:
            self.reply({"error": "Δεν βρέθηκε."}, 404)

    def do_POST(self):
        u = urllib.parse.urlsplit(self.path)
        if u.path not in ("/api/models", "/api/chat", "/api/add", "/api/remove", "/api/upload",
                          "/api/limits", "/api/stats", "/api/nous/run", "/api/nous/send", "/api/nous/check",
                          "/api/nous/library", "/api/nous/fetch", "/api/nous/runs", "/api/nous/attach", "/api/far"):
            return self.reply({"error": "Δεν βρέθηκε."}, 404)
        if not self.guard(admin=u.path in ("/api/add", "/api/remove", "/api/upload")):
            return
        try:
            if not SHARE and self.headers.get("X-Far") and u.path in FAR_PATHS:
                return self.far(u.path)
            if u.path == "/api/upload":
                return self.upload(urllib.parse.parse_qs(u.query).get("name", ["model.gguf"])[0])
            d = self.body()
            if u.path.startswith("/api/nous/"):
                allowed = not SHARE or (CODE and self.role() == "admin" and u.path.split("/")[-1] in ("run", "send", "check", "runs", "attach"))
                if not allowed:  # τρέχει κώδικα σε αυτόν τον υπολογιστή, άρα μόνο για τον διαχειριστή και μόνο με --code
                    raise Problem("Αυτός ο server δεν τρέχει προγράμματα. Ξεκίνα τον με --share --code και βάλε τον κωδικό "
                                  "διαχειριστή.")
                if u.path.endswith("/run"):
                    return self.stream(nous_run(str(d.get("code") or ""), d.get("library") or {}, env=dist_env(d.get("dist")),
                                                keep=bool(d.get("keep")), name=d.get("name") or "", files=d.get("files"), safe=bool(d.get("safe"))))
                if u.path.endswith("runs"):
                    return self.reply({"runs": [r.info(k) for k, r in list(runs.items()) if r.keep]})
                if u.path.endswith("attach"):
                    if d.get("run") not in runs:
                        raise Problem("Το πρόγραμμα έχει κλείσει.")
                    return self.stream(follow(d["run"]))
                if u.path.endswith("check"):
                    return self.reply(nous_check(str(d.get("code") or ""), d.get("library") or {}))
                if u.path.endswith("library"):
                    return self.reply(library(d))
                if u.path.endswith("fetch"):
                    return self.reply({"text": fetch_text(str(d.get("url") or ""))})
                p = running.get(d.get("run"))
                if not p:
                    raise Problem("Το πρόγραμμα έχει κλείσει.")
                if (d.get("msg") or {}).get("t") == "stop":
                    nous_kill(p)
                    return self.reply({"ok": True})
                nous_say(p, d.get("msg") or {})
                return self.reply({"ok": True})
            if u.path == "/api/far":
                if SHARE:
                    raise Problem("Αυτή η ρύθμιση γίνεται στον δικό σου υπολογιστή.")
                return self.reply(far_edit(d))
            if u.path == "/api/models":
                self.reply({"models": list_models(d.get("provider"), d.get("key"))})
            elif u.path == "/api/limits":
                self.reply(key_limits(d.get("key")))
            elif u.path == "/api/stats":
                if not SHARE:
                    add_stat(d.get("event") if isinstance(d.get("event"), dict) else {})
                self.reply({"ok": True})
            elif u.path == "/api/chat":
                self.stream(chat(d))
            elif u.path == "/api/add":
                self.stream(add_link(str(d.get("link") or "")))
            else:
                remove(d.get("provider"), str(d.get("model") or ""))
                self.reply({"ok": True})
        except Problem as e:
            self.reply({"error": str(e)}, 400)
        except OSError:
            pass

    def upload(self, name):
        total = int(self.headers.get("Content-Length") or 0)
        if not total:
            raise Problem("Άδειο αρχείο.")
        local_models()
        path, digest, size = spool(self.rfile, total)
        try:
            self.reply(register(path, digest, size, name))
        finally:
            os.unlink(path)


# ---------------------------------------------------------------- εκκίνηση

def start_ollama():
    try:
        local_models()
        return "τρέχει"
    except (Problem, ValueError):
        pass
    exe = shutil.which("ollama")
    if not exe and os.name == "nt":
        guess = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Ollama/ollama.exe"
        exe = str(guess) if guess.exists() else None
    if not exe or "OLLAMA_URL" in os.environ:
        return "δεν βρέθηκε (ollama.com/download)"
    flags = {"creationflags": 0x08000000} if os.name == "nt" else {}
    p = subprocess.Popen([exe, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **flags)
    atexit.register(p.terminate)
    for _ in range(30):
        time.sleep(0.5)
        try:
            local_models()
            return "ξεκίνησε"
        except (Problem, ValueError):
            pass
    return "δεν ξεκίνησε"


def lan_ip():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))
            return s.getsockname()[0]
        except OSError:
            return "IP-του-server"


def main():
    global SHARE, CODE, CFG
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Κόμβος: όλα τα μοντέλα AI σε ένα πρόγραμμα")
    ap.add_argument("--share", action="store_true", help="πρόσβαση και από άλλους, με κωδικούς")
    ap.add_argument("--code", action="store_true", help="με --share: ο διαχειριστής τρέχει προγράμματα Νους εδώ")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--no-browser", action="store_true", help="να μην ανοίξει ο browser")
    a = ap.parse_args()
    SHARE, CODE, CFG = a.share, a.share and a.code, load_config()
    if SHARE and not (CFG.get("admin_code") and CFG.get("user_code")):
        CFG["admin_code"], CFG["user_code"] = secrets.token_urlsafe(12), secrets.token_urlsafe(9)
        save_config(CFG)
    try:
        srv = ThreadingHTTPServer(("0.0.0.0" if SHARE else "127.0.0.1", a.port), Handler)
    except OSError:
        sys.exit(f"Η θύρα {a.port} χρησιμοποιείται ήδη. Δοκίμασε: python server.py --port {a.port + 1}")
    srv.daemon_threads = True
    print("\n  ΚΟΜΒΟΣ\n  " + "-" * 46)
    print("  Ollama:          ", start_ollama())
    print(f"  Άνοιξε:           http://localhost:{a.port}")
    if SHARE:
        print(f"  Για τους άλλους:  http://{lan_ip()}:{a.port}")
        print("  Κωδικός χρηστών: ", CFG["user_code"])
        print("  Κωδικός δικός σου:", CFG["admin_code"], "(προσθέτει/αφαιρεί μοντέλα)")
        if CODE:
            print("  Προγράμματα Νους: τρέχουν εδώ, μόνο με τον δικό σου κωδικό")
        print("  Για πρόσβαση από το internet βάλε HTTPS μπροστά (δες README).")
    print("  Κλείσιμο:         Ctrl+C\n", flush=True)
    if not a.no_browser:
        threading.Timer(0.5, webbrowser.open, [f"http://localhost:{a.port}"]).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("  Έκλεισε.")


if __name__ == "__main__":
    main()
