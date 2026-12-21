#!/usr/bin/env python3
"""Giao diện đồ hoạ: .venv/bin/python app.py  (mở http://127.0.0.1:8777)"""
from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

from urllib.parse import quote

from fastapi import Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from nicegui import app, background_tasks, run, ui

import core
import library
import library_ui
import tiktok_ui
import ui_theme as T

# ============================================================================ state (1 người dùng, dùng chung)
S = SimpleNamespace(
    cfg=core.load_raw_config(),
    con=core.db(),
    tg=None,
    results=[],            # list[core.Result]
    by_id={},              # id -> Result
    ver=0,                 # tăng mỗi khi danh sách kết quả đổi
    dl_ver=0,              # tăng mỗi khi trạng thái tải của 1 dòng đổi
    busy=False, task="", cancel=None,
    msg="", frac=0.0, finished_at=0.0, ok=True,
    logs=[], log_seq=0,
    dialogs=None,          # cache danh sách group/kênh
    topics=[],             # dòng của bảng gộp nghệ sĩ
    login_stage="phone",   # phone -> code -> password
    dl_queue=[], dl_running=False,
)
NAV = [("home", "Tổng quan", "space_dashboard"), ("tracks", "Bài mới", "library_music"),
       ("tiktok", "TikTok", "smart_display"),
       ("library", "Dọn thư viện", "auto_fix_high"), ("sources", "Nguồn & nghệ sĩ", "hub"), ("settings", "Cài đặt", "tune")]


def tg() -> core.Telegram:
    if S.tg is None:
        S.tg = core.Telegram(S.cfg)
    return S.tg


def progress(msg: str, frac: float | None = None, quiet: bool = False) -> None:
    S.msg = msg
    if frac is not None:
        S.frac = frac
    if quiet:                  # chỉ là trạng thái (tiến độ tải…), không ghi nhật ký
        return
    now = time.time()
    # dòng tiến độ dày đặc (vd "Đối chiếu 250/57411") chỉ ghi vào nhật ký mỗi 2 giây; thông báo khác ghi đủ
    if frac is not None and 0 < frac < 1 and now - getattr(S, "_last_frac_log", 0) < 2:
        return
    S._last_frac_log = now if frac is not None and 0 < frac < 1 else 0
    S.log_seq += 1
    S.logs.append((S.log_seq, time.strftime("%H:%M:%S ") + msg))
    del S.logs[:-1500]


def set_results(results: list) -> None:
    S.results = results
    S.by_id = {r.id: r for r in results}
    for r in results:
        r.as_dict().setdefault("dl", "")
    S.ver += 1


def stats() -> dict:
    c = {"new": 0, "maybe": 0, "have": 0, "new_gb": 0.0}
    for r in S.results:
        st = r.match.status
        c[st] = c.get(st, 0) + 1
        if st == "new":
            c["new_gb"] += (r.row["size"] or 0) / 1e9
    return c


def group_names() -> dict[str, str]:
    try:
        return json.loads(core.meta_get(S.con, "group_names", "{}") or "{}")
    except ValueError:
        return {}


async def reset_tg() -> None:
    if S.tg is not None:
        await S.tg.disconnect()
    S.tg = None


app.on_shutdown(reset_tg)


async def compare_bg() -> None:
    """Đối chiếu nền khi mở app – không gắn với trang nào, nên tải lại trang cũng không làm nó bị huỷ."""
    if S.busy or S.results or not core.counts(S.con).get("new", 0):
        return
    S.busy, S.task, S.frac, S.ok, S.cancel = True, "Đối chiếu với thư viện", 0.0, True, None
    progress("▶ Đối chiếu với thư viện")
    try:
        set_results(await run.io_bound(core.compute, S.cfg, S.con, progress))
    except Exception as e:  # noqa: BLE001
        S.ok = False
        progress(f"✖ {e}")
    finally:
        S.busy = False
        S.finished_at = time.time()


app.on_startup(lambda: background_tasks.create(compare_bg(), name="compare_bg"))


# ============================================================================ nghe thử: stream có hỗ trợ tua (HTTP Range)
def _parse_range(header: str | None, size: int) -> tuple[int, int] | None:
    if not header or not header.startswith("bytes="):
        return 0, size - 1
    a, _, b = header[6:].split(",")[0].strip().partition("-")
    try:
        if a == "":
            start, end = max(0, size - int(b)), size - 1
        else:
            start, end = int(a), (int(b) if b else size - 1)
    except ValueError:
        return 0, size - 1
    if start >= size:
        return None
    return start, min(end, size - 1)


async def _prefetch(chat_id: int, msg_id: int, idx: int) -> None:
    try:
        await tg().read_chunk(chat_id, msg_id, idx)
    except Exception:  # noqa: BLE001
        pass


@app.get("/preview/tg/{chat_id}/{msg_id}")
async def preview_tg(request: Request, chat_id: int, msg_id: int):
    row = S.con.execute("SELECT file_name, size FROM tracks WHERE chat_id=? AND msg_id=?", (chat_id, msg_id)).fetchone()
    if row is None:
        return Response("Không có bài này", status_code=404)
    try:
        if not await tg().authorized():
            return Response("Chưa đăng nhập Telegram", status_code=401)
        msg = await tg().get_message(chat_id, msg_id)
    except Exception as e:  # noqa: BLE001
        return Response(str(e), status_code=404)
    size = int(msg.file.size or row["size"] or 0)
    rng = _parse_range(request.headers.get("range"), size)
    if rng is None:
        return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
    start, end = rng
    ch = core.PREVIEW_CHUNK
    last_idx = (size - 1) // ch

    async def body():
        pos = start
        while pos <= end:
            idx = pos // ch
            chunk = await tg().read_chunk(chat_id, msg_id, idx)
            if idx + 1 <= last_idx:
                asyncio.create_task(_prefetch(chat_id, msg_id, idx + 1))   # tải trước đoạn kế -> phát mượt
            lo, hi = pos - idx * ch, min(len(chunk), end - idx * ch + 1)
            if lo >= hi:
                break
            yield chunk[lo:hi]
            pos = idx * ch + hi

    mime = core.MIME.get(Path(row["file_name"]).suffix.lower(), "application/octet-stream")
    headers = {"Accept-Ranges": "bytes", "Content-Length": str(end - start + 1), "Cache-Control": "no-store"}
    partial = bool(request.headers.get("range"))
    if partial:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    return StreamingResponse(body(), status_code=206 if partial else 200, media_type=mime, headers=headers)


@app.get("/preview/local")
async def preview_local(path: str):
    # chỉ phát file nằm trong thư viện đã quét hoặc file app đã tải (không mở file tuỳ ý)
    known = S.con.execute("SELECT 1 FROM local_files WHERE path=? UNION SELECT 1 FROM tracks WHERE local_path=?",
                          (path, path)).fetchone()
    if not known:
        try:
            known = S.con.execute("SELECT 1 FROM lib_ops WHERE new_path=? AND undone=0", (path,)).fetchone()
        except Exception:  # noqa: BLE001
            known = None
    if not known or not os.path.isfile(path):
        return Response("Không tìm thấy file", status_code=404)
    return FileResponse(path, media_type=core.MIME.get(Path(path).suffix.lower(), "application/octet-stream"))

STATUS_SLOT = """
<q-td :props="props">
  <q-spinner-dots v-if="props.row.dl=='downloading'" color="primary" size="22px"><q-tooltip>Đang tải</q-tooltip></q-spinner-dots>
  <span v-else-if="props.row.dl=='done'" class="pill ok"><q-icon name="check" size="13px"/>Đã tải</span>
  <span v-else-if="props.row.dl=='error'" class="pill bad">Lỗi tải</span>
  <span v-else-if="props.row.dl=='gone'" class="pill">Đã xoá</span>
  <span v-else-if="props.row.dl=='queued'" class="pill brand">Chờ tải</span>
  <span v-else :class="'pill ' + (props.value=='new' ? 'ok' : props.value=='maybe' ? 'warn' : '')">
    {{ props.value=='new' ? 'Mới' : props.value=='maybe' ? 'Xem lại' : 'Đã có' }}</span>
</q-td>"""
STATUS_HELP = """<div style="font-size:12.5px;line-height:1.6">
<b>Mới</b>: chưa thấy bài nào giống trong máy.<br>
<b>Cần xem lại</b>: có file gần giống (khác producer / phiên bản / thời lượng) – nghe so sánh rồi quyết.<br>
<b>Đã có</b>: khớp với file trong máy – kể cả file bạn <b>đã đổi tên</b> (so theo tên cũ) và
<b>bản trùng đã chuyển</b> ra thư mục file trùng.<br>
App tách mỗi tên thành <b>tên bài + producer + bản</b>: cùng bài khác producer = <b>bài khác</b> (Mới, kèm ghi chú
“trong máy có bản …”); cùng producer khác bản (V2/Fix/Final) = Cần xem lại. Nút <b>AI đọc tên</b> nhờ Gemini đọc
các tên lộn xộn cho chính xác hơn.<br>
Bài đã tải bằng app hoặc đã bấm “bỏ qua” sẽ không hiện lại.<br>
<span class="pill brand">vừa quét</span> = lần đầu thấy ở lần quét Telegram gần nhất.</div>"""
TITLE_SLOT = """
<q-td :props="props" style="max-width:440px">
  <div class="break" style="font-weight:500" :class="props.row.playing ? 'text-primary' : ''">
    <q-icon v-if="props.row.playing" name="graphic_eq" color="primary" size="16px" class="q-mr-xs"/>{{ props.row.file_name }}
    <span v-if="props.row.fresh" class="pill brand q-ml-xs" style="vertical-align:1px">vừa quét</span></div>
  <div class="muted small q-mt-xs">
    <span style="font-weight:600">{{ props.row.artist }}</span> · {{ props.row.group }} / {{ props.row.topic }}
    <span v-if="props.row.copies > 1" class="pill brand q-ml-xs">×{{ props.row.copies }}
      <q-tooltip>Có ở {{ props.row.copies }} nơi – đã chọn bản tốt nhất</q-tooltip></span>
  </div>
</q-td>"""
FMT_SLOT = """
<q-td :props="props"><span :class="'fmt' + (props.row.lossless ? ' lossless' : '')">{{ (props.row.ext || '?').toUpperCase() }}</span></q-td>"""
LOCAL_SLOT = """
<q-td :props="props" style="max-width:340px">
  <template v-if="props.row.local">
    <div class="small break"><q-icon name="folder" size="14px" class="q-mr-xs faint"/>{{ props.row.local }}
      <q-tooltip>{{ props.row.local_path }}</q-tooltip></div>
    <div class="small" :style="{color: props.row.status=='have' ? 'var(--ok)' : 'var(--warn)'}">
      {{ props.row.reason || ('giống ' + props.row.score + '%') }}</div>
  </template>
  <span v-else class="faint">—</span>
</q-td>"""
ACTIONS_SLOT = """
<q-td :props="props" auto-width>
  <div class="row no-wrap items-center">
  <q-btn flat round dense size="sm" :icon="props.row.playing ? 'graphic_eq' : 'play_arrow'" :color="props.row.playing ? 'primary' : ''"
         @click.stop="() => $parent.$emit('play', props.row)"><q-tooltip>Nghe thử</q-tooltip></q-btn>
  <q-btn flat round dense size="sm" icon="download" color="primary"
         :disable="['downloading','done','queued'].includes(props.row.dl)"
         @click.stop="() => $parent.$emit('dl', props.row)"><q-tooltip>Tải bài này</q-tooltip></q-btn>
  <q-btn flat round dense size="sm" icon="do_not_disturb_on" class="faint" :disable="props.row.dl=='done'"
         @click.stop="() => $parent.$emit('ignore', props.row)"><q-tooltip>Đã có / bỏ qua</q-tooltip></q-btn>
  </div>
</q-td>"""


TABLE_PROPS = ("flat dense separator=horizontal rows-per-page-label='Dòng mỗi trang' "
               ":rows-per-page-options='[25,50,100,200]' "
               ":pagination-label=\"(a, b, n) => a + '–' + b + ' / ' + n.toLocaleString('vi')\"")

# ============================================================================ helpers UI
card, section_header = T.card, T.section_header


async def pick_folder(start: str | None) -> str | None:
    p0 = core.expand(start) if start and core.expand(start).exists() else Path.home()
    state = {"p": p0}
    with ui.dialog() as dlg, card("w-[600px] max-w-full q-pa-md"):
        ui.label("Chọn thư mục").classes("sec-title")
        cur = ui.label().classes("mono muted break-all")
        with ui.row().classes("gap-1"):
            for label, target in (("Home", Path.home()), ("/", Path("/")), ("/media", Path("/media")), ("/mnt", Path("/mnt"))):
                if target.exists():
                    ui.button(label, on_click=lambda t=target: show(t)).props("flat dense no-caps size=sm")
        lst = ui.list().props("dense separator").classes("w-full overflow-auto").style("height:340px")
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Huỷ", on_click=lambda: dlg.submit(None)).props("flat no-caps")
            ui.button("Chọn thư mục này", icon="check", on_click=lambda: dlg.submit(str(state["p"]))).props("unelevated no-caps")

    def show(p: Path):
        state["p"] = p
        cur.text = str(p)
        lst.clear()
        try:
            subs = sorted((d for d in p.iterdir() if d.is_dir() and not d.name.startswith(".")), key=lambda d: d.name.lower())
        except OSError:
            subs = []
        with lst:
            if p.parent != p:
                with ui.item(on_click=lambda: show(p.parent)):
                    with ui.item_section().props("avatar"):
                        ui.icon("arrow_upward")
                    ui.item_section("..")
            for d in subs[:800]:
                with ui.item(on_click=lambda d=d: show(d)):
                    with ui.item_section().props("avatar"):
                        ui.icon("folder", color="amber-7")
                    ui.item_section(d.name)
            if not subs:
                ui.item("(không có thư mục con)").classes("muted")

    show(p0)
    result = await dlg
    dlg.delete()
    return result


# ============================================================================ page
@ui.page("/", response_timeout=60)      # lúc mới mở app, việc đối chiếu nền chiếm CPU nên dựng trang có thể >3s
async def index():
    T.apply()
    dark = ui.dark_mode(app.storage.general.get("dark"))
    seen = {"ver": -1, "dl_ver": -1, "log": S.log_seq}
    player = {"id": None, "src": "tg", "sync": False, "ctx": "tracks", "path": None, "queue": [], "alts": []}

    # ---------------------------------------------------------------- header + nav
    with ui.header().classes("app-header items-center q-px-md gap-3 no-wrap"):
        ui.button(icon="menu", on_click=lambda: drawer.toggle()).props("flat round dense").classes("lt-md")
        with ui.row().classes("items-center gap-3 no-wrap"):
            with ui.element("div").classes("brand-logo"):
                ui.icon("graphic_eq", size="19px")
            with ui.column().classes("gap-0"):
                ui.label("Music Sync").classes("brand-name").style("line-height:1.1")
                ui.label("Telegram → thư viện nhạc").classes("faint gt-xs").style("font-size:11.5px")
        ui.space()
        acct = ui.button("Đang kiểm tra…", icon="hourglass_empty", on_click=lambda: go("settings")).props(
            "outline no-caps rounded dense").classes("q-px-sm acct").style("font-weight:500;font-size:13px")
        acct.tooltip("Tài khoản Telegram – bấm để mở Cài đặt")

        DARK_ICON = {None: "brightness_auto", True: "dark_mode", False: "light_mode"}
        DARK_TIP = {None: "Giao diện: theo hệ thống", True: "Giao diện: tối", False: "Giao diện: sáng"}

        def toggle_dark():
            nxt = {None: True, True: False, False: None}[dark.value]
            dark.set_value(nxt)
            app.storage.general["dark"] = nxt
            dark_btn.props(f"icon={DARK_ICON[nxt]}")
            ui.notify(DARK_TIP[nxt], position="top-right", timeout=1200)

        dark_btn = ui.button(on_click=toggle_dark).props(f"flat round icon={DARK_ICON[dark.value]}").classes("muted").props(remove="color")
        dark_btn.tooltip("Đổi giao diện sáng / tối / theo hệ thống")

    nav_items: dict[str, ui.item] = {}
    nav_badges: dict[str, ui.label] = {}
    # value=None thì NiceGUI phải hỏi trình duyệt trạng thái menu trong 1 giây, dễ quá giờ khi đang đối chiếu;
    # để Quasar tự mở trên màn hình rộng (show-if-above) và tự báo lại.
    with ui.left_drawer(value=False, bordered=False).classes("app-drawer q-pt-sm").props(
            "width=240 breakpoint=900 show-if-above") as drawer:
        for cap, keys in (("Đồng bộ Telegram", ("home", "tracks", "sources")), ("Nghệ sĩ Future", ("tiktok",)), ("Thư viện", ("library",)),
                          ("Hệ thống", ("settings",))):
            ui.label(cap).classes("nav-cap")
            for key, label, icon in (n for n in NAV if n[0] in keys):
                with ui.item(on_click=lambda k=key: go(k)).classes("nav-item").on(
                        "click", js_handler="() => { if (window.innerWidth < 900) "
                                            "document.querySelector('.q-drawer__backdrop')?.click() }") as it:
                    with ui.item_section().props("avatar").style("min-width:34px"):
                        ui.icon(icon)
                    ui.item_section(label)
                    if key in ("tracks", "tiktok"):
                        with ui.item_section().props("side"):
                            nav_badges[key] = ui.label("").classes("nav-count")
                nav_items[key] = it
        ui.space()
        with ui.element("div").classes("q-mx-md q-mb-md card-flat q-pa-sm"):
            with ui.row().classes("items-center gap-2 no-wrap"):
                ui.icon("schedule", size="16px").classes("faint")
                last_lbl = ui.label("").classes("muted").style("font-size:11.5px;white-space:pre-line;line-height:1.5")

    def go(key: str):
        if key == "home" and panels.value != "home":
            dashboard.refresh()
        panels.set_value(key)
        for k, it in nav_items.items():
            it.classes(add="active") if k == key else it.classes(remove="active")

    async def refresh_account():
        if not core.credentials_ok(S.cfg):
            acct.text = "Chưa cấu hình Telegram"
            acct.props("icon=link_off").style("color:var(--warn)")
        else:
            try:
                ok = await tg().authorized()
            except Exception as e:  # noqa: BLE001
                ok = False
                progress(f"Lỗi kết nối Telegram: {e}")
            if ok:
                me = tg().me
                acct.text = f"{me.first_name or ''} {('@' + me.username) if me.username else ''}".strip()
                acct.props("icon=verified").style("color:var(--ok)")
            else:
                acct.text = "Chưa đăng nhập"
                acct.props("icon=login").style("color:var(--warn)")
        acct.update()
        account_card.refresh()
        dashboard.refresh()

    async def guard(label: str, fn):
        if S.busy:
            ui.notify("Đang có tác vụ khác chạy, đợi xong đã nhé.", type="warning")
            return None
        S.busy, S.task, S.frac, S.ok = True, label, 0.0, True
        S.cancel = None
        progress(f"▶ {label}")
        try:
            return await fn()
        except Exception as e:  # noqa: BLE001
            S.ok = False
            progress(f"✖ {e}")
            ui.notify(str(e), type="negative", multi_line=True, close_button=True)
            return None
        finally:
            S.busy = False
            S.finished_at = time.time()

    # ---------------------------------------------------------------- actions
    async def do_compare():
        async def job():
            res = await run.io_bound(core.compute, S.cfg, S.con, progress)
            set_results(res)
        await guard("Đối chiếu với thư viện", job)

    async def ai_read_names(cands: list, ask: bool = True):
        """Nhờ Gemini đọc tên (tên bài / producer / bản) các bài Telegram rồi đối chiếu lại."""
        keys = library.gemini_keys(S.cfg)
        if not keys:
            ui.notify("Chưa có Gemini API key – thêm ở trang Cài đặt.", type="warning")
            go("settings")
            return
        todo = library.tg_ai_todo(S.con, cands)
        if not todo:
            ui.notify("Các bài này AI đã đọc rồi (hoặc tên đã rõ ràng).", type="info")
            return
        if ask:
            cap = 5000
            mins = max(1, round(min(len(todo), cap) / 50 * 12 / 60))
            with ui.dialog() as dlg, card("q-pa-lg").style("width:520px;max-width:100%"):
                ui.label(f"Nhờ AI đọc {T.fmt_int(min(len(todo), cap))} tên bài?").classes("sec-title").style("font-size:18px")
                ui.label("Gemini tách tên bài (thêm dấu, bỏ rác), producer và bản (V2, Fix, Final…) để nhận ra bài đã có "
                         "dù tên khác hẳn, và tách bài cùng tên nhưng khác producer.").classes("muted q-mt-xs")
                with ui.element("div").classes("hint q-mt-md"):
                    ui.icon("info", size="18px")
                    ui.label(f"Chỉ gửi tên file, không gửi nhạc. Khoảng {mins} phút với {len(keys)} key. "
                             "Kết quả được lưu lại – lần sau không gọi lại.")
                if len(todo) > cap:
                    with ui.element("div").classes("hint warn q-mt-sm"):
                        ui.icon("warning", size="18px").style("color:var(--warn)")
                        ui.label(f"Có {T.fmt_int(len(todo))} tên chưa đọc; lần này làm {T.fmt_int(cap)} tên đầu. Nên lọc "
                                 "“Cần xem lại” hoặc “Chỉ bài vừa quét” trước cho nhanh.")
                with ui.row().classes("w-full justify-end gap-2 q-mt-lg"):
                    T.btn("Huỷ", on_click=lambda: dlg.submit(False), kind="flat")
                    T.btn("Bắt đầu", "auto_awesome", lambda: dlg.submit(True), kind="primary")
            ok = await dlg
            dlg.delete()
            if not ok:
                return
            todo = todo[:cap]
        before = {r.id: r.match.status for r in S.results}

        async def job():
            S.cancel = asyncio.Event()
            err = None
            try:
                await run.io_bound(library.tg_ai_fill, S.cfg, S.con, todo, progress, S.cancel)
            except RuntimeError as e:          # hết quota giữa chừng: vẫn đối chiếu lại với phần đã đọc
                err = e
            res = await run.io_bound(core.compute, S.cfg, S.con, progress)
            set_results(res)
            moved = sum(1 for r in res if r.id in before and before[r.id] != r.match.status)
            ui.notify(f"AI đã đọc xong – {T.fmt_int(moved)} bài đổi trạng thái" if not err else str(err),
                      type="positive" if not err else "warning", multi_line=True)
        await guard("AI đọc tên bài Telegram", job)

    async def need_login():
        if not core.credentials_ok(S.cfg) or not await tg().authorized():
            go("settings")
            raise RuntimeError("Cần đăng nhập Telegram trước (tab Cài đặt).")

    # ---------------------------------------------------------------- quét theo phạm vi
    DAY_OPTIONS = {7: "7 ngày", 30: "30 ngày", 90: "90 ngày", 365: "1 năm", 0: "Toàn bộ lịch sử"}

    def saved_scope() -> dict:
        return core.saved_scope(S.con)

    async def get_topics(refresh: bool = False) -> list[dict]:
        """Danh sách topic: lấy từ cache (bảng topics), chỉ hỏi Telegram khi chưa có / đổi group / bấm làm mới."""
        if not refresh:
            cached = core.cached_topics(S.cfg, S.con)
            if cached and len({t["group_id"] for t in cached}) == len(S.cfg.get("groups") or []):
                return cached
        await tg().group_topics(progress, S.con)
        return core.cached_topics(S.cfg, S.con)

    def scan_targets(topics: list[dict]) -> list[dict]:
        amap = core.alias_map(S.cfg)
        status = core.scan_status(S.con)
        out = []
        for t in topics:
            if core.is_skipped(S.cfg, t["topic"]) or t["topic_id"] == core.GENERAL_TOPIC_ID:
                continue
            key = core.topic_key(t["group_id"], t["topic_id"])
            st = status.get(key) or {}
            out.append({**t, "key": key, "artist": core.resolve_artist(amap, t["topic"]),
                        "scanned_at": st.get("scanned_at"), "full": st.get("full", False), "tracks": st.get("tracks", 0)})
        return out

    def scope_label(sc: dict) -> str:
        keys = sc.get("keys")
        what = "tất cả topic" if not keys else f"{len(sc.get('artists') or [])} nghệ sĩ · {len(keys)} topic"
        return f"{what} · {DAY_OPTIONS.get(sc.get('days', 0), 'toàn bộ')}"

    async def do_scan(only: set[str] | None = None, days: int | None = None, label: str = "Quét Telegram"):
        async def job():
            await need_login()
            if not S.cfg.get("groups"):
                go("sources")
                raise RuntimeError("Chưa chọn group nào để quét (tab Nguồn & nghệ sĩ).")
            S.cancel = asyncio.Event()
            await tg().scan(S.con, progress, only=only, days=days or None, cancel=S.cancel)
        await guard(label, job)
        await do_compare()
        fresh = [r for r in S.results if r.fresh and r.match.status != "have"]
        if fresh and S.cfg.get("ai_after_scan", True) and library.gemini_keys(S.cfg):
            todo = library.tg_ai_todo(S.con, fresh)
            if 0 < len(todo) <= 3000:       # quét lớn (lần đầu) thì để người dùng tự chọn phạm vi
                await ai_read_names(todo, ask=False)
                fresh = [r for r in S.results if r.fresh and r.match.status != "have"]
        n_new = sum(1 for r in fresh if r.match.status == "new")
        if fresh:                       # mở ngay danh sách bài vừa quét được
            f_fresh.set_value(True)
            f_status.set_value("new" if n_new else "maybe")
            go("tracks")
        ui.notify(f"Lần quét này: {n_new} bài mới, {len(fresh) - n_new} cần xem lại" if fresh
                  else "Lần quét này không có bài nào mới so với thư viện.", type="positive" if fresh else "info")

    async def scan_last_scope():
        sc = saved_scope()
        if not sc:
            await open_scan_dialog()
            return
        await do_scan(set(sc["keys"]) if sc.get("keys") else None, sc.get("days") or None)

    async def scan_artist(artist: str):
        topics = None

        async def load():
            nonlocal topics
            await need_login()
            topics = await get_topics()
        await guard("Tải danh sách topic", load)
        if topics is None:
            return
        keys = {t["key"] for t in scan_targets(topics) if t["artist"] == artist}
        if not keys:
            await open_scan_dialog([artist])
            return
        await do_scan(keys, saved_scope().get("days", 90) or None, f"Quét Telegram · {artist}")

    async def open_scan_dialog(preset_artists: list[str] | None = None):
        if S.busy:
            ui.notify("Đang có tác vụ khác chạy, đợi xong đã nhé.", type="warning")
            return
        if not S.cfg.get("groups"):
            go("sources")
            ui.notify("Chọn group cần theo dõi trước.", type="warning")
            return
        topics = None

        async def load(refresh=False):
            nonlocal topics
            await need_login()
            topics = await get_topics(refresh)
        await guard("Tải danh sách topic", load)
        if topics is None:
            return
        items = scan_targets(topics)
        sc = saved_scope()
        all_keys = {i["key"] for i in items}
        if preset_artists:
            sel = {i["key"] for i in items if i["artist"] in preset_artists}
        elif sc.get("keys"):
            sel = set(sc["keys"]) & all_keys
        else:
            sel = set(all_keys)
        state = {"mode": "artist", "q": ""}

        def artists() -> list[dict]:
            agg: dict[str, dict] = {}
            for it in items:
                a = agg.setdefault(it["artist"], {"name": it["artist"], "keys": [], "groups": set(), "tracks": 0,
                                                  "never": 0, "partial": 0, "last": None})
                a["keys"].append(it["key"])
                a["groups"].add(it["group"])
                a["tracks"] += it["tracks"]
                if not it["scanned_at"]:
                    a["never"] += 1
                elif not it["full"]:
                    a["partial"] += 1
                if it["scanned_at"] and (a["last"] is None or it["scanned_at"] > a["last"]):
                    a["last"] = it["scanned_at"]
            return sorted(agg.values(), key=lambda a: a["name"].lower())

        def status_badge(never: bool, partial: bool, last: str | None):
            if never:
                ui.badge("chưa quét", color="orange").props("outline")
            elif partial:
                ui.badge("chưa đủ lịch sử", color="info").props("outline").tooltip(f"Quét lần cuối {last}")
            else:
                ui.label(f"quét {last[5:16] if last else ''}").classes("muted").style("font-size:12px")

        with ui.dialog().props("maximized=false") as dlg, card("w-[760px] max-w-full q-pa-lg"):
            with ui.row().classes("w-full items-center justify-between no-wrap"):
                with ui.column().classes("gap-0"):
                    ui.label("Quét Telegram").classes("sec-title").style("font-size:18px")
                    ui.label("Chọn nghệ sĩ hoặc channel cần quét – càng ít càng nhanh.").classes("h-sub")
                ui.button(icon="refresh", on_click=lambda: refresh_topics()).props("flat round").tooltip(
                    "Lấy lại danh sách topic từ Telegram")
            with ui.row().classes("w-full items-center gap-3 q-mt-md"):
                mode = ui.toggle({"artist": "Theo nghệ sĩ", "topic": "Theo channel / topic"}, value="artist").props(
                    "no-caps rounded unelevated toggle-color=primary dense")
                q = ui.input(placeholder="Tìm…").props("outlined dense clearable debounce=200").classes("w-56")
                with q.add_slot("prepend"):
                    ui.icon("search")
            with ui.row().classes("w-full gap-1 q-mt-sm"):
                ui.button("Chọn tất cả đang hiện", on_click=lambda: bulk(True)).props("flat dense no-caps size=sm")
                ui.button("Bỏ chọn đang hiện", on_click=lambda: bulk(False)).props("flat dense no-caps size=sm")
                ui.button("Chọn mục chưa quét", on_click=lambda: pick_unscanned()).props("flat dense no-caps size=sm")
            with ui.scroll_area().classes("w-full q-mt-xs").style("height:min(380px, calc(100vh - 420px));min-height:160px;border:1px solid var(--border);border-radius:12px"):
                list_box = ui.column().classes("w-full gap-0 q-px-sm")
            with ui.row().classes("w-full items-center gap-3 q-mt-md"):
                days = ui.select(DAY_OPTIONS, value=sc.get("days", 90), label="Lấy bài đăng trong").props(
                    "outlined dense options-dense").classes("w-48")
                ui.label("Chỉ giới hạn lịch sử cũ – bài mới kể từ lần quét trước luôn lấy đủ. "
                         "Chọn khoảng dài hơn sau này sẽ quét bổ sung phần còn thiếu.").classes("h-sub").style("flex:1")
            with ui.row().classes("w-full items-center q-mt-md"):
                summary = ui.label("").classes("text-weight-medium")
                ui.space()
                ui.button("Huỷ", on_click=lambda: dlg.submit(None)).props("flat no-caps")
                go_btn = ui.button("Quét", icon="cloud_sync", on_click=lambda: dlg.submit(True)).props("unelevated no-caps")

        def visible_rows():
            qq = (q.value or "").lower().strip()
            if state["mode"] == "artist":
                return [a for a in artists() if not qq or qq in a["name"].lower()]
            return [i for i in items if not qq or qq in i["topic"].lower() or qq in i["artist"].lower()
                    or qq in i["group"].lower()]

        def update_summary():
            sel_artists = {i["artist"] for i in items if i["key"] in sel}
            summary.text = f"Đã chọn {len(sel_artists)} nghệ sĩ · {len(sel)}/{len(items)} topic"
            go_btn.set_enabled(bool(sel))

        def toggle_keys(keys, value):
            (sel.update if value else sel.difference_update)(keys)
            update_summary()

        def render():
            list_box.clear()
            rows = visible_rows()
            with list_box:
                if not rows:
                    ui.label("Không có mục nào.").classes("muted q-pa-md")
                for r in rows[:1500]:
                    with ui.row().classes("w-full items-center no-wrap q-py-xs").style("border-bottom:1px solid var(--border)"):
                        if state["mode"] == "artist":
                            ui.checkbox(value=all(k in sel for k in r["keys"]),
                                        on_change=lambda e, ks=r["keys"]: toggle_keys(ks, e.value))
                            with ui.column().classes("gap-0").style("flex:1;min-width:0"):
                                ui.label(r["name"]).classes("text-weight-medium ellipsis")
                                ui.label(f"{len(r['keys'])} topic · {len(r['groups'])} group · {r['tracks']} bài đã biết").classes(
                                    "muted").style("font-size:12px")
                            status_badge(r["never"] > 0, r["partial"] > 0, r["last"])
                        else:
                            ui.checkbox(value=r["key"] in sel, on_change=lambda e, k=r["key"]: toggle_keys([k], e.value))
                            with ui.column().classes("gap-0").style("flex:1;min-width:0"):
                                ui.label(r["topic"]).classes("text-weight-medium ellipsis")
                                ui.label(f"{r['group']} → {r['artist']} · {r['tracks']} bài đã biết").classes(
                                    "muted ellipsis").style("font-size:12px")
                            status_badge(not r["scanned_at"], not r["full"], r["scanned_at"])
            update_summary()

        def bulk(value: bool):
            for r in visible_rows():
                toggle_keys(r["keys"] if state["mode"] == "artist" else [r["key"]], value)
            render()

        def pick_unscanned():
            sel.clear()
            sel.update(i["key"] for i in items if not i["scanned_at"])
            render()
            if not sel:
                ui.notify("Mọi topic đều đã được quét.", type="info")

        async def refresh_topics():
            nonlocal items
            await guard("Tải danh sách topic", lambda: load(True))
            items = scan_targets(topics or [])
            all_keys.update(i["key"] for i in items)
            render()

        mode.on_value_change(lambda e: (state.update(mode=e.value), render()))
        q.on_value_change(lambda _: render())
        render()
        ok = await dlg
        dlg.delete()
        if not ok or not sel:
            return
        chosen_days = int(days.value or 0)
        everything = sel >= all_keys
        sel_artists = sorted({i["artist"] for i in items if i["key"] in sel})
        core.meta_set(S.con, "scan_scope", json.dumps(
            {"keys": [] if everything else sorted(sel), "artists": sel_artists, "days": chosen_days}, ensure_ascii=False))
        await do_scan(None if everything else set(sel), chosen_days or None)

    async def do_download(items: list[dict]):
        # dùng đúng dict trong bộ nhớ (hàng chọn từ trình duyệt chỉ là bản sao)
        items = [S.by_id[it["id"]].as_dict() for it in items if it.get("id") in S.by_id]
        items = [it for it in items if it.get("dl") not in ("done", "downloading", "queued")]
        if not items:
            ui.notify("Không có bài nào để tải.", type="warning")
            return
        if S.busy and not S.dl_running:
            ui.notify("Đang có tác vụ khác chạy, đợi xong đã nhé.", type="warning")
            return
        for it in items:
            it["dl"] = "queued"
        S.dl_queue.extend(items)
        S.dl_ver += 1
        if S.dl_running:                       # đang tải -> chỉ thêm vào hàng chờ
            ui.notify(f"Đã thêm {len(items)} bài vào hàng chờ tải.", type="info")
            return

        def on_item(it: dict, state: str):
            it["dl"] = state
            if state == "done" and it["id"] in S.by_id:
                S.by_id[it["id"]].match.status = "have"
            S.dl_ver += 1

        async def job():
            S.dl_running = True
            total = done = 0
            try:
                await need_login()
                S.cancel = asyncio.Event()
                while S.dl_queue and not S.cancel.is_set():
                    batch, S.dl_queue = S.dl_queue, []
                    total += len(batch)
                    S.task = f"Tải nhạc · {total} bài"
                    done += await tg().download(S.con, batch, progress, S.cancel, on_item)
            finally:
                S.dl_running = False
                for r in S.results:            # bài còn chờ (bị dừng/lỗi đăng nhập) -> trả lại trạng thái
                    if r.as_dict().get("dl") == "queued":
                        r.as_dict()["dl"] = ""
                S.dl_queue = []
                S.dl_ver += 1
            ui.notify(f"Đã tải {done}/{total} bài", type="positive" if done == total else "warning")
            S.ver += 1
        await guard("Tải nhạc", job)

    def do_ignore(rows: list[dict]):
        res = [S.by_id[r["id"]] for r in rows if r["id"] in S.by_id]
        if not res:
            return
        core.ignore_results(S.con, res)
        ids = {r.id for r in res}
        set_results([r for r in S.results if r.id not in ids])
        ui.notify(f"Đã bỏ qua {len(res)} bài – sẽ không hiện lại.", type="info")

    async def do_sync():
        await open_scan_dialog()

    # ================================================================ panels
    with ui.tab_panels(value="home", animated=False).classes("w-full bg-transparent").props("keep-alive") as panels:

        # ============================================================ HOME
        with ui.tab_panel("home").classes("q-pa-none"):
            with ui.element("div").classes("page"):
                @ui.refreshable
                def dashboard():
                    c = stats()
                    cnt = core.counts(S.con)
                    creds = core.credentials_ok(S.cfg)
                    logged = bool(S.tg and S.tg.me)
                    has_groups = bool(S.cfg.get("groups"))
                    dirs = core.music_dirs(S.cfg)
                    has_dirs = bool(dirs) and all(d.exists() for d in dirs)

                    with T.page_header("Tổng quan", "Quét các group Telegram, so với thư viện trong máy và tải bài còn thiếu."):
                        T.btn("Đối chiếu lại", "compare_arrows", do_compare).tooltip(
                            "So lại kết quả quét với các file trong máy (không cần mạng)")
                        sc = saved_scope()
                        if sc:
                            T.btn("Quét như lần trước", "replay", scan_last_scope).tooltip("Phạm vi: " + scope_label(sc))
                        T.btn("Quét Telegram…", "cloud_sync", do_sync, kind="primary")

                    steps = [
                        ("Nhập API Telegram", creds, "settings"),
                        ("Đăng nhập tài khoản", logged, "settings"),
                        ("Chọn thư mục nhạc trong máy", has_dirs, "settings"),
                        ("Chọn group cần theo dõi", has_groups, "sources"),
                    ]
                    if not all(s_[1] for s_ in steps):
                        n_done = sum(1 for s_ in steps if s_[1])
                        with card("w-full q-pa-lg q-mb-lg"):
                            with ui.row().classes("w-full items-center justify-between"):
                                section_header("Bắt đầu", "Hoàn thành các bước sau để đồng bộ lần đầu")
                                ui.label(f"{n_done}/{len(steps)} bước").classes("pill brand")
                            ui.linear_progress(n_done / len(steps), show_value=False).props("size=6px").classes("q-mt-md")
                            with ui.grid().classes("w-full gap-3 q-mt-md grid-cols-1 sm:grid-cols-2 lg:grid-cols-4"):
                                first_todo = next(i for i, s_ in enumerate(steps) if not s_[1])
                                for i, (label, done, target) in enumerate(steps):
                                    cur = i == first_todo
                                    with ui.element("div").classes("card-flat q-pa-md cursor-pointer").style(
                                            "border-color:var(--brand)" if cur else "").on("click", lambda t=target: go(t)):
                                        with ui.row().classes("items-center no-wrap gap-3"):
                                            with ui.element("div").classes("step-dot").style(
                                                    "background:var(--ok);color:#fff" if done else
                                                    ("background:var(--brand);color:#fff" if cur else
                                                     "background:var(--surface-3);color:var(--muted)")):
                                                ui.icon("check", size="16px") if done else ui.label(str(i + 1))
                                            with ui.column().classes("gap-0"):
                                                ui.label(label).classes("muted" if done else "").style("font-weight:600")
                                                ui.label("Xong" if done else ("Làm ngay →" if cur else "Chưa làm")).classes(
                                                    "small").style("color:var(--brand-text)" if cur else "color:var(--faint)")

                    tiles = [
                        ("Bài mới", c["new"], f"~{T.fmt_num(c['new_gb'])} GB cần tải", "fiber_new", "#12b76a", "new"),
                        ("Cần xem lại", c["maybe"], "có thể đã có trong máy", "rule", "#f79009", "maybe"),
                        ("Đã có", c["have"], "khớp với file trong máy", "task_alt", "#64748b", "have"),
                        ("Đã tải", cnt.get("downloaded", 0), "bài tải bằng app", "download_done", "#0ea5e9", None),
                        ("File trong máy", cnt.get("local", 0), f"{len(dirs)} thư mục nhạc", "folder_open", "#a855f7", "library"),
                        ("Group theo dõi", len(S.cfg.get("groups") or []),
                         f"{len(S.cfg.get('artists') or {})} nghệ sĩ đã gộp", "hub", "#6d4aff", "sources"),
                    ]
                    with ui.grid().classes("w-full gap-4 grid-cols-2 md:grid-cols-3 2xl:grid-cols-6"):
                        for label, num, sub, icon, color, target in tiles:
                            def click(t=target):
                                if t in ("new", "maybe", "have"):
                                    f_status.set_value(t)
                                    go("tracks")
                                elif t:
                                    go(t)
                            with card("tile" if target else "q-pa-md").style("" if target else "padding:18px 20px").on(
                                    "click", click):
                                with ui.row().classes("items-start justify-between w-full no-wrap"):
                                    with ui.column().classes("gap-1"):
                                        ui.label(label).classes("muted").style("font-weight:500;font-size:13px")
                                        ui.label(T.fmt_int(num)).classes("num")
                                    with ui.element("div").classes("ico").style(f"background:{color}1c;color:{color}"):
                                        ui.icon(icon, size="21px")
                                ui.label(sub).classes("lbl q-mt-xs")

                    with ui.grid().classes("w-full gap-4 q-mt-lg grid-cols-1 lg:grid-cols-5"):
                        # Nghệ sĩ có nhiều bài mới nhất
                        by_artist: dict[str, int] = {}
                        for r in S.results:
                            if r.match.status == "new":
                                by_artist[r.artist] = by_artist.get(r.artist, 0) + 1
                        with card("q-pa-lg lg:col-span-3"):
                            section_header("Nghệ sĩ có nhiều bài mới", "Bấm để xem danh sách bài của nghệ sĩ")
                            if not by_artist:
                                with ui.column().classes("empty items-center w-full").style("padding:36px 8px"):
                                    ui.icon("cloud_sync", size="40px").classes("muted")
                                    ui.label("Chưa có bài mới – bấm “Quét Telegram…” để tìm bài mới." if has_groups
                                             else "Chọn group cần theo dõi ở trang Nguồn & nghệ sĩ.").classes("muted")
                            else:
                                top = sorted(by_artist.items(), key=lambda kv: -kv[1])[:10]
                                mx = top[0][1]
                                with ui.column().classes("w-full gap-1 q-mt-md"):
                                    for name, n in top:
                                        def open_artist(n_=name):
                                            f_status.set_value("new")
                                            f_artist.set_value(n_)
                                            go("tracks")
                                        with ui.row().classes("w-full items-center no-wrap gap-3 cursor-pointer nav-item").style(
                                                "margin:0;min-height:34px;padding:4px 8px").on("click", open_artist):
                                            ui.label(name).classes("ellipsis").style("width:200px;color:var(--text);font-weight:500")
                                            with ui.element("div").style("flex:1;height:6px;border-radius:9px;background:var(--surface-3)"):
                                                ui.element("div").style(f"width:{max(4, n / mx * 100):.0f}%;height:100%;"
                                                                        "border-radius:9px;background:var(--brand)")
                                            ui.label(T.fmt_int(n)).classes("num-tab").style("width:56px;text-align:right;font-weight:600")
                        # Dọn thư viện
                        lib = getattr(S, "lib", None)
                        with card("q-pa-lg lg:col-span-2"):
                            with ui.row().classes("items-center gap-3 no-wrap"):
                                with ui.element("div").classes("ico").style("background:#a855f71c;color:#a855f7"):
                                    ui.icon("auto_fix_high", size="21px")
                                section_header("Dọn thư viện", "Chuẩn hoá tên file và lọc file trùng")
                            if lib is not None and lib.rows:
                                n_change = sum(1 for r in lib.rows if r["changed"])
                                n_unsure = sum(1 for r in lib.rows if r["conf"] != "high")
                                facts = [(T.fmt_int(n_change), "file cần đổi tên"), (T.fmt_int(n_unsure), "tên chưa chắc")]
                                if lib.groups is not None:
                                    facts.append((T.fmt_int(len(lib.groups)), "nhóm nghi trùng"))
                                with ui.row().classes("w-full gap-6 q-mt-md"):
                                    for v, l_ in facts:
                                        with ui.column().classes("gap-0"):
                                            ui.label(v).classes("num-tab").style("font-size:22px;font-weight:700")
                                            ui.label(l_).classes("muted small")
                            else:
                                ui.label("Đặt lại tên theo quy ước “Tên Bài (Producer Remix) [Bản]”, giữ dấu tiếng Việt; "
                                         "tìm file trùng bằng vân tay âm thanh và nghe so sánh A/B.").classes("muted q-mt-md")
                            T.btn("Mở Dọn thư viện", "arrow_forward", lambda: go("library")).classes("q-mt-md")

                dashboard()

        # ============================================================ TRACKS
        with ui.tab_panel("tracks").classes("q-pa-none"):
            with ui.element("div").classes("page"):
                with T.page_header("Bài mới", "") as hdr:
                    summary = hdr.sub
                    T.btn("Đối chiếu lại", "compare_arrows", do_compare)
                    ai_names_btn = T.btn("AI đọc tên", "auto_awesome",
                                         lambda: ai_read_names([S.by_id[i] for i in view["ids"] if i in S.by_id
                                                                and S.by_id[i].match.status != "have"]))
                    ai_names_btn.props("color=accent").classes(remove="btn-soft")
                    ai_names_btn.tooltip("Nhờ Gemini đọc tên các bài đang lọc (tên bài, producer, bản) để đối chiếu "
                                         "chính xác hơn")
                    T.btn("Quét Telegram…", "cloud_sync", open_scan_dialog)
                    dl_all_btn = T.btn("Tải tất cả bài mới", "download", lambda: download_all_new(), kind="primary")

                with card("w-full q-pa-md"):
                    with ui.row().classes("w-full items-center gap-3"):
                        f_status = T.seg({"new": "Mới", "maybe": "Cần xem lại", "have": "Đã có", "all": "Tất cả"}, "new")
                        f_search = T.search_input("Tìm tên bài, nghệ sĩ, file trong máy…")
                        f_artist = ui.select(["(Tất cả nghệ sĩ)"], value="(Tất cả nghệ sĩ)", with_input=True).props(
                            "outlined dense options-dense").classes("w-60")
                        scan_art_btn = ui.button(icon="cloud_sync", on_click=lambda: scan_artist(f_artist.value)).props(
                            "flat round color=primary")
                        scan_art_btn.tooltip("Quét Telegram chỉ cho nghệ sĩ này")
                        scan_art_btn.set_visibility(False)
                        f_fresh = ui.switch("Chỉ bài vừa quét").props("dense")
                        f_fresh.tooltip("Chỉ hiện bài lần đầu tìm thấy ở lần quét Telegram gần nhất")
                        f_lossless = ui.switch("Chỉ lossless").props("dense")
                        with ui.icon("help_outline", size="18px").classes("faint cursor-pointer"):
                            with ui.tooltip().props("max-width=380px"):
                                ui.html(STATUS_HELP, sanitize=False)
                        shown_lbl = ui.label("").classes("muted small q-ml-auto")

                    with ui.row().classes("selbar w-full items-center q-mt-md no-wrap") as selbar:
                        ui.icon("check_circle", size="20px")
                        sel_lbl = ui.label("").style("font-weight:600")
                        sel_all_btn = ui.button("", on_click=lambda: select_all_filtered()).props(
                            "flat dense no-caps color=white").style("text-decoration:underline;font-weight:500")
                        ui.space()
                        ui.button("Tải các bài đã chọn", icon="download",
                                  on_click=lambda: confirm_download(list(table.selected), always=False)).props(
                            "unelevated no-caps color=white text-color=primary")
                        ui.button("Đã có / bỏ qua", icon="do_not_disturb_on",
                                  on_click=lambda: (do_ignore(list(table.selected)), clear_sel())).props("flat no-caps color=white")
                        ui.button(icon="close", on_click=lambda: clear_sel()).props("flat round dense color=white").tooltip(
                            "Bỏ chọn")
                    selbar.set_visibility(False)

                    columns = [
                        {"name": "status", "label": "", "field": "status", "align": "left", "sortable": True},
                        {"name": "title", "label": "Bài trên Telegram", "field": "file_name", "align": "left", "sortable": True},
                        {"name": "fmt", "label": "Định dạng", "field": "ext", "sortable": True},
                        {"name": "size_mb", "label": "MB", "field": "size_mb", "sortable": True},
                        {"name": "duration", "label": "Dài", "field": "duration"},
                        {"name": "local", "label": "Trong máy", "field": "local", "align": "left"},
                        {"name": "date", "label": "Ngày đăng", "field": "date", "sortable": True},
                        {"name": "actions", "label": "", "field": "id"},
                    ]
                    # Phân trang phía server: chỉ gửi trang đang xem (gửi cả nghìn dòng mỗi lần bấm phát/tải rất chậm)
                    table = ui.table(rows=[], columns=columns, row_key="id", selection="multiple",
                                     pagination=50).classes("w-full q-mt-sm").props(TABLE_PROPS)
                    pager = T.Pager(table, view=lambda d: {**d, "playing": d["id"] == player["id"]})
                    table.add_slot("body-cell-status", STATUS_SLOT)
                    table.add_slot("body-cell-title", TITLE_SLOT)
                    table.add_slot("body-cell-fmt", FMT_SLOT)
                    table.add_slot("body-cell-local", LOCAL_SLOT)
                    table.add_slot("body-cell-actions", ACTIONS_SLOT)
                    table.add_slot("no-data", """
                        <div class="full-width column items-center q-pa-xl muted">
                          <q-icon name="library_music" size="44px" style="opacity:.5"/>
                          <div class="q-mt-sm">Không có bài nào ở mục này.</div>
                        </div>""")

        def clear_sel():
            table.selected = []
            table.update()
            on_select()

        def on_select(_=None):
            n = len(table.selected)
            selbar.set_visibility(n > 0)
            mb = sum((S.by_id[r["id"]].row["size"] or 0) for r in table.selected if r.get("id") in S.by_id) / 1e6
            sel_lbl.text = f"Đã chọn {T.fmt_int(n)} bài · {T.fmt_size(mb)}"
            total = len(pager.all)
            sel_all_btn.set_visibility(0 < n < total)
            sel_all_btn.text = f"Chọn cả {T.fmt_int(total)} bài đang lọc"

        def select_all_filtered():
            table.selected = [{"id": r["id"]} for r in pager.all]
            table.update()
            on_select()

        table.on_select(on_select)
        table.on("dl", lambda e: do_download([S.by_id[e.args["id"]].as_dict()] if e.args["id"] in S.by_id else []))
        table.on("ignore", lambda e: do_ignore([e.args]))
        table.on("play", lambda e: play(e.args["id"]))

        async def confirm_download(items: list[dict], always: bool = True) -> None:
            items = [S.by_id[it["id"]].as_dict() for it in items if it.get("id") in S.by_id]
            items = [d for d in items if d.get("dl") not in ("done", "downloading", "queued")]
            if not items:
                ui.notify("Không có bài nào để tải.", type="info")
                return
            if always or len(items) > 30:
                size = T.fmt_size(sum((d["size_mb"] or 0) for d in items))
                with ui.dialog() as dlg, card("q-pa-lg").style("width:480px;max-width:100%"):
                    ui.label(f"Tải {T.fmt_int(len(items))} bài?").classes("sec-title").style("font-size:18px")
                    ui.label(f"Khoảng {size}, lưu vào {S.cfg.get('download_dir')}.").classes("muted q-mt-xs break")
                    if len(items) > 300:
                        with ui.element("div").classes("hint warn q-mt-md"):
                            ui.icon("warning", size="18px").style("color:var(--warn)")
                            ui.label("Danh sách rất dài. Nên lọc theo nghệ sĩ hoặc chỉ chọn những bài cần, "
                                     "hoặc nghe thử rồi bấm D để tải từng bài.")
                    with ui.row().classes("w-full justify-end gap-2 q-mt-lg"):
                        T.btn("Huỷ", on_click=lambda: dlg.submit(False), kind="flat")
                        T.btn(f"Tải {T.fmt_int(len(items))} bài", "download", lambda: dlg.submit(True), kind="primary")
                ok = await dlg
                dlg.delete()
                if not ok:
                    return
            clear_sel()
            await do_download(items)

        view = {"ids": []}

        async def download_all_new():
            await confirm_download([r.as_dict() for r in S.results if r.match.status == "new"])

        def render_table(reset_page: bool = False):
            st = f_status.value
            art = f_artist.value
            q = (f_search.value or "").lower().strip()
            ll = f_lossless.value
            fr = f_fresh.value
            rows = []
            for r in S.results:
                d = r.as_dict()
                if st != "all" and d["status"] != st and not (d.get("dl") and st == "new"):
                    continue
                if art and art != "(Tất cả nghệ sĩ)" and d["artist"] != art:
                    continue
                if ll and not d["lossless"]:
                    continue
                if fr and not d["fresh"]:
                    continue
                if q and q not in d["file_name"].lower() and q not in d["local"].lower() and q not in d["artist"].lower():
                    continue
                rows.append(d)
            pager.set(rows, reset_page=reset_page)
            view["ids"] = [d["id"] for d in rows]
            if table.selected:                    # bỏ chọn bài không còn trong danh sách đang lọc
                keep = set(view["ids"])
                table.selected = [r for r in table.selected if r["id"] in keep]
            on_select()
            scan_art_btn.set_visibility(bool(art and art != "(Tất cả nghệ sĩ)"))
            c = stats()
            f_status.set_options({"new": f"Mới · {T.fmt_int(c['new'])}", "maybe": f"Cần xem lại · {T.fmt_int(c['maybe'])}",
                                  "have": f"Đã có · {T.fmt_int(c['have'])}", "all": "Tất cả"}, value=st)
            shown_lbl.text = f"{T.fmt_int(len(rows))} bài"
            summary.text = (f"{T.fmt_int(c['new'])} bài mới (~{T.fmt_num(c['new_gb'])} GB) · {T.fmt_int(c['maybe'])} cần xem lại · "
                            f"{T.fmt_int(c['have'])} đã có"
                            if S.results else "Chưa đối chiếu – bấm “Quét Telegram…” hoặc “Đối chiếu lại”.")
            n_fresh = sum(1 for r in S.results if r.fresh and r.match.status != "have")
            f_fresh.text = f"Chỉ bài vừa quét · {T.fmt_int(n_fresh)}"
            f_fresh.set_visibility(n_fresh > 0 or bool(f_fresh.value))
            if n_fresh and S.results:
                summary.text += f" · {T.fmt_int(n_fresh)} vừa quét được"
            dl_all_btn.set_enabled(c["new"] > 0)

        for el in (f_status, f_artist, f_search, f_lossless, f_fresh):
            el.on_value_change(lambda _: render_table(reset_page=True))

        # ============================================================ DỌN THƯ VIỆN
        with ui.tab_panel("library").classes("q-pa-none"):
            with ui.element("div").classes("page"):
                lib_api = library_ui.build(SimpleNamespace(
                    S=S, guard=lambda label, fn: guard(label, fn), progress=progress, go=lambda k: go(k),
                    save_cfg=lambda: core.save_raw_config(S.cfg),
                    play_lib=lambda *a, **k: play_lib(*a, **k)))

        # ============================================================ TIKTOK
        with ui.tab_panel("tiktok").classes("q-pa-none"):
            with ui.element("div").classes("page"):
                def on_tiktok_count(n: int):
                    nav_badges["tiktok"].text = T.fmt_int(n) if n else ""
                    nav_badges["tiktok"].set_visibility(bool(n))
                tiktok_ui.build(SimpleNamespace(
                    S=S, guard=guard, progress=progress, do_download=do_download, on_count=on_tiktok_count,
                    play=lambda i: play(i), play_lib=lambda *a, **k: play_lib(*a, **k)))

        # ============================================================ SOURCES
        with ui.tab_panel("sources").classes("q-pa-none"):
            with ui.element("div").classes("page"):
                T.page_header("Nguồn & nghệ sĩ", "Chọn group cần theo dõi và gộp các kênh/topic khác tên nhưng cùng một DJ.")

                with card("w-full q-pa-lg"):
                    with ui.row().classes("w-full items-center justify-between"):
                        section_header("Group đang theo dõi", "Mỗi topic (hoặc mỗi channel) trong group được xem là một nghệ sĩ")
                        ui.button("Chọn group", icon="playlist_add_check", on_click=lambda: open_group_picker()).props("unelevated no-caps")

                    @ui.refreshable
                    def group_chips():
                        names = group_names()
                        gs = S.cfg.get("groups") or []
                        if not gs:
                            ui.label("Chưa chọn group nào.").classes("muted q-mt-sm")
                            return
                        with ui.row().classes("gap-2 q-mt-sm"):
                            for g in gs:
                                ui.chip(names.get(str(g), str(g)), icon="forum", removable=True,
                                        on_value_change=lambda e, g=g: remove_group(g) if not e.value else None).props("outline")
                    group_chips()

                with card("w-full q-pa-lg q-mt-lg"):
                    with ui.row().classes("w-full items-center justify-between"):
                        section_header("Gộp nghệ sĩ", "Topic nào cùng một DJ thì đặt cùng tên nghệ sĩ. Để trống = dùng tên topic.")
                        with ui.row().classes("gap-2"):
                            ui.button("Tải topic", icon="download", on_click=lambda: load_topics()).props("outline no-caps").classes("btn-soft").props(remove="color")
                            ui.button("Tự gợi ý gộp", icon="auto_awesome", on_click=lambda: auto_suggest()).props("outline no-caps").classes("btn-soft").props(remove="color")
                            ui.button("Lưu", icon="save", on_click=lambda: save_mapping()).props("unelevated no-caps")
                    with ui.row().classes("w-full items-center gap-3 q-mt-sm"):
                        t_search = T.search_input("Lọc topic / nghệ sĩ…", debounce=0)
                        topics_info = ui.label("Bấm “Tải topic” để lấy danh sách topic của các group.").classes("muted").style("font-size:13px")
                    ui.html('<datalist id="artist-list"></datalist>', sanitize=False).classes("hidden")
                    t_table = ui.table(
                        rows=[], row_key="key", pagination={"rowsPerPage": 50},
                        columns=[
                            {"name": "topic", "label": "Topic / kênh", "field": "topic", "align": "left", "sortable": True},
                            {"name": "group", "label": "Group", "field": "group", "align": "left", "sortable": True},
                            {"name": "artist", "label": "Nghệ sĩ (tên chuẩn)", "field": "artist", "align": "left", "sortable": True},
                            {"name": "skip", "label": "Bỏ qua", "field": "skip"},
                        ]).classes("w-full q-mt-sm").props(TABLE_PROPS + " no-data-label='Chưa có topic – bấm “Tải topic”'")
                    t_table.add_slot("body-cell-group", """
                        <q-td :props="props"><span class="pill outline"><q-icon name="forum" size="12px"/>{{ props.value }}</span></q-td>""")
                    t_table.add_slot("body-cell-artist", """
                        <q-td :props="props" style="min-width:260px">
                          <q-input v-model="props.row.artist" dense outlined debounce="300" :placeholder="props.row.topic"
                                   list="artist-list"
                                   @update:model-value="() => $parent.$emit('rename', props.row)">
                            <template v-slot:append><q-icon v-if="props.row.suggested && !props.row.artist" name="auto_awesome"
                              color="accent" class="cursor-pointer" size="18px"
                              @click="() => { props.row.artist = props.row.suggested; $parent.$emit('rename', props.row) }">
                              <q-tooltip>Gợi ý: {{ props.row.suggested }}</q-tooltip></q-icon></template>
                          </q-input>
                        </q-td>""")
                    t_table.add_slot("body-cell-skip", """
                        <q-td :props="props"><q-toggle v-model="props.row.skip" dense
                              @update:model-value="() => $parent.$emit('rename', props.row)"/></q-td>""")
                    t_table.bind_filter_from(t_search, "value")

        def remove_group(g):
            S.cfg["groups"] = [x for x in S.cfg.get("groups") or [] if x != g]
            core.save_raw_config(S.cfg)
            group_chips.refresh()
            dashboard.refresh()

        async def open_group_picker():
            async def load():
                await need_login()
                S.dialogs = await tg().dialogs()
            if S.dialogs is None:
                await guard("Tải danh sách group", load)
                if S.dialogs is None:
                    return
            chosen = {str(g) for g in S.cfg.get("groups") or []}
            checks: dict = {}
            with ui.dialog() as dlg, card("w-[640px] max-w-full q-pa-md"):
                ui.label("Chọn group / kênh nhạc").classes("sec-title")
                flt = ui.input(placeholder="Tìm theo tên…").props("outlined dense clearable autofocus").classes("w-full")
                with ui.scroll_area().style("height:420px").classes("w-full"):
                    rows_box = ui.column().classes("w-full gap-0")
                    with rows_box:
                        for d in sorted(S.dialogs, key=lambda d: (str(d["id"]) not in chosen, d["name"].lower())):
                            with ui.row().classes("w-full items-center no-wrap q-py-xs") as row:
                                cb = ui.checkbox(value=str(d["id"]) in chosen)
                                ui.label(d["name"]).classes("text-weight-medium ellipsis").style("flex:1")
                                ui.badge({"forum": "Forum (có topic)", "group": "Group", "channel": "Channel"}[d["kind"]],
                                         color={"forum": "primary", "group": "secondary", "channel": "info"}[d["kind"]]).props("outline")
                            checks[d["id"]] = (cb, row, d["name"].lower())

                def apply_filter():
                    q = (flt.value or "").lower()
                    for cb, row, name in checks.values():
                        row.set_visibility(q in name)
                flt.on_value_change(lambda _: apply_filter())
                with ui.row().classes("w-full justify-end gap-2 q-mt-sm"):
                    ui.button("Huỷ", on_click=lambda: dlg.submit(None)).props("flat no-caps")
                    ui.button("Lưu", icon="check", on_click=lambda: dlg.submit(
                        [gid for gid, (cb, _, _) in checks.items() if cb.value])).props("unelevated no-caps")
            res = await dlg
            dlg.delete()
            if res is None:
                return
            S.cfg["groups"] = res
            core.save_raw_config(S.cfg)
            names = {str(d["id"]): d["name"] for d in S.dialogs}
            core.meta_set(S.con, "group_names", json.dumps(names, ensure_ascii=False))
            group_chips.refresh()
            dashboard.refresh()
            ui.notify(f"Đang theo dõi {len(res)} group.", type="positive")
            if res:
                await load_topics()

        def refresh_topic_table():
            t_table.rows = S.topics
            t_table.update()
            artists = sorted({r["artist"] for r in S.topics if r["artist"]} | set((S.cfg.get("artists") or {}).keys()),
                             key=str.lower)
            opts = "".join(f'<option value="{a.replace(chr(34), "&quot;")}"></option>' for a in artists)
            ui.run_javascript(f"document.getElementById('artist-list').innerHTML = {json.dumps(opts)}")
            n_art = len({core.norm_name(r['artist'] or r['topic']) for r in S.topics if not r["skip"]})
            sug = sum(1 for r in S.topics if r["suggested"] and not r["artist"])
            topics_info.text = (f"{len(S.topics)} topic → {n_art} nghệ sĩ"
                                + (f" · {sug} gợi ý gộp chưa áp dụng (bấm ✨)" if sug else ""))

        async def load_topics():
            async def job():
                await need_login()
                rows = await tg().group_topics(progress, S.con)
                amap = core.alias_map(S.cfg)
                sug = core.suggest_artists([r["topic"] for r in rows])
                # cụm nào đã có topic được đặt tên trước đó -> dùng tên đó cho cả cụm
                for name in set(sug.values()):
                    members = [t for t, n in sug.items() if n == name]
                    existing = next((amap[core.norm_name(t)] for t in members if core.norm_name(t) in amap), None)
                    if existing:
                        for t in members:
                            sug[t] = existing
                S.topics = []
                for r in rows:
                    mapped = amap.get(core.norm_name(r["topic"]), "")
                    S.topics.append({
                        "key": f"{r['group_id']}:{r['topic_id']}", "topic": r["topic"], "group": r["group"],
                        "artist": mapped if core.norm_name(mapped) != core.norm_name(r["topic"]) else "",
                        "suggested": sug.get(r["topic"], ""),
                        "skip": core.is_skipped(S.cfg, r["topic"]),
                    })
                S.topics.sort(key=lambda r: (core.norm_name(r["artist"] or r["suggested"] or r["topic"]), r["group"]))
                refresh_topic_table()
                progress(f"Có {len(rows)} topic", 1)
            await guard("Tải topic", job)

        def on_rename(e):
            row = next((r for r in S.topics if r["key"] == e.args["key"]), None)
            if row:
                row["artist"] = (e.args.get("artist") or "").strip()
                row["skip"] = bool(e.args.get("skip"))
        t_table.on("rename", on_rename)

        def auto_suggest():
            if not S.topics:
                ui.notify("Bấm “Tải topic” trước.", type="warning")
                return
            n = 0
            for r in S.topics:
                if r["suggested"] and not r["artist"]:
                    r["artist"] = r["suggested"]
                    n += 1
            refresh_topic_table()
            ui.notify(f"Đã điền {n} gợi ý – kiểm tra lại rồi bấm Lưu." if n else "Không có gợi ý mới.",
                      type="info")

        def save_mapping():
            if not S.topics:
                ui.notify("Chưa có topic nào.", type="warning")
                return
            loaded = {core.norm_name(r["topic"]) for r in S.topics}
            artists: dict[str, list[str]] = {}
            for canon, aliases in (S.cfg.get("artists") or {}).items():
                keep = [a for a in aliases or [] if core.norm_name(str(a)) not in loaded]
                if keep:
                    artists[canon] = keep
            skips = [s for s in S.cfg.get("skip_topics") or [] if core.norm_name(s) not in loaded]
            canon_by_norm = {core.norm_name(k): k for k in artists}   # gộp "Artbat" / "ARTBAT"
            for r in S.topics:
                name = (r["artist"] or "").strip()
                if name:
                    name = canon_by_norm.setdefault(core.norm_name(name), name)
                    r["artist"] = name
                if r["skip"]:
                    skips.append(r["topic"])
                if name and core.norm_name(name) != core.norm_name(r["topic"]):
                    lst = artists.setdefault(name, [])
                    if r["topic"] not in lst:
                        lst.append(r["topic"])
            S.cfg["artists"], S.cfg["skip_topics"] = artists, list(dict.fromkeys(skips))
            core.save_raw_config(S.cfg)
            refresh_topic_table()
            dashboard.refresh()
            ui.notify(f"Đã lưu: {len(artists)} nghệ sĩ gộp, {len(S.cfg['skip_topics'])} topic bỏ qua.", type="positive")
            if S.results:
                asyncio.create_task(do_compare())

        # ============================================================ SETTINGS
        with ui.tab_panel("settings").classes("q-pa-none"):
            with ui.element("div").classes("page"):
                T.page_header("Cài đặt", "Các thay đổi được lưu tự động.")
                with ui.grid().classes("w-full gap-5 grid-cols-1 lg:grid-cols-2"):
                    with card("q-pa-lg"):
                        @ui.refreshable
                        def account_card():
                            creds = core.credentials_ok(S.cfg)
                            logged = bool(S.tg and S.tg.me)
                            section_header("Tài khoản Telegram")
                            if logged:
                                me = S.tg.me
                                with ui.row().classes("items-center gap-3 q-mt-md"):
                                    initials = "".join(x[0] for x in f"{me.first_name or ''} {me.last_name or ''}".split()[:2]).upper() or "?"
                                    with ui.element("div").classes("step-dot").style(
                                            "width:44px;height:44px;background:var(--brand);color:#fff;font-size:16px"):
                                        ui.label(initials)
                                    with ui.column().classes("gap-0"):
                                        ui.label(f"{me.first_name or ''} {me.last_name or ''}".strip()).classes("text-weight-medium")
                                        ui.label(f"@{me.username}" if me.username else f"ID {me.id}").classes("muted")
                                    ui.space()
                                    ui.badge("Đã kết nối", color="positive").props("rounded")
                                with ui.row().classes("gap-2 q-mt-md"):
                                    ui.button("Đăng xuất", icon="logout", on_click=lambda: confirm_logout()).props("outline no-caps color=negative")
                                return
                            if not creds:
                                ui.markdown("Vào **[my.telegram.org](https://my.telegram.org)** → *API development tools* → "
                                            "tạo app bất kỳ → copy **api_id** và **api_hash**.").classes("muted q-mt-sm")
                            else:
                                ui.label("API đã lưu. Đăng nhập bằng số điện thoại Telegram của bạn.").classes("muted q-mt-sm")
                            with ui.expansion("API Telegram", icon="key", value=not creds).classes("w-full q-mt-sm").props("dense"):
                                api_id = ui.input("api_id", value=str(S.cfg.get("api_id") or "") if creds else "").props("outlined dense").classes("w-full")
                                api_hash = ui.input("api_hash", value=str(S.cfg.get("api_hash") or "") if creds else "",
                                                    password=True, password_toggle_button=True).props("outlined dense").classes("w-full q-mt-sm")

                                async def save_api():
                                    S.cfg["api_id"] = int(api_id.value) if (api_id.value or "").strip().isdigit() else None
                                    S.cfg["api_hash"] = (api_hash.value or "").strip()
                                    core.save_raw_config(S.cfg)
                                    await reset_tg()
                                    if not core.credentials_ok(S.cfg):
                                        ui.notify("api_id phải là số, api_hash dài 32 ký tự.", type="warning")
                                    else:
                                        ui.notify("Đã lưu API.", type="positive")
                                    await refresh_account()
                                ui.button("Lưu API", icon="save", on_click=save_api).props("unelevated no-caps").classes("q-mt-sm")
                            if not creds:
                                return
                            ui.separator().classes("q-my-md")
                            if S.login_stage == "phone":
                                phone = ui.input("Số điện thoại", placeholder="+84 912 345 678").props("outlined dense").classes("w-full")

                                async def send_code():
                                    async def job():
                                        await tg().send_code((phone.value or "").replace(" ", ""))
                                        S.login_stage = "code"
                                        account_card.refresh()
                                        ui.notify("Đã gửi mã – mở app Telegram để xem.", type="positive")
                                    await guard("Gửi mã đăng nhập", job)
                                ui.button("Gửi mã đăng nhập", icon="sms", on_click=send_code).props("unelevated no-caps").classes("q-mt-sm")
                            else:
                                need_pw = S.login_stage == "password"
                                code = ui.input("Mã đăng nhập (trong app Telegram)").props("outlined dense").classes("w-full")
                                code.set_visibility(not need_pw)
                                pw = ui.input("Mật khẩu 2 lớp", password=True, password_toggle_button=True).props(
                                    "outlined dense").classes("w-full")
                                pw.set_visibility(need_pw)

                                async def login():
                                    async def job():
                                        res = await tg().sign_in(code=(code.value or "").strip() or None,
                                                                 password=(pw.value or "") or None)
                                        if res == "need_password":
                                            S.login_stage = "password"
                                            account_card.refresh()
                                            ui.notify("Tài khoản có mật khẩu 2 lớp – nhập để tiếp tục.", type="info")
                                            return
                                        S.login_stage = "phone"
                                        ui.notify("Đăng nhập thành công!", type="positive")
                                        await refresh_account()
                                        go("sources" if not S.cfg.get("groups") else "home")
                                    await guard("Đăng nhập", job)
                                with ui.row().classes("gap-2 q-mt-sm"):
                                    ui.button("Đăng nhập", icon="login", on_click=login).props("unelevated no-caps")
                                    ui.button("Đổi số", on_click=lambda: (setattr(S, "login_stage", "phone"), account_card.refresh())).props("flat no-caps")
                        account_card()

                    with card("q-pa-lg"):
                        section_header("Thư viện nhạc", "Các thư mục dùng để kiểm tra bài đã có (quét cả thư mục con)")

                        @ui.refreshable
                        def folders():
                            with ui.column().classes("w-full gap-2 q-mt-md"):
                                for i, d in enumerate(S.cfg.get("music_dirs") or []):
                                    ok = core.expand(d).exists()
                                    with ui.row().classes("folder-row w-full items-center no-wrap"):
                                        ui.icon("folder" if ok else "folder_off", color="amber-7" if ok else "negative")
                                        ui.label(d).classes("mono ellipsis").style("flex:1")
                                        if not ok:
                                            ui.badge("không tồn tại", color="negative").props("outline")
                                        ui.button(icon="close", on_click=lambda i=i: remove_dir(i)).props("flat round dense size=sm")
                                ui.button("Thêm thư mục", icon="create_new_folder", on_click=lambda: add_dir()).props("outline no-caps").classes("btn-soft").props(remove="color")
                                ui.label("Thư mục lưu bài tải về").classes("text-weight-medium q-mt-md")
                                with ui.row().classes("folder-row w-full items-center no-wrap"):
                                    ui.icon("download", color="primary")
                                    ui.label(str(S.cfg.get("download_dir"))).classes("mono ellipsis").style("flex:1")
                                    ui.button("Đổi", on_click=lambda: change_dl()).props("flat no-caps dense")
                        folders()

                    with card("q-pa-lg"):
                        section_header("Độ nhạy so khớp", "Điểm giống nhau giữa tên bài trên Telegram và file trong máy (0–100)")
                        ui.label("“Đã có” khi điểm ≥").classes("q-mt-md")
                        s_have = ui.slider(min=80, max=100, step=1, value=S.cfg.get("have_threshold", 90)).props("label-always color=positive")
                        ui.label("“Cần xem lại” khi điểm ≥").classes("q-mt-sm")
                        s_maybe = ui.slider(min=50, max=90, step=1, value=S.cfg.get("maybe_threshold", 70)).props("label-always color=orange")
                        s_tags = ui.switch("Đọc tag (nghệ sĩ, tên bài, thời lượng) trong file nhạc",
                                           value=bool(S.cfg.get("read_tags", True))).classes("q-mt-sm")
                        ui.label("Bài khác phiên bản (Extended/Radio), khác bản remix, hay chỉ trùng tên ngắn luôn được "
                                 "đưa vào “Cần xem lại” để bạn tự quyết.").classes("h-sub q-mt-sm")

                    with card("q-pa-lg"):
                        section_header("Tốc độ", "Tăng số luồng giúp nhanh hơn; quá cao có thể bị Telegram giới hạn tạm thời")
                        ui.label("Số bài tải cùng lúc").classes("q-mt-md")
                        s_pdl = ui.slider(min=1, max=6, step=1, value=S.cfg.get("parallel_downloads", 3)).props("label-always markers")
                        ui.label("Số topic quét cùng lúc").classes("q-mt-sm")
                        s_psc = ui.slider(min=1, max=6, step=1, value=S.cfg.get("parallel_scans", 3)).props("label-always markers")

                    with card("q-pa-lg"):
                        section_header("AI – Google AI Studio (tuỳ chọn)",
                                       "Đọc tên file lộn xộn: tách tên bài, producer, bản; thêm dấu tiếng Việt")
                        ui.markdown("Key miễn phí tại **[aistudio.google.com/apikey](https://aistudio.google.com/apikey)**. "
                                    "Nhiều key sẽ được **xoay vòng** khi một key hết quota. Chỉ gửi *tên file*, không gửi "
                                    "nhạc; gói miễn phí Google có thể dùng dữ liệu gửi lên để cải thiện sản phẩm."
                                    ).classes("muted q-mt-sm").style("font-size:13px")
                        own_keys = list(dict.fromkeys([k for k in [S.cfg.get("gemini_api_key") or "",
                                                                   *(S.cfg.get("gemini_api_keys") or [])] if k]))
                        g_file = ui.input("Dùng chung key từ file .env (GEMINI_API_KEY / GEMINI_API_KEYS)",
                                          value=S.cfg.get("gemini_keys_file") or "",
                                          placeholder="~/workspace/autoedit/.env").props("outlined dense clearable").classes(
                            "w-full q-mt-sm")

                        @ui.refreshable
                        def key_list():
                            with ui.row().classes("w-full items-center gap-2 q-mt-sm"):
                                env_n = len(set(library.keys_from_env_file(g_file.value))) if g_file.value else 0
                                if g_file.value:
                                    ui.html(f'<span class="pill {"brand" if env_n else "warn"}">'
                                            f'{env_n} key từ file .env</span>', sanitize=False)
                                for k in own_keys:
                                    with ui.element("span").classes("pill outline mono"):
                                        ui.label(library.mask_key(k))
                                        ui.icon("close", size="14px").classes("cursor-pointer q-ml-xs").on(
                                            "click", lambda _, k=k: (own_keys.remove(k), key_list.refresh()))
                                if not own_keys and not g_file.value:
                                    ui.label("Chưa có key.").classes("faint small")

                        key_list()
                        g_file.on("blur", lambda _: key_list.refresh())
                        with ui.row().classes("w-full items-center no-wrap gap-2 q-mt-sm"):
                            g_key = ui.input("Thêm key", password=True, password_toggle_button=True).props(
                                "outlined dense").classes("col")

                            def add_key():
                                k = (g_key.value or "").strip()
                                if k and k not in own_keys:
                                    own_keys.append(k)
                                g_key.value = ""
                                key_list.refresh()
                            g_key.on("keydown.enter", lambda _: add_key())
                            T.btn("Thêm", "add", add_key)
                        g_model = ui.input("Model (đổi tên / thêm dấu ở Dọn thư viện)",
                                           value=S.cfg.get("gemini_model") or "gemini-flash-latest").props(
                            "outlined dense").classes("w-full q-mt-sm")
                        g_after = ui.switch("Quét Telegram xong tự nhờ AI đọc tên các bài vừa quét",
                                            value=bool(S.cfg.get("ai_after_scan", True))).classes("q-mt-xs")
                        g_status = ui.label("").classes("muted q-mt-xs break").style("font-size:12px")

                        async def save_ai(check: bool = True):
                            S.cfg["gemini_api_key"] = ""
                            S.cfg["gemini_api_keys"] = list(own_keys)
                            S.cfg["gemini_keys_file"] = (g_file.value or "").strip()
                            S.cfg["gemini_model"] = (g_model.value or "").strip() or "gemini-flash-latest"
                            S.cfg["ai_after_scan"] = bool(g_after.value)
                            core.save_raw_config(S.cfg)
                            key_list.refresh()
                            keys = library.gemini_keys(S.cfg)
                            if not check or not keys:
                                g_status.text = "Đã lưu." if keys else "Đã lưu – chưa có key nào."
                                return
                            g_status.text = f"Đang kiểm tra {len(keys)} key…"
                            try:
                                g_status.text = "✔ " + await run.io_bound(library.gemini_check, keys, S.cfg["gemini_model"])
                            except Exception as e:  # noqa: BLE001
                                g_status.text = "✖ " + str(e)
                        T.btn("Lưu & kiểm tra", "verified", save_ai, kind="primary").classes("q-mt-sm")

                    with card("q-pa-lg"):
                        _lib = library
                        section_header("File trùng", "Bản thừa được chuyển (không xoá) sang thư mục này – nằm ngoài thư viện "
                                       "để app và Mixxx không quét lại")

                        @ui.refreshable
                        def dup_dir_row():
                            with ui.row().classes("folder-row w-full items-center no-wrap q-mt-md"):
                                ui.icon("folder_special", color="orange")
                                ui.label(str(_lib.dup_root(S.cfg))).classes("mono ellipsis").style("flex:1")
                                ui.button("Đổi", on_click=lambda: change_dup()).props("flat no-caps dense")
                        dup_dir_row()

                        async def change_dup():
                            p_ = await pick_folder(str(_lib.dup_root(S.cfg).parent))
                            if p_:
                                if any(Path(p_).resolve().is_relative_to(d.resolve()) for d in core.music_dirs(S.cfg) if d.exists()):
                                    ui.notify("Nên chọn thư mục nằm ngoài thư mục nhạc.", type="warning")
                                    return
                                S.cfg["dup_dir"] = p_
                                core.save_raw_config(S.cfg)
                                dup_dir_row.refresh()

        def save_prefs(_=None):
            S.cfg.update(have_threshold=int(s_have.value), maybe_threshold=int(min(s_maybe.value, s_have.value - 1)),
                         read_tags=bool(s_tags.value), parallel_downloads=int(s_pdl.value),
                         parallel_scans=int(s_psc.value))
            core.save_raw_config(S.cfg)
        for el in (s_have, s_maybe, s_pdl, s_psc):
            el.on("change", save_prefs)       # chỉ lưu khi thả chuột
        s_tags.on_value_change(save_prefs)

        def remove_dir(i: int):
            dirs = list(S.cfg.get("music_dirs") or [])
            dirs.pop(i)
            S.cfg["music_dirs"] = dirs
            core.save_raw_config(S.cfg)
            folders.refresh()
            dashboard.refresh()

        async def add_dir():
            p = await pick_folder((S.cfg.get("music_dirs") or ["~"])[-1])
            if p and p not in (S.cfg.get("music_dirs") or []):
                S.cfg["music_dirs"] = [*(S.cfg.get("music_dirs") or []), p]
                core.save_raw_config(S.cfg)
                folders.refresh()
                dashboard.refresh()
                ui.notify("Đã thêm thư mục – bấm “Đối chiếu lại” để cập nhật.", type="positive")

        async def change_dl():
            p = await pick_folder(str(S.cfg.get("download_dir")))
            if p:
                S.cfg["download_dir"] = p
                core.save_raw_config(S.cfg)
                folders.refresh()

        async def confirm_logout():
            with ui.dialog() as dlg, card("q-pa-lg"):
                ui.label("Đăng xuất khỏi Telegram?").classes("sec-title")
                ui.label("Phiên đăng nhập của app sẽ bị huỷ. Lần sau cần đăng nhập lại bằng mã.").classes("muted")
                with ui.row().classes("w-full justify-end gap-2 q-mt-md"):
                    ui.button("Huỷ", on_click=lambda: dlg.submit(False)).props("flat no-caps")
                    ui.button("Đăng xuất", on_click=lambda: dlg.submit(True)).props("unelevated no-caps color=negative")
            ok = await dlg
            dlg.delete()
            if ok:
                await guard("Đăng xuất", lambda: tg().log_out())
                await refresh_account()

    # ---------------------------------------------------------------- task panel (nổi góc phải dưới)
    with ui.page_sticky(position="bottom-right", x_offset=20, y_offset=20):
        with card("taskpanel q-pa-md") as panel:
            with ui.row().classes("w-full items-center no-wrap gap-2"):
                t_spin = ui.spinner(size="18px", color="primary")
                t_icon = ui.icon("check_circle", color="positive", size="20px")
                t_title = ui.label("").classes("ellipsis").style("flex:1;font-weight:600")
                t_stop = ui.button("Dừng", icon="stop", on_click=lambda: stop_task()).props(
                    "flat dense no-caps color=negative size=sm")
                ui.button(icon="close", on_click=lambda: setattr(S, "finished_at", 1)).props(
                    "flat round dense size=sm").classes("muted").props(remove="color").tooltip("Ẩn")
            t_bar = ui.linear_progress(value=0, show_value=False).props("rounded size=6px").classes("q-mt-sm")
            t_msg = ui.label("").classes("muted ellipsis q-mt-xs small")
            with ui.expansion("Nhật ký", icon="receipt_long").props("dense dense-toggle").classes("w-full q-mt-xs").style(
                    "font-size:12px"):
                t_log = ui.log(max_lines=400).classes("mono w-full").style(
                    "height:180px;background:var(--surface-2);border-radius:8px;padding:6px 8px")
    panel.set_visibility(False)

    def stop_task():
        if S.cancel:
            S.cancel.set()
            progress("Đang dừng…")

    # ---------------------------------------------------------------- thanh nghe thử (cố định ở đáy)
    KEYS_TRACKS = ("<kbd>Space</kbd> phát / dừng<br><kbd>←</kbd><kbd>→</kbd> tua 15 giây · <kbd>1</kbd>–<kbd>9</kbd> nhảy 10–90%<br>"
                   "<kbd>N</kbd> / <kbd>P</kbd> bài tiếp / trước<br><kbd>D</kbd> tải bài này · <kbd>X</kbd> bỏ qua<br>"
                   "<kbd>C</kbd> đổi bản Telegram ↔ trong máy<br><kbd>Esc</kbd> đóng")
    KEYS_LIB = ("<kbd>Space</kbd> phát / dừng<br><kbd>←</kbd><kbd>→</kbd> tua 15 giây · <kbd>1</kbd>–<kbd>9</kbd> nhảy 10–90%<br>"
                "<kbd>N</kbd> / <kbd>P</kbd> file tiếp / trước<br><kbd>C</kbd> chuyển bản A → B → C (giữ vị trí)<br><kbd>Esc</kbd> đóng")
    with ui.element("div").classes("ms-bar"):
        with ui.element("div").classes("ms-grid"):
            with ui.row().classes("items-center no-wrap gap-3").style("min-width:0"):
                with ui.element("div").classes("ms-cover"):
                    for _ in range(4):
                        ui.element("span")
                with ui.column().classes("gap-0").style("min-width:0;flex:1"):
                    p_title = ui.label("").classes("ellipsis").style("max-width:100%;font-weight:600")
                    p_sub = ui.label("").classes("muted ellipsis small").style("max-width:100%")
                    p_reason = ui.label("").classes("ellipsis small").style("max-width:100%;color:var(--warn)")
                    ui.html('<span class="ms-err"></span>', sanitize=False)
            with ui.column().classes("gap-1 w-full"):
                ui.html(T.PLAYER_TRANSPORT, sanitize=False).classes("w-full")
            with ui.row().classes("items-center no-wrap gap-2 justify-end"):
                p_src = T.seg({"tg": "Telegram", "local": "Trong máy"}, "tg").classes("ms-seg")
                p_src.tooltip("Nghe bản trên Telegram hoặc bản trong máy, giữ nguyên vị trí (phím C)")
                p_alt = T.seg({}, None).classes("ms-seg")
                p_alt.tooltip("Chuyển giữa các bản trong nhóm, giữ nguyên vị trí đang nghe (phím C)")
                p_alt.set_visibility(False)
                p_dl = ui.button(icon="download", on_click=lambda: p_download()).props("unelevated round dense color=primary")
                p_dl.tooltip("Tải bài này và nghe bài tiếp (D)")
                p_ign = ui.button(icon="do_not_disturb_on", on_click=lambda: p_ignore()).props("flat round dense").classes("muted").props(remove="color")
                p_ign.tooltip("Đã có / bỏ qua và nghe bài tiếp (X)")
                ui.html(T.PLAYER_VOLUME, sanitize=False).classes("gt-sm")
                with ui.button(icon="keyboard").props("flat round dense").classes("muted gt-xs").props(remove="color"):
                    with ui.tooltip().props("anchor='top middle' self='bottom middle'"):
                        p_keys = ui.html(KEYS_TRACKS, sanitize=False).classes("ms-keys")
                ui.button(icon="close", on_click=lambda: close_player()).props("flat round dense").classes("muted").props(remove="color").tooltip(
                    "Đóng (Esc)")

    def mark_playing(follow: bool = False):
        if follow and player["id"]:
            ids = [r["id"] for r in pager.all]
            if player["id"] in ids and pager.pg.get("rowsPerPage"):
                pager.pg["page"] = ids.index(player["id"]) // pager.pg["rowsPerPage"] + 1
        pager.render()

    def play(row_id: str, src: str = "tg", keep: bool = False):
        r = S.by_id.get(row_id)
        if r is None:
            return
        d = r.as_dict()
        if src == "local" and not d["local_path"]:
            src = "tg"
        if src == "tg" and not (S.tg and S.tg.me):
            ui.notify("Cần đăng nhập Telegram để nghe thử.", type="warning")
            return
        url = (f"/preview/tg/{d['chat_id']}/{d['msg_id']}" if src == "tg"
               else "/preview/local?path=" + quote(d["local_path"]))
        player.update(id=row_id, src=src, ctx="tracks")
        set_player_mode("tracks")
        lib_api.on_play(None)
        ui.run_javascript(f"msPlayer.load({json.dumps(url)}, {'true' if keep else 'false'})")
        if src == "tg":
            p_title.text = d["file_name"]
            p_sub.text = f"{d['artist']} · Telegram: {d['group']} / {d['topic']} · {d['ext'].upper()} · {d['size_mb']} MB"
            ext = Path(d["file_name"]).suffix.lower()
        else:
            p_title.text = d["local"]
            p_sub.text = f"File trong máy · {d['local_path']}"
            ext = Path(d["local_path"]).suffix.lower()
        p_reason.text = ((("Trình duyệt thường không phát được " + ext.upper().lstrip(".") + ". ") if ext in core.BROWSER_UNPLAYABLE else "")
                         + (f"So với: {d['local']} – {d['reason'] or 'giống ' + str(d['score']) + '%'}" if d["local"] and src == "tg" else ""))
        player["sync"] = True
        p_src.set_visibility(bool(d["local_path"]))
        p_src.set_value(src)
        player["sync"] = False
        p_dl.set_enabled(d.get("dl") not in ("done", "downloading", "queued"))
        mark_playing(follow=True)

    def set_player_mode(mode: str):
        lib = mode == "lib"
        p_keys.content = KEYS_LIB if lib else KEYS_TRACKS
        p_dl.set_visibility(not lib)
        p_ign.set_visibility(not lib)
        if lib:
            p_src.set_visibility(False)
        p_alt.set_visibility(lib and len(player["alts"]) > 1)

    lib_meta: dict[str, tuple[str, str]] = {}

    def play_lib(path: str, queue: list[str], alts: list[str] | None = None, title: str | None = None,
                 sub: str | None = None, keep: bool = False, metas: dict | None = None):
        """Nghe file trong thư viện (trang Dọn thư viện). alts: các bản để so A/B, giữ vị trí khi chuyển.
        metas: {path: (tiêu đề, dòng phụ)} cho cả hàng đợi, để bài tiếp theo cũng hiện đúng tên."""
        if metas:
            lib_meta.update(metas)
        if title:
            lib_meta[path] = (title, sub or "")
        player.update(id=None, ctx="lib", path=path, queue=list(queue), alts=list(alts or []))
        url = "/preview/local?path=" + quote(path)
        ui.run_javascript(f"msPlayer.load({json.dumps(url)}, {'true' if keep else 'false'})")
        default = ((chr(65 + player["alts"].index(path)) + ". ") if path in player["alts"] else "") + os.path.basename(path)
        t, s_ = lib_meta.get(path, (default, os.path.dirname(path)))
        p_title.text, p_sub.text = t, s_
        ext = Path(path).suffix.lower()
        p_reason.text = ("Trình duyệt thường không phát được " + ext.upper().lstrip(".") + ".") if ext in core.BROWSER_UNPLAYABLE else ""
        player["sync"] = True
        if player["alts"]:
            p_alt.set_options({a: chr(65 + i) for i, a in enumerate(player["alts"])}, value=path)
        player["sync"] = False
        set_player_mode("lib")
        lib_api.on_play(path)
        if any(r.get("playing") for r in table.rows):
            mark_playing()

    def on_alt_change(e):
        if not player["sync"] and e.value and player["ctx"] == "lib" and e.value != player["path"]:
            play_lib(e.value, player["queue"], player["alts"], keep=True)
    p_alt.on_value_change(on_alt_change)

    def on_src_change(e):
        if not player["sync"] and player["id"]:
            play(player["id"], e.value, keep=True)      # giữ nguyên vị trí đang nghe để so sánh A/B
    p_src.on_value_change(on_src_change)

    def neighbour(delta: int) -> str | None:
        ids = [r["id"] for r in pager.all]
        if not ids:
            return None
        i = ids.index(player["id"]) if player["id"] in ids else (-1 if delta > 0 else len(ids))
        j = i + delta
        return ids[j] if 0 <= j < len(ids) else None

    def step(delta: int):
        if player["ctx"] == "lib":
            q = player["queue"]
            i = q.index(player["path"]) if player["path"] in q else -1
            j = i + delta
            if 0 <= j < len(q):
                play_lib(q[j], q, player["alts"] if q[j] in player["alts"] else None)
            else:
                ui.notify("Đã hết danh sách.", type="info")
            return
        nxt = neighbour(delta)
        if nxt:
            play(nxt)
        else:
            ui.notify("Đã hết danh sách.", type="info")

    def close_player():
        player.update(id=None, path=None)
        ui.run_javascript("msPlayer.show(false)")
        lib_api.on_play(None)
        mark_playing()

    async def p_download():
        cur, nxt = player["id"], neighbour(1)
        if not cur:
            return
        if nxt:
            play(nxt)                                    # nghe tiếp bài sau trong lúc tải
        await do_download([{"id": cur}])

    def p_ignore():
        cur, nxt = player["id"], neighbour(1)
        if not cur:
            return
        do_ignore([{"id": cur}])
        if nxt:
            play(nxt)
        else:
            close_player()

    async def on_key(e):
        k = e.args[0] if isinstance(e.args, list) else e.args
        if player["ctx"] == "lib" and k in ("download", "ignore"):
            return
        if player["ctx"] == "lib" and k == "compare":
            alts = player["alts"]
            if len(alts) > 1 and player["path"] in alts:
                nxt = alts[(alts.index(player["path"]) + 1) % len(alts)]
                play_lib(nxt, player["queue"], alts, keep=True)
            return
        if k == "next":
            step(1)
        elif k == "prev":
            step(-1)
        elif k == "download":
            await p_download()
        elif k == "ignore":
            p_ignore()
        elif k == "compare" and player["id"] and p_src.visible:
            play(player["id"], "local" if player["src"] == "tg" else "tg", keep=True)
        elif k == "close":
            close_player()
    ui.on("ms_key", on_key)

    # ---------------------------------------------------------------- tick: đồng bộ state -> UI
    def tick():
        for seq, line in S.logs:
            if seq > seen["log"]:
                t_log.push(line)
        seen["log"] = S.log_seq
        show = S.busy or (time.time() - S.finished_at < 6)
        panel.set_visibility(show)
        if show:
            t_title.text = S.task + ("" if S.busy else (" – xong" if S.ok else " – lỗi"))
            t_msg.text = S.msg
            t_bar.value = S.frac or 0
            t_spin.set_visibility(S.busy)
            t_icon.set_visibility(not S.busy)
            t_icon.props(f"name={'check_circle' if S.ok else 'error'} color={'positive' if S.ok else 'negative'}")
            t_stop.set_visibility(S.busy and S.cancel is not None)
        if seen["ver"] != S.ver:
            seen["ver"] = S.ver
            arts = sorted({r.artist for r in S.results}, key=str.lower)
            cur = f_artist.value if f_artist.value in arts else "(Tất cả nghệ sĩ)"
            f_artist.set_options(["(Tất cả nghệ sĩ)", *arts], value=cur)
            render_table()
            dashboard.refresh()
            c = stats()
            nav_badges["tracks"].text = T.fmt_int(c["new"]) if c["new"] else ""
            nav_badges["tracks"].set_visibility(bool(c["new"]))
            ls, lc = core.meta_get(S.con, "last_scan"), core.meta_get(S.con, "last_compare")
            last_lbl.text = (f"Quét Telegram: {ls or 'chưa'}\nĐối chiếu: {lc or 'chưa'}")
        if seen["dl_ver"] != S.dl_ver:
            seen["dl_ver"] = S.dl_ver
            pager.render()

    ui.timer(0.4, tick)
    go("home" if core.credentials_ok(S.cfg) else "settings")
    await ui.context.client.connected()      # hiện trang trước, rồi mới kết nối Telegram
    await refresh_account()
    if not S.results and not S.busy:
        background_tasks.create(compare_bg(), name="compare_bg")   # tự đối chiếu khi mở app (nhanh nhờ cache)


if __name__ in {"__main__", "__mp_main__"}:
    ui.run(title="Music Sync", host="127.0.0.1", port=int(os.environ.get("PORT", 8777)), reload=False,
           show=not os.environ.get("NO_BROWSER"), favicon="🎧", language="vi", dark=None)
