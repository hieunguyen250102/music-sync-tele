"""Dọn thư viện: chuẩn hoá tên file (nhạc remix/vinahouse), lọc trùng bằng vân tay âm thanh, đổi tên + hoàn tác.

Quy ước tên:  Tên Bài (Producer Remix) [Phiên bản].ext
  - Producer nhiều người nối bằng " x ".  Ca sĩ gốc chỉ ghi vào tag, không đưa vào tên file.
  - Cùng bài nhưng khác producer = bài khác.  Cùng producer nhưng khác bản (V2 / Fix / 2022) = khác phiên bản.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import time
import unicodedata
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from multiprocessing import get_context
from pathlib import Path
from typing import Iterable

import core

FP_DB = core.ROOT / "fingerprints.sqlite"
MIXXX_DB = Path.home() / ".mixxx" / "mixxxdb.sqlite"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta"
SKIP_DIRS = {"_duplicates"}


# ============================================================================ chữ
def has_marks(s: str) -> bool:
    """Có dấu tiếng Việt?"""
    return core.strip_accents(s) != s


def _drop_symbols(s: str) -> str:
    out = []
    for c in s:
        cat = unicodedata.category(c)
        if cat in ("So", "Sk", "Cs", "Co", "Cn", "Cf") or c in "♪♫★☆✪✓✔|•·":
            out.append(" ")
        else:
            out.append(c)
    return "".join(out)


_CJK = re.compile(r"[぀-ヿ㐀-鿿가-힯]")
_SP = re.compile(r"\s+")
REMIX_WORDS = {"remix", "rmx", "rmxx", "rmix", "rimix", "mix", "bootleg", "edit", "fix", "final", "remake", "rework", "flip"}
TRAIL_JUNK = {"full", "fulll", "fullll", "mp3", "wav", "hq", "official", "okok", "ok"}
VERSION_RE = re.compile(
    r"\b(?:ver(?:sion)?\.?\s*(?P<ver>\d+(?:\.\d+)?|fix|chuẩn|chuan|final|new|mới|moi)"
    r"|v\.?\s?(?P<v>\d+(?:\.\d+)?)(?![\w.])"
    r"|(?P<word>fix|final|remake|vip)(?P<vipn>\s?\d{1,4})?"
    r"|(?P<year>(?:19[89]\d|20[0-3]\d))"
    r"|2k(?P<k>\d{2})"
    r"|(?P<dot>\d\.\d))\b", re.I)
_LEAD_KEY = [re.compile(p, re.I) for p in (
    r"^\(\s*[A-G][#b]?m?\s*\)\s*",                          # ( D#m )
    r"^\d{1,2}[A-G][#b]?[A-Za-z]?\s*-\s*(?:\d{1,3}\s*-\s*)?",  # 7A - 135 -   3FC -   2a -
)]
_COPY = re.compile(r"(?:\s*\(\d\)|_\d|\s*-?\s+copy(?:\s*\(\d+\))?)$", re.I)
_COPY_LEAD = re.compile(r"^(?:copy\s*(?:\(\d+\)\s*)?of\s+|bản sao của\s+)", re.I)
_YTID = re.compile(r"[_ ](?=[A-Za-z0-9_-]{11}$)(?=.*\d)(?=.*[A-Z])(?=.*[a-z])[A-Za-z0-9_-]{11}$")
_BRACKET = re.compile(r"[\(\[]([^()\[\]]*)[\)\]]")
_SEG_SPLIT = re.compile(r"\s+-\s*|\s*-\s+|\s+[–—]\s*|\s*[–—]\s+")
_COLLAB = re.compile(r"\s+(?:x|ft\.?|feat\.?|featuring|vs\.?)\s+|\s*&\s*|\s*,\s*|\s+X\s+", re.I)


def clean_stem(stem: str) -> str:
    s = unicodedata.normalize("NFKC", stem).strip()
    s = _COPY.sub("", _COPY_LEAD.sub("", s)).strip()
    s = _YTID.sub("", s)
    s = _drop_symbols(s)
    s = re.sub(r"\s_+\s+|\s_+(?=\w{2})|(?<=\w{2})_+\s", " - ", s)   # "Bài _ Producer", "Bài _Producer"
    s = re.sub(r"(?<=[A-Za-z])_(?=(?:t|s|m|d|ll|re|ve)\b)", "'", s)      # Don_t -> Don't
    s = s.replace("_", " ")
    s = re.sub(r"\+{2,}", " ", s)
    s = re.sub(r"\(\s*\)|\[\s*\]", " ", s)
    s = _SP.sub(" ", s).strip(" -.")
    return unicodedata.normalize("NFC", s)


def pkey(s: str) -> str:
    """Khoá so producer: bỏ dấu, hoa/thường, khoảng trắng, chấm, 'DJ', đuôi 'Remix'."""
    w = core.norm_name(s).split()
    while w and w[0] in {"dj", "deejay", "prod", "producer", "mc", "by"}:
        w = w[1:]
    while w and (w[-1] in REMIX_WORDS or w[-1] in TRAIL_JUNK or re.fullmatch(r"(19|20)\d\d", w[-1])):
        w = w[:-1]
    return "".join(w)


def _initials(s: str) -> str:
    return "".join(x[0] for x in core.norm_name(s).split() if x)


_SMALL = {"ft", "x", "feat", "vs", "&"}
GENRES = {"go", "au", "viet", "edm", "trung", "anh", "hoa", "thai", "khmer", "lao", "house", "vina", "ke",
          "noname", "china", "nhac", "us", "uk", "cam"}


def tidy(s: str) -> str:
    s = _SP.sub(" ", s.replace("( ", "(").replace(" )", ")")).strip(" -_.,;")
    return re.sub(r"\(\s*\)", "", s).strip()


def title_case(s: str) -> str:
    s = tidy(re.sub(r"\b(?:feat\.?|ft\.)(?=\s)", "ft", s, flags=re.I))
    letters = [c for c in s if c.isalpha() and not _CJK.match(c)]
    whole_upper = letters and all(c.isupper() for c in letters)
    whole_lower = letters and all(c.islower() for c in letters)
    out = []
    for w in s.split(" "):
        lw = w.lower()
        if lw in _SMALL:
            out.append(lw)
        elif whole_upper or whole_lower or w.islower():
            out.append(w[:1].upper() + w[1:].lower() if (whole_upper or whole_lower) else w[:1].upper() + w[1:])
        else:
            out.append(w)
    return " ".join(out)


def nice_name(s: str) -> str:
    """Tên người (producer): giữ nguyên nếu đã có chữ hoa/thường hợp lý, viết hoa nếu toàn chữ thường."""
    s = tidy(s)
    return title_case(s) if s.islower() else s


# ============================================================================ từ điển producer
@dataclass
class Producers:
    """Ánh xạ cách viết -> tên chuẩn. user: {tên chuẩn: [cách viết khác]} do người dùng xác nhận."""
    user: dict[str, list[str]] = field(default_factory=dict)
    auto: dict[str, list[str]] = field(default_factory=dict)
    map: dict[str, str] = field(default_factory=dict)

    def build(self) -> "Producers":
        self.map = {}
        self._fuzzy = {}
        for src in (self.auto, self.user):       # người dùng ghi đè tự động
            for canon, aliases in src.items():
                for a in [canon, *(aliases or [])]:
                    k = pkey(a)
                    if k:
                        self.map[k] = canon
        return self

    def lookup(self, s: str) -> str | None:
        if not s:
            return None
        k = pkey(s)
        hit = self.map.get(k)
        if hit or len(k) < 6:
            return hit
        if not hasattr(self, "_fuzzy"):
            self._fuzzy: dict[str, str | None] = {}
        if k not in self._fuzzy:                       # lỗi gõ: "Thai Haong" ~ "Thái Hoàng"
            from rapidfuzz import fuzz, process
            m = process.extractOne(k, [x for x in self.map if len(x) >= 6], scorer=fuzz.ratio, score_cutoff=88)
            self._fuzzy[k] = self.map[m[0]] if m else None
        return self._fuzzy[k]

    def canonicals(self) -> list[str]:
        return sorted(set(self.map.values()), key=str.lower)


def _split_collab(s: str, prod: Producers | None) -> list[str]:
    s = tidy(re.sub(r"(?:\s+(?:x|X|ft\.?|feat\.?)(?=\s))+\s+", " x ", s))
    if not s:
        return []
    if prod and prod.lookup(s):
        return [s]
    return [p for p in (tidy(x) for x in _COLLAB.split(s)) if p]


def _strip_versions(s: str) -> tuple[str, list[str]]:
    """Tách các từ chỉ phiên bản ra khỏi chuỗi: 'Thái Hoàng Remix Fix 2019' -> ('Thái Hoàng Remix', ['Fix', '2019'])."""
    found: list[str] = []

    def rep(m: re.Match) -> str:
        if m.group("ver"):
            v = m.group("ver").lower()
            found.append({"fix": "Fix", "chuẩn": "Chuẩn", "chuan": "Chuẩn", "final": "Final", "new": "New",
                          "mới": "Mới", "moi": "Mới"}.get(v, "V" + v))
        elif m.group("v"):
            found.append("V" + m.group("v"))
        elif m.group("word"):
            w = m.group("word").lower()
            found.append({"fix": "Fix", "final": "Final", "remake": "Remake", "vip": "VIP"}[w]
                         + ((" " + m.group("vipn").strip()) if m.group("vipn") else ""))
        elif m.group("year"):
            found.append(m.group("year"))
        elif m.group("k"):
            found.append("20" + m.group("k"))
        elif m.group("dot"):
            found.append("V" + m.group("dot"))
        return " "
    out = VERSION_RE.sub(rep, s)
    out = " ".join(w for w in out.split() if w.lower() not in TRAIL_JUNK)
    return tidy(out), found


_REMIX_RX = re.compile(r"\b(?:remix|rmx+|rmix|rimix|mix|bootleg|edit|remake|rework|flip)\b", re.I)


def _prod_part(text: str, prod: Producers | None) -> tuple[list[str], list[str], bool]:
    """'Future feat. Nkim Sdie Remix' -> (['Future', 'Nkim Sdie'], versions, có_từ_remix)."""
    text = _BRACKET.sub(" ", text)
    had = bool(_REMIX_RX.search(text))
    # phần sau chữ Remix cuối cùng: chỉ giữ nếu là producer đã biết ("Thái Hoàng Remix Up" -> bỏ "Up")
    ms = list(re.finditer(r"\b(?:remix|rmx+|rmix|rimix)\b", text, re.I))
    if ms and prod is not None:
        tail = text[ms[-1].end():]
        tail_names = [n for n in _split_collab(_strip_versions(tail)[0], prod) if pkey(n)]
        if tail_names and not all(prod.lookup(n) for n in tail_names):
            text = text[:ms[-1].end()] + " " + " ".join(_strip_versions(tail)[1])
    t, vers = _strip_versions(text)
    words = t.split()
    while words and words[-1].lower() in REMIX_WORDS:
        words.pop()
    while words and words[0].lower() in {"dj", "deejay", "prod", "prod.", "by"}:
        had = had or words[0].lower().startswith("prod")
        words.pop(0)
    rest = " ".join(words)
    rest = re.sub(r"\b(?:remix|rmx+|rmix|rimix)\b", " x ", rest, flags=re.I)   # 'MinhSing Rmx X Tii Menh Rmx'
    names = [n for n in _split_collab(rest, prod) if n and pkey(n) and not pkey(n).isdigit()]
    return names, vers, had


# ============================================================================ tách tên
@dataclass
class Parsed:
    song: str = ""
    producers: list[str] = field(default_factory=list)
    version: str = ""
    singer: str = ""
    genre: str = ""
    extra: list[str] = field(default_factory=list)     # người up / ghi chú bị bỏ
    conf: str = "low"                                  # high | medium | low
    notes: list[str] = field(default_factory=list)
    source: str = "rule"                               # rule | ai | manual

    def to_dict(self) -> dict:
        return asdict(self)


def _looks_known(s: str, prod: Producers) -> bool:
    return any(prod.lookup(p) for p in _split_collab(s, prod)) or bool(prod.lookup(s))


def parse_name(file_name: str, folder: str | None, prod: Producers) -> Parsed:
    stem = core._AUDIO_EXT_RE.sub("", file_name)
    s = clean_stem(stem)
    p = Parsed()
    versions: list[str] = []
    prods: list[str] = []         # theo thứ tự xuất hiện
    strong = False

    # ---- tiền tố: tone/BPM, thể loại "(GÕ DẮT)"
    for _ in range(2):
        for rx in _LEAD_KEY:
            s = rx.sub("", s)
        m = re.match(r"^[\(\[]\s*([^()\[\]]{1,30}?)\s*[\)\]]\s*[-_]*\s*", s)
        g0 = m.group(1) if m else ""
        is_genre = bool(m) and (g0.upper() == g0 or core.norm_name(g0).split()[:1] and core.norm_name(g0).split()[0] in GENRES)
        if m and is_genre and not re.search(r"\b(remix|rmx|ft|feat)\b", g0, re.I) and not prod.lookup(g0):
            g = tidy(m.group(1))
            p.genre = p.genre or (g.upper() if len(g) <= 12 else g)
            s = s[m.end():]

    # ---- phần trong ngoặc
    keep_parts: list[str] = []

    def bracket(m: re.Match) -> str:
        nonlocal strong
        inner = tidy(m.group(1))
        before = s[:m.start()]
        if not inner:
            return " "
        low = inner.lower()
        if _CJK.search(before) and not re.search(r"\b(remix|rmx|mix)\b", low):
            return m.group(0)                          # (Tên dịch) của bài Hoa/Hàn -> giữ
        if re.match(r"^(ft|feat|featuring)\b\.?", low):
            p.singer = tidy(re.sub(r"^(ft|feat|featuring)\.?\s*", "", inner, flags=re.I))
            return " "
        names, vers, had = _prod_part(inner, prod)
        had = had or bool(re.search(r"\b(fix|final)\b", low))          # "(Zym Fix)", "(DJ BTN FIX)"
        if had or (names and any(prod.lookup(n) for n in names)):
            versions.extend(vers)
            if names:
                prods.extend(names)
                strong = True
            return " "
        if vers and not names:
            versions.extend(vers)
            return " "
        if len(inner.split()) >= 3 and not prod.lookup(inner):
            keep_parts.append(inner)                   # (Never Give It Up) = phụ đề của bài
            return m.group(0)
        p.extra.append(inner)                          # ( e Khanh ), (BRT): người up / ghi chú
        return " "

    s = _BRACKET.sub(bracket, s)
    s = tidy(s)

    # ---- tách đoạn theo dấu " - "
    segs = [tidy(x) for x in _SEG_SPLIT.split(s)]
    segs = [x for x in segs if x and x.lower() not in TRAIL_JUNK]

    kinds: list[str] = []
    seg_info: list[tuple[list[str], list[str], bool]] = []
    for i, seg in enumerate(segs):
        names, vers, had = _prod_part(seg, prod)
        base = _strip_versions(seg)[0]
        if not base or all(w.lower() in REMIX_WORDS for w in base.split()):
            kinds.append("version")
        elif had and names:
            kinds.append("strong")
        elif names and any(prod.lookup(n) for n in names) and len(segs) > 1:
            kinds.append("known")
        elif re.match(r"^(dj|deejay|prod\.?)\s", seg, re.I) and names:
            kinds.append("strong")
        else:
            kinds.append("other")
        seg_info.append((names, vers, had))

    # đoạn producer đầu tiên (ưu tiên vị trí >= 1: "Bài - Producer")
    pidx = next((i for i, k in enumerate(kinds) if i >= 1 and k in ("strong", "known")), None)
    if pidx is None and len(segs) >= 2 and kinds[0] in ("strong", "known"):
        pidx = 0                                       # "TH - Kẹo"
    from_bracket = bool(prods)
    song_segs: list[str] = []
    for i, seg in enumerate(segs):
        names, vers, had = seg_info[i]
        k = kinds[i]
        if k == "version":
            versions.extend(vers)
            continue
        if pidx is not None and i == pidx:
            prods.extend(names)
            versions.extend(vers)
            strong = strong or k == "strong" or any(prod.lookup(n) for n in names)
            continue
        if pidx is not None and 0 < pidx < i or (from_bracket and song_segs and i > 0 and k != "other"):
            # sau đoạn producer: cùng producer (viết khác) hoặc người up -> bỏ
            if k in ("strong", "known") and names and not from_bracket and pidx is not None and i == pidx + 1 \
                    and all(prod.lookup(n) for n in names):
                prods.extend(names)
            else:
                p.extra.append(seg)
            continue
        if from_bracket and song_segs and k == "other" and i >= 1 and len(song_segs) >= 1 and \
                (i == len(segs) - 1) and len(segs) >= 3:
            p.extra.append(seg)                        # "... (Future Remix) - Người Up"
            continue
        song_segs.append(seg)

    # "Bài Remix - Producer": chữ Remix dính cuối tên bài
    def cut_tail(x: str) -> str:
        nonlocal strong
        words = x.split()
        # "Mạc Vấn Quy Kỳ BT Remix" -> producer nằm ngay trước chữ Remix
        for j in range(len(words) - 1, 0, -1):
            if words[j].lower() in ("remix", "rmx", "rmix"):
                for n in range(min(4, j), 0, -1):
                    cand = " ".join(words[j - n:j])
                    if prod.lookup(cand) and j - n >= 1:
                        prods.append(cand)
                        strong = True
                        tail = _strip_versions(" ".join(words[j + 1:]))
                        versions.extend(tail[1])
                        if tail[0]:
                            p.extra.append(tail[0])
                        return " ".join(words[:j - n])
                break
        while words and words[-1].lower() in REMIX_WORDS:
            w = words.pop().lower()
            if w in ("fix", "final", "remake"):
                versions.append(w.capitalize())
        return " ".join(words)

    song_segs = [cut_tail(x) for x in song_segs]
    clean_segs = []
    for x in song_segs:
        base, vers = _strip_versions(x)
        versions.extend(vers)
        if base:
            clean_segs.append(base)
    # trong tên bài có "ft <producer>"? (TH - Fairy One Bad ft Le Duy)
    if clean_segs:
        last = clean_segs[-1]
        m = re.search(r"\s+(?:ft\.?|feat\.?)\s+(.+)$", last, re.I)
        if m and prods and _looks_known(m.group(1), prod):
            prods.extend(_split_collab(m.group(1), prod))
            clean_segs[-1] = last[:m.start()]

    guessed = False
    if len(clean_segs) == 1:
        p.song = clean_segs[0]
    elif len(clean_segs) == 2:
        if prods:
            p.singer, p.song = p.singer or clean_segs[0], clean_segs[1]
        else:                                          # "Bài - Ai Đó": quy ước remix thường là Bài - Producer
            p.song = clean_segs[0]
            prods.extend(_split_collab(clean_segs[1], prod))
            guessed = True
    elif len(clean_segs) >= 3:
        p.singer, p.song = clean_segs[0], clean_segs[1]
        p.extra.extend(clean_segs[2:])
        p.notes.append("tên có nhiều đoạn, cần xem lại")
    if keep_parts and not p.song:
        p.song = keep_parts[0]

    # producer từ thư mục
    from_folder = False
    if not prods and folder:
        fp = prod.lookup(folder)
        if fp:
            prods.append(fp)
            from_folder = True
            p.notes.append(f"producer lấy theo thư mục “{folder}”")

    # chuẩn hoá producer
    canon: list[str] = []
    unknown = []
    for n in prods:
        c = prod.lookup(n)
        if not c:
            unknown.append(n)
            c = nice_name(n)
        if c and pkey(c) not in {pkey(x) for x in canon}:
            canon.append(c)
    p.producers = canon
    order = {"V": 0, "F": 1, "C": 1, "R": 2}
    vs = list(dict.fromkeys(versions))
    vs.sort(key=lambda v: (v[:1].isdigit(), order.get(v[:1], 1)))
    p.version = " ".join(vs)
    p.song = title_case(p.song) if p.song else ""
    p.singer = nice_name(p.singer) if p.singer else ""

    # độ tin cậy
    if not p.song:
        p.conf = "low"
        p.notes.append("không tách được tên bài")
    elif not p.producers:
        p.conf = "low"
        p.notes.append("chưa rõ producer")
    elif guessed and unknown:
        p.conf = "low"
        p.notes.append(f"đoán “{', '.join(unknown)}” là producer")
    elif from_folder or (unknown and not strong) or len(clean_segs) >= 3 or any(len(u.split()) >= 3 for u in unknown):
        p.conf = "medium"
    else:
        p.conf = "high"
    if unknown and p.conf != "low":
        p.notes.append("producer chưa có trong từ điển: " + ", ".join(unknown))
    return p


def build_name(p: Parsed, ext: str) -> str:
    name = p.song or "Không Rõ Tên"
    if p.producers:
        name += f" ({' x '.join(p.producers)} Remix)"
    if p.version:
        name += f" [{p.version}]"
    name = core.safe(name)
    return name[:180] + ext.lower()


def identity(p: Parsed) -> str:
    """Khoá nhận diện một bài (không gồm phiên bản): tên bài + nhóm producer."""
    return core.norm_name(p.song) + "|" + ",".join(sorted(pkey(x) for x in p.producers))


# ============================================================================ học từ điển từ thư viện
def learn_producers(names: list[tuple[str, str | None]], extra_known: Iterable[str] = (),
                    user: dict[str, list[str]] | None = None) -> dict[str, list[str]]:
    """Tự gom các cách viết producer từ tên file + tên thư mục + tên nghệ sĩ Telegram.

    names: [(file_name, folder)].  Trả về {tên chuẩn: [cách viết khác]}.
    """
    strong: Counter = Counter()
    weak: Counter = Counter()
    variants: dict[str, Counter] = defaultdict(Counter)

    def add(n: str, cnt: Counter, w: int = 1):
        n = tidy(n)
        k = pkey(n)
        if not k or len(k) < 2 or k.isdigit() or len(n.split()) > 4:
            return
        cnt[k] += w
        variants[k][n] += w

    for fname, folder in names:
        s = clean_stem(core._AUDIO_EXT_RE.sub("", fname))
        for m in _BRACKET.finditer(s):
            names_, _, had = _prod_part(m.group(1), None)
            if had:
                for n in names_:
                    add(n, strong)
        segs = [tidy(x) for x in _SEG_SPLIT.split(_BRACKET.sub(" ", s)) if tidy(x)]
        for i, seg in enumerate(segs):
            names_, _, had = _prod_part(seg, None)
            if (had and i >= 1) or re.match(r"^(dj|deejay|prod\.?)\s", seg, re.I):
                for n in names_:
                    add(n, strong)
            elif i == len(segs) - 1 and i >= 1 and len(segs) == 2:
                for n in names_:
                    add(n, weak)
            elif i == 0 and len(segs) == 2:
                for n in names_:
                    add(n, weak)
    for n in extra_known:
        add(n, strong, 3)
    known = {k for k, c in strong.items() if c >= 1}
    known |= {k for k, c in weak.items() if c >= 6 and k in strong or c >= 12}
    folders = Counter(f for _, f in names if f)
    for folder, c in folders.items():
        for f in _SEG_SPLIT.split(folder):              # "DangQuang - Đăng Thoan" -> 2 cách viết
            k = pkey(f)
            if k and any(k == x or (len(k) >= 4 and (x.startswith(k) or k.startswith(x))) for x in known):
                known.add(k)
                variants[k][tidy(f)] += 1
                strong[k] += 2

    # gom cụm: trùng khoá, tiền tố (future ⊂ futuredaproducer), chữ cái đầu (th = Thái Hoàng)
    total = {k: strong[k] * 3 + weak[k] for k in known}
    order = sorted(known, key=lambda k: -total[k])
    parent: dict[str, str] = {k: k for k in order}

    def find(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    for i, a in enumerate(order):
        for b in order[:i]:
            short = min(len(a), len(b))
            if short >= 4 and (a.startswith(b) or b.startswith(a)) and \
                    (short >= 5 or abs(len(a) - len(b)) <= max(len(a), len(b)) * 0.6):
                parent[find(a)] = find(b)
                break
    multi = {k: v for k, v in variants.items() if k in known}
    for a in order:
        if 2 <= len(a) <= 3 and a.isalpha():
            hits: Counter = Counter()
            for b in order:
                if b != a and len(b) >= 4 and total[b] >= 3 and any(_initials(v) == a for v in multi[b]):
                    hits[find(b)] += total[b]
            top = hits.most_common(2)
            if top and (len(top) == 1 or top[0][1] >= 3 * top[1][1]):   # "TH" = Thái Hoàng áp đảo "Tom HP"
                parent[find(a)] = top[0][0]

    clusters: dict[str, list[str]] = defaultdict(list)
    for k in order:
        clusters[find(k)].append(k)

    def score(v: str, c: int) -> tuple:
        k = pkey(v)
        mixed = not v.isupper() and not v.islower()
        bad = v.lower().startswith(("dj ", "deejay ")) or v.lower().endswith((" remix", " rmx", " mix")) or " - " in v
        return (len(k) >= 4, not bad, has_marks(v), mixed or (len(k) <= 3 and v.isupper()), c, -len(v))

    out: dict[str, list[str]] = {}
    for root, keys in clusters.items():
        allv: Counter = Counter()
        for k in keys:
            allv.update(variants[k])
        if sum(total[k] for k in keys) < 2:
            continue
        best = max(allv.items(), key=lambda kv: score(*kv))[0]
        best = nice_name(best)
        out[best] = sorted({v for v in allv if v != best}, key=str.lower)
    # không gợi ý lại thứ người dùng đã xác nhận
    if user:
        ukeys = {pkey(a) for c, al in user.items() for a in [c, *(al or [])]}
        out = {c: al for c, al in out.items() if pkey(c) not in ukeys}
    return out


_CORPUS: dict[str, Counter] = {}


def build_accent_corpus(texts: Iterable[str]) -> dict[str, Counter]:
    """{tên không dấu: Counter(các cách viết có dấu)} để khôi phục dấu cho tên bài."""
    corpus: dict[str, Counter] = defaultdict(Counter)
    for t in texts:
        s = clean_stem(core._AUDIO_EXT_RE.sub("", t))
        s = _BRACKET.sub(" - ", s)
        for seg in _SEG_SPLIT.split(s):
            seg = _strip_versions(seg)[0]
            if has_marks(seg) and 1 <= len(seg.split()) <= 10:
                corpus[core.norm_name(seg)][title_case(seg)] += 1
    return corpus


VN_SYL = set("""anh em yeu nguoi cua khong toi trong mot la co thi nhu nhung da di ve den minh tinh ai con doi
nho thuong buon vui chi dung roi cho nay nao dau gio mua nang hoa trai tim xa lai lam ta ban cung voi mai hai
ba bon nam sau bay tam chin muoi cau chuyen ngay dem chieu sang toi phai biet duoc noi moi thoi lan lieu kiep
huynh de giang ho tu quan song nuoc trang sao ben nhau hen ho chua tung ngo mat khoc cuoi tham tra nang my""".split())


def looks_vietnamese(s: str) -> bool:
    w = core.norm_name(s).split()
    return bool(w) and sum(x in VN_SYL for x in w) / len(w) >= 0.5


def restore_marks(song: str, corpus: dict[str, Counter]) -> str | None:
    if not song or has_marks(song):
        return None
    hit = corpus.get(core.norm_name(song))
    if hit:
        return hit.most_common(1)[0][0]
    parts = re.split(r"(\s+(?:ft|x)\s+)", song)          # mashup "A ft B": khôi phục từng phần
    if len(parts) > 1:
        fixed = [restore_marks(x, corpus) or x if i % 2 == 0 else x for i, x in enumerate(parts)]
        if fixed != parts:
            return "".join(fixed)
    return None


# ============================================================================ Gemini (AI Studio, key miễn phí)
AI_PROMPT_VER = "v1"
AI_SCHEMA = {
    "type": "ARRAY",
    "items": {
        "type": "OBJECT",
        "properties": {
            "id": {"type": "INTEGER"},
            "song": {"type": "STRING"},
            "singer": {"type": "STRING"},
            "producers": {"type": "ARRAY", "items": {"type": "STRING"}},
            "version": {"type": "STRING"},
            "genre": {"type": "STRING"},
            "confident": {"type": "BOOLEAN"},
        },
        "required": ["id", "song", "producers", "confident"],
    },
}


def _ai_prompt(items: list[dict], known: list[str]) -> str:
    lines = "\n".join(json.dumps({"id": it["id"], "file": it["file"], "folder": it.get("folder") or "",
                                  "guess": it.get("guess") or {}}, ensure_ascii=False) for it in items)
    return f"""Bạn chuẩn hoá tên file nhạc remix (chủ yếu Vinahouse / nhạc remix Việt Nam, có cả bài Âu, Hoa).
Với mỗi file, tách ra:
- song: tên bài gốc. Bài tiếng Việt viết thiếu dấu thì KHÔI PHỤC ĐỦ DẤU tiếng Việt cho đúng tên bài
  (vd "Rat Lau Roi Moi Khoc" -> "Rất Lâu Rồi Mới Khóc"). Bài tiếng Anh/Hoa giữ nguyên, không dịch.
  Viết hoa chữ cái đầu mỗi từ. Bỏ rác: Full, MP3, tone/BPM (7A, D#m, 135), năm, tên web, tên người up.
  Mashup "A ft B" (hai tên bài) thì giữ "A ft B".
- singer: ca sĩ gốc nếu có (không phải producer), không có thì "".
- producers: người làm bản remix (DJ/producer), KHÔNG phải ca sĩ, KHÔNG phải người đăng/up lại.
  Nếu trùng (kể cả viết tắt/viết khác) với tên trong danh sách producer đã biết thì trả về đúng tên trong danh sách.
  Không chắc ai remix thì để [] — không bịa. "folder" (thư mục hoặc kênh Telegram chứa file) thường là tên producer.
- version: phiên bản nếu có: "V2", "Fix", "Final", "Remake", "VIP", năm "2022"… ghép bằng dấu cách. Không có thì "".
- genre: thể loại ghi ở đầu tên như (GÕ), (GÕ DẮT), (ÂU), (VIỆT) nếu có.
- confident: true nếu bạn khá chắc chắn.
  Kiểu đặt tên vinahouse hay gặp: "Tên Bài - Tên DJ" hoặc "Tên DJ - Tên Bài" -> phần tên người thường là PRODUCER
  (trừ khi đó rõ ràng là ca sĩ gốc nổi tiếng). Kênh "DJ/Producer X" -> X là producer.
"guess" là kết quả tách bằng luật (có thể sai), chỉ để tham khảo.

Producer đã biết: {", ".join(known[:400])}

Danh sách file (mỗi dòng một JSON):
{lines}

Trả về JSON array, mỗi phần tử ứng với một id."""


def _http_json(url: str, key: str, body: dict | None = None, timeout: int = 120) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if body is not None else "GET",
                                 headers={"x-goog-api-key": key, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


# ---- nhiều key, xoay vòng khi hết quota (Google tính quota riêng từng project + model)
_ENV_KEY = re.compile(r"^\s*(?:export\s+)?GEMINI_API_KEYS?\s*=\s*(.*)$")
_KEY_BLOCK: dict[tuple[str, str], tuple[float, str]] = {}   # (key, model) -> (đến lúc, lý do)
_KEY_BAD: dict[str, str] = {}                               # key sai / bị khoá


def keys_from_env_file(path: str) -> list[str]:
    """Đọc GEMINI_API_KEY / GEMINI_API_KEYS (ngăn bằng dấu phẩy) từ file .env của dự án khác."""
    try:
        text = Path(os.path.expanduser(path)).read_text(encoding="utf-8")
    except OSError:
        return []
    out: list[str] = []
    for line in text.splitlines():
        m = _ENV_KEY.match(line)
        if m:
            out += [k.strip().strip("\"'") for k in m.group(1).split("#")[0].split(",")]
    return [k for k in out if k]


def gemini_keys(cfg: dict) -> list[str]:
    keys = [cfg.get("gemini_api_key") or "", *(cfg.get("gemini_api_keys") or [])]
    if cfg.get("gemini_keys_file"):
        keys += keys_from_env_file(cfg["gemini_keys_file"])
    return list(dict.fromkeys(k.strip() for k in keys if k and k.strip()))


def mask_key(k: str) -> str:
    return f"{k[:4]}…{k[-4:]}" if len(k) > 10 else "…"


def _pacific_midnight() -> float:
    """Quota ngày của Google reset lúc 0h giờ Thái Bình Dương."""
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    now = datetime.now(ZoneInfo("America/Los_Angeles"))
    return (now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).timestamp() + 60


def _usable(keys: list[str], model: str) -> list[str]:
    now = time.time()
    return [k for k in keys if k not in _KEY_BAD and _KEY_BLOCK.get((k, model), (0, ""))[0] <= now]


def key_status(keys: list[str], model: str) -> str:
    now = time.time()
    bad = sum(1 for k in keys if k in _KEY_BAD)
    daily = sum(1 for k in keys if k not in _KEY_BAD and _KEY_BLOCK.get((k, model), (0, ""))[0] > now
                and _KEY_BLOCK[(k, model)][1] == "daily")
    parts = [f"{len(keys)} key"]
    if daily:
        parts.append(f"{daily} hết quota hôm nay")
    if bad:
        parts.append(f"{bad} key lỗi")
    return " · ".join(parts)


def _err_detail(e: urllib.error.HTTPError) -> str:
    detail = e.read().decode(errors="ignore")
    try:
        err = json.loads(detail)["error"]
        return json.dumps(err, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        return detail


def _err_msg(detail: str) -> str:
    try:
        return json.loads(detail)["message"]
    except Exception:  # noqa: BLE001
        return detail[:300]


def gemini_check(keys: list[str] | str, model: str) -> str:
    keys = [keys] if isinstance(keys, str) else keys
    if not keys:
        raise RuntimeError("Chưa có key.")
    ok, errs, name = 0, [], model
    for k in keys:
        try:
            info = _http_json(f"{GEMINI_URL}/models/{model}", k, timeout=20)
            name = info.get("displayName") or model
            ok += 1
            _KEY_BAD.pop(k, None)
        except urllib.error.HTTPError as e:
            msg = _err_msg(_err_detail(e))
            errs.append(f"{mask_key(k)}: {msg[:120]}")
            if e.code in (400, 401, 403):
                _KEY_BAD[k] = msg
        except OSError as e:
            errs.append(f"{mask_key(k)}: {e}")
    if not ok:
        raise RuntimeError("Không key nào dùng được – " + "; ".join(errs))
    return f"{name} · {ok}/{len(keys)} key dùng được" + (" · lỗi: " + "; ".join(errs) if errs else "")


FALLBACK_MODEL = "gemini-flash-lite-latest"     # nhanh, quota rộng; dùng khi model chính quá tải / hết quota


def gemini_parse(keys: list[str] | str, model: str, items: list[dict], known: list[str], progress=core._noop,
                 cancel=None, batch: int = 60, on_batch=None) -> dict[int, dict]:
    """items: [{'id', 'file', 'folder', 'guess'}] -> {id: {...}}.

    Nhiều key: key đang dùng hết quota ngày / bị giới hạn mỗi phút / không hợp lệ -> chuyển ngay sang key kế.
    Model chính quá tải (503) hoặc mọi key hết quota -> chuyển sang model dự phòng. Hết cả hai thì chờ (nếu chỉ
    là giới hạn mỗi phút) hoặc dừng và báo. on_batch(part_result) được gọi sau mỗi lô để lưu dần."""
    keys = [keys] if isinstance(keys, str) else list(keys)
    models = list(dict.fromkeys([model, FALLBACK_MODEL, "gemini-3.5-flash-lite"]))
    mi = 0
    out: dict[int, dict] = {}
    n = len(items)

    def sleep(sec: int) -> bool:
        for _ in range(sec):
            if cancel is not None and cancel.is_set():
                return False
            time.sleep(1)
        return True

    def next_model(why: str) -> bool:
        nonlocal mi
        if mi + 1 < len(models):
            mi += 1
            progress(f"{why} – chuyển sang {models[mi]}", None)
            return True
        return False

    for k in range(0, n, batch):
        if cancel is not None and cancel.is_set():
            break
        part = items[k:k + batch]
        body = {"contents": [{"role": "user", "parts": [{"text": _ai_prompt(part, known)}]}],
                "generationConfig": {"responseMimeType": "application/json", "responseSchema": AI_SCHEMA,
                                     "temperature": 0.1}}
        got: dict[int, dict] = {}
        bad_json = busy = 0
        while True:
            cur = models[mi]
            live = _usable(keys, cur)
            if not live:
                if next_model(f"Mọi key hết lượt cho {cur}"):
                    continue
                now = time.time()
                waits = [u for (kk, mm), (u, why) in _KEY_BLOCK.items() if kk in keys and mm in models and u > now]
                soon = min(waits) - now if waits else 0
                if not waits or soon > 120:
                    raise RuntimeError("Hết quota Gemini của mọi key cho hôm nay (" + key_status(keys, cur)
                                       + "). Phần đã đọc được vẫn được lưu; mai bấm chạy tiếp.")
                progress(f"Mọi key đang bị giới hạn mỗi phút – chờ {int(soon) + 1}s …", None)
                if not sleep(int(soon) + 1):
                    return out
                mi = 0
                continue
            key = live[0]
            try:
                res = _http_json(f"{GEMINI_URL}/models/{cur}:generateContent", key, body, timeout=150)
                text = "".join(pt.get("text", "") for pt in res["candidates"][0]["content"]["parts"])
                for obj in json.loads(text):
                    if isinstance(obj, dict) and "id" in obj:
                        got[int(obj["id"])] = obj
                break
            except urllib.error.HTTPError as e:
                detail = _err_detail(e)
                if e.code == 429:
                    daily = "PerDay" in detail or "per day" in detail.lower()
                    m = re.search(r'"retryDelay":\s*"(\d+)', detail)
                    until = _pacific_midnight() if daily else time.time() + (int(m.group(1)) + 2 if m else 30)
                    _KEY_BLOCK[(key, cur)] = (until, "daily" if daily else "rate")
                    if len(keys) > 1:
                        progress(f"Key {mask_key(key)} {'hết quota hôm nay' if daily else 'bị giới hạn mỗi phút'}"
                                 " – chuyển key khác", None)
                    continue
                if e.code in (400, 401, 403) and ("API key" in detail or "PERMISSION_DENIED" in detail
                                                  or "API_KEY" in detail):
                    _KEY_BAD[key] = _err_msg(detail)
                    progress(f"Key {mask_key(key)} không dùng được – chuyển key khác", None)
                    continue
                if e.code == 404 and len(models) > 1:       # model đã bị Google gỡ -> bỏ khỏi danh sách
                    models.pop(mi)
                    mi = min(mi, len(models) - 1)
                    progress(f"Không dùng được model {cur} – chuyển sang {models[mi]}", None)
                    continue
                if e.code in (500, 502, 503, 504):
                    if next_model(f"{cur} đang quá tải ({e.code})"):
                        continue
                    busy += 1
                    if busy <= 4:
                        progress(f"Gemini đang quá tải ({e.code}) – chờ {15 * busy}s rồi thử lại …", None)
                        if not sleep(15 * busy):
                            return out
                        mi = 0
                        continue
                raise RuntimeError(f"Gemini báo lỗi {e.code}: {_err_msg(detail)[:300]}") from None
            except (KeyError, IndexError, ValueError) as e:
                bad_json += 1
                if bad_json < 3:
                    continue
                progress(f"Gemini trả về dữ liệu lạ ({e}) – bỏ qua {len(part)} dòng", None)
                break
            except OSError as e:          # mất mạng / quá thời gian chờ
                if next_model(f"{cur} trả lời quá chậm"):
                    continue
                busy += 1
                if busy > 4:
                    raise RuntimeError(f"Không gọi được Gemini: {e}") from None
                if not sleep(5 * busy):
                    return out
        out.update(got)
        if on_batch and got:
            on_batch(got)
        progress(f"AI đã đọc {min(k + batch, n)}/{n} tên ({models[mi]})", min(k + batch, n) / max(n, 1))
    return out


# ============================================================================ CSDL
def lib_db(con: sqlite3.Connection) -> None:
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS lib_ops(
            id INTEGER PRIMARY KEY AUTOINCREMENT, batch TEXT, kind TEXT, old_path TEXT, new_path TEXT,
            old_tags TEXT, ts TEXT, undone INTEGER DEFAULT 0);
        CREATE INDEX IF NOT EXISTS lib_ops_batch ON lib_ops(batch);
        CREATE TABLE IF NOT EXISTS lib_edits(path TEXT PRIMARY KEY, data TEXT);
        CREATE TABLE IF NOT EXISTS ai_cache(k TEXT PRIMARY KEY, data TEXT);
        CREATE TABLE IF NOT EXISTS dup_ignore(a TEXT, b TEXT, PRIMARY KEY(a, b));
        """)
    con.commit()


def ai_key(model: str, file_name: str, folder: str | None) -> str:
    return hashlib.sha1(f"{AI_PROMPT_VER}|{model}|{folder or ''}|{file_name}".encode()).hexdigest()


def fp_db() -> sqlite3.Connection:
    con = sqlite3.connect(FP_DB, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.executescript(
        """
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS fp(path TEXT PRIMARY KEY, mtime REAL, size INTEGER, dur REAL, bitrate INTEGER,
                                      data BLOB, err TEXT, hash TEXT);
        """)
    return con


# ============================================================================ quét thư viện
@dataclass
class LibFile:
    path: str
    root: str
    folder: str | None          # thư mục chứa (None nếu nằm ngay thư mục gốc)
    size: int
    mtime: float
    duration: int
    tag_artist: str | None
    tag_title: str | None

    @property
    def name(self) -> str:
        return os.path.basename(self.path)

    @property
    def ext(self) -> str:
        return os.path.splitext(self.path)[1].lower()


def list_library(cfg: dict, con: sqlite3.Connection, progress=core._noop) -> list[LibFile]:
    core.refresh_local(cfg, con, progress)
    roots = [str(d) for d in core.music_dirs(cfg) if d.exists()]
    out = []
    for r in con.execute("SELECT * FROM local_files"):
        p = r["path"]
        root = next((x for x in sorted(roots, key=len, reverse=True) if p.startswith(x.rstrip("/") + "/")), None)
        if root is None:
            continue
        rel = os.path.relpath(p, root).split(os.sep)
        if any(x in SKIP_DIRS for x in rel[:-1]):
            continue
        parent = os.path.basename(os.path.dirname(p))
        folder = parent if os.path.dirname(p) != root.rstrip("/") else None
        out.append(LibFile(p, root, folder, r["size"] or 0, r["mtime"] or 0, r["duration"] or 0,
                           r["artist"], r["title"]))
    out.sort(key=lambda f: f.path.lower())
    return out


# ============================================================================ vân tay âm thanh
# Kiểu Philips (Haitsma & Kalker): 33 dải tần log 300–2000 Hz, mỗi khung 32 bit = dấu của hiệu năng lượng
# giữa các dải và giữa 2 khung liền nhau. Bền với khác định dạng/bitrate (MP3 320 vs WAV), nhưng khác
# hẳn khi phần beat/bản phối khác -> 2 bản remix khác producer dùng chung vocal vẫn bị tách ra.
FP_SR = 5512
FP_FRAME = 2048
FP_HOP = 128                         # ~23 ms / khung
FP_SECONDS = 150
FPS = FP_SR / FP_HOP


def _band_matrix():
    import numpy as np
    freqs = np.fft.rfftfreq(FP_FRAME, 1 / FP_SR)
    edges = np.geomspace(300, 2000, 34)
    m = np.zeros((freqs.size, 33), np.float32)
    for b in range(33):
        m[(freqs >= edges[b]) & (freqs < edges[b + 1]), b] = 1
    return m


def fingerprint(path: str):
    import av
    import numpy as np

    with av.open(path) as c:
        st = c.streams.audio[0]
        dur = float(c.duration) / 1e6 if c.duration else float((st.duration or 0) * (st.time_base or 0))
        bitrate = int(c.bit_rate or st.bit_rate or 0)
        res = av.AudioResampler(format="flt", layout="mono", rate=FP_SR)
        chunks, total, limit = [], 0, FP_SECONDS * FP_SR
        for frame in c.decode(st):
            for f in res.resample(frame):
                a = f.to_ndarray().reshape(-1)
                chunks.append(a)
                total += a.size
            if total >= limit:
                break
        for f in res.resample(None):
            chunks.append(f.to_ndarray().reshape(-1))
    if not chunks:
        return np.zeros(0, np.uint32), dur, bitrate
    x = np.concatenate(chunks)[:limit].astype(np.float32)
    if x.size < FP_FRAME * 4:
        return np.zeros(0, np.uint32), dur, bitrate
    win = np.hanning(FP_FRAME).astype(np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(x, FP_FRAME)[::FP_HOP]
    bands = _band_matrix()
    e = np.empty((frames.shape[0], 33), np.float32)
    for s in range(0, frames.shape[0], 512):
        blk = frames[s:s + 512] * win
        e[s:s + 512] = (np.abs(np.fft.rfft(blk, axis=1)) ** 2).astype(np.float32) @ bands
    d = e[:, :-1] - e[:, 1:]
    bits = (d[1:] - d[:-1]) > 0
    w = (np.uint64(1) << np.arange(32, dtype=np.uint64))
    fp = (bits.astype(np.uint64) * w).sum(1).astype(np.uint32)
    return fp, dur, bitrate


def _fp_init() -> None:
    try:
        os.nice(10)                    # nhường máy cho việc khác
    except OSError:
        pass


def _fp_worker(path: str):
    try:
        fp, dur, br = fingerprint(path)
        return path, fp.tobytes(), dur, br, None
    except Exception as e:  # noqa: BLE001
        return path, b"", 0.0, 0, str(e)[:200]


def update_fingerprints(files: list[LibFile], progress=core._noop, cancel=None) -> dict[str, dict]:
    """Tính vân tay cho file mới/đổi (đa tiến trình), cache trong fingerprints.sqlite."""
    con = fp_db()
    cached = {r["path"]: r for r in con.execute("SELECT path, mtime, size FROM fp")}
    todo = [f.path for f in files if not (f.path in cached and cached[f.path]["mtime"] == f.mtime
                                          and cached[f.path]["size"] == f.size)]
    meta = {f.path: f for f in files}
    if todo:
        progress(f"Tính vân tay âm thanh cho {len(todo)} file (lần đầu hơi lâu, các lần sau chỉ tính file mới) …", 0)
        workers = max(1, (os.cpu_count() or 4) // 2)
        done = 0
        # mỗi tiến trình chỉ 1 luồng numpy/ffmpeg, tránh N tiến trình x N luồng làm treo máy
        for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
            os.environ.setdefault(k, "1")
        with ProcessPoolExecutor(max_workers=workers, mp_context=get_context("spawn"), initializer=_fp_init) as ex:
            futs = [ex.submit(_fp_worker, p) for p in todo]
            batch = []
            for fu in as_completed(futs):
                path, data, dur, br, err = fu.result()
                f = meta[path]
                batch.append((path, f.mtime, f.size, dur, br, data, err, None))
                done += 1
                if len(batch) >= 50:
                    con.executemany("INSERT OR REPLACE INTO fp VALUES(?,?,?,?,?,?,?,?)", batch)
                    con.commit()
                    batch = []
                if done % 20 == 0 or done == len(todo):
                    progress(f"Vân tay: {done}/{len(todo)} · {os.path.basename(path)}", done / len(todo))
                if cancel is not None and cancel.is_set():
                    for x in futs:
                        x.cancel()
                    break
            if batch:
                con.executemany("INSERT OR REPLACE INTO fp VALUES(?,?,?,?,?,?,?,?)", batch)
                con.commit()
    paths = set(meta)
    gone = [p for p in cached if p not in paths]
    if gone:
        con.executemany("DELETE FROM fp WHERE path=?", [(g,) for g in gone])
        con.commit()
    out = {r["path"]: dict(r) for r in con.execute("SELECT * FROM fp") if r["path"] in paths}
    con.close()
    return out


def byte_hashes(files: list[LibFile], progress=core._noop) -> dict[str, str]:
    """Hash toàn file, chỉ cho các file trùng kích thước (rẻ)."""
    by_size: dict[int, list[LibFile]] = defaultdict(list)
    for f in files:
        by_size[f.size].append(f)
    cand = [f for g in by_size.values() if len(g) > 1 for f in g]
    con = fp_db()
    cached = {r["path"]: (r["mtime"], r["size"], r["hash"]) for r in con.execute("SELECT path, mtime, size, hash FROM fp")}
    out = {}
    for i, f in enumerate(cand):
        c = cached.get(f.path)
        if c and c[0] == f.mtime and c[1] == f.size and c[2]:
            out[f.path] = c[2]
            continue
        h = hashlib.blake2b(digest_size=16)
        try:
            with open(f.path, "rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
        except OSError:
            continue
        out[f.path] = h.hexdigest()
        con.execute("UPDATE fp SET hash=? WHERE path=?", (out[f.path], f.path))
        if i % 20 == 0:
            progress(f"So từng byte các file cùng kích thước: {i}/{len(cand)}", None)
    con.commit()
    con.close()
    return out


@dataclass
class PairSim:
    ber: float          # tỉ lệ bit lệch ở vị trí khớp nhất (0 = y hệt, ~0.5 = không liên quan)
    cover: float        # tỉ lệ đoạn ~6s giống nhau trong phần chồng lên nhau
    overlap: float      # số giây chồng lên nhau
    offset: float       # lệch thời gian (s): b chậm hơn a bao nhiêu


def compare_fp(a, b, delta: int) -> PairSim:
    import numpy as np
    lo = max(0, delta)
    hi = min(a.size, b.size + delta)
    if hi - lo < 256:
        return PairSim(0.5, 0.0, 0.0, delta / FPS)
    x = a[lo:hi] ^ b[lo - delta:hi - delta]
    bits = np.bitwise_count(x).astype(np.float32)
    ber = float(bits.mean() / 32)
    nb = bits.size // 256
    blocks = bits[:nb * 256].reshape(nb, 256).mean(1) / 32
    cover = float((blocks < 0.30).mean()) if nb else 0.0
    return PairSim(ber, cover, (hi - lo) / FPS, delta / FPS)


def find_similar(fps: dict[str, "object"], progress=core._noop, min_votes: int = 6) -> dict[tuple[str, str], PairSim]:
    """Tìm các cặp file có âm thanh giống nhau bất kể tên: chỉ mục giá trị 32-bit + bỏ phiếu độ lệch."""
    import numpy as np

    paths = [p for p, a in fps.items() if a is not None and a.size >= 512]
    if len(paths) < 2:
        return {}
    progress(f"So vân tay giữa {len(paths)} file …", None)
    step = 2
    vals, fid, pos = [], [], []
    for i, p in enumerate(paths):
        a = fps[p]
        idx = np.arange(0, a.size, step)
        vals.append(a[idx])
        fid.append(np.full(idx.size, i, np.int32))
        pos.append(idx.astype(np.int32))
    vals = np.concatenate(vals)
    fid = np.concatenate(fid)
    pos = np.concatenate(pos)
    order = np.argsort(vals, kind="stable")
    vals, fid, pos = vals[order], fid[order], pos[order]
    bounds = np.flatnonzero(np.diff(vals)) + 1
    starts = np.concatenate(([0], bounds))
    ends = np.concatenate((bounds, [vals.size]))
    lens = ends - starts
    del vals
    # Sinh cặp (file_i, file_j, độ lệch) theo từng độ dài nhóm, hoàn toàn bằng numpy (giá trị quá phổ biến
    # như đoạn im lặng bị bỏ). Khoá int64: fi<<42 | fj<<21 | (độ lệch/4 + 2^20).
    keys = []
    for L_ in range(2, 9):
        st = starts[lens == L_]
        if st.size == 0:
            continue
        for a in range(L_):
            for b in range(a + 1, L_):
                fa, fb = fid[st + a].astype(np.int64), fid[st + b].astype(np.int64)
                d = (pos[st + a] - pos[st + b]).astype(np.int64)
                ok = fa != fb
                fa, fb, d = fa[ok], fb[ok], d[ok]
                swap = fa > fb
                lo, hi = np.where(swap, fb, fa), np.where(swap, fa, fb)
                d = np.where(swap, -d, d) // 4 + (1 << 20)
                keys.append((lo << 42) | (hi << 21) | d)
    if not keys:
        return {}
    allk = np.concatenate(keys)
    del keys
    uk, cnt = np.unique(allk, return_counts=True)
    del allk
    pair = uk >> 21
    dq = (uk & ((1 << 21) - 1)) - (1 << 20)
    # cộng phiếu của độ lệch kề nhau (lệch nửa khung do mã hoá khác nhau)
    tot = cnt.copy()
    same_prev = np.concatenate(([False], (pair[1:] == pair[:-1]) & (dq[1:] - dq[:-1] == 1)))
    same_next = np.concatenate(((pair[:-1] == pair[1:]) & (dq[1:] - dq[:-1] == 1), [False]))
    tot[same_prev] += cnt[np.flatnonzero(same_prev) - 1]
    tot[same_next] += cnt[np.flatnonzero(same_next) + 1]
    keep = tot >= min_votes
    best: dict[tuple[int, int], tuple[int, int]] = {}
    for pk, d, t in zip(pair[keep].tolist(), dq[keep].tolist(), tot[keep].tolist()):
        i, j = pk >> 21, pk & ((1 << 21) - 1)
        if t > best.get((i, j), (0, 0))[0]:
            best[(i, j)] = (t, d)
    progress(f"Kiểm tra kỹ {len(best)} cặp nghi trùng …", None)
    out = {}
    for (i, j), (_, dq) in best.items():
        a, b = fps[paths[i]], fps[paths[j]]
        sims = [compare_fp(a, b, d) for d in range(dq * 4 - 6, dq * 4 + 10)]
        s = min(sims, key=lambda x: x.ber)
        if s.cover >= 0.2:
            out[(paths[i], paths[j])] = s
    return out


# ============================================================================ nhóm trùng
KIND_LABEL = {
    "bytes": "Giống hệt từng byte",
    "same": "Cùng một bản thu",
    "reup": "Âm thanh trùng nhưng ghi khác producer",
    "near": "Gần giống (bản fix / cắt / kéo dài?)",
    "versions": "Cùng tên & producer, âm thanh khác",
}


def sim_class(s: PairSim) -> str | None:
    if s.ber <= 0.06 and s.cover >= 0.9:             # thực tế đo: cùng bản thu khác bitrate ~0.00–0.05
        return "same"
    if s.cover >= 0.5:
        return "near"
    return None


# ============================================================================ tag
def read_tags_full(path: str) -> dict:
    """Ảnh chụp các tag sẽ bị sửa (để hoàn tác)."""
    from mutagen import File as MFile

    out = {"title": None, "artist": None, "genre": None, "orig_artist": None, "orig_name": None}
    try:
        m = MFile(path)
    except Exception:  # noqa: BLE001
        return out
    if m is None or m.tags is None:
        return out
    t = m.tags
    try:
        from mutagen.id3 import ID3
        if isinstance(t, ID3):
            g = lambda k: str(t[k].text[0]) if k in t and t[k].text else None  # noqa: E731
            out.update(title=g("TIT2"), artist=g("TPE1"), genre=g("TCON"), orig_artist=g("TOPE"),
                       orig_name=g("TXXX:ORIGINAL_FILENAME"))
            return out
    except Exception:  # noqa: BLE001
        pass
    try:
        keys = {"title": ["title", "©nam"], "artist": ["artist", "©ART"], "genre": ["genre", "©gen"],
                "orig_artist": ["originalartist"], "orig_name": ["original_filename", "----:com.apple.iTunes:ORIGINAL_FILENAME"]}
        for k, cands in keys.items():
            for c in cands:
                if c in t:
                    v = t[c]
                    v = v[0] if isinstance(v, list) and v else v
                    out[k] = v.decode() if isinstance(v, bytes) else str(v)
                    break
    except Exception:  # noqa: BLE001
        pass
    return out


def write_tags(path: str, vals: dict) -> None:
    """vals: title / artist / genre / orig_artist / orig_name (None = xoá)."""
    from mutagen import File as MFile
    from mutagen.id3 import ID3, TCON, TIT2, TOPE, TPE1, TXXX

    m = MFile(path)
    if m is None:
        raise RuntimeError("không đọc được file")
    if m.tags is None:
        m.add_tags()
    t = m.tags
    if isinstance(t, ID3):
        frames = {"title": ("TIT2", TIT2), "artist": ("TPE1", TPE1), "genre": ("TCON", TCON),
                  "orig_artist": ("TOPE", TOPE)}
        for k, (fid, cls) in frames.items():
            if k not in vals:
                continue
            t.delall(fid)
            if vals[k]:
                t.add(cls(encoding=3, text=[vals[k]]))
        if "orig_name" in vals:
            t.delall("TXXX:ORIGINAL_FILENAME")
            if vals["orig_name"]:
                t.add(TXXX(encoding=3, desc="ORIGINAL_FILENAME", text=[vals["orig_name"]]))
        m.save()
        return
    mp4 = path.lower().endswith((".m4a", ".mp4", ".alac", ".aac"))
    names = ({"title": "©nam", "artist": "©ART", "genre": "©gen", "orig_artist": None,
              "orig_name": "----:com.apple.iTunes:ORIGINAL_FILENAME"} if mp4 else
             {"title": "title", "artist": "artist", "genre": "genre", "orig_artist": "originalartist",
              "orig_name": "original_filename"})
    for k, v in vals.items():
        key = names.get(k)
        if not key:
            continue
        if v:
            t[key] = [v.encode() if key.startswith("----") else v]
        elif key in t:
            del t[key]
    m.save()


# ============================================================================ Mixxx
def mixxx_running() -> bool:
    try:
        return subprocess.run(["pgrep", "-x", "mixxx"], capture_output=True).returncode == 0
    except OSError:
        return False


def mixxx_refs(paths: Iterable[str]) -> dict[str, dict]:
    """{path: {'cues': n, 'playlists': n}} cho các file có trong thư viện Mixxx (đọc, không sửa)."""
    if not MIXXX_DB.exists():
        return {}
    paths = list(paths)
    out: dict[str, dict] = {}
    try:
        con = sqlite3.connect(f"file:{MIXXX_DB}?mode=ro", uri=True, timeout=5)
        rows = con.execute(
            "SELECT tl.location, l.id, (SELECT COUNT(*) FROM cues c WHERE c.track_id=l.id),"
            " (SELECT COUNT(*) FROM PlaylistTracks pt WHERE pt.track_id=l.id)"
            " FROM track_locations tl JOIN library l ON l.location=tl.id WHERE l.mixxx_deleted=0").fetchall()
        con.close()
    except sqlite3.Error:
        return {}
    want = set(paths)
    for loc, _id, cues, pls in rows:
        if loc in want:
            out[loc] = {"cues": cues, "playlists": pls}
    return out


def mixxx_relocate(pairs: list[tuple[str, str]], tags: dict[str, dict] | None = None) -> int:
    """Cập nhật đường dẫn (và tên/nghệ sĩ nếu có) trong Mixxx để không mất cue/playlist. Sao lưu DB trước."""
    if not pairs or not MIXXX_DB.exists():
        return 0
    bak = MIXXX_DB.with_name(f"mixxxdb.sqlite.bak-{time.strftime('%Y%m%d-%H%M%S')}")
    shutil.copy2(MIXXX_DB, bak)
    con = sqlite3.connect(MIXXX_DB, timeout=10)
    n = 0
    try:
        for old, new in pairs:
            cur = con.execute("UPDATE track_locations SET location=?, filename=?, directory=? WHERE location=?",
                              (new, os.path.basename(new), os.path.dirname(new), old))
            n += cur.rowcount
            t = (tags or {}).get(new)
            if t and cur.rowcount:
                con.execute("UPDATE library SET title=COALESCE(?, title), artist=COALESCE(?, artist),"
                            " genre=COALESCE(?, genre) WHERE location=(SELECT id FROM track_locations WHERE location=?)",
                            (t.get("title"), t.get("artist"), t.get("genre"), new))
        con.commit()
    finally:
        con.close()
    return n


# ============================================================================ đổi tên / chuyển file + hoàn tác
def _update_paths(con: sqlite3.Connection, pairs: list[tuple[str, str]]) -> None:
    fcon = fp_db()
    for old, new in pairs:
        try:
            st = os.stat(new)
            mt, sz = st.st_mtime, st.st_size
        except OSError:
            mt = sz = None
        con.execute("UPDATE OR REPLACE local_files SET path=?, mtime=COALESCE(?, mtime), size=COALESCE(?, size)"
                    " WHERE path=?", (new, mt, sz, old))
        con.execute("UPDATE tracks SET local_path=? WHERE local_path=?", (new, old))
        con.execute("UPDATE OR REPLACE lib_edits SET path=? WHERE path=?", (new, old))
        con.execute("UPDATE OR IGNORE dup_ignore SET a=? WHERE a=?", (new, old))
        con.execute("UPDATE OR IGNORE dup_ignore SET b=? WHERE b=?", (new, old))
        fcon.execute("UPDATE OR REPLACE fp SET path=?, mtime=COALESCE(?, mtime), size=COALESCE(?, size), hash=NULL"
                     " WHERE path=?", (new, mt, sz, old))
    con.commit()
    fcon.commit()
    fcon.close()
    core._LOCAL_KEY_CACHE.clear()


def _new_batch() -> str:
    return time.strftime("%Y%m%d-%H%M%S-") + os.urandom(3).hex()


def _free_name(path: str, own: str | None = None) -> str:
    if not os.path.exists(path) or (own and os.path.exists(own) and os.path.samefile(path, own)):
        return path
    stem, ext = os.path.splitext(path)
    for i in range(2, 100):
        cand = f"{stem} ({i}){ext}"
        if not os.path.exists(cand):
            return cand
    raise RuntimeError(f"Không tìm được tên trống cho {path}")


def apply_renames(con: sqlite3.Connection, items: list[dict], write_tag: bool, progress=core._noop) -> dict:
    """items: [{'path', 'new_name', 'song', 'producers', 'version', 'singer', 'genre'}]. Đổi tên trong cùng thư mục."""
    batch = _new_batch()
    ts = time.strftime("%Y-%m-%d %H:%M")
    done, errors, pairs, tag_map = 0, [], [], {}
    for i, it in enumerate(items):
        old = it["path"]
        new_name = core.safe(it["new_name"].strip())
        if not os.path.splitext(new_name)[1]:
            new_name += os.path.splitext(old)[1].lower()
        if not os.path.exists(old):
            errors.append(f"{os.path.basename(old)}: không còn file")
            continue
        new = os.path.join(os.path.dirname(old), new_name)
        try:
            old_tags = read_tags_full(old) if write_tag else None
            if new != old:
                new = _free_name(new, own=old)
                os.rename(old, new)
            tags = None
            if write_tag:
                pr = it.get("producers") or []
                prods = (pr if isinstance(pr, str) else " x ".join(pr)) or None
                title = os.path.splitext(os.path.basename(new))[0]
                tags = {"title": title, "artist": prods, "genre": it.get("genre") or old_tags.get("genre"),
                        "orig_artist": it.get("singer") or old_tags.get("orig_artist"),
                        "orig_name": old_tags.get("orig_name") or os.path.basename(old)}
                try:
                    write_tags(new, tags)
                    tag_map[new] = tags
                except Exception as e:  # noqa: BLE001
                    errors.append(f"{os.path.basename(new)}: đổi tên được nhưng không ghi được tag ({e})")
            if new != old or tags:
                con.execute("INSERT INTO lib_ops(batch, kind, old_path, new_path, old_tags, ts) VALUES(?,?,?,?,?,?)",
                            (batch, "rename", old, new, json.dumps(old_tags, ensure_ascii=False) if tags else None, ts))
                pairs.append((old, new))
                done += 1
        except OSError as e:
            errors.append(f"{os.path.basename(old)}: {e}")
        if i % 25 == 0:
            progress(f"Đổi tên {i + 1}/{len(items)}", (i + 1) / max(len(items), 1))
    con.commit()
    _update_paths(con, pairs)
    moved = mixxx_relocate([(o, n) for o, n in pairs if o != n or n in tag_map], tag_map) if pairs else 0
    return {"batch": batch, "done": done, "errors": errors, "mixxx": moved}


def dup_root(cfg: dict) -> Path:
    d = cfg.get("dup_dir")
    if d:
        return core.expand(d)
    dirs = core.music_dirs(cfg)
    base = dirs[0] if dirs else Path.home() / "Music"
    return base.parent / (base.name + "_trung_lap")


def move_duplicates(con: sqlite3.Connection, cfg: dict, paths: list[str], progress=core._noop) -> dict:
    """Chuyển file thừa sang thư mục riêng (ngoài thư viện, Mixxx không quét lại), giữ cấu trúc thư mục."""
    root = dup_root(cfg)
    roots = sorted((str(d) for d in core.music_dirs(cfg)), key=len, reverse=True)
    batch = _new_batch()
    ts = time.strftime("%Y-%m-%d %H:%M")
    pairs, errors = [], []
    for p in paths:
        base = next((r for r in roots if p.startswith(r.rstrip("/") + "/")), os.path.dirname(p))
        dest = root / os.path.relpath(p, base)
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            d = _free_name(str(dest))
            shutil.move(p, d)
            con.execute("INSERT INTO lib_ops(batch, kind, old_path, new_path, old_tags, ts) VALUES(?,?,?,?,?,?)",
                        (batch, "move", p, d, None, ts))
            pairs.append((p, d))
        except OSError as e:
            errors.append(f"{os.path.basename(p)}: {e}")
    con.commit()
    for old, _ in pairs:
        con.execute("DELETE FROM local_files WHERE path=?", (old,))
    con.commit()
    core._LOCAL_KEY_CACHE.clear()
    fcon = fp_db()
    fcon.executemany("DELETE FROM fp WHERE path=?", [(o,) for o, _ in pairs])
    fcon.commit()
    fcon.close()
    mixxx_relocate(pairs)
    return {"batch": batch, "done": len(pairs), "errors": errors, "dest": str(root), "moved": [o for o, _ in pairs]}


def batches(con: sqlite3.Connection, limit: int = 20) -> list[dict]:
    return [dict(r) for r in con.execute(
        "SELECT batch, kind, MIN(ts) ts, COUNT(*) n, SUM(undone) undone FROM lib_ops GROUP BY batch, kind"
        " ORDER BY batch DESC LIMIT ?", (limit,))]


def undo_batch(con: sqlite3.Connection, batch: str) -> dict:
    rows = con.execute("SELECT * FROM lib_ops WHERE batch=? AND undone=0 ORDER BY id DESC", (batch,)).fetchall()
    pairs, errors, restored_moves = [], [], []
    for r in rows:
        old, new = r["old_path"], r["new_path"]
        try:
            if not os.path.exists(new):
                errors.append(f"{os.path.basename(new)}: không còn file")
                continue
            if r["kind"] == "rename" and r["old_tags"]:
                try:
                    write_tags(new, json.loads(r["old_tags"]))
                except Exception as e:  # noqa: BLE001
                    errors.append(f"{os.path.basename(new)}: không khôi phục được tag ({e})")
            if new != old:
                if os.path.exists(old):
                    errors.append(f"{os.path.basename(old)}: đã có file trùng tên ở chỗ cũ, bỏ qua")
                    continue
                os.makedirs(os.path.dirname(old), exist_ok=True)
                shutil.move(new, old)
            con.execute("UPDATE lib_ops SET undone=1 WHERE id=?", (r["id"],))
            (restored_moves if r["kind"] == "move" else pairs).append((new, old))
        except OSError as e:
            errors.append(f"{os.path.basename(new)}: {e}")
    con.commit()
    _update_paths(con, pairs)
    mixxx_relocate(pairs + restored_moves)
    return {"done": len(pairs) + len(restored_moves), "errors": errors}


# ============================================================================ phân tích (cho giao diện)
def row_id(path: str) -> str:
    return hashlib.sha1(path.encode()).hexdigest()[:12]


_CORPUS_CACHE: dict = {"n": -1, "corpus": {}}


def accent_corpus(con: sqlite3.Connection, files: list[LibFile]) -> dict[str, Counter]:
    n = con.execute("SELECT COUNT(*) FROM tracks").fetchone()[0] + len(files)
    if _CORPUS_CACHE["n"] != n:
        texts = [f.name for f in files] + [r[0] for r in con.execute("SELECT file_name FROM tracks") if r[0]]
        _CORPUS_CACHE.update(n=n, corpus=build_accent_corpus(texts))
    return _CORPUS_CACHE["corpus"]


def producers_for(cfg: dict, files: list[LibFile]) -> Producers:
    user = cfg.get("producers") or {}
    auto = learn_producers([(f.name, f.folder) for f in files], list((cfg.get("artists") or {}).keys()), user)
    return Producers(user=user, auto=auto).build()


def _parsed_from(d: dict, prod: Producers, source: str) -> Parsed:
    prods = d.get("producers") or []
    if isinstance(prods, str):
        prods = [x for x in (tidy(y) for y in re.split(r"\s+x\s+|,", prods)) if x]
    canon = []
    for n in prods:
        c = prod.lookup(n) or nice_name(n)
        if c and pkey(c) not in {pkey(x) for x in canon}:
            canon.append(c)
    return Parsed(song=tidy(d.get("song") or ""), producers=canon, version=tidy(d.get("version") or ""),
                  singer=tidy(d.get("singer") or ""), genre=tidy(d.get("genre") or ""),
                  conf=d.get("conf") or ("high" if d.get("confident", True) else "medium"), source=source,
                  notes=list(d.get("notes") or []))


def make_row(f: LibFile, p: Parsed, manual_name: str | None = None) -> dict:
    new_name = manual_name or build_name(p, f.ext)
    return {
        "id": row_id(f.path), "path": f.path, "folder": f.folder or "", "name": f.name, "ext": f.ext,
        "song": p.song, "producers": " x ".join(p.producers), "version": p.version, "singer": p.singer,
        "genre": p.genre, "new_name": new_name, "name_manual": bool(manual_name), "conf": p.conf,
        "source": p.source, "notes": "; ".join(p.notes), "changed": new_name != f.name,
        "no_marks": bool(p.song) and not has_marks(p.song) and looks_vietnamese(p.song),
        "duration": f.duration,
    }


def analyze(cfg: dict, con: sqlite3.Connection, progress=core._noop) -> tuple[list[dict], Producers, list[LibFile]]:
    lib_db(con)
    files = list_library(cfg, con, progress)
    progress(f"Tách tên {len(files)} file …", None)
    prod = producers_for(cfg, files)
    corpus = accent_corpus(con, files)
    edits = {r["path"]: json.loads(r["data"]) for r in con.execute("SELECT * FROM lib_edits")}
    model = cfg.get("gemini_model") or DEFAULT_MODEL
    ai = {r["k"]: json.loads(r["data"]) for r in con.execute("SELECT * FROM ai_cache")}
    rows = []
    for f in files:
        e = edits.get(f.path)
        if e:
            p = _parsed_from(e, prod, "manual")
            p.conf = "high"
            rows.append(make_row(f, p, e.get("new_name") if e.get("name_manual") else None))
            continue
        a = ai.get(ai_key(model, f.name, f.folder))
        if a and a.get("song"):
            p = _parsed_from(a, prod, "ai")
            if not p.producers and f.folder and prod.lookup(f.folder):
                p.producers = [prod.lookup(f.folder)]
                p.notes.append(f"producer lấy theo thư mục “{f.folder}”")
            if not p.producers:
                p.conf = "low"
                p.notes.append("chưa rõ producer")
        else:
            p = parse_name(f.name, f.folder, prod)
        fixed = restore_marks(p.song, corpus)
        if fixed and fixed != p.song:
            p.song = fixed
            p.notes.append("đã thêm dấu theo tên bài ở file khác")
        rows.append(make_row(f, p))
    progress(f"Đã phân tích {len(rows)} file", 1.0)
    return rows, prod, files


DEFAULT_MODEL = "gemini-flash-latest"


def ai_fill(cfg: dict, con: sqlite3.Connection, rows: list[dict], prod: Producers, progress=core._noop,
            cancel=None) -> int:
    """Nhờ Gemini xử lý các dòng chưa chắc / thiếu dấu (chưa có trong cache). Trả về số dòng được AI xử lý."""
    keys = gemini_keys(cfg)
    if not keys:
        raise RuntimeError("Chưa có Gemini API key (trang Cài đặt).")
    model = cfg.get("gemini_model") or DEFAULT_MODEL
    cached = {r["k"] for r in con.execute("SELECT k FROM ai_cache")}
    todo = [r for r in rows if r["source"] == "rule" and (r["conf"] != "high" or r["no_marks"])
            and ai_key(model, r["name"], r["folder"] or None) not in cached]
    if not todo:
        return 0
    items = [{"id": i, "file": r["name"], "folder": r["folder"],
              "guess": {"song": r["song"], "producers": r["producers"], "version": r["version"]}}
             for i, r in enumerate(todo)]
    progress(f"Gửi {len(items)} tên file cho Gemini ({model}) …", 0)
    def save(part: dict[int, dict]):
        for i, obj in part.items():
            if 0 <= i < len(todo):
                r = todo[i]
                con.execute("INSERT OR REPLACE INTO ai_cache VALUES(?,?)",
                            (ai_key(model, r["name"], r["folder"] or None), json.dumps(obj, ensure_ascii=False)))
        con.commit()

    res = gemini_parse(keys, model, items, prod.canonicals(), progress, cancel, on_batch=save)
    return len(res)


def save_edit(con: sqlite3.Connection, row: dict) -> None:
    con.execute("INSERT OR REPLACE INTO lib_edits VALUES(?,?)", (row["path"], json.dumps({
        "song": row["song"], "producers": row["producers"], "version": row["version"], "singer": row["singer"],
        "genre": row["genre"], "new_name": row["new_name"], "name_manual": row["name_manual"]}, ensure_ascii=False)))
    con.commit()


def drop_edit(con: sqlite3.Connection, path: str) -> None:
    con.execute("DELETE FROM lib_edits WHERE path=?", (path,))
    con.commit()


def producer_counts(rows: list[dict]) -> Counter:
    c: Counter = Counter()
    for r in rows:
        for p in (r["producers"] or "").split(" x "):
            if p:
                c[p] += 1
    return c


# ============================================================================ nhóm trùng (cho giao diện)
def scan_duplicates(cfg: dict, con: sqlite3.Connection, rows: list[dict], files: list[LibFile],
                    progress=core._noop, cancel=None) -> list[dict]:
    import numpy as np

    lib_db(con)
    fprows = update_fingerprints(files, progress, cancel)
    if cancel is not None and cancel.is_set():
        return []
    hashes = byte_hashes(files, progress)
    fps = {p: np.frombuffer(r["data"], np.uint32) for p, r in fprows.items() if r.get("data")}
    pairs = find_similar(fps, progress)
    ignored = {(r["a"], r["b"]) for r in con.execute("SELECT a, b FROM dup_ignore")}

    def ign(a, b):
        return (a, b) in ignored or (b, a) in ignored

    by_path = {r["path"]: r for r in rows}
    parent: dict[str, str] = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    edge: dict[tuple[str, str], str] = {}
    # 1) giống hệt từng byte
    by_hash: dict[str, list[str]] = defaultdict(list)
    for p, h in hashes.items():
        by_hash[h].append(p)
    for ps in by_hash.values():
        for x in ps[1:]:
            if not ign(ps[0], x):
                parent[find(x)] = find(ps[0])
                edge[(ps[0], x)] = "bytes"
    # 2) âm thanh giống nhau
    sims: dict[tuple[str, str], PairSim] = {}
    for (a, b), s in pairs.items():
        c = sim_class(s)
        if c and not ign(a, b):
            parent[find(b)] = find(a)
            edge.setdefault((a, b), c)
            sims[(a, b)] = sims[(b, a)] = s
    groups: dict[str, list[str]] = defaultdict(list)
    for p in list(parent):
        groups[find(p)].append(p)
    out = []
    in_audio = set()
    for members in groups.values():
        if len(members) < 2:
            continue
        in_audio.update(members)
        kinds = {edge.get((a, b)) or edge.get((b, a)) for a in members for b in members if a < b} - {None}
        prods = [{pkey(x) for x in (by_path.get(m, {}).get("producers") or "").split(" x ") if x} for m in members]
        differ = any(a and b and not (a & b) for i, a in enumerate(prods) for b in prods[i + 1:])
        durs = [fprows.get(m, {}).get("dur") or 0 for m in members]
        identical = kinds <= {"bytes", "same"}
        if identical and differ:                     # cùng âm thanh, khác producer -> người dùng tự chọn
            kind = "reup"
        elif kinds == {"bytes"}:
            kind = "bytes"
        elif identical and max(durs) - min(durs) <= 2:
            kind = "same"
        else:
            kind = "near"
        out.append(_group(kind, members, by_path, fprows, sims))
    # 3) cùng tên bài + producer nhưng âm thanh khác (V1/V2/Fix…): để người dùng nghe rồi chọn
    by_ident: dict[str, list[str]] = defaultdict(list)
    for r in rows:
        if r["path"] in in_audio or not r["song"] or not r["producers"]:
            continue
        ident = core.norm_name(r["song"]) + "|" + ",".join(sorted(pkey(x) for x in r["producers"].split(" x ")))
        by_ident[ident].append(r["path"])
    for ps in by_ident.values():
        if len(ps) >= 2 and not all(ign(a, b) for i, a in enumerate(ps) for b in ps[i + 1:]):
            out.append(_group("versions", ps, by_path, fprows, sims))
    order = ["bytes", "same", "reup", "near", "versions"]
    out.sort(key=lambda g: (order.index(g["kind"]), g["members"][0]["name"].lower()))
    refs = mixxx_refs(m["path"] for g in out for m in g["members"])
    for g in out:
        for m in g["members"]:
            r = refs.get(m["path"])
            m["cues"], m["playlists"] = (r["cues"], r["playlists"]) if r else (0, 0)
            m["mixxx"] = bool(r)
        _default_keep(g)
    return out


def _group(kind: str, members: list[str], by_path: dict, fprows: dict, sims: dict) -> dict:
    ms = []
    first = members[0]
    for p in members:
        fr = fprows.get(p) or {}
        r = by_path.get(p) or {}
        ext = os.path.splitext(p)[1].lower()
        dur = fr.get("dur") or r.get("duration") or 0
        try:
            size = os.path.getsize(p)
        except OSError:
            size = 0
        s = sims.get((first, p))
        ms.append({
            "id": row_id(p), "path": p, "name": os.path.basename(p), "folder": r.get("folder") or "",
            "ext": ext.lstrip("."), "lossless": ext in core.LOSSLESS_EXTS, "size_mb": round(size / 1e6, 1),
            "duration": f"{int(dur) // 60}:{int(dur) % 60:02d}" if dur else "", "dur": dur,
            "kbps": int((fr.get("bitrate") or 0) / 1000), "producers": r.get("producers") or "",
            "new_name": r.get("new_name") or "",
            "sim": (f"giống {round(s.cover * 100)}%" + (f", lệch {s.offset:+.1f}s" if abs(s.offset) >= 0.5 else ""))
            if s else "",
            "keep": True,
        })
    return {"id": row_id("|".join(sorted(members))), "kind": kind, "label": KIND_LABEL[kind], "members": ms}


def _default_keep(g: dict) -> None:
    if g["kind"] not in ("bytes", "same"):
        return                                         # bản khác nhau: để người dùng nghe rồi chọn
    best = max(g["members"], key=lambda m: (m["lossless"], round(m["kbps"] / 64), m["cues"] > 0,
                                            m["playlists"] > 0, bool(m["producers"]), -len(m["name"])))
    for m in g["members"]:
        m["keep"] = m is best


def ignore_group(con: sqlite3.Connection, paths: list[str]) -> None:
    con.executemany("INSERT OR IGNORE INTO dup_ignore VALUES(?,?)",
                    [(a, b) for i, a in enumerate(paths) for b in paths[i + 1:]])
    con.commit()


# ============================================================================ đối chiếu Telegram theo tên bài + producer
# Quy ước của người dùng: cùng tên bài nhưng KHÁC producer = bài khác. Bộ so khớp mờ trong core chỉ nhìn chuỗi
# ký tự nên hay nhầm (ghép "Bốn Chữ Lắm - An Nguyễn" với "Chiếc Khăn Gió Ấm - VA Remix", hoặc bỏ sót
# "Fly Away - Ben Heineken" khi trong máy là "(GÕ) Fly Away - Ben heineken 2018 Remix"). Ở đây tách cả hai
# phía thành (tên bài, producer, bản) rồi so theo đúng quy ước đó.
_SONGKEY_Y = re.compile(r"y")
_IDENT_CACHE: dict = {"sig": None, "tg": {}, "lib": {}}
TG_AI_NS = "tg"              # "model" trong khoá cache AI cho tên Telegram (không phụ thuộc model đang chọn)


def song_key(s: str) -> str:
    """kỷ/kỉ, Mây/May, khoảng trắng… -> cùng một khoá."""
    return _SONGKEY_Y.sub("i", core.norm_name(s)).replace(" ", "")


def _version_key(v: str) -> str:
    return " ".join(sorted(w for w in core.norm_name(v).split() if not re.fullmatch(r"(19|20)\d\d", w)))


def _prod_match(a: str, b: str) -> bool:
    if a == b:
        return True
    if min(len(a), len(b)) >= 3 and (a.startswith(b) or b.startswith(a)):    # Ben ~ Ben Heineken
        return True
    from rapidfuzz import fuzz
    return min(len(a), len(b)) >= 4 and fuzz.ratio(a, b) >= 85              # Ben Heniken ~ Ben Heineken


def _prod_overlap(xs: set[str], ys: set[str]) -> bool:
    return any(_prod_match(a, b) for a in xs for b in ys)


def _pkeys(p: Parsed, prod: Producers) -> set[str]:
    return {pkey(prod.lookup(x) or x) for x in p.producers if pkey(x)}


_CHANNEL_PREFIX = re.compile(r"^\s*(?:dj\s*/\s*producer|producer|dj|deejay)\s+", re.I)


def channel_producer(artist: str) -> str:
    """"DJ/Producer Haozi" -> "Haozi" (tên kênh/topic dùng như thư mục chứa file)."""
    return _CHANNEL_PREFIX.sub("", artist or "").strip() or artist


def tg_ai_key(file_name: str, artist: str) -> str:
    return ai_key(TG_AI_NS, file_name, artist)


def _folder_of(path: str, roots: list[str]) -> str | None:
    d = os.path.dirname(path)
    return None if d.rstrip("/") in roots else os.path.basename(d)


def refine_results(cfg: dict, con: sqlite3.Connection, results: list, local: list, progress=core._noop) -> dict:
    """Chỉnh trạng thái bài Telegram (core.Result) theo (tên bài, producer). Trả về thống kê thay đổi."""
    from rapidfuzz import fuzz

    lib_db(con)
    roots = [str(d).rstrip("/") for d in [*core.music_dirs(cfg), core.download_dir(cfg)]]
    paths = list(dict.fromkeys(lt.path for lt in local))
    names = [(os.path.basename(p), _folder_of(p, roots)) for p in paths]
    user = cfg.get("producers") or {}
    auto = learn_producers(names, list((cfg.get("artists") or {}).keys()), user)
    prod = Producers(user=user, auto=auto).build()
    _IDENT_CACHE["prod"] = prod
    model = cfg.get("gemini_model") or DEFAULT_MODEL
    sig = (hashlib.sha1(json.dumps(prod.map, sort_keys=True).encode()).hexdigest(), model)
    if _IDENT_CACHE["sig"] != sig:
        _IDENT_CACHE.update(sig=sig, tg={}, lib={}, prod=prod)
    ai = {r["k"]: r["data"] for r in con.execute("SELECT * FROM ai_cache")}
    edits = {r["path"]: r["data"] for r in con.execute("SELECT * FROM lib_edits")}

    def parsed_from_ai(raw: str | None) -> Parsed | None:
        if not raw:
            return None
        try:
            d = json.loads(raw)
        except ValueError:
            return None
        return _parsed_from(d, prod, "ai") if d.get("song") else None

    # ---- phía thư viện
    progress("Tách tên bài + producer của thư viện …", None)
    idx: dict[str, list[tuple[str, set[str], str, Parsed]]] = defaultdict(list)
    lib_ident: dict[str, Parsed] = {}
    lcache = _IDENT_CACHE["lib"]
    for p, (name, folder) in zip(paths, names):
        ck = (p, name, folder, edits.get(p))
        pp = lcache.get(ck)
        if pp is None:
            pp = (parsed_from_ai(edits.get(p)) if edits.get(p) else None) \
                 or parsed_from_ai(ai.get(ai_key(model, name, folder))) \
                 or parse_name(name, folder, prod)
            lcache[ck] = pp
        lib_ident[p] = pp
        sk = song_key(pp.song)
        if sk:
            idx[sk].append((p, _pkeys(pp, prod), _version_key(pp.version), pp))
    notes = {lt.path: lt.note for lt in local if getattr(lt, "note", "")}

    # ---- phía Telegram
    progress(f"Tách tên bài + producer của {len(results)} bài Telegram …", None)
    tcache = _IDENT_CACHE["tg"]
    stats: Counter = Counter()
    for r in results:
        name, artist = r.row["file_name"], r.artist
        ak = tg_ai_key(name, artist)
        ck = (name, artist, ak in ai)
        tp = tcache.get(ck)
        if tp is None:
            tp = parse_name(name, channel_producer(artist), prod)
            tai = parsed_from_ai(ai.get(ak))
            if tai:                 # AI tách tên bài tốt hơn, nhưng hay bỏ trống producer -> bù bằng luật / kênh
                if not tai.producers:
                    sk_ai = song_key(tai.song)
                    tai.producers = [x for x in tp.producers if song_key(x) not in sk_ai]
                    ch = channel_producer(artist)
                    if not tai.producers and len(pkey(ch)) >= 3 and pkey(ch) in pkey(name) \
                            and pkey(ch) not in pkey(tai.song):
                        tai.producers = [prod.lookup(ch) or ch]
                tai.version = tai.version or tp.version
                tp = tai
            tcache[ck] = tp
        r.ident = tp
        sk = song_key(tp.song)
        if not sk:
            continue
        strong = tp.source == "ai" or tp.conf in ("high", "medium")
        tps = _pkeys(tp, prod)
        m = r.match
        before = m.status
        hits = idx.get(sk, [])
        same = [h for h in hits if tps and h[1] and _prod_overlap(tps, h[1])]

        def show(h) -> str:
            return os.path.basename(h[0])

        if same:
            vk = _version_key(tp.version)
            h = next((x for x in same if x[0] == m.local_path), None) \
                or next((x for x in same if x[2] == vk), same[0])
            m.local_path = h[0]
            m.score = max(m.score, 95.0)
            extra = [notes[h[0]]] if h[0] in notes else []
            if vk and h[2] and vk != h[2]:
                m.status = "maybe"
                m.reason = "; ".join([f"cùng bài + producer, khác bản: [{tp.version}] ≠ [{h[3].version}]", *extra])
            else:
                m.status = "have"
                m.reason = "; ".join(["cùng tên bài + producer", *extra])
        elif tps and hits and all(h[1] for h in hits):
            others = sorted({" x ".join(h[3].producers) for h in hits})
            txt = "cùng tên bài, khác producer – trong máy có bản " + ", ".join(others[:3])
            if strong or m.status != "have":
                m.status = "new"
            else:
                m.status = "maybe"
            if not m.local_path or m.local_path not in {h[0] for h in hits}:
                m.local_path = hits[0][0]
            m.reason = txt
        elif hits:
            if m.status == "new" or (m.local_path and m.local_path not in {h[0] for h in hits}):
                m.status = "maybe"
                m.local_path = hits[0][0]
                m.reason = "cùng tên bài, chưa rõ producer – nghe thử để so"
        elif m.status != "new" and m.local_path and m.local_path in lib_ident:
            lp = lib_ident[m.local_path]
            near = fuzz.token_set_ratio(core.norm_name(tp.song), core.norm_name(lp.song)) if lp.song else 100
            if near < 75 and strong and lp.conf != "low" and m.score < 100:
                if m.status == "maybe":
                    m.status, m.local_path, m.reason, m.score = "new", None, "", 0.0
                else:
                    m.status = "maybe"
                    m.reason = f"tên bài khác: “{tp.song}” ≠ “{lib_ident[m.local_path].song}”"
        if m.status != before:
            stats[f"{before}->{m.status}"] += 1
    return dict(stats)


def tg_ai_todo(con: sqlite3.Connection, results: list) -> list:
    """Bài Telegram nên nhờ AI đọc tên: chưa có trong cache và bộ tách bằng luật chưa chắc."""
    lib_db(con)
    have = {r[0] for r in con.execute("SELECT k FROM ai_cache")}
    out = []
    for r in results:
        p = getattr(r, "ident", None)
        if p is not None and p.source == "rule" and (p.conf != "high" or not p.producers) \
                and tg_ai_key(r.row["file_name"], r.artist) not in have:
            out.append(r)
    return out


def tg_ai_fill(cfg: dict, con: sqlite3.Connection, results: list, progress=core._noop, cancel=None) -> int:
    """Nhờ Gemini đọc tên các bài Telegram (đã lọc sẵn). Lưu dần vào ai_cache; trả về số bài AI đã đọc."""
    keys = gemini_keys(cfg)
    if not keys:
        raise RuntimeError("Chưa có Gemini API key (trang Cài đặt).")
    model = FALLBACK_MODEL          # việc hàng loạt: model nhẹ nhanh hơn hẳn, quota rộng hơn
    todo = tg_ai_todo(con, results)
    if not todo:
        return 0
    prod = _IDENT_CACHE.get("prod")
    known = prod.canonicals() if prod else sorted((cfg.get("producers") or {}).keys(), key=str.lower)
    items = [{"id": i, "file": r.row["file_name"], "folder": channel_producer(r.artist),
              "guess": {"song": r.ident.song, "producers": r.ident.producers, "version": r.ident.version}}
             for i, r in enumerate(todo)]
    progress(f"Gửi {len(items)} tên bài Telegram cho Gemini ({model}, {key_status(keys, model)}) …", 0)

    def save(part: dict[int, dict]):
        for i, obj in part.items():
            if 0 <= i < len(todo):
                r = todo[i]
                con.execute("INSERT OR REPLACE INTO ai_cache VALUES(?,?)",
                            (tg_ai_key(r.row["file_name"], r.artist), json.dumps(obj, ensure_ascii=False)))
        con.commit()

    return len(gemini_parse(keys, model, items, known, progress, cancel, batch=50, on_batch=save))
