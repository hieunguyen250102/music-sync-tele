"""Tải nhạc ở trang của producer.

- hypeddit: tự bấm theo kịch bản người dùng đưa, bằng một Chrome chạy ẩn có profile riêng. Chỉ bấm nút như người dùng, không giải
  captcha, không giấu việc đang chạy tự động; trang đòi bước khác thì báo lỗi để người dùng mở tay.
- Trang khác (pumpyoursound…, cần đăng nhập): người dùng tải trong Chrome thật của mình, app canh thư mục Downloads và chuyển
  file về thư mục của nghệ sĩ (claim_download)."""
from __future__ import annotations

import os
import re
import shutil
import sqlite3
import subprocess
import time
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

from rapidfuzz import fuzz

import core
import tiktok

PROFILE = core.DATA / ".chrome-profile"
AUTO_SITES = {"hypeddit.com"}      # trang app tự bấm được mà không cần đăng nhập
WATCH_SECS = 15 * 60      # canh Downloads bao lâu sau khi người dùng mở trang tải
MIN_SIZE = 500_000        # nhỏ hơn thì không phải bài nhạc
MAX_FAILS = 3             # lỗi liên tiếp ngần này bài thì dừng, khỏi bấm vô ích


class GateError(RuntimeError):
    pass


class Stopped(RuntimeError):
    pass


def supported(url: str | None) -> bool:
    u = urlparse(url or "")
    return u.scheme == "https" and (u.hostname or "").removeprefix("www.") in AUTO_SITES


def target_dir(cfg: dict, artist: str) -> Path:
    """Thư mục lưu: tiktok.folder trong cấu hình, hoặc thư mục trùng tên nghệ sĩ có sẵn trong thư viện (nhiều nhạc nhất)."""
    folder = (cfg.get("tiktok") or {}).get("folder")
    if folder:
        return core.expand(folder)
    want, best, best_n = core.norm_name(artist), None, -1
    for root in core.music_dirs(cfg):
        for d, dirs, files in os.walk(root):
            dirs[:] = [x for x in dirs if not x.startswith(".")]
            if core.norm_name(os.path.basename(d)) == want:
                n = sum(f.lower().endswith(tuple(core.AUDIO_EXTS)) for f in files)
                if n > best_n:
                    best, best_n = Path(d), n
    return best or core.download_dir(cfg) / core.safe(artist)


# ============================================================================ thao tác trên trang
_HIT = """sel => {
  for (const e of document.querySelectorAll(sel)) {
    if (!e.offsetParent) continue;
    let r = e.getBoundingClientRect();
    if (r.top < 0 || r.bottom > innerHeight) { e.scrollIntoView({block: 'center'}); r = e.getBoundingClientRect(); }
    const x = r.x + r.width / 2, y = r.y + r.height / 2, t = document.elementFromPoint(x, y);
    if (r.width && t && (e.contains(t))) return [x, y];
  }
  return null;
}"""


class _Tab:
    """Một bài = một tab chính + các cửa sổ nhỏ nó mở ra."""

    def __init__(self, ctx, page, progress, cancel):
        self.ctx, self.page, self.progress, self.cancel = ctx, page, progress, cancel
        self.downloads: list = []
        page.on("download", self.downloads.append)
        self._on_page = lambda p: p.on("download", self.downloads.append)
        ctx.on("page", self._on_page)

    def close(self):
        self.ctx.remove_listener("page", self._on_page)
        self.close_popups()

    def popups(self) -> list:
        return [p for p in self.ctx.pages if p is not self.page and not p.is_closed()]

    def close_popups(self):
        for p in self.popups():
            p.close()

    def sleep(self, ms: int = 300):
        if self.cancel is not None and self.cancel.is_set():
            raise Stopped()
        self.page.wait_for_timeout(ms)

    def hit(self, sel: str, page=None):
        """Toạ độ nút nếu nút đang hiện, đứng yên và không bị che."""
        page = page or self.page
        a = page.evaluate(_HIT, sel)
        if not a:
            return None
        page.wait_for_timeout(150)
        b = page.evaluate(_HIT, sel)
        return b if b and abs(a[0] - b[0]) < 1 and abs(a[1] - b[1]) < 1 else None

    def click(self, sel: str, page=None) -> bool:
        p = self.hit(sel, page)
        if p:
            (page or self.page).mouse.click(*p)
        return bool(p)

    def captcha(self) -> bool:
        for f in self.page.query_selector_all('iframe[src*="recaptcha"][src*="bframe"], iframe[src*="hcaptcha"][src*="challenge"]'):
            b = f.bounding_box()
            if f.is_visible() and b and b["y"] >= 0 and b["height"] > 100:
                return True
        return False

    def wait(self, cond: Callable, timeout: float, why: str):
        """Chờ tới khi cond() có giá trị. Chạy ẩn nên gặp captcha thì dừng, để người dùng mở tay."""
        end = time.monotonic() + timeout
        while True:
            v = cond()
            if v:
                return v
            if self.captcha():
                raise GateError(CAPTCHA)
            if time.monotonic() > end:
                raise GateError(why)
            self.sleep()


CAPTCHA = "trang hỏi captcha, bấm nút mở trang để tải trong Chrome của bạn"


def _hypeddit(t: _Tab):
    """Download → Follow / Like / Repost (mở cửa sổ nhỏ rồi đóng ngay) → Next → Download."""
    t.wait(lambda: t.click("#downloadProcess"), 20, "không thấy nút Download")
    idle = time.monotonic()
    while not t.downloads:
        if t.click("#soundcloud_status a.undone"):
            t.wait(t.popups, 8, "bấm Follow / Like / Repost mà không mở cửa sổ nhỏ")
            t.sleep(400)
            t.close_popups()
            idle = time.monotonic()
        elif t.click("#skipper_sc_next"):
            t.sleep(800)
            idle = time.monotonic()
        elif t.click("#gateDownloadButton"):
            t.wait(lambda: t.downloads, 40, "đã bấm Download nhưng file không về")
        elif t.captcha():
            raise GateError(CAPTCHA)
        elif time.monotonic() - idle > 20:
            raise GateError("trang đòi bước khác ngoài Follow / Like / Repost, bấm nút mở trang để tải trong Chrome của bạn")
        t.sleep(200)


def _place(tmp: Path, dest_dir: Path, name: str) -> Path:
    """Đổi tên tmp (đã nằm trong dest_dir) thành name; không bao giờ ghi đè file có sẵn."""
    stem, ext = os.path.splitext(name)
    size = tmp.stat().st_size
    if size < MIN_SIZE:
        raise GateError(f"file tải về quá nhỏ ({size / 1e3:.0f} KB)")
    dest, k = dest_dir / name, 2
    while dest.exists():
        if dest.stat().st_size == size and dest.read_bytes() == tmp.read_bytes():
            return dest                           # đúng file này đã có
        dest, k = dest_dir / f"{stem} ({k}){ext}", k + 1
    tmp.rename(dest)
    return dest


def _save(download, dest_dir: Path) -> Path:
    name = core.safe(download.suggested_filename)
    if os.path.splitext(name)[1].lower() not in core.AUDIO_EXTS:
        raise GateError(f"file tải về không phải nhạc: {name}")
    dest_dir.mkdir(parents=True, exist_ok=True)
    tmp = dest_dir / (name + ".part")
    try:
        download.save_as(tmp)
        return _place(tmp, dest_dir, name)
    finally:
        tmp.unlink(missing_ok=True)


# ============================================================================ nhặt file người dùng tải bằng Chrome thật
def downloads_dir() -> Path:
    try:
        out = subprocess.run(["xdg-user-dir", "DOWNLOAD"], capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        out = ""
    d = Path(out) if out else Path.home() / "Downloads"
    return d if d != Path.home() else d / "Downloads"


def snapshot(folder: Path) -> dict[str, tuple[int, int]]:
    """Các file nhạc trong thư mục: {đường dẫn: (cỡ, giờ sửa)}. File Chrome đang tải dở có đuôi .crdownload nên không lọt vào."""
    out = {}
    try:
        for e in os.scandir(folder):
            if e.is_file() and os.path.splitext(e.name)[1].lower() in core.AUDIO_EXTS:
                st = e.stat()
                out[e.path] = (st.st_size, st.st_mtime_ns)
    except OSError:
        pass
    return out


def _clean(file_name: str) -> str:
    """Bỏ đuôi " (1)" mà Chrome thêm khi trùng tên."""
    stem, ext = os.path.splitext(file_name)
    return re.sub(r"\s*\(\d{1,2}\)$", "", stem) + ext


def name_score(file_name: str, titles: list[str]) -> float:
    """Độ giống nếu cùng tên bài VÀ gần cùng cả tên đầy đủ (bài của một producer thường giống nhau phần "(… Remix)"), không thì 0."""
    best = 0.0
    a = os.path.splitext(_clean(file_name))[0].replace("_", " ")
    for t in filter(None, titles):
        song_a, song_t = " ".join(tiktok._words(a)), " ".join(tiktok._words(t))
        full = fuzz.token_sort_ratio(a.lower(), t.lower())
        if song_a and fuzz.token_sort_ratio(song_a, song_t) >= 88 and fuzz.token_sort_ratio(
                core.norm_name(a), core.norm_name(t)) >= 80:
            best = max(best, full)
    return best


def claim_download(con: sqlite3.Connection, path: str, video_id: str, dest_dir: Path) -> Path:
    """Chuyển file vừa tải vào thư mục nghệ sĩ và ghi nhận cho video này."""
    src = Path(path)
    dest_dir.mkdir(parents=True, exist_ok=True)
    name = core.safe(_clean(src.name))
    tmp = dest_dir / (name + ".part")
    try:
        shutil.copy2(src, tmp)
        dest = _place(tmp, dest_dir, name)
    finally:
        tmp.unlink(missing_ok=True)
    src.unlink()
    con.execute("UPDATE tiktok SET file=? WHERE video_id=?", (str(dest), video_id))
    con.commit()
    return dest


# ============================================================================ tải hàng loạt (chạy ẩn)
def download(con: sqlite3.Connection, items: list[dict], dest_dir: Path, progress=core._noop, cancel=None,
             on_item: Callable[[dict, str, str], None] | None = None) -> int:
    """Tải lần lượt từng bài. items: {id, title, url}. on_item(item, 'downloading'|'done'|'error'|'', ghi chú)."""
    from playwright.sync_api import Error as PWError, sync_playwright
    on_item = on_item or (lambda *_: None)
    done = fails = 0
    with sync_playwright() as p:
        try:
            ctx = p.chromium.launch_persistent_context(str(PROFILE), channel="chrome", headless=True,
                                                       viewport={"width": 1280, "height": 800}, accept_downloads=True)
        except PWError as e:
            raise RuntimeError("Không mở được Google Chrome để tải. Kiểm tra máy đã cài Chrome và không có app thứ hai "
                               f"đang tải. ({str(e).splitlines()[0]})") from e
        try:
            for i, it in enumerate(items):
                if cancel is not None and cancel.is_set():
                    break
                progress(f"Đang tải {i + 1}/{len(items)} · {it['title']}", i / len(items), True)
                on_item(it, "downloading", "")
                page = ctx.new_page()
                for q in ctx.pages:
                    if q is not page:
                        q.close()
                t = _Tab(ctx, page, progress, cancel)
                try:
                    if not supported(it["url"]):
                        raise GateError("app chưa có kịch bản cho trang này")
                    page.goto(it["url"], wait_until="domcontentloaded", timeout=40_000)
                    page.wait_for_timeout(1200)
                    _hypeddit(t)
                    dest = _save(t.downloads[0], dest_dir)
                    con.execute("UPDATE tiktok SET file=? WHERE video_id=?", (str(dest), it["id"]))
                    con.commit()
                    done, fails = done + 1, 0
                    progress(f"✔ {dest.name}", (i + 1) / len(items))
                    on_item(it, "done", "")
                except Stopped:
                    on_item(it, "", "")
                    break
                except (GateError, PWError, OSError) as e:
                    if page.is_closed() or not ctx.pages:
                        on_item(it, "", "")
                        raise RuntimeError(f"Chrome chạy ẩn bị tắt giữa chừng nên dừng tải (xong {done}/{len(items)} bài).") from e
                    msg = str(e).splitlines()[0]
                    fails += 1
                    progress(f"✖ {it['title']}: {msg}", None)
                    on_item(it, "error", msg)
                    if fails >= MAX_FAILS and i + 1 < len(items):
                        raise RuntimeError(f"{fails} bài liên tiếp bị lỗi nên dừng (xong {done}/{len(items)} bài). "
                                           "Có thể trang đã đổi giao diện hoặc đang chặn.") from e
                finally:
                    if not page.is_closed():
                        t.close()
        finally:
            try:
                ctx.close()
            except PWError:
                pass
    return done
