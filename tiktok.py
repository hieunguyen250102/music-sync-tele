"""Theo dõi kênh TikTok của producer: đọc mô tả video, lấy link tải, báo bài nào trong máy còn thiếu.

Chỉ đọc dữ liệu công khai (không đăng nhập TikTok). Phần tự tải ở trang đăng nhạc nằm trong webdl.py."""
from __future__ import annotations

import html
import os
import re
import sqlite3
import time
import urllib.error
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urljoin, urlparse

import core
import library as L

SHORTENERS = {"bit.ly"}
PAGE_HOSTS = {"hypeddit.com", "pumpyoursound.com"}       # chỉ mở các trang này; trang lạ thì chỉ lưu link
KNOWN_STREAK = 40         # gặp ngần này video đã biết liên tiếp thì dừng (kênh có vài video không theo thứ tự ngày)
RANK = {"new": 0, "maybe": 1, "have": 2}

_URL = re.compile(r"(?:https?://\s?)?(?:bit\.\s?ly|(?:[\w-]+\.)+[a-z]{2,})/[^\s#|]+", re.I)
_DL_WORD = re.compile(r"\|?\s*\b(?:free\s+)?do[wn]{2}load\b(?:\s+full)?\s*:?\s*$", re.I)      # cả lỗi gõ "DONWLOAD"
_TAIL = re.compile(r"\s*\|\s*official\s+audio\b.*$", re.I)
_CLIP_NOTE = re.compile(r"\s*\b(?:played by|live (?:in|at))\b.*$", re.I)      # ghi chú của clip, không phải tên bản
_PAGE_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.S | re.I)


def ensure_db(con: sqlite3.Connection) -> None:
    con.execute("""CREATE TABLE IF NOT EXISTS tiktok(
        video_id TEXT PRIMARY KEY, channel TEXT, date TEXT, caption TEXT, title TEXT,
        link TEXT, final TEXT, page_title TEXT, seen_at TEXT, mark TEXT, file TEXT)""")
    if "file" not in {r[1] for r in con.execute("PRAGMA table_info(tiktok)")}:
        con.execute("ALTER TABLE tiktok ADD COLUMN file TEXT")        # file app đã tải về cho video này
    con.commit()


# ============================================================================ đọc mô tả
def parse_caption(caption: str) -> tuple[str, str] | None:
    """"Tên bài (X Remix) | Official Audio Download FULL: https://bit.ly/abc #tag" -> (tên bài, link)."""
    text = re.sub(r"\s+", " ", caption or "").strip()
    m = next((m for m in _URL.finditer(text) if "tiktok.com" not in m[0].lower()), None)
    if m is None:
        return None
    link = re.sub(r"\s", "", m[0]).rstrip(".,;)")
    if not link.lower().startswith("http"):
        link = "https://" + link
    title = re.sub(r"#\S+", "", text[:m.start()])
    title = _CLIP_NOTE.sub("", _TAIL.sub("", _DL_WORD.sub("", title.rstrip()))).strip(" -|:")
    return (title, link) if title else None


def video_date(video_id: str) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(int(video_id) >> 32))     # 32 bit đầu của ID là giờ đăng


def video_url(channel: str, video_id: str) -> str:
    return f"https://www.tiktok.com/@{channel}/video/{video_id}"


def site_of(url: str | None) -> str:
    return (urlparse(url or "").hostname or "").removeprefix("www.")


# ============================================================================ quét kênh
class _Quiet:
    def __init__(self):
        self.errors: list[str] = []

    def debug(self, _):
        pass

    info = warning = debug

    def error(self, m):
        self.errors.append(re.sub(r"\x1b\[[\d;]*m", "", str(m)))


def _entries(channel: str):
    """Video của kênh, mới nhất trước; lấy dần theo trang nên dừng sớm được."""
    try:
        import yt_dlp
    except ImportError as e:
        raise RuntimeError("Thiếu thư viện yt-dlp – chạy: .venv/bin/pip install -r requirements.txt") from e
    log = _Quiet()
    with yt_dlp.YoutubeDL({"extract_flat": True, "quiet": True, "logger": log, "socket_timeout": 25}) as y:
        try:
            info = y.extract_info(f"https://www.tiktok.com/@{channel}", download=False, process=False)
            yield from (info or {}).get("entries") or []
        except yt_dlp.utils.YoutubeDLError as e:
            msg = re.sub(r"\x1b\[[\d;]*m", "", str(e)).split("; please report")[0]
            raise RuntimeError(f"Không đọc được kênh TikTok @{channel}: {msg[:200]}. "
                               "Nếu lặp lại, hãy cập nhật: .venv/bin/pip install -U yt-dlp") from e


def scan(con: sqlite3.Connection, channel: str, progress=core._noop, cancel=None, full: bool = False,
         entries=None) -> dict:
    """Lưu video mới. Lần đầu đọc cả kênh; các lần sau dừng khi gặp lại phần đã biết."""
    ensure_db(con)
    known = {r[0] for r in con.execute("SELECT video_id FROM tiktok WHERE channel=?", (channel,))}
    done_before = core.meta_get(con, f"tiktok_full:{channel}") == "1"
    quick = done_before and not full
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    seen = added = added_links = streak = 0
    stopped = False
    try:
        for e in (entries if entries is not None else _entries(channel)):
            if cancel is not None and cancel.is_set():
                stopped = True
                break
            vid = str(e.get("id") or "")
            if not vid.isdigit():
                continue
            seen += 1
            if vid in known:
                streak += 1
                if quick and streak >= KNOWN_STREAK:
                    break
                continue
            streak = 0
            known.add(vid)
            cap = e.get("description") or e.get("title") or ""
            title, link = parse_caption(cap) or (None, None)
            con.execute("INSERT INTO tiktok(video_id, channel, date, caption, title, link, seen_at) VALUES(?,?,?,?,?,?,?)",
                        (vid, channel, video_date(vid), cap, title, link, ts))
            added += 1
            added_links += bool(link)
            if seen % 30 == 0:
                con.commit()
                progress(f"TikTok @{channel}: đã đọc {seen} video, {added_links} link tải mới", None, True)
    finally:
        con.commit()
    if not seen and not stopped:
        raise RuntimeError(f"TikTok không trả về video nào của @{channel}. Thử lại sau, hoặc cập nhật yt-dlp.")
    if not stopped:
        core.meta_set(con, f"tiktok_full:{channel}", "1")
        core.meta_set(con, f"tiktok_scan:{channel}", ts)
        # lần quét đầu tiên thì bài nào cũng "mới" -> không đánh dấu
        core.meta_set(con, f"tiktok_fresh:{channel}", ts if done_before else "")
    progress(f"TikTok @{channel}: đọc {seen} video, thêm {added} video, {added_links} link tải mới", None)
    return {"seen": seen, "added": added, "links": added_links, "stopped": stopped}


# ============================================================================ dò link
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _resolve(link: str) -> tuple[str, str]:
    """Link rút gọn -> (trang cuối, tên bài ghi trên trang). Chỉ đọc, không bấm gì trên trang."""
    url = link
    for _ in range(5):
        host = site_of(url)
        if host not in SHORTENERS | PAGE_HOSTS or urlparse(url).scheme not in ("http", "https"):
            return url, ""
        try:
            with _OPENER.open(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=25) as r:
                m = _PAGE_TITLE.search(r.read(1_000_000).decode("utf-8", "ignore"))
        except urllib.error.HTTPError as e:
            loc = e.headers.get("Location")
            if e.code in (301, 302, 303, 307, 308) and loc:
                nxt = urljoin(url, loc)
                if urlparse(nxt).scheme not in ("http", "https"):
                    return link, ""
                url = nxt
                continue
            raise
        t = html.unescape(m[1]).strip() if m else ""
        if host == "hypeddit.com":
            t = re.sub(r"\s+by\s+[^|]*$", "", t.split("| Free Download")[0].strip()) if "| Free Download" in t else ""
        else:
            t = t.partition("|")[2].strip()
        return url, _CLIP_NOTE.sub("", t).strip()
    return url, ""


def resolve_links(con: sqlite3.Connection, channel: str, progress=core._noop, cancel=None) -> int:
    """Dò các link chưa biết trang đích. Trả về số link lỗi (lần quét sau thử lại)."""
    todo = con.execute("SELECT video_id, link FROM tiktok WHERE channel=? AND link IS NOT NULL AND final IS NULL",
                       (channel,)).fetchall()
    bad = 0
    ex = ThreadPoolExecutor(4)
    try:
        futs = {ex.submit(_resolve, r["link"]): r for r in todo}
        for i, f in enumerate(as_completed(futs), 1):
            r = futs[f]
            try:
                final, page = f.result()
                con.execute("UPDATE tiktok SET final=?, page_title=? WHERE video_id=?", (final, page, r["video_id"]))
            except (OSError, ValueError) as e:
                bad += 1
                progress(f"Không mở được {r['link']}: {e}", None)
            if i % 10 == 0:
                con.commit()
                progress(f"Dò link tải {i}/{len(todo)}", i / len(todo), True)
            if cancel is not None and cancel.is_set():
                break
    finally:
        ex.shutdown(wait=True, cancel_futures=True)
        con.commit()
    return bad


# ============================================================================ so với thư viện
def _result(title: str, vid: str, artist: str) -> core.Result:
    fn = title + ".mp3"
    row = dict(chat_id=0, msg_id=int(vid), file_name=fn, performer=None, title=None, duration=0, size=0,
               source=artist, chat_title="TikTok", date="", seen_at=None)
    return core.Result(row, artist, core.make_key(fn, None, None, 0, artist))


_NOISE = {"feat", "ft", "x", "cover", "full", "remix", "rmx", "mix", "mashup"}


def _words(name: str) -> list[str]:
    """Các từ trong phần tên bài (bỏ cụm "(… Remix)")."""
    s = re.sub(r"\([^()]*\b(?:remix|rmx|mix|mashup)\b[^()]*\)", " ", name.replace("_", " "), flags=re.I)
    return [w for w in core.norm_name(s).split() if w not in _NOISE]


def _collab_differs(a: set[str], b: set[str]) -> bool:
    return any(not L._prod_overlap({x}, b) for x in a) or any(not L._prod_overlap({x}, a) for x in b)


def compare(cfg: dict, con: sqlite3.Connection, channel: str, artist: str, progress=core._noop) -> list[dict]:
    """Mọi bài có link của kênh, kèm trạng thái so với thư viện: new (thiếu) | maybe (cần nghe lại) | have."""
    ensure_db(con)
    items = con.execute("SELECT * FROM tiktok WHERE channel=? AND link IS NOT NULL ORDER BY CAST(video_id AS INTEGER) DESC",
                        (channel,)).fetchall()
    if not items:
        return []
    files = core.refresh_local(cfg, con, progress)
    local = files + core.history_aliases(con, files)
    matcher = core.Matcher(local, int(cfg.get("have_threshold", 90)), int(cfg.get("maybe_threshold", 70)))
    # tên trên trang tải đôi khi đủ hơn mô tả TikTok (có ca sĩ, tên gốc) -> thử cả hai, lấy kết quả khớp hơn
    res: list[core.Result] = []
    owner: list[int] = []
    for i, r in enumerate(items):
        for name in dict.fromkeys(n for n in (r["title"], r["page_title"]) if n):
            x = _result(name, r["video_id"], artist)
            x.match = matcher.match(x.key)
            res.append(x)
            owner.append(i)
    L.refine_results(cfg, con, res, local)
    best: dict[int, core.Result] = {}
    first: dict[int, core.Result] = {}
    for i, x in zip(owner, res):
        first.setdefault(i, x)
        if i not in best or RANK[x.match.status] > RANK[best[i].match.status]:
            best[i] = x

    prod = L._IDENT_CACHE["prod"]
    me = L.pkey(prod.lookup(artist) or artist)
    mine = [(lt.path, _words(os.path.splitext(os.path.basename(lt.path))[0])) for lt in files
            if me in L.pkey(os.path.basename(lt.path)) or me == L.pkey(os.path.basename(os.path.dirname(lt.path)))]
    fresh_ts = core.meta_get(con, f"tiktok_fresh:{channel}")
    out = []
    for i, r in enumerate(items):
        m, ident = best[i].match, first[i].ident
        status, path, reason = m.status, m.local_path or "", m.reason
        keys = L._pkeys(ident, prod) if ident else set()
        if status != "new" and path and keys:
            lp = L.parse_name(os.path.basename(path), os.path.basename(os.path.dirname(path)), prod)
            theirs = L._pkeys(lp, prod)
            if theirs and status == "maybe" and not L._prod_overlap(keys, theirs):
                status = "new"
                reason = "cùng tên bài, khác producer – trong máy có bản " + " x ".join(lp.producers)
            elif theirs and status == "have" and _collab_differs(keys, theirs):
                status = "maybe"
                reason = f"cùng tên bài nhưng người làm chung khác: {' x '.join(ident.producers)} ≠ {' x '.join(lp.producers)}"
        elif status == "new":
            near = _near(_words(r["title"]), mine)
            if near:
                status, path, reason = "maybe", near, "tên gần giống, cùng producer – nghe thử để so"
        if r["file"] and os.path.exists(r["file"]):
            status, path, reason = "have", r["file"], "app đã tải từ trang của producer"
        if r["mark"] == "have":
            status, reason = "have", "bạn đã đánh dấu là có"
        elif r["mark"] == "new":
            status, reason = "new", "bạn đã đánh dấu là chưa có"
        out.append({
            "id": r["video_id"], "title": r["title"], "page_title": r["page_title"] or "", "date": r["date"], "status": status,
            "local": os.path.basename(path), "local_path": path, "reason": reason, "mark": r["mark"] or "",
            "url": r["final"] or r["link"], "site": site_of(r["final"] or r["link"]),
            "video": video_url(channel, r["video_id"]), "fresh": bool(fresh_ts) and r["seen_at"] == fresh_ts,
            "song": L.song_key(ident.song) if ident else "", "keys": keys,
            "people": list(ident.producers) if ident else [],
            "version": L._version_key(ident.version) if ident else "",
        })
    c = {s: sum(x["status"] == s for x in out) for s in RANK}
    progress(f"TikTok @{channel}: thiếu {c['new']}, cần nghe lại {c['maybe']}, đã có {c['have']}", 1.0)
    return out


def _near(words: list[str], mine: list[tuple[str, list[str]]]) -> str | None:
    """File cùng producer có tên gần giống (đảo từ, thiếu tên bài phụ của mashup…)."""
    best, score = None, 0.0
    q = set(words)
    for path, w in mine:
        common = q & set(w)
        if len(common) < 2 or sum(map(len, common)) < 6 or len(common) < min(len(q), len(set(w))):
            continue
        j = len(common) / len(q | set(w))
        a, b = sorted((f" {' '.join(words)} ", f" {' '.join(w)} "), key=len)
        if (j >= 0.5 or (len(common) >= 3 and a in b)) and j > score:      # tên ngắn trùng vài từ rời thì không tính
            best, score = path, j
    return best


def link_telegram(rows: list[dict], results: list, artist: str) -> None:
    """Gắn bản trên Telegram (nếu lần quét Telegram đã thấy) để tải thẳng, khỏi qua trang làm nhiệm vụ."""
    idx: dict[str, list] = defaultdict(list)
    prod = L._IDENT_CACHE.get("prod")
    me = L.pkey(artist)
    loose = []                        # file có tên producer này: (Result, các từ trong tên bài) cho tên viết khác đi
    for r in results:
        if r.ident is not None and r.ident.song:
            idx[L.song_key(r.ident.song)].append(r)
        if me in L.pkey(r.row["file_name"]):
            loose.append((r, set(_words(os.path.splitext(r.row["file_name"])[0]))))
    for d in rows:
        hits = []
        for r in idx.get(d["song"], []) if prod and d["song"] and d["keys"] else []:
            keys = L._pkeys(r.ident, prod)
            if keys and L._prod_overlap(d["keys"], keys):
                exact = not _collab_differs(d["keys"], keys) and L._version_key(r.ident.version) == d["version"]
                hits.append((exact, r.quality, r))
        if not hits and d["status"] != "have":
            q = set(_words(d["title"]))
            who = {w for p_ in d["people"] for w in core.norm_name(p_).split()} | {me}
            for r, w in loose:
                w = w - who
                if len(q & w) >= 2 and len(q & w) / len(q | w) >= 0.6:
                    hits.append((False, (len(q & w) / len(q | w), *r.quality), r))
        hit = max(hits, key=lambda h: h[:2], default=None)
        d["tg"] = hit[2].id if hit else ""
        d["tg_exact"] = bool(hit and hit[0])
        d["tg_name"] = hit[2].row["file_name"] if hit else ""


def set_mark(con: sqlite3.Connection, video_id: str, mark: str | None) -> None:
    con.execute("UPDATE tiktok SET mark=? WHERE video_id=?", (mark, video_id))
    con.commit()
