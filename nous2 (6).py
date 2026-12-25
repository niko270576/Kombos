"""Νους 2: μεγάλα μοντέλα AI από το μηδέν, με PyTorch, σε κάθε κάρτα γραφικών.

Ένα πρόγραμμα γίνεται Νους 2 όταν η πρώτη του γραμμή γράφει «νους 2». Όλα τα υπόλοιπα της Νους δουλεύουν όπως πριν.

    μοντέλο Βοηθός:
        μέγεθος "μεσαίο"                      # ή αρχιτεκτονική layers=12, dim=768, heads=12
    εκπαίδευσε Βοηθός, κείμενα("βιβλία/"), steps=2000
    τύπωσε Βοηθός.write("Μια φορά κι έναν καιρό")
    εξαγωγή Βοηθός                             # μπαίνει στη λίστα του Κόμβου

Η αρχιτεκτονική είναι ίδια με των ανοιχτών μεγάλων μοντέλων (RMSNorm, RoPE, SwiGLU, GQA, προαιρετικά Mixture of Experts),
ώστε το Ollama και ο Κόμβος Server να τα τρέχουν χωρίς μετατροπή.
"""
import hashlib
import heapq
import json
import math
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import nous
from nous import NousError

os.environ.setdefault("TORCH_CPP_LOG_LEVEL", "ERROR")  # χωρίς τεχνικές προειδοποιήσεις στην οθόνη
try:
    import torch
    import torch.nn as nn
    import torch.nn.functional as F
except ImportError:
    torch = None

VERSION = "2.0"
WHERE = {"cuda": "σε κάρτα NVIDIA", "rocm": "σε κάρτα AMD", "xpu": "σε κάρτα Intel", "mps": "στην κάρτα του Mac",
         "directml": "σε κάρτα γραφικών (DirectML)", "cpu": "στον επεξεργαστή"}
KINDS = {"cuda": "NVIDIA", "rocm": "AMD", "xpu": "Intel", "mps": "Apple", "directml": "DirectML", "cpu": "επεξεργαστής"}
END, USER, ASSISTANT, SYSTEM = "<|end|>", "<|user|>", "<|assistant|>", "<|system|>"
SPECIALS = [END, USER, ASSISTANT, SYSTEM]


SEP = "," if nous.LANG == "el" else "."  # δεκαδικά: 1,5 στα ελληνικά, 1.5 στα αγγλικά


def say(*a):
    print(*a, flush=True)


def need_torch():
    if torch is None:
        raise NousError("Η Νους 2 θέλει το PyTorch, που δεν είναι εγκατεστημένο εδώ. Τρέξε μία φορά το πρόγραμμα:\n"
                        "    νους 2\n    εγκατάσταση()\n"
                        "Βρίσκει την κάρτα γραφικών σου και βάζει τη σωστή έκδοση.")
    return torch


def num(n, digits=1):
    """1234567 -> 1,2 εκατ."""
    for size, word in ((1e12, "τρισ."), (1e9, "δισ."), (1e6, "εκατ."), (1e3, "χιλ.")):
        if abs(n) >= size:
            return f"{n / size:.{digits}f}".replace(".", SEP) + " " + word
    return str(int(n))


def gb(b):
    if b >= 2 ** 40:
        return f"{b / 2 ** 40:.1f}".replace(".", SEP) + " TB"
    if b < 2 ** 20:
        return f"{max(1, round(b / 1024))} KB"
    if b < 2 ** 30:
        return f"{max(1, round(b / 2 ** 20))} MB"
    return f"{b / 2 ** 30:.1f}".replace(".", SEP) + " GB"


def dec(x, d=3):
    return f"{x:.{d}f}".replace(".", SEP)


def thousands(n):
    return f"{int(n):,}".replace(",", "." if SEP == "," else ",")


def span(sec):
    if sec < 90:
        return "1 δευτερόλεπτο" if round(sec) <= 1 else f"{round(sec)} δευτερόλεπτα"
    if sec < 5400:
        return f"{round(sec / 60)} λεπτά"
    if sec < 172800:
        return f"{sec / 3600:.1f}".replace(".", SEP) + " ώρες"
    if sec < 3e6:
        return f"{round(sec / 86400)} μέρες"
    if sec < 6.3e7:
        return f"{sec / 2.6e6:.1f}".replace(".", SEP) + " μήνες"
    return num(sec / 3.15e7, 0) + " χρόνια"


def slug(name):
    """Όνομα για αρχεία και για το Ollama: λατινικά, μικρά, χωρίς κενά."""
    table = dict(zip("αβγδεζηθικλμνξοπρστυφχψωάέήίόύώϊϋΐΰς",
                     ["a", "v", "g", "d", "e", "z", "i", "th", "i", "k", "l", "m", "n", "x", "o", "p", "r", "s", "t", "y", "f",
                      "ch", "ps", "o", "a", "e", "i", "i", "o", "y", "o", "i", "y", "i", "y", "s"]))
    s = "".join(table.get(c, c) for c in str(name).lower())
    s = re.sub(r"[^a-z0-9._-]+", "-", s).strip("-.")
    return s or "montelo"


# ==================================================================== 1. ΚΑΡΤΕΣ ΓΡΑΦΙΚΩΝ

def ram():
    try:
        if os.name == "nt":
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                    (n, ctypes.c_ulonglong) for n in ("total", "avail", "a", "b", "c", "d", "e")]
            s = Status(length=ctypes.sizeof(Status))
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s))
            return s.total
        if sys.platform == "darwin":
            return int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True).stdout)
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (OSError, ValueError, AttributeError):
        return 8 * 2 ** 30


def find_devices():
    """Όλες οι κάρτες που βλέπει το PyTorch, από την καλύτερη: [{"kind", "dev", "name", "memory"}]."""
    t = need_torch()
    out = []
    if t.cuda.is_available():
        kind = "rocm" if getattr(t.version, "hip", None) else "cuda"
        for i in range(t.cuda.device_count()):
            p = t.cuda.get_device_properties(i)
            out.append({"kind": kind, "dev": f"cuda:{i}", "name": p.name, "memory": p.total_memory})
    elif hasattr(t, "xpu") and t.xpu.is_available():
        for i in range(t.xpu.device_count()):
            p = t.xpu.get_device_properties(i)
            out.append({"kind": "xpu", "dev": f"xpu:{i}", "name": p.name, "memory": p.total_memory})
    elif getattr(t.backends, "mps", None) is not None and t.backends.mps.is_available():
        out.append({"kind": "mps", "dev": "mps", "name": "Apple " + (platform.machine() or "GPU"), "memory": int(ram() * .7)})
    else:
        try:
            import torch_directml as dml
            for i in range(dml.device_count()):
                out.append({"kind": "directml", "dev": f"dml:{i}", "name": dml.device_name(i), "memory": 0})
        except ImportError:
            pass
    if not out:
        out.append({"kind": "cpu", "dev": "cpu", "name": platform.processor() or platform.machine() or "Επεξεργαστής",
                    "memory": ram()})
    return out


def torch_device(dev):
    if dev.startswith("dml:"):
        import torch_directml as dml
        return dml.device(int(dev[4:]))
    return torch.device(dev)


def devices():
    """Τυπώνει και επιστρέφει τις κάρτες αυτού του μηχανήματος."""
    rows = find_devices()
    for d in rows:
        mem = f", {gb(d['memory'])}" if d["memory"] else ""
        say(f"{KINDS[d['kind']]}: {d['name']}{mem}")
    if rows[0]["kind"] == "cpu":
        say("Δεν βρήκα κάρτα γραφικών. Η εκπαίδευση τρέχει στον επεξεργαστή, που είναι πολύ πιο αργός.")
    return rows


def local_count():
    """Για την εκπαίδευση σε πολλά μηχανήματα: πόσες κάρτες και τι είδους έχει αυτό εδώ."""
    rows = find_devices()
    return {"kind": rows[0]["kind"], "count": len(rows) if rows[0]["kind"] in ("cuda", "rocm", "xpu") else 1,
            "names": [d["name"] for d in rows], "memory": rows[0]["memory"]}


def what_gpu():
    """Ποια κάρτα έχει το μηχάνημα, χωρίς PyTorch."""
    found = set()
    if shutil.which("nvidia-smi"):
        found.add("nvidia")
    try:
        if os.name == "nt":
            r = subprocess.run(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_VideoController).Name"],
                               capture_output=True, text=True, timeout=30, creationflags=0x08000000)
            names = r.stdout.lower()
        elif sys.platform == "darwin":
            return {"apple"}
        else:
            names = subprocess.run(["sh", "-c", "lspci 2>/dev/null | grep -Ei 'vga|3d|display'"], capture_output=True,
                                   text=True, timeout=20).stdout.lower()
            if os.path.exists("/dev/kfd") or shutil.which("rocminfo"):
                found.add("amd")
        for key, words in (("nvidia", ("nvidia", "geforce", "quadro", "rtx", "tesla")), ("amd", ("amd", "radeon")),
                           ("intel", ("arc", "intel(r) graphics", "iris xe"))):
            if any(w in names for w in words):
                found.add(key)
    except (OSError, subprocess.SubprocessError):
        pass
    return found


def install(what="βασικά"):
    """Βάζει το σωστό PyTorch για την κάρτα αυτού του μηχανήματος. what="όλα" βάζει και ό,τι χρειάζονται τα έτοιμα μοντέλα."""
    gpu, win = what_gpu(), os.name == "nt"
    pt = "https://download.pytorch.org/whl/"
    if "nvidia" in gpu:
        label, tries = "κάρτα NVIDIA", ([["torch", "--index-url", pt + v] for v in ("cu130", "cu128", "cu126")] if win else [["torch"]])
    elif "amd" in gpu and not win:
        label, tries = "κάρτα AMD με ROCm", [["torch", "--index-url", pt + v] for v in ("rocm7.2", "rocm7.1", "rocm7.0", "rocm6.4")]
    elif "intel" in gpu:
        label, tries = "κάρτα Intel", [["torch", "--index-url", pt + "xpu"], ["torch-directml"]]
    elif "apple" in gpu:
        label, tries = "Mac με Apple Silicon", [["torch"]]
    elif win and gpu:
        label, tries = "κάρτα γραφικών μέσω DirectML", [["torch-directml"]]
    else:
        label, tries = "χωρίς κάρτα γραφικών, στον επεξεργαστή", [["torch", "--index-url", pt + "cpu"], ["torch"]]
    say(f"Βρήκα: {label}.")
    extra = ["numpy", "tokenizers", "regex"] + (["transformers", "safetensors", "accelerate", "datasets", "huggingface_hub"]
                                                if what in ("όλα", "all") else [])

    def pip(args):
        cmd = [sys.executable, "-m", "pip", "install", "--upgrade", *args]
        say("$ pip install " + " ".join(args))
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
        text = []
        for line in p.stdout:
            text.append(line)
            if line.startswith(("Collecting", "Successfully", "ERROR")) or "Downloading" in line and "MB" in line:
                say("  " + line.strip()[:160])
        if p.wait() and "externally-managed" in "".join(text):
            say("Η Python του συστήματος δεν αφήνει εγκαταστάσεις. Τα βάζω μόνο για τον λογαριασμό σου.")
            return pip([*args, "--user", "--break-system-packages"])
        return p.returncode == 0
    if not any(pip(t) for t in tries):
        raise NousError("Η εγκατάσταση του PyTorch δεν πέτυχε. Δες τα μηνύματα από πάνω, ή διάλεξε εντολή από το pytorch.org.")
    pip(extra)
    r = subprocess.run([sys.executable, "-c", "import torch; print(torch.__version__)"], capture_output=True, text=True)
    if r.returncode:
        raise NousError("Το PyTorch μπήκε αλλά δεν ανοίγει: " + r.stderr.strip()[-300:])
    say(f"Έτοιμο: PyTorch {r.stdout.strip()}. Ξανάτρεξε το πρόγραμμά σου.")


# ==================================================================== 2. TOKENIZER

def byte_map():
    """Κάθε byte γίνεται ένας ορατός χαρακτήρας, όπως στο GPT-2, ώστε το Ollama να διαβάζει τα ίδια tokens."""
    bs = [*range(ord("!"), ord("~") + 1), *range(ord("¡"), ord("¬") + 1), *range(ord("®"), ord("ÿ") + 1)]
    cs, n = bs[:], 0
    for b in range(256):
        if b not in bs:
            bs.append(b)
            cs.append(256 + n)
            n += 1
    return dict(zip(bs, map(chr, cs)))


B2U = byte_map()
U2B = {v: k for k, v in B2U.items()}
try:
    import regex
    SPLIT = regex.compile(r"""'s|'t|'re|'ve|'m|'ll|'d| ?\p{L}+| ?\p{N}+| ?[^\s\p{L}\p{N}]+|\s+(?!\S)|\s+""")
except ImportError:
    SPLIT = re.compile(r"""'s|'t|'re|'ve|'m|'ll|'d| ?[^\W\d_]+| ?\d+| ?(?:[^\s\w]|_)+|\s+(?!\S)|\s+""")
SPECIAL_RE = re.compile("(" + "|".join(map(re.escape, SPECIALS)) + ")")


class Tokenizer:
    """Byte-level BPE. Μαθαίνει από τα δεδομένα σου ποια κομμάτια λέξεων αξίζουν δικό τους αριθμό."""

    def __init__(self, tokens, merges):
        self.tokens, self.merges = list(tokens), [tuple(m) for m in merges]
        for s in SPECIALS:
            if s not in self.tokens:
                self.tokens.append(s)
        self.ids = {t: i for i, t in enumerate(self.tokens)}
        self.ranks = {m: i for i, m in enumerate(self.merges)}
        self.special = {self.ids[s] for s in SPECIALS}
        self.end, self.cache, self._fast = self.ids[END], {}, None

    def __len__(self):
        return len(self.tokens)

    @property
    def hash(self):
        return hashlib.sha1(json.dumps([self.tokens, self.merges], ensure_ascii=False).encode()).hexdigest()[:16]

    def to_json(self):
        return {"tokens": self.tokens, "merges": [" ".join(m) for m in self.merges]}

    @classmethod
    def from_json(cls, d):
        return cls(d["tokens"], [m.split(" ") for m in d["merges"]])

    # -- εκμάθηση
    @classmethod
    def train(cls, texts, size, limit=200_000_000):
        size = max(300, int(size)) - len(SPECIALS)
        try:
            return cls.train_fast(texts, size, limit)
        except ImportError:
            return cls.train_python(texts, size, min(limit, 20_000_000))

    @staticmethod
    def sample(texts, limit):
        got = 0
        for t in texts:
            if got >= limit:
                return
            t = SPECIAL_RE.sub(" ", t[:limit - got])
            got += len(t)
            yield t

    @classmethod
    def train_fast(cls, texts, size, limit):
        from tokenizers import Tokenizer as Fast, models, pre_tokenizers, trainers
        tk = Fast(models.BPE())
        tk.pre_tokenizer = pre_tokenizers.ByteLevel(add_prefix_space=False, use_regex=True)
        trainer = trainers.BpeTrainer(vocab_size=size, min_frequency=2, show_progress=False, special_tokens=[],
                                      initial_alphabet=pre_tokenizers.ByteLevel.alphabet())
        tk.train_from_iterator(cls.sample(texts, limit), trainer=trainer)
        m = json.loads(tk.to_str())["model"]
        tokens = [t for t, _ in sorted(m["vocab"].items(), key=lambda kv: kv[1])]
        merges = [x.split(" ") if isinstance(x, str) else x for x in m["merges"]]
        return cls(tokens, merges)

    @classmethod
    def train_python(cls, texts, size, limit):
        words = Counter()
        for t in cls.sample(texts, limit):
            words.update("".join(B2U[b] for b in w.encode("utf-8")) for w in SPLIT.findall(t))
        vocab = [B2U[b] for b in range(256)]
        seqs, freq = [list(w) for w in words], list(words.values())
        stats, where = defaultdict(int), defaultdict(set)
        for i, s in enumerate(seqs):
            for p in zip(s, s[1:]):
                stats[p] += freq[i]
                where[p].add(i)
        heap = [(-c, p) for p, c in stats.items()]
        heapq.heapify(heap)
        merges = []
        while len(vocab) < size and heap:
            c, p = heapq.heappop(heap)
            if -c != stats.get(p, 0):
                continue
            if -c < 2:
                break
            merges.append(p)
            joined = p[0] + p[1]
            vocab.append(joined)
            touched = set()
            for i in list(where[p]):
                s, f = seqs[i], freq[i]
                for q in zip(s, s[1:]):
                    stats[q] -= f
                    touched.add(q)
                j, new = 0, []
                while j < len(s):
                    if j < len(s) - 1 and s[j] == p[0] and s[j + 1] == p[1]:
                        new.append(joined)
                        j += 2
                    else:
                        new.append(s[j])
                        j += 1
                seqs[i] = new
                for q in zip(new, new[1:]):
                    stats[q] += f
                    where[q].add(i)
                    touched.add(q)
            stats.pop(p, None)
            where.pop(p, None)
            for q in touched:
                if stats.get(q, 0) > 0:
                    heapq.heappush(heap, (-stats[q], q))
        return cls(vocab, merges)

    # -- χρήση
    def fast(self):
        if self._fast is None:
            try:
                from tokenizers import Tokenizer as Fast, models, pre_tokenizers, decoders, AddedToken
                bpe = models.BPE(vocab={t: i for i, t in enumerate(self.tokens) if i not in self.special},
                                 merges=self.merges)
                tk = Fast(bpe)
                tk.pre_tokenizer = pre_tokenizers.ByteLevel(add_prefix_space=False, use_regex=True)
                tk.decoder = decoders.ByteLevel()
                tk.add_special_tokens([AddedToken(s, special=True) for s in SPECIALS])
                ok = all(tk.token_to_id(s) == self.ids[s] for s in SPECIALS)
                self._fast = tk if ok else False
            except (ImportError, Exception):
                self._fast = False
        return self._fast

    def bpe(self, word):
        if word in self.cache:
            return self.cache[word]
        parts = list(word)
        while len(parts) > 1:
            best = min(((self.ranks.get(p, 1e18), i) for i, p in enumerate(zip(parts, parts[1:]))), default=(1e18, 0))
            if best[0] == 1e18:
                break
            i = best[1]
            a, b = parts[i], parts[i + 1]
            out, j = [], 0
            while j < len(parts):
                if j < len(parts) - 1 and parts[j] == a and parts[j + 1] == b:
                    out.append(a + b)
                    j += 2
                else:
                    out.append(parts[j])
                    j += 1
            parts = out
        ids = [self.ids[x] for x in parts]
        if len(self.cache) < 500_000:
            self.cache[word] = ids
        return ids

    def encode(self, text):
        f = self.fast()
        if f:
            return f.encode(text).ids
        out = []
        for chunk in SPECIAL_RE.split(text):
            if chunk in self.ids and chunk in SPECIALS:
                out.append(self.ids[chunk])
                continue
            for w in SPLIT.findall(chunk):
                out += self.bpe("".join(B2U[b] for b in w.encode("utf-8")))
        return out

    def encode_many(self, texts):
        f = self.fast()
        return [e.ids for e in f.encode_batch(texts)] if f else [self.encode(t) for t in texts]

    def decode(self, ids, specials=False):
        text, out = [], []
        for i in ids:
            t = self.tokens[int(i)]
            if int(i) in self.special:
                if text:
                    out.append(bytes(U2B.get(c, 63) for c in "".join(text)).decode("utf-8", "replace"))
                    text = []
                if specials:
                    out.append(t)
            else:
                text.append(t)
        if text:
            out.append(bytes(U2B.get(c, 63) for c in "".join(text)).decode("utf-8", "replace"))
        return "".join(out)

    def chat_ids(self, messages, open_reply=False):
        """Μια συζήτηση σε tokens, με 1 στη μάσκα όπου μαθαίνει (οι απαντήσεις του βοηθού)."""
        ids, mask = [], []
        for m in messages:
            tag = {"system": SYSTEM, "user": USER}.get(m["role"], ASSISTANT)
            head, body = [self.ids[tag]], self.encode(m["content"]) + [self.end]
            ids += head + body
            mask += [0] * len(head) + [int(tag == ASSISTANT)] * len(body)
        if open_reply:
            ids.append(self.ids[ASSISTANT])
            mask.append(0)
        return ids, mask


class HFTokenizer:
    """Ο tokenizer ενός έτοιμου μοντέλου, με την ίδια μορφή με τον δικό μας."""

    def __init__(self, tk):
        self.tk = tk
        self.end = tk.eos_token_id if tk.eos_token_id is not None else 0
        self.hash = hashlib.sha1((tk.name_or_path + str(len(tk))).encode()).hexdigest()[:16]

    def __len__(self):
        return len(self.tk)

    def encode(self, text):
        return self.tk.encode(text, add_special_tokens=False)

    def encode_many(self, texts):
        return [self.encode(t) for t in texts]

    def decode(self, ids, specials=False):
        return self.tk.decode(ids, skip_special_tokens=not specials)

    def render(self, messages, reply):
        if self.tk.chat_template:
            r = self.tk.apply_chat_template(messages, tokenize=True, add_generation_prompt=reply)
            return list(r["input_ids"] if isinstance(r, dict) or hasattr(r, "keys") else r)
        text = "".join(("System: " if m["role"] == "system" else "User: " if m["role"] == "user" else "Assistant: ") +
                       m["content"] + "\n" for m in messages) + ("Assistant: " if reply else "")
        return self.encode(text)

    def chat_ids(self, messages, open_reply=False):
        full = self.render(messages, open_reply)
        mask = [0] * len(full)
        for i, m in enumerate(messages):
            if m["role"] == "assistant":
                a, b = len(self.render(messages[:i], True)), len(self.render(messages[:i + 1], False))
                for j in range(a, min(b, len(mask))):
                    mask[j] = 1
        if not self.tk.chat_template:
            full, mask = full + [self.end], mask + [1]
        return full, mask


# ==================================================================== 3. ΔΕΔΟΜΕΝΑ

ROLE = {"user": "user", "human": "user", "χρήστης": "user", "assistant": "assistant", "gpt": "assistant", "bot": "assistant",
        "model": "assistant", "βοηθός": "assistant", "system": "system", "σύστημα": "system"}
PAIRS = (("prompt", "response"), ("prompt", "completion"), ("instruction", "output"), ("question", "answer"),
         ("ερώτηση", "απάντηση"), ("input", "output"), ("q", "a"))


def as_chat(row):
    """Μια συζήτηση σε κοινή μορφή, από όποια μορφή κι αν έρχεται. None αν δεν είναι συζήτηση."""
    if isinstance(row, list):
        row = {"messages": row}
    if not isinstance(row, dict):
        return None
    msgs = row.get("messages") or row.get("conversations") or row.get("μηνύματα")
    if isinstance(msgs, list):
        out = []
        for m in msgs:
            if isinstance(m, dict):
                role = ROLE.get(str(m.get("role") or m.get("from") or "").lower())
                text = m.get("content") if m.get("content") is not None else m.get("value")
                if role and isinstance(text, str):
                    out.append({"role": role, "content": text})
        return out if any(m["role"] == "assistant" for m in out) else None
    for q, a in PAIRS:
        if isinstance(row.get(q), str) and isinstance(row.get(a), str):
            ask = row[q] + ("\n\n" + row["input"] if q == "instruction" and row.get("input") else "")
            out = [{"role": "user", "content": ask}, {"role": "assistant", "content": row[a]}]
            if isinstance(row.get("system"), str) and row["system"]:
                out.insert(0, {"role": "system", "content": row["system"]})
            return out
    return None


class Data:
    """Δεδομένα εκπαίδευσης: κείμενα, συζητήσεις, ή σύνολα από το Hugging Face. Ενώνονται με +."""

    def __init__(self, parts):
        self.parts = list(parts)

    def __add__(self, other):
        return Data(self.parts + other.parts)

    def __repr__(self):
        return f"<δεδομένα: {len(self.parts)} πηγές>"

    def key(self):
        h = hashlib.sha1()
        for p in self.parts:
            if p[0] == "rows":
                h.update(json.dumps(p[1], ensure_ascii=False, default=str).encode())
            elif p[0] == "text":
                h.update(p[1].encode())
            elif p[0] == "path":
                for f in files_in(p[1]):
                    st = f.stat()
                    h.update(f"{f}{st.st_size}{st.st_mtime}".encode())
            else:
                h.update(repr(p).encode())
        return h.hexdigest()[:16]

    def docs(self):
        """('text', κείμενο) ή ('chat', μηνύματα), ένα ένα."""
        for p in self.parts:
            if p[0] == "text":
                yield "text", p[1]
            elif p[0] == "rows":
                for r in p[1]:
                    c = as_chat(r)
                    if c:
                        yield "chat", c
                    elif isinstance(r, str):
                        yield "text", r
                    elif isinstance(r, dict) and isinstance(r.get("text"), str):
                        yield "text", r["text"]
            elif p[0] == "path":
                for f in files_in(p[1]):
                    yield from read_file(f)
            elif p[0] == "hf":
                yield from hf_rows(*p[1:])

    def texts(self):
        for kind, d in self.docs():
            yield d if kind == "text" else "\n".join(m["content"] for m in d)


def files_in(path):
    p = Path(path)
    if p.is_file():
        return [p]
    return sorted(f for f in p.rglob("*") if f.is_file() and f.suffix.lower() in (".txt", ".md", ".text", ".jsonl", ".json", ".csv"))


def read_file(f):
    if f.suffix.lower() in (".jsonl", ".json"):
        text = f.read_text("utf-8", "replace")
        try:
            rows = json.loads(text) if f.suffix.lower() == ".json" else None
        except ValueError:
            rows = None
        lines = rows if isinstance(rows, list) else (json.loads(x) for x in text.splitlines() if x.strip())
        for r in lines:
            c = as_chat(r)
            if c:
                yield "chat", c
            elif isinstance(r, dict) and isinstance(r.get("text"), str):
                yield "text", r["text"]
            elif isinstance(r, str):
                yield "text", r
        return
    if f.suffix.lower() == ".csv":
        import csv
        with open(f, encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                c = as_chat(row)
                yield ("chat", c) if c else ("text", " ".join(str(v) for v in row.values() if v))
        return
    with open(f, encoding="utf-8", errors="replace") as fh:
        while True:
            chunk = fh.read(4_000_000)
            if not chunk:
                return
            yield "text", chunk + fh.readline()


def hf_rows(name, column, split, limit, config):
    try:
        from datasets import load_dataset
    except ImportError:
        raise NousError("Για δεδομένα από το Hugging Face χρειάζεται η βιβλιοθήκη datasets. Τρέξε μία φορά: εγκατάσταση(\"όλα\")") from None
    rows = load_dataset(name, config, split=split, streaming=True)
    for i, r in enumerate(rows):
        if limit and i >= limit:
            return
        c = as_chat(r)
        if c:
            yield "chat", c
        elif isinstance(r.get(column), str):
            yield "text", r[column]


def texts(*sources):
    """κείμενα("φάκελος/"), κείμενα("αρχείο.txt"), κείμενα("σκέτο κείμενο"), κείμενα(["ένα", "δύο"])"""
    parts = []
    for s in sources:
        if isinstance(s, Data):
            parts += s.parts
        elif isinstance(s, (list, tuple)):
            parts.append(("rows", list(s)))
        elif isinstance(s, str) and len(s) < 1000 and "\n" not in s and _exists(s):
            parts.append(("path", str(Path(s).resolve())))
        elif isinstance(s, str) and len(s) < 300 and "\n" not in s and re.search(r"[\\/]|\.(txt|md|jsonl?|csv)$", s):
            if node() > 0:  # στα υπόλοιπα μηχανήματα τα δεδομένα έρχονται από το πρώτο
                continue
            raise NousError(f"Δεν βρέθηκε το «{s}». Τα αρχεία μπαίνουν δίπλα στο πρόγραμμα ή με όλη τη διαδρομή.")
        else:
            parts.append(("text", str(s)))
    return Data(parts)


def _exists(s):
    try:
        return Path(s).exists()
    except (OSError, ValueError):  # πολύ μεγάλο όνομα: είναι σκέτο κείμενο
        return False


def chats(*sources):
    """συνομιλίες("αρχείο.jsonl") ή συνομιλίες([{"ερώτηση": "...", "απάντηση": "..."}])"""
    d = texts(*sources)
    if node() == 0 and not any(k == "chat" for k, _ in _first(d.docs(), 50)):
        raise NousError("Δεν βρήκα συζητήσεις. Κάθε γραμμή θέλει π.χ. {\"ερώτηση\": \"...\", \"απάντηση\": \"...\"} "
                        "ή {\"messages\": [{\"role\": \"user\", \"content\": \"...\"}, ...]}.")
    return d


def _first(it, n):
    out = []
    for x in it:
        out.append(x)
        if len(out) >= n:
            break
    return out


def hf_data(name, column="text", split="train", limit=None, config=None):
    """Ένα σύνολο δεδομένων από το Hugging Face, π.χ. hf_δεδομένα("roneneldan/TinyStories", limit=100000)"""
    return Data([("hf", str(name), column, split, limit, config)])


# Έτοιμα δεδομένα με ελεύθερη άδεια, για να ξεκινάς χωρίς να ψάχνεις.
READY = {
    "βικιπαίδεια": ("wikimedia/wikipedia", "20231101.el", "text", 20000,
                    "Η ελληνική Βικιπαίδεια, περίπου 227 χιλ. άρθρα", "CC BY-SA: αν μοιραστείς το μοντέλο, γράψε ότι έμαθε από τη Βικιπαίδεια."),
    "ιστός": ("HuggingFaceFW/fineweb-2", "ell_Grek", "text", 50000,
              "Ελληνικές ιστοσελίδες, καθαρισμένες (FineWeb 2)", "ODC-By: ελεύθερη χρήση, με αναφορά στην πηγή."),
    "κοινό_κτήμα": ("HPLT/HPLT2.0_cleaned", "ell_Grek", "text", 50000,
                    "Ελληνικά κείμενα από το internet (HPLT 2.0)", "CC0: ελεύθερα για κάθε χρήση."),
    "wikipedia-en": ("wikimedia/wikipedia", "20231101.en", "text", 20000,
                     "Η αγγλική Βικιπαίδεια", "CC BY-SA: αν μοιραστείς το μοντέλο, γράψε ότι έμαθε από τη Βικιπαίδεια."),
    "ιστορίες-en": ("roneneldan/TinyStories", None, "text", 100000,
                    "Απλές αγγλικές ιστορίες για παιδιά, ιδανικές για μικρά μοντέλα", "CDLA-Sharing: ελεύθερη χρήση, μοιράζεσαι με την ίδια άδεια."),
}
READY_EN = {"wikipedia": "βικιπαίδεια", "wikipedia-el": "βικιπαίδεια", "web": "ιστός", "public": "κοινό_κτήμα",
            "stories-en": "ιστορίες-en", "tinystories": "ιστορίες-en", "βικιπαιδεια": "βικιπαίδεια", "ιστος": "ιστός",
            "κοινο_κτημα": "κοινό_κτήμα", "ιστοριες-en": "ιστορίες-en"}


READY_SHOW = {"βικιπαίδεια": "wikipedia", "ιστός": "web", "κοινό_κτήμα": "public", "ιστορίες-en": "stories-en", "wikipedia-en": "wikipedia-en"}


def ready_name(k):
    return READY_SHOW[k] if nous.LANG == "en" else k


def ready_data(name=None, limit=None):
    """Έτοιμα δεδομένα με ελεύθερη άδεια: έτοιμα_δεδομένα("βικιπαίδεια"). Χωρίς όνομα δείχνει τη λίστα."""
    if name is None:
        for k, (repo, conf, col, lim, what, lic) in READY.items():
            say(f"  {ready_name(k):14} {what}. Άδεια {lic}")
        return [ready_name(k) for k in READY]
    key = READY_EN.get(str(name).strip().lower(), str(name).strip().lower())
    if key not in READY:
        raise NousError(f"Δεν ξέρω τα δεδομένα «{name}». Υπάρχουν: " + ", ".join(map(ready_name, READY)) + ".")
    repo, conf, col, lim, what, lic = READY[key]
    if node() == 0:
        say(f"{what}. Άδεια {lic}")
    return Data([("hf", repo, col, "train", limit or lim, conf)])


def folder_name(kind):
    return {"μοντέλα": "models", "δεδομένα": "data"}[kind] if nous.LANG == "en" else kind


def make_data(topic, count=100, using=None, language=None, file=None):
    """Ένα άλλο AI (π.χ. το Claude) γράφει παραδείγματα ερωτήσεων και απαντήσεων για να μάθει το δικό σου."""
    language = language or ("English" if nous.LANG == "en" else "ελληνικά")
    path = Path(file or Path(folder_name("δεδομένα")) / (slug(topic)[:50] + ".jsonl"))
    path.parent.mkdir(parents=True, exist_ok=True)
    if node() > 0:  # τα δεδομένα έρχονται από το πρώτο μηχάνημα
        return Data([("path", str(path.resolve()))]) if path.exists() else Data([])
    rows = [json.loads(x) for x in path.read_text("utf-8").splitlines() if x.strip()] if path.exists() else []
    seen = {r.get("ερώτηση") for r in rows}
    tries = 0
    while len(rows) < count and tries < count // 5 + 10:
        tries += 1
        n = min(10, count - len(rows))
        known = "; ".join(list(seen)[-15:]) if seen else ""
        prompt = (f"Γράψε {n} διαφορετικά παραδείγματα για να εκπαιδευτεί ένα μοντέλο AI στο θέμα: {topic}.\n"
                  f"Κάθε παράδειγμα είναι μια ερώτηση ενός χρήστη και η καλύτερη απάντηση ενός βοηθού, στα {language}.\n"
                  "Κάνε τις ερωτήσεις ποικίλες: απλές και δύσκολες, σύντομες και μεγάλες.\n" +
                  (f"Μην επαναλάβεις αυτές: {known}\n" if known else "") +
                  "Απάντησε ΜΟΝΟ με λίστα JSON: [{\"ερώτηση\": \"...\", \"απάντηση\": \"...\"}]")
        text = nous.RT.ask(prompt, using=using)
        try:
            got = nous.find_json(text)
        except (ValueError, TypeError):
            continue
        with open(path, "a", encoding="utf-8") as f:
            for r in got if isinstance(got, list) else []:
                if len(rows) >= count:
                    break
                if isinstance(r, dict) and r.get("ερώτηση") and r.get("απάντηση") and r["ερώτηση"] not in seen:
                    seen.add(r["ερώτηση"])
                    rows.append(r)
                    f.write(json.dumps({"ερώτηση": str(r["ερώτηση"]), "απάντηση": str(r["απάντηση"])}, ensure_ascii=False) + "\n")
        say(f"Παραδείγματα: {len(rows)} από {count}")
    if not rows:
        raise NousError("Το AI δεν έγραψε παραδείγματα. Δες αν είναι συνδεδεμένο ένα μοντέλο στον Κόμβο.")
    return Data([("path", str(path.resolve()))])


def tokenize(data, tok, folder):
    """Τα δεδομένα σε tokens, σε αρχείο στον δίσκο ώστε να χωράνε όσο μεγάλα κι αν είναι. Γίνεται μία φορά."""
    import numpy as np
    folder = Path(folder) / "tokens"
    folder.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha1((data.key() + tok.hash).encode()).hexdigest()[:16]
    meta, binf, maskf = folder / f"{key}.json", folder / f"{key}.bin", folder / f"{key}.mask"
    dtype = np.uint16 if len(tok) < 65535 else np.uint32
    if meta.exists():
        m = json.loads(meta.read_text())
        arr = np.memmap(binf, dtype=dtype, mode="r", shape=(m["count"],))
        return arr, (np.memmap(maskf, dtype=np.uint8, mode="r", shape=(m["count"],)) if m["mask"] else None)
    for old in folder.glob("*"):
        old.unlink()
    count, chat, t0, last = 0, False, time.time(), time.time()
    with open(binf, "wb") as fb, open(maskf, "wb") as fm:
        batch = []

        def flush():
            nonlocal count, chat
            texts_ = [d for k, d in batch if k == "text"]
            done = iter(tok.encode_many(texts_)) if texts_ else iter(())
            for k, d in batch:
                if k == "text":
                    ids = next(done) + [tok.end]
                    mask = [1] * len(ids)
                else:
                    ids, mask = tok.chat_ids(d)
                    chat = True
                np.asarray(ids, dtype=dtype).tofile(fb)
                np.asarray(mask, dtype=np.uint8).tofile(fm)
                count += len(ids)
            batch.clear()
        for doc in data.docs():
            batch.append(doc)
            if len(batch) >= 256:
                flush()
                if time.time() - last > 5:
                    last = time.time()
                    say(f"Ετοιμάζω τα δεδομένα: {num(count)} tokens ως τώρα")
        flush()
    if count < 2:
        raise NousError("Τα δεδομένα είναι άδεια.")
    if not chat:
        maskf.unlink()
    meta.write_text(json.dumps({"count": count, "mask": chat}))
    if time.time() - t0 > 5:
        say(f"Τα δεδομένα έγιναν {num(count)} tokens.")
    return tokenize(data, tok, folder.parent)


# ==================================================================== 4. ΑΡΧΙΤΕΚΤΟΝΙΚΗ

PRESETS = {  # layers, dim, heads, kv_heads, hidden, context, vocab
    "μικροσκοπικό": (4, 256, 4, 4, 768, 512, 4096),
    "μικρό": (8, 512, 8, 4, 1536, 1024, 16000),
    "μεσαίο": (12, 768, 12, 4, 2048, 2048, 32000),
    "μεγάλο": (24, 1024, 16, 8, 2816, 2048, 32000),
    "1B": (16, 2048, 32, 8, 8192, 4096, 64000),
    "3B": (28, 3072, 24, 8, 8192, 4096, 64000),
    "7B": (32, 4096, 32, 8, 14336, 8192, 64000),
    "13B": (40, 5120, 40, 8, 13824, 8192, 64000),
    "34B": (48, 8192, 64, 8, 22016, 8192, 64000),
    "70B": (80, 8192, 64, 8, 28672, 8192, 128000),
    "405B": (126, 16384, 128, 8, 53248, 8192, 128000),
}
SIZE_WORDS = {"tiny": "μικροσκοπικό", "small": "μικρό", "medium": "μεσαίο", "large": "μεγάλο", "μικροσκοπικο": "μικροσκοπικό",
              "μικρο": "μικρό", "μεσαιο": "μεσαίο", "μεγαλο": "μεγάλο"}


class Config:
    FIELDS = ("vocab", "dim", "layers", "heads", "kv_heads", "hidden", "context", "experts", "active", "rope", "eps", "tie")

    def __init__(self, **k):
        self.vocab, self.dim, self.layers, self.heads, self.kv_heads = 32000, 768, 12, 12, 0
        self.hidden, self.context, self.experts, self.active = 0, 2048, 0, 2
        self.rope, self.eps, self.tie = 10000.0, 1e-5, None
        for n, v in k.items():
            setattr(self, n, v)
        self.fix()

    def fix(self):
        for n in ("vocab", "dim", "layers", "heads", "kv_heads", "hidden", "context", "experts", "active"):
            setattr(self, n, int(getattr(self, n) or 0))
        if self.dim < 8 or self.layers < 1 or self.heads < 1:
            raise NousError("Η αρχιτεκτονική θέλει dim τουλάχιστον 8, και layers και heads τουλάχιστον 1.")
        if self.dim % self.heads or (self.dim // self.heads) % 2:
            raise NousError(f"Το dim={self.dim} πρέπει να μοιράζεται σε {self.heads} κεφαλές, με ζυγό αριθμό η καθεμία.")
        self.kv_heads = self.kv_heads or self.heads
        if self.heads % self.kv_heads:
            raise NousError(f"Οι {self.heads} κεφαλές πρέπει να μοιράζονται στις {self.kv_heads} κεφαλές κλειδιών (kv_heads).")
        if not self.hidden:
            self.hidden = (int(8 * self.dim / 3) + 255) // 256 * 256
        if self.experts and not 1 <= self.active <= self.experts:
            raise NousError(f"Οι ενεργοί ειδικοί πρέπει να είναι από 1 ως {self.experts}.")
        if self.tie is None:
            self.tie = self.dim < 1536

    def to_json(self):
        return {n: getattr(self, n) for n in self.FIELDS}

    def count(self, active=False):
        hd = self.dim // self.heads
        e = (self.active if active else self.experts) or 1
        attn = self.dim * self.heads * hd * 2 + self.dim * self.kv_heads * hd * 2
        ffn = 3 * self.dim * self.hidden * e + (self.dim * self.experts if self.experts else 0)
        return self.vocab * self.dim * (1 if self.tie else 2) + self.layers * (attn + ffn + 2 * self.dim) + self.dim

    def describe(self):
        moe = f", {self.experts} ειδικοί με {self.active} ενεργούς" if self.experts else ""
        return (f"{self.layers} στρώματα, διάσταση {self.dim}, {self.heads} κεφαλές ({self.kv_heads} για κλειδιά), "
                f"πλαίσιο {thousands(self.context)} tokens, λεξιλόγιο {thousands(self.vocab)}{moe}")


if torch is not None:
    class RMSNorm(nn.Module):
        def __init__(self, n, eps):
            super().__init__()
            self.weight, self.eps = nn.Parameter(torch.ones(n)), eps

        def forward(self, x):
            y = x.float()
            return (y * torch.rsqrt(y.pow(2).mean(-1, keepdim=True) + self.eps)).type_as(x) * self.weight

    def rope(x, cos, sin):
        """Θέση με περιστροφή ζευγαριών (x0,x1), (x2,x3)... ίδια με του llama.cpp, ώστε η εξαγωγή να μη θέλει μετατροπή."""
        y = x.float().reshape(*x.shape[:-1], -1, 2)
        a, b = y[..., 0], y[..., 1]
        c, s = cos[None, :, None, :], sin[None, :, None, :]
        return torch.stack((a * c - b * s, a * s + b * c), -1).flatten(-2).type_as(x)

    class Attention(nn.Module):
        def __init__(self, c):
            super().__init__()
            self.h, self.kv, self.hd = c.heads, c.kv_heads, c.dim // c.heads
            self.wq = nn.Linear(c.dim, c.heads * self.hd, bias=False)
            self.wk = nn.Linear(c.dim, c.kv_heads * self.hd, bias=False)
            self.wv = nn.Linear(c.dim, c.kv_heads * self.hd, bias=False)
            self.wo = nn.Linear(c.heads * self.hd, c.dim, bias=False)

        def forward(self, x, cos, sin, cache=None, pos=0):
            b, t, _ = x.shape
            q = rope(self.wq(x).view(b, t, self.h, self.hd), cos, sin)
            k = rope(self.wk(x).view(b, t, self.kv, self.hd), cos, sin)
            v = self.wv(x).view(b, t, self.kv, self.hd)
            if cache is not None:
                cache[0][:b, pos:pos + t], cache[1][:b, pos:pos + t] = k, v
                k, v = cache[0][:b, :pos + t], cache[1][:b, :pos + t]
            q, k, v = q.transpose(1, 2), k.transpose(1, 2), v.transpose(1, 2)
            if self.kv != self.h:
                k, v = k.repeat_interleave(self.h // self.kv, 1), v.repeat_interleave(self.h // self.kv, 1)
            o = F.scaled_dot_product_attention(q, k, v, is_causal=t > 1)
            return self.wo(o.transpose(1, 2).reshape(b, t, -1))

    class FeedForward(nn.Module):
        def __init__(self, c):
            super().__init__()
            self.w1 = nn.Linear(c.dim, c.hidden, bias=False)
            self.w3 = nn.Linear(c.dim, c.hidden, bias=False)
            self.w2 = nn.Linear(c.hidden, c.dim, bias=False)

        def forward(self, x):
            return self.w2(F.silu(self.w1(x)) * self.w3(x))

    class Experts(nn.Module):
        """Mixture of Experts: κάθε token πάει σε λίγους από πολλούς ειδικούς. Έτσι δουλεύουν πολλά από τα μεγαλύτερα μοντέλα."""

        def __init__(self, c):
            super().__init__()
            self.n, self.k, self.aux = c.experts, c.active, None
            self.gate = nn.Linear(c.dim, c.experts, bias=False)
            self.w1 = nn.Parameter(torch.empty(c.experts, c.hidden, c.dim))
            self.w3 = nn.Parameter(torch.empty(c.experts, c.hidden, c.dim))
            self.w2 = nn.Parameter(torch.empty(c.experts, c.dim, c.hidden))

        def forward(self, x):
            shape = x.shape
            x = x.reshape(-1, shape[-1])
            p = F.softmax(self.gate(x).float(), -1)
            w, idx = p.topk(self.k, -1)
            w = (w / w.sum(-1, keepdim=True)).type_as(x)
            out = torch.zeros_like(x)
            for e in range(self.n):
                rows, slot = (idx == e).nonzero(as_tuple=True)
                if rows.numel():
                    h = x[rows]
                    y = F.linear(F.silu(F.linear(h, self.w1[e])) * F.linear(h, self.w3[e]), self.w2[e])
                    out.index_add_(0, rows, y * w[rows, slot, None])
            if self.training:  # να μοιράζεται η δουλειά σε όλους τους ειδικούς
                used = F.one_hot(idx, self.n).float().sum(1).mean(0)
                self.aux = self.n * (used * p.mean(0)).sum() / self.k
            return out.view(shape)

    class Block(nn.Module):
        def __init__(self, c):
            super().__init__()
            self.attn_norm, self.attn = RMSNorm(c.dim, c.eps), Attention(c)
            self.ffn_norm, self.ffn = RMSNorm(c.dim, c.eps), (Experts(c) if c.experts else FeedForward(c))

        def forward(self, x, cos, sin, cache=None, pos=0):
            x = x + self.attn(self.attn_norm(x), cos, sin, cache, pos)
            return x + self.ffn(self.ffn_norm(x))

    class GPT(nn.Module):
        def __init__(self, c):
            super().__init__()
            self.c, self.ckpt = c, False
            self.emb = nn.Embedding(c.vocab, c.dim)
            self.blocks = nn.ModuleList(Block(c) for _ in range(c.layers))
            self.norm = RMSNorm(c.dim, c.eps)
            self.out = None if c.tie else nn.Linear(c.dim, c.vocab, bias=False)
            hd = c.dim // c.heads
            f = 1.0 / (c.rope ** (torch.arange(0, hd, 2).float() / hd))
            a = torch.outer(torch.arange(c.context).float(), f)
            self.register_buffer("cos", a.cos(), persistent=False)
            self.register_buffer("sin", a.sin(), persistent=False)
            self.apply(self._init)
            for n, p in self.named_parameters():
                if n.endswith(("wo.weight", "w2.weight", ".w2")):
                    nn.init.normal_(p, std=.02 / math.sqrt(2 * c.layers))
                elif n.endswith((".w1", ".w3")):
                    nn.init.normal_(p, std=.02)

        @staticmethod
        def _init(m):
            if isinstance(m, (nn.Linear, nn.Embedding)):
                nn.init.normal_(m.weight, std=.02)

        def forward(self, idx, targets=None, cache=None, pos=0):
            t = idx.shape[1]
            x = self.emb(idx)
            cos, sin = self.cos[pos:pos + t], self.sin[pos:pos + t]
            for i, b in enumerate(self.blocks):
                if self.ckpt and self.training:
                    x = torch.utils.checkpoint.checkpoint(b, x, cos, sin, use_reentrant=False)
                else:
                    x = b(x, cos, sin, cache[i] if cache else None, pos)
            x = self.norm(x)
            logits = F.linear(x, self.emb.weight if self.out is None else self.out.weight)
            if targets is None:
                return logits
            loss = F.cross_entropy(logits.float().view(-1, logits.shape[-1]), targets.reshape(-1), ignore_index=-100)
            if self.c.experts:
                loss = loss + .01 * sum(b.ffn.aux for b in self.blocks if b.ffn.aux is not None) / self.c.layers
            return logits, loss

    class LoRA(nn.Module):
        """Μαθαίνει μια μικρή διόρθωση πάνω σε ένα παγωμένο στρώμα ενός έτοιμου μοντέλου."""

        def __init__(self, base, r, alpha):
            super().__init__()
            self.base, self.scale = base, alpha / r
            self.a = nn.Parameter(torch.empty(r, base.in_features, device=base.weight.device))
            self.b = nn.Parameter(torch.zeros(base.out_features, r, device=base.weight.device))
            nn.init.kaiming_uniform_(self.a, a=math.sqrt(5))

        def forward(self, x):
            return self.base(x) + (F.linear(F.linear(x.to(self.a.dtype), self.a), self.b) * self.scale).to(x.dtype)

        def merged(self):
            return (self.base.weight.float() + self.scale * (self.b.float() @ self.a.float())).to(self.base.weight.dtype)


TARGETS = ("q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj", "query_key_value", "dense",
           "fc1", "fc2", "wq", "wk", "wv", "wo", "w1", "w2", "w3", "qkv_proj", "gate_up_proj")


def add_lora(model, r, alpha):
    count = 0
    for name, mod in list(model.named_modules()):
        for child_name, child in list(mod.named_children()):
            if isinstance(child, nn.Linear) and child_name in TARGETS:
                setattr(mod, child_name, LoRA(child, r, alpha))
                count += 1
    if not count:
        raise NousError("Δεν βρήκα στρώματα για LoRA σε αυτό το μοντέλο. Δοκίμασε lora 0 για πλήρη εκπαίδευση.")
    return count


def merge_lora(model):
    for name, mod in list(model.named_modules()):
        for child_name, child in list(mod.named_children()):
            if isinstance(child, LoRA):
                with torch.no_grad():
                    child.base.weight.copy_(child.merged())
                setattr(mod, child_name, child.base)


# ==================================================================== 5. ΤΟ ΜΟΝΤΕΛΟ ΣΤΟ ΠΡΟΓΡΑΜΜΑ

def node():
    return int(os.environ.get("NOUS_NODE", "0") or 0)


class BigModel:
    """Αυτό που φτιάχνει το «μοντέλο Όνομα:» σε πρόγραμμα Νους 2."""

    def __init__(self, name):
        self.name, self.want, self.base_id, self.lora_r = name, {}, None, 16
        self.cfg = self.tok = self.net = self.hf = None
        self.steps_done, self.history = 0, []
        self.chatty, self.weights = None, None
        self.folder = Path(folder_name("μοντέλα")) / slug(name)

    def __enter__(self):
        nous.RT.building = self
        return self

    def __exit__(self, *exc):
        nous.RT.building = None
        if exc[0] is None:
            self.settle()

    def __repr__(self):
        if self.base_id:
            return f"<μοντέλο {self.name}: εκπαίδευση του {self.base_id}" + (f" με LoRA {self.lora_r}>" if self.lora_r else ">")
        n = self.cfg.count()
        return f"<μοντέλο {self.name}: {num(n)} παράμετροι, {self.cfg.describe()}>"

    def __call__(self, message, past=None):
        return self.chat(message)

    # -- ορισμός
    def set(self, **k):
        self.want.update({n: v for n, v in k.items() if v is not None})

    def settle(self):
        """Η αρχιτεκτονική που ζήτησες, ή αυτή που έχει ήδη εκπαιδευτεί στον φάκελο αν είναι ίδια."""
        if self.base_id:
            return
        want = dict(self.want)
        size = want.pop("size", None) or ("μεσαίο" if not want else None)
        k = {}
        if size:
            key = SIZE_WORDS.get(nous.plain(str(size)).lower(), str(size).upper() if str(size)[-1:].lower() == "b" else str(size))
            if key not in PRESETS:
                raise NousError(f"Δεν ξέρω το μέγεθος «{size}». Διάλεξε: " + ", ".join(
                    ["tiny", "small", "medium", "large", *list(PRESETS)[4:]] if nous.LANG == "en" else PRESETS) + ".")
            k = dict(zip(("layers", "dim", "heads", "kv_heads", "hidden", "context", "vocab"), PRESETS[key]))
        k.update(want)
        if "experts" in k and k["experts"] and "hidden" not in want and size:
            k["hidden"] = max(256, k["hidden"] // 2 // 64 * 64)  # οι ειδικοί είναι πιο μικροί, όπως στα μοντέλα MoE
        self.cfg = Config(**k)
        saved = self.folder / "config.json"
        if saved.exists():
            old = json.loads(saved.read_text("utf-8"))
            mine = self.cfg.to_json()
            same = all(old.get(n) == mine[n] for n in mine if n != "vocab")
            if same:
                self.cfg = Config(**old)
                self.steps_done = int(old.get("_steps", 0))
            elif node() == 0:
                keep = self.folder.with_name(self.folder.name + time.strftime("-%Y%m%d-%H%M"))
                self.folder.rename(keep)
                say(f"Άλλαξες την αρχιτεκτονική, οπότε ξεκινάει καινούριο μοντέλο. Το παλιό είναι στον φάκελο «{keep}».")

    def tokenizer(self, data=None):
        if self.tok is not None:
            return self.tok
        if self.base_id:
            try:
                from transformers import AutoTokenizer
            except ImportError:
                raise NousError("Για έτοιμα μοντέλα χρειάζεται η βιβλιοθήκη transformers. Τρέξε μία φορά: εγκατάσταση(\"όλα\")") from None
            try:
                tk = AutoTokenizer.from_pretrained(self.base_id)
            except OSError as e:
                raise NousError(f"Δεν βρέθηκε το μοντέλο «{self.base_id}». Γράψε το όνομα όπως στο huggingface.co, π.χ. Qwen/Qwen3-0.6B. ({e})") from None
            if tk.pad_token_id is None:
                tk.pad_token = tk.eos_token
            self.tok = HFTokenizer(tk)
            saved = self.folder / "config.json"
            if saved.exists():
                self.steps_done = int(json.loads(saved.read_text("utf-8")).get("_steps", 0))
            return self.tok
        f = self.folder / "tokenizer.json"
        if f.exists():
            self.tok = Tokenizer.from_json(json.loads(f.read_text("utf-8")))
            return self.tok
        if data is None:
            raise NousError(f"Το «{self.name}» δεν έχει εκπαιδευτεί ακόμα. Πρώτα: εκπαίδευσε {self.name}, δεδομένα")
        say(f"Μαθαίνω λεξιλόγιο {thousands(self.cfg.vocab)} κομματιών από τα δεδομένα…")
        self.tok = Tokenizer.train(data.texts(), self.cfg.vocab)
        if len(self.tok) < self.cfg.vocab:
            say(f"Τα δεδομένα έδωσαν {len(self.tok)} κομμάτια, λιγότερα από τα {self.cfg.vocab}. Αρκούν.")
        self.cfg.vocab = len(self.tok)
        self.folder.mkdir(parents=True, exist_ok=True)
        write_json(f, self.tok.to_json())
        write_json(self.folder / "config.json", {**self.cfg.to_json(), "_steps": 0})
        return self.tok

    def build(self):
        """Το δίκτυο στη μνήμη, με τα βάρη από τον φάκελο αν υπάρχουν."""
        if self.net is not None:
            return self.net
        if self.base_id:
            self.load_base()
            return self.net
        self.tokenizer()
        self.net = GPT(self.cfg)
        w = self.weights or self.folder / "model.pt"
        if w.exists():
            self.net.load_state_dict(torch.load(w, map_location="cpu", weights_only=True))
        return self.net

    def load_base(self):
        if self.hf is not None:
            return
        need_torch()
        self.tokenizer()
        from transformers import AutoModelForCausalLM
        say(f"Φορτώνω το {self.base_id}…")
        dev = find_devices()[0]
        dtype = torch.bfloat16 if dev["kind"] in ("cuda", "rocm", "xpu") and (dev["kind"] == "xpu" or torch.cuda.is_bf16_supported()) else torch.float32
        full = self.folder / "full"
        net = AutoModelForCausalLM.from_pretrained(full if full.exists() and not self.lora_r else self.base_id, dtype=dtype)
        self.hf = net
        if self.lora_r:
            n = add_lora(net, self.lora_r, 2 * self.lora_r)
            for nm, p in net.named_parameters():
                p.requires_grad = nm.endswith((".a", ".b"))
            say(f"LoRA σε {n} στρώματα: εκπαιδεύονται {num(sum(p.numel() for p in net.parameters() if p.requires_grad))} "
                f"από {num(sum(p.numel() for p in net.parameters()))} παραμέτρους.")
        w = self.folder / "lora.pt"
        if w.exists():
            state = torch.load(w, map_location="cpu", weights_only=True)
            net.load_state_dict(state, strict=False)
        self.net = net

    # -- σχέδιο
    def plan(self, tokens=None):
        """Πόσο μεγάλο είναι, πόση μνήμη θέλει, πόσα δεδομένα και πόσο χρόνο, με τις κάρτες αυτού του μηχανήματος."""
        if self.base_id:
            return say(repr(self))
        c, devs = self.cfg, find_devices()
        n, act = c.count(), c.count(active=True)
        say(f"Μοντέλο «{self.name}»: {num(n)} παράμετροι" + (f", από τις οποίες δουλεύουν {num(act)} σε κάθε token" if c.experts else ""))
        say("Αρχιτεκτονική: " + c.describe())
        train_mem, use_mem = n * 16 * 1.2, n * 2
        say(f"Μνήμη για εκπαίδευση: περίπου {gb(train_mem)}. Για να απαντάει: {gb(use_mem)} (ή {gb(n * .6)} συμπιεσμένο).")
        d = devs[0]
        cards = len(devs) if d["kind"] in ("cuda", "rocm", "xpu") else 1
        if d["kind"] == "cpu":
            fits = "χωράει" if train_mem < d["memory"] * .7 else "δεν χωράει, θέλει κάρτες γραφικών"
            say(f"Εδώ: επεξεργαστής με {gb(d['memory'])} μνήμη → {fits}.")
        elif d["memory"]:
            need = math.ceil(train_mem / (d["memory"] * .85))
            fits = "χωράει σε μία" if need <= 1 else f"θέλει τουλάχιστον {need} τέτοιες κάρτες μαζί"
            say(f"Εδώ: {cards} × {KINDS[d['kind']]} {d['name']}, {gb(d['memory'])} → {fits}.")
        good = 20 * act
        say(f"Δεδομένα για καλό αποτέλεσμα: περίπου {num(good)} tokens (20 για κάθε παράμετρο).")
        speed = measure(d) * cards
        if speed:
            sec = 6 * act * (tokens or good) / speed
            say(f"Χρόνος με τις κάρτες σου: περίπου {span(sec)}.")
            if sec > 3e7:
                need_h100 = 6 * act * good / (400e12 * .4) / (90 * 86400)
                k = max(1, round(need_h100))
                say(f"Για να τελειώσει σε 3 μήνες θα ήθελε περίπου {num(k, 0)} " + ("κάρτα" if k == 1 else "κάρτες") + " NVIDIA H100.")
        if n > 3e10:
            say("Για σύγκριση: η Meta εκπαίδευσε το Llama 3 405B με περίπου 15 τρισ. tokens σε 16.000 κάρτες H100.")
        return {"params": n, "active": act, "train_memory": train_mem, "tokens": good}

    # -- εκπαίδευση
    def train(self, data, steps=None, tokens=None, batch=None, lr=None, cards="όλες", save_every=None, checkpointing=None,
              warmup=None, quiet=False, **extra):
        need_torch()
        if extra:
            raise NousError("Δεν ξέρω τις ρυθμίσεις: " + ", ".join(extra) + ". Υπάρχουν: steps, tokens, batch, lr, cards, "
                            "save_every, checkpointing, warmup.")
        if not isinstance(data, Data):
            data = texts(data)
        dist_env = {k: os.environ.get(k) for k in ("NOUS_MASTER", "NOUS_PORT", "NOUS_WORLD", "NOUS_OFFSET", "NOUS_NODE", "NOUS_NODES")}
        nodes = int(dist_env["NOUS_NODES"] or 1)
        if nodes > 1:
            share_files(self, data)
        else:
            self.prepare(data)
        devs = find_devices()
        kind = devs[0]["kind"]
        if kind == "cpu" and os.environ.get("NOUS_CPU_PROCS"):  # για δοκιμές της εκπαίδευσης σε πολλές κάρτες
            devs = devs * int(os.environ["NOUS_CPU_PROCS"])
            kind = "cpu-many"
        many = kind in ("cuda", "rocm", "xpu", "cpu-many")
        kind = "cpu" if kind == "cpu-many" else kind
        local = len(devs) if many and cards in ("όλες", "all", None) else (min(int(cards), len(devs)) if isinstance(cards, int) and many else 1)
        world = int(dist_env["NOUS_WORLD"] or local)
        job = {"name": self.name, "folder": str(self.folder.resolve()), "base": self.base_id, "lora": self.lora_r,
               "cfg": self.cfg.to_json() if self.cfg else None, "data": str(self.tokens_file), "mask": self.mask_file,
               "count": self.token_count, "vocab": len(self.tok), "end": self.tok.end, "kind": kind,
               "devs": [d["dev"] for d in devs], "memory": devs[0]["memory"], "world": world,
               "offset": int(dist_env["NOUS_OFFSET"] or 0), "master": dist_env["NOUS_MASTER"] or "127.0.0.1",
               "port": int(dist_env["NOUS_PORT"] or free_port()), "quiet": quiet or node() > 0,
               "opts": {"steps": steps, "tokens": tokens, "batch": batch, "lr": lr, "save_every": save_every,
                        "checkpointing": checkpointing, "warmup": warmup}, "start": self.steps_done}
        if local == 1 and world == 1:
            result = worker(0, job, None)
        else:
            result = spawn(job, local)
        if result:
            self.steps_done, self.history = result.get("steps", self.steps_done), self.history + result.get("losses", [])
            self.check = result.get("check")
        if nodes == 1:
            self.chatty = bool(self.mask_file)
        self.keep_version()
        self.net = None  # τα νέα βάρη είναι στον φάκελο
        if self.base_id:
            self.hf = None
        return self

    def keep_version(self):
        """Κρατάει κάθε εκπαίδευση σαν έκδοση, π.χ. «Όνομα@200», για σύγκριση. Μόνο για μοντέλα ως 500 MB."""
        w = self.folder / "model.pt"
        if node() > 0 or self.base_id or not w.exists() or w.stat().st_size > 500e6:
            return
        v = self.folder / "versions"
        v.mkdir(exist_ok=True)
        to = v / f"{self.steps_done}.pt"
        if to.exists():
            to.unlink()
        try:
            os.link(w, to)  # ο εκπαιδευτής γράφει πάντα νέο αρχείο, οπότε ο σύνδεσμος κρατάει την παλιά έκδοση
        except OSError:
            shutil.copy2(w, to)

    def prepare(self, data):
        tok = self.tokenizer(data)
        self.folder.mkdir(parents=True, exist_ok=True)
        arr, mask = tokenize(data, tok, self.folder)
        self.token_count = len(arr)
        self.tokens_file = Path(arr.filename)
        self.mask_file = str(mask.filename) if mask is not None else None
        if self.base_id:
            self.hf = self.net = None  # ο εκπαιδευτής φορτώνει δικό του αντίγραφο
            write_json(self.folder / "config.json", {"_base": self.base_id, "_lora": self.lora_r, "_steps": self.steps_done})

    # -- χρήση
    def device(self):
        d = find_devices()[0]
        return torch_device(d["dev"])

    def ready(self):
        if self.base_id:
            self.load_base()
            self.tokenizer()
        else:
            self.build()
        dev = self.device()
        if getattr(self, "_on", None) != str(dev):
            self.net.to(dev).eval()
            self._on = str(dev)
        return dev

    @torch.no_grad() if torch is not None else (lambda f: f)
    def generate(self, ids, length=200, heat=.8, top_p=.95, stop=None):
        dev = self.ready()
        if self.base_id:
            x = torch.tensor([ids], device=dev)
            out = self.net.generate(x, max_new_tokens=length, do_sample=heat > 0, temperature=max(heat, 1e-3), top_p=top_p,
                                    pad_token_id=self.tok.tk.pad_token_id, eos_token_id=stop or self.tok.end)
            return out[0, len(ids):].tolist()
        c = self.cfg
        ids = ids[-(c.context - 1):] or [self.tok.end]
        length = min(length, c.context - len(ids))
        hd = c.dim // c.heads
        dt = next(self.net.parameters()).dtype
        cache = [(torch.zeros(1, c.context, c.kv_heads, hd, device=dev, dtype=dt),
                  torch.zeros(1, c.context, c.kv_heads, hd, device=dev, dtype=dt)) for _ in range(c.layers)]
        x, pos, out = torch.tensor([ids], device=dev), 0, []
        for _ in range(length):
            logits = self.net(x, cache=cache, pos=pos)[0, -1].float()
            pos += x.shape[1]
            if heat <= 0:
                nxt = int(logits.argmax())
            else:
                p = F.softmax(logits / heat, -1)
                sp, si = p.sort(descending=True)
                cut = (sp.cumsum(0) - sp) > top_p
                sp[cut] = 0
                nxt = int(si[torch.multinomial(sp / sp.sum(), 1)])
            if stop is not None and nxt == stop:
                break
            out.append(nxt)
            x = torch.tensor([[nxt]], device=dev)
        return out

    def write(self, start="", length=200, heat=.8):
        """Συνεχίζει ένα κείμενο."""
        if node() > 0:
            return "(το μοντέλο βρίσκεται στο πρώτο μηχάνημα)"
        tok = self.tokenizer()
        ids = tok.encode(start) if start else [tok.end]
        return start + tok.decode(self.generate(ids, length, heat, stop=tok.end))

    def chat(self, message, system=None, new=False, length=400, heat=.7):
        """Απάντηση σε μήνυμα. Θυμάται τη συζήτηση ώσπου να γράψεις new=True."""
        if node() > 0:
            return "(το μοντέλο βρίσκεται στο πρώτο μηχάνημα)"
        tok = self.tokenizer()
        if new or not hasattr(self, "talk"):
            self.talk = [{"role": "system", "content": system}] if system else []
        self.talk.append({"role": "user", "content": str(message)})
        ids, _ = tok.chat_ids(self.talk, open_reply=True)
        reply = tok.decode(self.generate(ids, length, heat, stop=tok.end)).strip()
        self.talk.append({"role": "assistant", "content": reply})
        return reply

    γράψε, συζήτα, σχέδιο = write, chat, plan

    # -- εξαγωγή
    def export(self, name=None, quantize=None):
        """Το μοντέλο στο Ollama αυτού του μηχανήματος, ώστε να φαίνεται στη λίστα του Κόμβου ή του Κόμβου Server."""
        if node() > 0:
            return None
        name = slug(name or self.name)
        if self.base_id:
            path = export_hf(self)
            gguf = self.folder / f"{name}.gguf"
            arch = json.loads((path / "config.json").read_text("utf-8")).get("architectures", ["?"])[0]
            if arch in HF_ARCHS:
                say("Γράφω το αρχείο GGUF…")
                eos = hf_to_gguf(path, gguf)
                files, body = [gguf], {"parameters": {"stop": [eos]} if eos else {}}
            else:
                say(f"Το {arch} το μετατρέπει το ίδιο το Ollama.")
                files, body = sorted(p for p in path.iterdir() if p.is_file()), {}
        else:
            path = self.folder / f"{name}.gguf"
            say("Γράφω το αρχείο GGUF…")
            write_gguf(self, path)
            files = [path]
            body = {"template": ('{{- range .Messages }}{{ if eq .Role "system" }}' + SYSTEM + '{{ .Content }}' + END +
                                 '{{ else if eq .Role "user" }}' + USER + '{{ .Content }}' + END + '{{ else }}' + ASSISTANT +
                                 '{{ .Content }}' + END + '{{ end }}{{ end }}' + ASSISTANT),
                    "parameters": {"stop": [END, USER], "num_ctx": self.cfg.context}}
        register(name, files, body, quantize)
        say(f"Έτοιμο: το «{name}» είναι στη λίστα του Κόμβου" + (" σε αυτόν τον server." if os.environ.get("KOMBOS_DATA") else "."))
        return name

    εξαγωγή = export

    def save(self):
        say(f"Το μοντέλο σώζεται μόνο του στον φάκελο «{self.folder}» όσο εκπαιδεύεται.")


def load_model(name):
    """Ένα μοντέλο που έχεις ήδη εκπαιδεύσει, από τον φάκελο μοντέλα/. Με «Όνομα@200» η έκδοση μετά από 200 βήματα."""
    name, _, at = str(name).partition("@")
    m = BigModel(name)
    f = m.folder / "config.json"
    if not f.exists():
        raise NousError(f"Δεν βρήκα εκπαιδευμένο μοντέλο «{name}» στον φάκελο μοντέλα/.".replace("μοντέλα", folder_name("μοντέλα")))
    d = json.loads(f.read_text("utf-8"))
    m.chatty = d.get("_chat")
    if d.get("_base"):
        m.base_id, m.lora_r = d["_base"], d.get("_lora", 16)
    else:
        m.cfg, m.steps_done = Config(**{k: v for k, v in d.items() if not k.startswith("_")}), d.get("_steps", 0)
    if at:
        at = at.strip()
        w = m.folder / "versions" / f"{at}.pt"
        if m.base_id or not w.exists():
            have = versions(name)
            raise NousError(f"Δεν υπάρχει η έκδοση «{name}@{at}». " + (f"Υπάρχουν: {', '.join(have)}." if have else
                            "Εκδόσεις κρατιούνται μόνο για μοντέλα από το μηδέν, ως 500 MB."))
        m.weights, m.name, m.steps_done = w, f"{name}@{at}", int(at) if at.isdigit() else m.steps_done
    return m


def versions(name):
    """Οι εκδόσεις ενός μοντέλου, π.χ. ["Μικρό@100", "Μικρό@300"]."""
    v = BigModel(str(name)).folder / "versions"
    return [f"{name}@{n}" for n in sorted(int(p.stem) for p in v.glob("*.pt") if p.stem.isdigit())] if v.exists() else []


def answer_of(m, question, length):
    if m.chatty:
        reply = m.chat(question, new=True, length=length)
        if reply.strip():
            return reply
    return m.write(str(question), length=length)


def compare(first, second, *questions, length=120):
    """Ίδια ερώτηση σε δύο μοντέλα ή δύο εκδόσεις, δίπλα δίπλα: σύγκρινε("Μικρό@100", "Μικρό", "Η γάτα")"""
    if not questions:
        raise NousError("Γράψε και μια ερώτηση, π.χ. σύγκρινε(\"Α\", \"Β\", \"Τι είναι η θάλασσα;\").")
    models = [x if isinstance(x, BigModel) else load_model(x) for x in (first, second)]
    rows = []
    for q in questions:
        a, b = (answer_of(m, q, length).strip() for m in models)
        rows.append({"q": str(q), "a": a, "b": b})
    names = [m.name for m in models]
    bridge = getattr(nous.RT, "bridge", None)
    if isinstance(bridge, nous.PipeBridge):
        bridge.send({"t": "compare", "names": names, "rows": rows})
    else:
        pad = lambda t: t.replace("\n", "\n      ")
        for r in rows:
            say(f"\n» {r['q']}")
            say(f"  [{names[0]}] {pad(r['a'])}")
            say(f"  [{names[1]}] {pad(r['b'])}")
    return rows


def write_json(path, obj):
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False), "utf-8")
    os.replace(tmp, path)


def free_port():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def measure(d):
    """Πόσες πράξεις το δευτερόλεπτο κάνει στην πράξη αυτή η κάρτα, για να υπολογίσει τον χρόνο."""
    try:
        dev = torch_device(d["dev"])
        dt = torch.bfloat16 if d["kind"] in ("cuda", "rocm", "xpu") else torch.float32
        n = 4096 if d["kind"] != "cpu" else 768
        a, b = torch.randn(n, n, device=dev, dtype=dt), torch.randn(n, n, device=dev, dtype=dt)
        sync = getattr(getattr(torch, dev.type, None), "synchronize", lambda: None) if hasattr(dev, "type") else (lambda: None)
        (a @ b).sum().item()
        t, k = time.time(), 0
        while time.time() - t < .5:
            c = a @ b
            k += 1
        c.sum().item()
        sync()
        return 2 * n ** 3 * k / (time.time() - t) * .45  # περίπου τόσο πιάνει μια πραγματική εκπαίδευση
    except Exception:
        return 0


# ==================================================================== 6. Ο ΕΚΠΑΙΔΕΥΤΗΣ

def spawn(job, local):
    """Μία διεργασία για κάθε κάρτα. Η πρώτη στέλνει την πρόοδο εδώ, και εδώ πάει στο Στούντιο."""
    import torch.multiprocessing as mp
    q = mp.get_context("spawn").Queue()
    with nous.trusted():  # οι κάρτες του ίδιου μηχανήματος, όχι κώδικας του προγράμματος
        p = mp.start_processes(worker, args=(job, q), nprocs=local, join=False, start_method="spawn")
    result = None
    while True:
        try:
            m = q.get(timeout=2)
        except Exception:
            if not any(x.is_alive() for x in p.processes):
                break
            continue
        if m.get("t") == "result":
            result = m["v"]
        elif m.get("t") == "error":
            for x in p.processes:
                x.kill()
            raise NousError(m["msg"])
        else:
            emit(m)
    bad = [x.exitcode for x in p.processes if x.exitcode not in (0, None)]
    if bad and result is None:
        raise NousError("Η εκπαίδευση σταμάτησε σε μία από τις κάρτες. Το μοντέλο έχει σωθεί ως το τελευταίο σημείο.")
    return result


def emit(m):
    if m.get("t") == "print":
        say(m["s"])
    elif m.get("t") == "train":
        b = getattr(nous.RT, "bridge", None)
        if b is not None:
            b.send(m)


def worker(local_rank, job, q):
    """Μία κάρτα. Τρέχει και μόνη της, και σε ομάδα με DDP ή FSDP."""
    rank, world = job["offset"] + local_rank, job["world"]
    talk = (lambda m: q.put(m)) if q is not None else emit
    if q is not None:  # οι διεργασίες των καρτών δεν γράφουν στο κανάλι του Στούντιο
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, 1)
        os.dup2(devnull, 2)
        sys.stdout = sys.stderr = open(os.devnull, "w")
    try:
        return Trainer(job, rank, world, local_rank, talk).run()
    except NousError as e:
        if q is None:
            raise
        q.put({"t": "error", "msg": e.msg})
    except BaseException as e:
        if q is None:
            raise
        q.put({"t": "error", "msg": f"Η κάρτα {rank} σταμάτησε: {type(e).__name__}: {e}"})
        raise


class Trainer:
    def __init__(self, job, rank, world, local, talk):
        import numpy as np
        self.job, self.rank, self.world, self.talk, self.np = job, rank, world, talk, np
        self.main = rank == 0
        self.kind = job["kind"]
        self.dev = torch_device(job["devs"][local] if local < len(job["devs"]) else job["devs"][0])
        self.folder = Path(job["folder"])
        dt = np.uint16 if job["vocab"] < 65535 else np.uint32
        self.data = np.memmap(job["data"], dtype=dt, mode="r", shape=(job["count"],))
        self.mask = np.memmap(job["mask"], dtype=np.uint8, mode="r", shape=(job["count"],)) if job["mask"] else None
        self.fsdp = False

    def say(self, s):
        if self.main and not self.job["quiet"]:
            self.talk({"t": "print", "s": s})

    def run(self):
        import datetime
        job, opts = self.job, self.job["opts"]
        if self.world > 1:
            import torch.distributed as dist
            os.environ["MASTER_ADDR"], os.environ["MASTER_PORT"] = job["master"], str(job["port"])
            backend = {"cuda": "nccl", "rocm": "nccl", "xpu": "xccl"}.get(self.kind, "gloo")
            if self.kind in ("cuda", "rocm"):
                torch.cuda.set_device(self.dev)
            dist.init_process_group(backend, rank=self.rank, world_size=self.world, timeout=datetime.timedelta(minutes=30))
            self.dist = dist
        torch.manual_seed(1234)
        model, n = self.model()
        ctx_len = min(self.context, max(8, job["count"] // 4))
        # πόσα tokens σε κάθε βήμα: όσο μεγαλύτερο το μοντέλο, τόσο μεγαλύτερο
        target = opts["batch"] and opts["batch"] * ctx_len or (
            524288 if n > 1e9 else 262144 if n > 3e8 else 131072 if n > 5e7 else 32768 if n > 5e6 else 8192)
        target = max(ctx_len, min(target, job["count"] // 2))
        micro = self.micro(self.raw if not self.fsdp else model, ctx_len, target)
        accum = max(1, round(target / (micro * ctx_len * self.world)))
        per_step = micro * ctx_len * accum * self.world
        steps = opts["steps"] or (math.ceil(opts["tokens"] / per_step) if opts["tokens"] else max(100, min(100000, job["count"] // per_step)))
        steps = int(steps)
        lr = opts["lr"] or (2e-4 if job["base"] and job["lora"] else 2e-5 if job["base"] else
                           1e-3 if n < 5e7 else 6e-4 if n < 5e8 else 3e-4 if n < 3e9 else 1.5e-4)
        warm = opts["warmup"] if opts["warmup"] is not None else min(2000, max(10, steps // 20))
        save_every = opts["save_every"] or max(50, steps // 20)
        opt, start = self.optimizer(model, lr)
        if start >= steps:
            self.say(f"Το «{job['name']}» έχει ήδη κάνει {start} βήματα. Για παραπάνω γράψε μεγαλύτερο steps.")
            return {"steps": start, "losses": []}
        amp = self.precision()
        scaler = torch.amp.GradScaler("cuda") if amp == torch.float16 and self.kind == "cuda" else None
        # κρυφά κείμενα: ένα κομμάτι που δεν το βλέπει ποτέ στην εκπαίδευση, για να φαίνεται αν καταλαβαίνει ή αποστηθίζει
        count = job["count"]
        hold = 0 if count < ctx_len * 24 else max(ctx_len * 2 + 2, min(int(count * .05), 2_000_000))
        held = count - hold
        check_every = max(1, (steps - start) // 25)
        best, warned, val = None, False, None
        rng = self.np.random.default_rng(1000 * self.rank + start)
        where = (f"σε {self.world} " + ("επεξεργαστές" if self.kind == "cpu" else "κάρτες")) if self.world > 1 else WHERE[self.kind]
        self.say(f"Εκπαίδευση {where}: {steps - start} βήματα των {num(per_step)} tokens, ρυθμός μάθησης {lr:g}"
                 + (", συνέχεια από το βήμα " + str(start) if start else "") + ".")
        losses, t0, last_save, last_note, avg = [], time.time(), time.time(), 0, None
        model.train()
        for step in range(start, steps):
            now_lr = lr * (step + 1) / warm if step < warm else lr * (.1 + .45 * (1 + math.cos(math.pi * (step - warm) / max(1, steps - warm))))
            for g in opt.param_groups:
                g["lr"] = now_lr
            total = 0.0
            for i in range(accum):
                x, y = self.batch(rng, micro, ctx_len, held)
                sync = self.world == 1 or self.fsdp or i == accum - 1
                with (model.no_sync() if not sync and hasattr(model, "no_sync") else _null()):
                    with (torch.autocast(self.dev.type, dtype=amp) if amp else _null()):
                        loss = self.loss(model, x, y) / accum
                    (scaler.scale(loss) if scaler else loss).backward()
                total += float(loss.detach())
            if scaler:
                scaler.unscale_(opt)
            torch.nn.utils.clip_grad_norm_([p for p in model.parameters() if p.requires_grad], 1.0)
            (scaler.step(opt), scaler.update()) if scaler else opt.step()
            opt.zero_grad(set_to_none=True)
            if self.world > 1:
                t = torch.tensor([total], device=self.dev if self.kind != "cpu" else "cpu")
                self.dist.all_reduce(t)
                total = float(t) / self.world
            avg = total if avg is None else .95 * avg + .05 * total
            losses.append(total)
            done = step + 1
            fresh = False
            if self.main and hold and (done % check_every == 0 or done == steps):
                val = self.evaluate(model, ctx_len, held, amp)
                fresh = val is not None
                if val is not None:
                    best = val if best is None else min(best, val)
                    if not warned and done - start >= max(10, (steps - start) // 5) and self.memorizing(avg, val, best):
                        warned = True
                        if not self.job["quiet"]:
                            self.talk({"t": "train", "name": job["name"], "at": done, "of": steps, "loss": avg, "val": val,
                                       "warn": "Προσοχή: θυμάται τα κείμενα απ' έξω, δώσε περισσότερα."})
                        self.say("Προσοχή: θυμάται τα κείμενα απ' έξω, δώσε περισσότερα. "
                                 f"Σε όσα έχει δει το σφάλμα είναι {dec(avg)}, σε κρυφά κείμενα {dec(val)}.")
            if self.main and (done % max(1, (steps - start) // 300) == 0 or done in (start + 1, steps) or time.time() - last_note > 15 or fresh):
                spent = time.time() - t0
                speed = (done - start) * per_step / max(spent, 1e-6)
                left = (steps - done) * per_step / max(speed, 1e-6)
                note = f"{num(speed)} tokens/δευτ." + (f", μένουν {span(left)}" if done < steps else "")
                if not self.job["quiet"]:
                    self.talk({"t": "train", "name": job["name"], "at": done, "of": steps, "loss": avg, "note": note,
                               **({"val": val} if fresh else {})})
                last_note = time.time()
            if done % save_every == 0 or time.time() - last_save > 1800 or done == steps:
                self.save(model, opt, done)
                last_save = time.time()
                if done < steps and self.main:
                    self.say(f"Βήμα {done} από {steps}: σφάλμα {dec(avg)}" +
                             (f", σε κείμενο που δεν έχει δει {dec(val)}" if val else "") + ". Σώθηκε.")
        spent = time.time() - t0
        self.say(f"Τέλος σε {span(spent)}. Σφάλμα {dec(avg)}. Το μοντέλο είναι στον φάκελο «{self.folder.name}».")
        if self.main and val is not None:
            if self.memorizing(avg, val, best):
                self.say(f"Έλεγχος με κρυφά κείμενα: {dec(val)}. Προσοχή: θυμάται τα κείμενα απ' έξω, δώσε περισσότερα.")
            else:
                self.say(f"Έλεγχος με κρυφά κείμενα: {dec(val)}. Καταλαβαίνει: τα πάει σχεδόν το ίδιο καλά σε κείμενα που δεν έχει δει.")
        elif self.main and not hold:
            self.say("Τα κείμενα είναι πολύ λίγα για έλεγχο με κρυφά κείμενα. Δώσε περισσότερα για να δεις αν καταλαβαίνει.")
        if self.world > 1:
            self.dist.barrier()
            self.dist.destroy_process_group()
        result = {"steps": steps, "losses": losses[-2000:], "check": val}
        if self.talk is not emit and self.main:
            self.talk({"t": "result", "v": result})
        return result

    def precision(self):
        if self.kind in ("cuda", "rocm"):
            return torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
        if self.kind == "xpu":
            return torch.bfloat16
        return None

    def model(self):
        job = self.job
        if job["base"]:
            from transformers import AutoModelForCausalLM
            dt = self.precision() or torch.float32
            net = AutoModelForCausalLM.from_pretrained(job["base"], dtype=dt if dt == torch.bfloat16 else torch.float32)
            if job["lora"]:
                add_lora(net, job["lora"], 2 * job["lora"])
                for nm, p in net.named_parameters():
                    p.requires_grad = nm.endswith((".a", ".b"))
                w = self.folder / "lora.pt"
                if w.exists():
                    net.load_state_dict(torch.load(w, map_location="cpu", weights_only=True), strict=False)
            elif (self.folder / "full").exists():
                net = AutoModelForCausalLM.from_pretrained(self.folder / "full", dtype=torch.float32)
            self.context = min(4096, getattr(net.config, "max_position_embeddings", 2048) or 2048)
            if hasattr(net, "gradient_checkpointing_enable") and (job["opts"]["checkpointing"] or job["opts"]["checkpointing"] is None):
                net.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
                if job["lora"]:
                    net.enable_input_require_grads()
            net.to(self.dev)
            n = sum(p.numel() for p in net.parameters())
            self.raw = net
            return self.wrap(net, n), n
        cfg = Config(**job["cfg"])
        cfg.vocab = job["vocab"]
        self.context = cfg.context
        net = GPT(cfg)
        w = self.folder / "model.pt"
        if w.exists():
            net.load_state_dict(torch.load(w, map_location="cpu", weights_only=True))
        n = cfg.count()
        need = n * 16 * 1.2
        mem = job["memory"] or 0
        net.ckpt = bool(job["opts"]["checkpointing"]) if job["opts"]["checkpointing"] is not None else bool(mem and need > mem * .5)
        if mem and need > mem * .9 and not (self.world > 1 and self.kind in ("cuda", "rocm", "xpu")):
            cards = math.ceil(need / (mem * .85))
            raise NousError(f"Το μοντέλο θέλει περίπου {gb(need)} μνήμη για εκπαίδευση και η κάρτα έχει {gb(mem)}. "
                            f"Χρειάζονται περίπου {cards} τέτοιες κάρτες μαζί, ή μικρότερο μέγεθος.")
        self.raw = net
        if self.world > 1 and mem and need > mem * .6 and self.kind in ("cuda", "rocm", "xpu"):
            return self.shard(net), n
        net.to(self.dev)
        return self.wrap(net, n), n

    def wrap(self, net, n):
        if self.world == 1:
            return net
        from torch.nn.parallel import DistributedDataParallel as DDP
        ids = [self.dev.index] if self.kind in ("cuda", "rocm", "xpu") else None
        moe = bool(getattr(getattr(net, "c", None), "experts", 0))
        return DDP(net, device_ids=ids, find_unused_parameters=moe)

    def shard(self, net):
        """FSDP: κάθε κάρτα κρατάει ένα κομμάτι του μοντέλου, για μοντέλα που δεν χωράνε σε μία."""
        from torch.distributed.fsdp import MixedPrecisionPolicy, fully_shard
        policy = MixedPrecisionPolicy(param_dtype=self.precision() or torch.float32, reduce_dtype=torch.float32)
        net.to(self.dev)
        for b in net.blocks:
            fully_shard(b, mp_policy=policy)
        fully_shard(net, mp_policy=policy)
        self.fsdp = True
        self.say("Το μοντέλο μοιράζεται στις κάρτες (FSDP), γιατί δεν χωράει ολόκληρο σε μία.")
        return net

    def micro(self, model, ctx, target):
        """Πόσα κομμάτια χωράνε μαζί στην κάρτα. Δοκιμάζει, και αν δεν χωράει μικραίνει."""
        if self.job["opts"]["batch"]:
            return max(1, min(int(self.job["opts"]["batch"]), max(1, target // ctx)))
        if self.kind not in ("cuda", "rocm", "xpu"):
            return max(1, min(8, target // ctx))
        b = max(1, min(64, target // ctx))
        amp = self.precision()
        while b > 1:
            try:
                x = torch.randint(0, self.job["vocab"], (b, ctx), device=self.dev)
                with torch.autocast(self.dev.type, dtype=amp):
                    self.loss(model, x, x).backward()
                model.zero_grad(set_to_none=True)
                return b
            except torch.OutOfMemoryError:
                model.zero_grad(set_to_none=True)
                getattr(torch, self.dev.type).empty_cache()
                b //= 2
        return 1

    def loss(self, model, x, y):
        if self.job["base"]:
            logits = model(input_ids=x).logits
            return F.cross_entropy(logits.float().view(-1, logits.shape[-1]), y.reshape(-1), ignore_index=-100)
        return model(x, y)[1]

    @staticmethod
    def memorizing(train, check, best):
        """Αποστηθίζει όταν τα πάει πολύ καλύτερα σε ό,τι έχει δει, ή όταν τα κρυφά κείμενα αρχίζουν να χειροτερεύουν."""
        if train is None or check is None:
            return False
        gap = check - train
        return (gap > .5 and check > train * 1.3) or (best is not None and check > best * 1.15 and gap > .3)

    def batch(self, rng, b, ctx, held):
        np = self.np
        starts = rng.integers(0, max(1, held - ctx - 1), b)
        x = np.stack([self.data[s:s + ctx] for s in starts]).astype(np.int64)
        y = np.stack([self.data[s + 1:s + ctx + 1] for s in starts]).astype(np.int64)
        if self.mask is not None:
            m = np.stack([self.mask[s + 1:s + ctx + 1] for s in starts])
            y[m == 0] = -100
        x, y = torch.from_numpy(x), torch.from_numpy(y)
        return x.to(self.dev, non_blocking=True), y.to(self.dev, non_blocking=True)

    @torch.no_grad() if torch is not None else (lambda f: f)
    def evaluate(self, model, ctx, held, amp):
        if held >= self.job["count"] - ctx - 2 or self.fsdp:
            return None
        model.eval()
        rng, tot = self.np.random.default_rng(7), 0.0
        np = self.np
        for _ in range(16):
            s = int(rng.integers(held, self.job["count"] - ctx - 1))
            x = torch.from_numpy(np.asarray(self.data[s:s + ctx], dtype=np.int64)[None]).to(self.dev)
            y = torch.from_numpy(np.asarray(self.data[s + 1:s + ctx + 1], dtype=np.int64)[None]).to(self.dev)
            with (torch.autocast(self.dev.type, dtype=amp) if amp else _null()):
                tot += float(self.loss(self.raw, x, y))
        model.train()
        return tot / 16

    def optimizer(self, model, lr):
        params = [p for p in model.parameters() if p.requires_grad]
        decay = [p for p in params if p.dim() >= 2]
        rest = [p for p in params if p.dim() < 2]
        kw = {"fused": True} if self.kind == "cuda" and not self.fsdp else {}
        opt = torch.optim.AdamW([{"params": decay, "weight_decay": .1}, {"params": rest, "weight_decay": 0.0}],
                                lr=lr, betas=(.9, .95), eps=1e-8, **kw)
        start, state = int(self.job["start"] or 0), None
        f = self.folder / ("train.pt" if not self.fsdp else f"train-{self.rank}.pt")
        if f.exists() and (self.main or self.fsdp):
            try:
                saved = torch.load(f, map_location="cpu", weights_only=False)
                state, start = saved["opt"], int(saved.get("step", start))
            except (ValueError, KeyError, RuntimeError, EOFError):
                state = None
        if self.world > 1 and not self.fsdp:  # οι άλλες κάρτες παίρνουν την ίδια πρόοδο από την πρώτη
            box = [(state, start)]
            self.dist.broadcast_object_list(box, 0, device=self.dev if self.kind in ("cuda", "rocm") else None)
            state, start = box[0]
        if state is not None:
            try:
                opt.load_state_dict(state)
            except (ValueError, KeyError, RuntimeError):
                self.say("Η κατάσταση του βελτιστοποιητή δεν ταιριάζει, ξεκινάει από την αρχή. Τα βάρη κρατιούνται.")
        return opt, start

    def save(self, model, opt, step):
        """Σώζει βάρη και πρόοδο με ασφάλεια: πρώτα σε προσωρινό αρχείο, μετά στη θέση του."""
        job = self.job
        if self.fsdp:
            from torch.distributed.checkpoint.state_dict import StateDictOptions, get_model_state_dict
            state = get_model_state_dict(model, options=StateDictOptions(full_state_dict=True, cpu_offload=True))
            torch.save({"opt": opt.state_dict()}, self.folder / f"train-{self.rank}.pt.tmp")
            os.replace(self.folder / f"train-{self.rank}.pt.tmp", self.folder / f"train-{self.rank}.pt")
        elif self.main:
            state = self.raw.state_dict()
        else:
            return
        if not self.main:
            return
        if job["base"]:
            keep = {k: v.detach().cpu() for k, v in state.items() if k.endswith((".a", ".b"))} if job["lora"] else None
            if keep is not None:
                torch.save(keep, self.folder / "lora.pt.tmp")
                os.replace(self.folder / "lora.pt.tmp", self.folder / "lora.pt")
            else:
                self.raw.save_pretrained(self.folder / "full")
            write_json(self.folder / "config.json", {"_base": job["base"], "_lora": job["lora"], "_steps": step, "_chat": bool(job["mask"])})
        else:
            torch.save({k: v.detach().float().cpu() for k, v in state.items()}, self.folder / "model.pt.tmp")
            os.replace(self.folder / "model.pt.tmp", self.folder / "model.pt")
            write_json(self.folder / "config.json", {**job["cfg"], "vocab": job["vocab"], "_steps": step, "_chat": bool(job["mask"])})
        if not self.fsdp:
            torch.save({"opt": opt.state_dict(), "step": step}, self.folder / "train.pt.tmp")
            os.replace(self.folder / "train.pt.tmp", self.folder / "train.pt")


class _null:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


# ==================================================================== 7. ΠΟΛΛΑ ΜΗΧΑΝΗΜΑΤΑ

def share_files(model, data):
    """Το πρώτο μηχάνημα ετοιμάζει λεξιλόγιο και tokens και τα στέλνει στα άλλα. Τα βάρη τα μοιράζει μετά το DDP."""
    import datetime
    import torch.distributed as dist
    rank, nodes = node(), int(os.environ["NOUS_NODES"])
    os.environ["MASTER_ADDR"], os.environ["MASTER_PORT"] = os.environ["NOUS_MASTER"], str(int(os.environ["NOUS_PORT"]) + 1)
    if rank == 0:
        model.prepare(data)
    say(f"Μηχάνημα {rank + 1} από {nodes}: συνδέομαι με τα υπόλοιπα…")
    dist.init_process_group("gloo", rank=rank, world_size=nodes, timeout=datetime.timedelta(minutes=60))
    try:
        names = [None]
        if rank == 0:
            folder = model.folder.resolve()
            keep = [folder / "config.json", folder / "tokenizer.json", model.tokens_file, model.tokens_file.with_suffix(".json")]
            if model.mask_file:
                keep.append(Path(model.mask_file))
            names = [[(str(Path(p).resolve().relative_to(folder)), Path(p).stat().st_size) for p in keep if Path(p).exists()]]
        dist.broadcast_object_list(names, 0)
        if rank:
            shutil.rmtree(model.folder / "tokens", ignore_errors=True)
        model.folder.mkdir(parents=True, exist_ok=True)
        for rel, size in names[0]:
            path = model.folder / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "rb" if rank == 0 else "wb") as f:
                left = size
                while left > 0:
                    n = min(left, 64 * 2 ** 20)
                    buf = torch.frombuffer(bytearray(f.read(n)), dtype=torch.uint8) if rank == 0 else torch.empty(n, dtype=torch.uint8)
                    dist.broadcast(buf, 0)
                    if rank:
                        f.write(buf.numpy().tobytes())
                    left -= n
        dist.barrier()
    finally:
        dist.destroy_process_group()
    if rank:
        model.tok = None
        if not model.base_id:
            model.cfg = Config(**{k: v for k, v in json.loads((model.folder / "config.json").read_text("utf-8")).items() if not k.startswith("_")})
        model.tokenizer()
        meta = next((model.folder / "tokens").glob("*.json"))
        model.token_count = json.loads(meta.read_text())["count"]
        model.tokens_file = meta.with_suffix(".bin")
        model.mask_file = str(meta.with_suffix(".mask")) if meta.with_suffix(".mask").exists() else None


# ==================================================================== 8. ΕΞΑΓΩΓΗ ΣΤΟ OLLAMA

GGUF_T = {"u32": 4, "i32": 5, "f32": 6, "bool": 7, "str": 8, "arr": 9, "u64": 10}


def write_gguf(model, path):
    """Γράφει το μοντέλο σε GGUF με αρχιτεκτονική llama, που την τρέχει κατευθείαν το Ollama."""
    import numpy as np
    net, c, tok = model.build(), model.cfg, model.tokenizer()
    sd = {k: v.detach().float().cpu().numpy() for k, v in net.state_dict().items()}
    meta = [("general.architecture", "str", "llama"), ("general.name", "str", model.name),
            ("general.file_type", "u32", 1), ("llama.context_length", "u32", c.context),
            ("llama.embedding_length", "u32", c.dim), ("llama.block_count", "u32", c.layers),
            ("llama.feed_forward_length", "u32", c.hidden), ("llama.attention.head_count", "u32", c.heads),
            ("llama.attention.head_count_kv", "u32", c.kv_heads), ("llama.rope.dimension_count", "u32", c.dim // c.heads),
            ("llama.rope.freq_base", "f32", c.rope), ("llama.attention.layer_norm_rms_epsilon", "f32", c.eps),
            ("llama.vocab_size", "u32", len(tok)),
            ("tokenizer.ggml.model", "str", "gpt2"), ("tokenizer.ggml.pre", "str", "gpt-2"),
            ("tokenizer.ggml.tokens", "arr", ("str", tok.tokens)),
            ("tokenizer.ggml.token_type", "arr", ("i32", [3 if i in tok.special else 1 for i in range(len(tok))])),
            ("tokenizer.ggml.merges", "arr", ("str", [" ".join(m) for m in tok.merges])),
            ("tokenizer.ggml.bos_token_id", "u32", tok.end), ("tokenizer.ggml.eos_token_id", "u32", tok.end),
            ("tokenizer.ggml.add_bos_token", "bool", False)]
    if c.experts:
        meta += [("llama.expert_count", "u32", c.experts), ("llama.expert_used_count", "u32", c.active)]
    tensors = [("token_embd.weight", sd["emb.weight"])]
    for i in range(c.layers):
        p = f"blocks.{i}."
        tensors += [(f"blk.{i}.attn_norm.weight", sd[p + "attn_norm.weight"]), (f"blk.{i}.attn_q.weight", sd[p + "attn.wq.weight"]),
                    (f"blk.{i}.attn_k.weight", sd[p + "attn.wk.weight"]), (f"blk.{i}.attn_v.weight", sd[p + "attn.wv.weight"]),
                    (f"blk.{i}.attn_output.weight", sd[p + "attn.wo.weight"]), (f"blk.{i}.ffn_norm.weight", sd[p + "ffn_norm.weight"])]
        if c.experts:
            tensors += [(f"blk.{i}.ffn_gate_inp.weight", sd[p + "ffn.gate.weight"]), (f"blk.{i}.ffn_gate_exps.weight", sd[p + "ffn.w1"]),
                        (f"blk.{i}.ffn_up_exps.weight", sd[p + "ffn.w3"]), (f"blk.{i}.ffn_down_exps.weight", sd[p + "ffn.w2"])]
        else:
            tensors += [(f"blk.{i}.ffn_gate.weight", sd[p + "ffn.w1.weight"]), (f"blk.{i}.ffn_up.weight", sd[p + "ffn.w3.weight"]),
                        (f"blk.{i}.ffn_down.weight", sd[p + "ffn.w2.weight"])]
    tensors.append(("output_norm.weight", sd["norm.weight"]))
    if not c.tie:
        tensors.append(("output.weight", sd["out.weight"]))
    shapes = [(n, a.shape, np.float32 if a.ndim == 1 or "gate_inp" in n else np.float16) for n, a in tensors]
    write_tensors(path, meta, shapes, lambda k: tensors[k][1])
    return path


def export_hf(model):
    """Ένα έτοιμο μοντέλο με τη δική σου εκπαίδευση, σε μορφή Hugging Face που τη διαβάζει το Ollama."""
    model.load_base()
    net = model.net
    if model.lora_r:
        merge_lora(net)
    out = model.folder / "hf"
    if out.exists():
        shutil.rmtree(out)
    net.save_pretrained(out, safe_serialization=True)
    model.tok.tk.save_pretrained(out)
    model.hf = model.net = None
    return out


HF_ARCHS = {"LlamaForCausalLM": "llama", "MistralForCausalLM": "llama", "Qwen2ForCausalLM": "qwen2", "Qwen3ForCausalLM": "qwen3"}


def hf_to_gguf(folder, out):
    """Ένα μοντέλο Hugging Face (Llama, Mistral, Qwen 2/3) σε GGUF, τένσορα τένσορα ώστε να χωράει και όταν είναι μεγάλο.
    Επιστρέφει το κείμενο του token που τελειώνει μια απάντηση."""
    import numpy as np
    from safetensors import safe_open
    folder = Path(folder)
    cfg = json.loads((folder / "config.json").read_text("utf-8"))
    arch = HF_ARCHS[cfg["architectures"][0]]
    tkj = json.loads((folder / "tokenizer.json").read_text("utf-8"))
    tcfg = json.loads((folder / "tokenizer_config.json").read_text("utf-8")) if (folder / "tokenizer_config.json").exists() else {}
    if tkj["model"]["type"] != "BPE":
        raise NousError("Αυτό το μοντέλο έχει tokenizer που δεν ξέρω να μετατρέψω. Ο φάκελος Hugging Face είναι στο " + str(folder))
    vocab = tkj["model"]["vocab"]
    added = {a["content"]: a for a in tkj.get("added_tokens", [])}
    size = max([*vocab.values(), *(a["id"] for a in added.values())]) + 1
    size = max(size, cfg.get("vocab_size", size))
    tokens, types = [f"[PAD{i}]" for i in range(size)], [5] * size
    for t, i in vocab.items():
        tokens[i], types[i] = t, 1
    for t, a in added.items():
        tokens[a["id"]], types[a["id"]] = t, 3 if a.get("special") else 4
    merges = [m if isinstance(m, str) else " ".join(m) for m in tkj["model"].get("merges", [])]
    pre = json.dumps(tkj.get("pre_tokenizer") or {})
    kind = ("llama-bpe" if "\\p{N}{1,3}" in pre else "qwen2" if "(?i:'s|'t|'re|'ve|'m|'ll|'d)" in pre else
            "gpt-2" if "ByteLevel" in pre else "default")
    ids = {t: i for i, t in enumerate(tokens)}

    def tid(key):
        v = tcfg.get(key)
        v = v.get("content") if isinstance(v, dict) else v
        return ids.get(v) if v else None
    eos = tid("eos_token")
    if eos is None and isinstance(cfg.get("eos_token_id"), int):
        eos = cfg["eos_token_id"]
    heads, kv = cfg["num_attention_heads"], cfg.get("num_key_value_heads", cfg["num_attention_heads"])
    hd = cfg.get("head_dim") or cfg["hidden_size"] // heads
    rp = cfg.get("rope_parameters") or cfg.get("rope_scaling") or {}
    theta = float(rp.get("rope_theta") or cfg.get("rope_theta") or 10000.0)
    meta = [("general.architecture", "str", arch), ("general.name", "str", folder.parent.name), ("general.file_type", "u32", 1),
            (f"{arch}.context_length", "u32", cfg.get("max_position_embeddings", 4096)),
            (f"{arch}.embedding_length", "u32", cfg["hidden_size"]), (f"{arch}.block_count", "u32", cfg["num_hidden_layers"]),
            (f"{arch}.feed_forward_length", "u32", cfg["intermediate_size"]), (f"{arch}.attention.head_count", "u32", heads),
            (f"{arch}.attention.head_count_kv", "u32", kv), (f"{arch}.rope.dimension_count", "u32", hd),
            (f"{arch}.attention.key_length", "u32", hd), (f"{arch}.attention.value_length", "u32", hd),
            (f"{arch}.rope.freq_base", "f32", theta), (f"{arch}.attention.layer_norm_rms_epsilon", "f32", float(cfg.get("rms_norm_eps", 1e-6))),
            (f"{arch}.vocab_size", "u32", size),
            ("tokenizer.ggml.model", "str", "gpt2"), ("tokenizer.ggml.pre", "str", kind),
            ("tokenizer.ggml.tokens", "arr", ("str", tokens)), ("tokenizer.ggml.token_type", "arr", ("i32", types)),
            ("tokenizer.ggml.merges", "arr", ("str", merges)), ("tokenizer.ggml.add_bos_token", "bool", bool(tcfg.get("add_bos_token")))]
    for key, name in (("bos_token", "bos"), ("eos_token", "eos"), ("pad_token", "padding")):
        if tid(key) is not None:
            meta.append((f"tokenizer.ggml.{name}_token_id", "u32", tid(key)))
    template = tcfg.get("chat_template")
    if not template and (folder / "chat_template.jinja").exists():
        template = (folder / "chat_template.jinja").read_text("utf-8")
    if isinstance(template, str):
        meta.append(("tokenizer.chat_template", "str", template))
    handles = [safe_open(str(f), "pt") for f in sorted(folder.glob("*.safetensors"))]
    where = {k: h for h in handles for k in h.keys()}

    def get(name):
        t = where[name].get_tensor(name).float()
        return t.numpy()

    def permute(w, n):  # το Hugging Face περιστρέφει μισά-μισά, το llama.cpp ζευγάρια
        return w.reshape(n, 2, w.shape[0] // n // 2, *w.shape[1:]).swapaxes(1, 2).reshape(w.shape)
    plan = [("token_embd.weight", "model.embed_tokens.weight", None)]
    names = {"attn_norm": "input_layernorm", "ffn_norm": "post_attention_layernorm", "attn_q": "self_attn.q_proj",
             "attn_k": "self_attn.k_proj", "attn_v": "self_attn.v_proj", "attn_output": "self_attn.o_proj",
             "ffn_gate": "mlp.gate_proj", "ffn_up": "mlp.up_proj", "ffn_down": "mlp.down_proj",
             "attn_q_norm": "self_attn.q_norm", "attn_k_norm": "self_attn.k_norm"}
    for i in range(cfg["num_hidden_layers"]):
        for g, h in names.items():
            for suffix in ("weight", "bias"):
                src = f"model.layers.{i}.{h}.{suffix}"
                if src in where:
                    fix = (heads if g == "attn_q" else kv if g == "attn_k" else None) if arch == "llama" else None
                    plan.append((f"blk.{i}.{g}.{suffix}", src, fix))
    plan.append(("output_norm.weight", "model.norm.weight", None))
    if "lm_head.weight" in where and not cfg.get("tie_word_embeddings"):
        plan.append(("output.weight", "lm_head.weight", None))
    extra = []
    if arch == "llama" and rp.get("rope_type") == "llama3":
        f = 1.0 / (theta ** (np.arange(0, hd, 2, dtype=np.float32) / hd))
        fac, lo, hi, old = rp.get("factor", 8.0), rp.get("low_freq_factor", 1.0), rp.get("high_freq_factor", 4.0), rp.get("original_max_position_embeddings", 8192)
        out_f = []
        for q in f:
            wl = 2 * math.pi / q
            if wl < old / hi:
                out_f.append(1.0)
            elif wl > old / lo:
                out_f.append(fac)
            else:
                sm = (old / wl - lo) / (hi - lo)
                out_f.append(1 / ((1 - sm) / fac + sm))
        extra.append(("rope_freqs.weight", np.asarray(out_f, np.float32)))
    shapes = []
    for g, src, fix in plan:
        shp = tuple(where[src].get_slice(src).get_shape())
        shapes.append((g, shp, np.float32 if len(shp) == 1 else np.float16))
    shapes += [(g, a.shape, np.float32) for g, a in extra]

    def load(k):
        if k < len(plan):
            g, src, fix = plan[k]
            a = get(src)
            return permute(a, fix) if fix else a
        return extra[k - len(plan)][1]
    write_tensors(out, meta, shapes, load)
    return tokens[eos] if eos is not None and eos < len(tokens) else None


def write_tensors(path, meta, shapes, load):
    """Γράφει GGUF: πρώτα οι πληροφορίες, μετά τα βάρη ένα ένα."""
    import numpy as np

    def s(x):
        b = x.encode("utf-8")
        return struct.pack("<Q", len(b)) + b

    def value(kind, v):
        if kind == "str":
            return s(v)
        if kind == "arr":
            sub, items = v
            return struct.pack("<IQ", GGUF_T[sub], len(items)) + b"".join(value(sub, x) for x in items)
        return struct.pack({"u32": "<I", "i32": "<i", "f32": "<f", "bool": "<?", "u64": "<Q"}[kind], v)
    tmp = Path(str(path) + ".tmp")
    with open(tmp, "wb") as f:
        f.write(b"GGUF" + struct.pack("<IQQ", 3, len(shapes), len(meta)))
        for k, kind, v in meta:
            f.write(s(k) + struct.pack("<I", GGUF_T[kind]) + value(kind, v))
        off = 0
        for name, shape, dt in shapes:
            nbytes = int(np.prod(shape)) * np.dtype(dt).itemsize
            f.write(s(name) + struct.pack("<I", len(shape)) + b"".join(struct.pack("<Q", d) for d in reversed(shape)))
            f.write(struct.pack("<IQ", 0 if dt == np.float32 else 1, off))
            off += (nbytes + 31) // 32 * 32
        f.write(b"\0" * (-f.tell() % 32))
        for k, (name, shape, dt) in enumerate(shapes):
            a = np.ascontiguousarray(load(k), dtype=dt)
            f.write(a.tobytes())
            f.write(b"\0" * (-a.nbytes % 32))
    os.replace(tmp, path)


def ollama_url():
    u = os.environ.get("OLLAMA_URL") or os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434"
    return (u if u.startswith("http") else "http://" + u).rstrip("/")


def register(name, files, body, quantize=None):
    import urllib.error
    import urllib.request
    base, digests = ollama_url(), {}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for f in files:
        h = hashlib.sha256()
        with open(f, "rb") as fh:
            while chunk := fh.read(2 ** 22):
                h.update(chunk)
        d = "sha256:" + h.hexdigest()
        try:
            opener.open(urllib.request.Request(f"{base}/api/blobs/{d}", method="HEAD"), timeout=30).close()
        except urllib.error.HTTPError:
            if f.stat().st_size > 2 ** 24:
                say(f"Ανεβαίνει στο Ollama: {f.name} ({gb(f.stat().st_size)})")
            with open(f, "rb") as fh:
                req = urllib.request.Request(f"{base}/api/blobs/{d}", data=fh, method="POST",
                                             headers={"Content-Length": str(f.stat().st_size), "Content-Type": "application/octet-stream"})
                opener.open(req, timeout=3600).close()
        except (urllib.error.URLError, OSError):
            raise NousError("Το Ollama δεν τρέχει σε αυτό το μηχάνημα. Άνοιξέ το (ollama.com/download) και ξανάτρεξε την εξαγωγή.") from None
        digests[f.name] = d
    req = {"model": name, "files": digests, "stream": True, **body}
    if quantize:
        req["quantize"] = quantize
    r = opener.open(urllib.request.Request(f"{base}/api/create", json.dumps(req).encode(), {"Content-Type": "application/json"}), timeout=7200)
    for line in r:
        d = json.loads(line)
        if d.get("error"):
            raise NousError("Το Ollama δεν δέχτηκε το μοντέλο: " + d["error"])
        if d.get("status") and "quantiz" in d["status"]:
            say("Ollama: " + d["status"])
