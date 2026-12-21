"""Trang Future / TikTok: quét video mới của kênh, báo bài nào trong máy còn thiếu."""
from __future__ import annotations

import asyncio
import os
import time
from types import SimpleNamespace

from nicegui import background_tasks, run, ui

import core
import tiktok
import ui_theme as T
import webdl
from library_ui import TABLE_PROPS

STATUS_SLOT = """
<q-td :props="props">
  <span :class="'pill ' + (props.value=='new' ? 'ok' : props.value=='maybe' ? 'warn' : '')">
    {{ props.value=='new' ? 'Thiếu' : props.value=='maybe' ? 'Nghe lại' : 'Đã có' }}</span>
</q-td>"""
TITLE_SLOT = """
<q-td :props="props" style="min-width:220px;max-width:360px;white-space:normal">
  <div class="break" style="font-weight:500">{{ props.row.title }}
    <span v-if="props.row.fresh" class="pill brand q-ml-xs" style="vertical-align:1px">vừa quét</span></div>
  <a :href="props.row.video" target="_blank" rel="noopener noreferrer" class="muted small">Xem video TikTok</a>
  <span class="faint small"> · {{ props.row.site }}</span>
</q-td>"""
LOCAL_SLOT = """
<q-td :props="props" style="min-width:200px;max-width:270px;white-space:normal">
  <div v-if="props.row.local" class="row no-wrap items-start">
    <q-btn flat round dense size="sm" icon="play_arrow" class="q-mr-xs"
           @click.stop="() => $parent.$emit('play_local', props.row.id)"><q-tooltip>Nghe bản trong máy</q-tooltip></q-btn>
    <div style="min-width:0">
      <div class="small break">{{ props.row.local }}<q-tooltip>{{ props.row.local_path }}</q-tooltip></div>
      <div class="small" :style="{color: props.row.status=='have' ? 'var(--ok)' : 'var(--warn)'}">{{ props.row.reason }}</div>
    </div>
  </div>
  <span v-else class="faint">{{ props.row.reason || '—' }}</span>
</q-td>"""
TG_SLOT = """
<q-td :props="props" style="min-width:200px;max-width:270px;white-space:normal">
  <div v-if="props.row.tg" class="row no-wrap items-start">
    <q-btn flat round dense size="sm" icon="play_arrow"
           @click.stop="() => $parent.$emit('play_tg', props.row.id)"><q-tooltip>Nghe bản trên Telegram</q-tooltip></q-btn>
    <q-btn flat round dense size="sm" color="primary" class="q-mr-xs"
           :icon="props.row.dl=='done' ? 'check' : 'download'" :loading="['queued','downloading'].includes(props.row.dl)"
           :disable="['queued','downloading','done'].includes(props.row.dl)"
           @click.stop="() => $parent.$emit('dl_tg', props.row.id)"><q-tooltip>Tải từ Telegram</q-tooltip></q-btn>
    <div style="min-width:0">
      <div class="small break">{{ props.row.tg_name }}</div>
      <div class="small" :style="{color: props.row.tg_exact ? 'var(--ok)' : 'var(--warn)'}">
        {{ props.row.dl=='error' ? 'lỗi tải – thử lại' : props.row.tg_exact ? 'cùng bài + producer' : 'tên gần giống – nghe trước khi tải' }}</div>
    </div>
  </div>
  <span v-else class="faint">—</span>
</q-td>"""
ACTIONS_SLOT = """
<q-td :props="props" auto-width>
  <div class="row no-wrap items-center">
    <q-btn v-if="props.row.can_web" flat dense no-caps no-wrap size="sm"
           :color="props.row.web=='error' ? 'negative' : 'primary'"
           :icon="props.row.web=='done' ? 'check' : props.row.web=='error' ? 'refresh' : 'download'"
           :label="props.row.web=='done' ? 'Đã tải' : props.row.web=='queued' ? 'Chờ' : props.row.web=='error' ? 'Thử lại' : 'Tải'"
           :loading="props.row.web=='downloading'" :disable="['queued','downloading','done'].includes(props.row.web)"
           @click.stop="() => $parent.$emit('dl_web', props.row.id)">
      <q-tooltip>{{ props.row.web_note || ('Tự tải từ ' + props.row.site + ' vào thư mục nhạc') }}</q-tooltip></q-btn>
    <q-btn v-else flat dense no-caps no-wrap size="sm" type="a" :href="props.row.url" target="_blank" rel="noopener noreferrer"
           :color="props.row.web=='watch' ? 'warning' : 'primary'"
           :icon="props.row.web=='done' ? 'check' : props.row.web=='watch' ? 'hourglass_top' : 'open_in_new'"
           :label="props.row.web=='done' ? 'Đã tải' : props.row.web=='watch' ? 'Chờ file' : 'Mở & hứng'"
           @click="() => $parent.$emit('watch', props.row.id)">
      <q-tooltip>{{ props.row.web_note || ('Mở ' + props.row.site + ' để bạn tải, app tự chuyển file về thư mục nhạc') }}</q-tooltip></q-btn>
    <q-btn v-if="props.row.can_web" flat round dense size="sm" aria-label="Mở trang tải"
           :icon="props.row.web=='watch' ? 'hourglass_top' : 'open_in_new'"
           type="a" :href="props.row.url" target="_blank" rel="noopener noreferrer" @click="() => $parent.$emit('watch', props.row.id)">
      <q-tooltip>Tự tải bằng trình duyệt của bạn, app chuyển file về thư mục nhạc</q-tooltip></q-btn>
    <q-btn flat round dense size="sm" icon="more_vert" aria-label="Đánh dấu"><q-menu auto-close><q-list dense style="min-width:210px">
      <q-item v-if="props.row.status!='have'" clickable @click="() => $parent.$emit('mark', {id: props.row.id, mark: 'have'})">
        <q-item-section>Đánh dấu đã có / bỏ qua</q-item-section></q-item>
      <q-item v-if="props.row.status!='new'" clickable @click="() => $parent.$emit('mark', {id: props.row.id, mark: 'new'})">
        <q-item-section>Đánh dấu chưa có</q-item-section></q-item>
      <q-item v-if="props.row.mark" clickable @click="() => $parent.$emit('mark', {id: props.row.id, mark: null})">
        <q-item-section>Bỏ đánh dấu, để app tự so</q-item-section></q-item>
    </q-list></q-menu></q-btn>
  </div>
</q-td>"""

GUIDE = {
    "hypeddit.com – app tự làm": ["Bấm <b>Tải</b> hoặc <b>Tải hết</b>. App chạy ẩn, không hiện cửa sổ nào.",
                                  "App bấm Download, rồi Follow, Like, Repost và đóng từng cửa sổ nhỏ.",
                                  "App bấm Next, Download và lưu file."],
    "pumpyoursound.com – tải trong Chrome của bạn": [
        "Bấm <b>Mở & hứng</b> để mở trang.",
        "Bấm <b>SoundCloud Follow</b> nếu chưa có dấu ✓, rồi <b>Download</b>, chờ khoảng 10 giây.",
        "Bấm tải ở Google Drive. App thấy file trong thư mục Downloads thì tự chuyển về."],
}


def build(ctx: SimpleNamespace) -> SimpleNamespace:
    """ctx: S, guard, progress, play(id), play_lib(path, queue), do_download(items), on_count(n)."""
    S = ctx.S
    if not hasattr(S, "tt"):
        S.tt = SimpleNamespace(rows=[], by_id={}, ver=0, src_ver=-1, loading=False, web={}, queue=[], web_running=False,
                               watch={})
    st = S.tt
    conf = S.cfg.get("tiktok") or {}
    channel, artist = str(conf.get("channel") or "").lstrip("@"), str(conf.get("artist") or "")
    seen = {"ver": -1, "dl_ver": -1}
    tiktok.ensure_db(S.con)

    with T.page_header(f"{artist} / TikTok", f"Quét kênh @{channel}, lấy link tải trong mô tả video và báo bài nào trong máy "
                                             "còn thiếu.") as hdr:
        T.btn("So lại với thư viện", "compare_arrows", lambda: do_compare()).tooltip(
            "Dùng khi bạn tự chép thêm bài vào thư mục nhạc")
        T.btn("Quét video mới", "travel_explore", lambda: do_scan())
        b_all = T.btn("Tải hết bài thiếu", "download", lambda: ask_all(), kind="primary")
    summary = hdr.sub

    with T.card("w-full q-pa-md"):
        with ui.expansion("App tự tải như thế nào", icon="help_outline").props("dense dense-toggle").classes(
                "w-full q-mb-sm"):
            with ui.grid().classes("w-full gap-4 grid-cols-1 md:grid-cols-2 q-pa-sm"):
                for site, steps in GUIDE.items():
                    with ui.column().classes("gap-1"):
                        ui.label(site).style("font-weight:600")
                        ui.html("<ol style='margin:0;padding-left:20px;line-height:1.7;list-style:decimal'>"
                                + "".join(f"<li>{s}</li>" for s in steps) + "</ol>", sanitize=False).classes("muted")
            ui.label("Trang hypeddit nào hỏi captcha thì app báo lỗi, bạn bấm nút mở trang ở dòng đó rồi tải như cách bên phải."
                     ).classes("muted small q-px-sm q-pb-sm")
        with ui.row().classes("w-full items-center gap-3"):
            f_status = T.seg({"new": "Thiếu", "maybe": "Cần nghe lại", "have": "Đã có", "all": "Tất cả"}, "new")
            f_q = T.search_input("Tìm tên bài…", "w-56")
            f_fresh = ui.switch("Chỉ bài vừa quét").props("dense")
            f_fresh.tooltip("Chỉ hiện bài lần đầu thấy ở lần quét TikTok gần nhất")
            shown = ui.label("").classes("muted small q-ml-auto")
        table = ui.table(rows=[], row_key="id", pagination=50, columns=[
            {"name": "status", "label": "", "field": "status", "align": "left", "sortable": True},
            {"name": "title", "label": "Bài trên TikTok", "field": "title", "align": "left", "sortable": True},
            {"name": "local", "label": "Trong máy", "field": "local", "align": "left"},
            {"name": "tg", "label": "Trên Telegram", "field": "tg_name", "align": "left"},
            {"name": "date", "label": "Ngày đăng", "field": "date", "sortable": True},
            {"name": "actions", "label": "Trang tải", "field": "id", "align": "left"},
        ]).classes("w-full q-mt-sm").props(TABLE_PROPS)
        for name, slot in (("status", STATUS_SLOT), ("title", TITLE_SLOT), ("local", LOCAL_SLOT), ("tg", TG_SLOT),
                           ("actions", ACTIONS_SLOT)):
            table.add_slot(f"body-cell-{name}", slot)
        table.add_slot("no-data", """
            <div class="full-width column items-center q-pa-xl muted">
              <q-icon name="library_music" size="44px" style="opacity:.5"/>
              <div class="q-mt-sm">Không có bài nào ở mục này.</div>
            </div>""")
    SEND = ("id", "title", "date", "status", "local", "local_path", "reason", "mark", "url", "site", "video", "fresh",
            "tg", "tg_exact", "tg_name")

    def view(d: dict) -> dict:
        r = S.by_id.get(d.get("tg") or "")
        web, note = st.web.get(d["id"], ("", ""))
        return {**{k: d.get(k) for k in SEND}, "dl": r.as_dict().get("dl", "") if r else "",
                "web": web, "web_note": note, "can_web": webdl.supported(d["url"])}
    pager = T.Pager(table, view=view)

    # ---------------------------------------------------------------- dữ liệu
    async def reload(progress=core._noop) -> None:
        """So lại (≈1 giây) và gắn bản Telegram; dùng chung cho mọi tab đang mở."""
        st.loading = True
        src_ver = S.ver
        try:
            rows = await run.io_bound(tiktok.compare, S.cfg, S.con, channel, artist, progress)
            await run.io_bound(tiktok.link_telegram, rows, list(S.results), artist)
            st.rows, st.by_id = rows, {d["id"]: d for d in rows}
            st.ver += 1
        finally:
            st.src_ver = src_ver
            st.loading = False

    async def do_compare():
        await ctx.guard("So bài TikTok với thư viện", lambda: reload(ctx.progress))

    async def do_scan():
        async def job():
            S.cancel = asyncio.Event()
            r = await run.io_bound(tiktok.scan, S.con, channel, ctx.progress, S.cancel)
            bad = 0 if S.cancel.is_set() else await run.io_bound(tiktok.resolve_links, S.con, channel, ctx.progress, S.cancel)
            await reload(ctx.progress)
            miss = sum(d["status"] == "new" for d in st.rows)
            msg = f"{r['added']} video mới, {r['links']} bài có link tải. Đang thiếu {miss} bài."
            if r["stopped"]:
                msg = "Đã dừng quét giữa chừng. " + msg
            if bad:
                msg += f" {bad} link chưa mở được, lần quét sau sẽ thử lại."
            ui.notify(msg, type="warning" if bad or r["stopped"] else "positive", multi_line=True)
        await ctx.guard(f"Quét TikTok @{channel}", job)

    # ---------------------------------------------------------------- tự tải ở trang của producer
    def missing() -> list[dict]:
        return [d for d in st.rows if d["status"] == "new" and webdl.supported(d["url"])
                and st.web.get(d["id"], ("",))[0] not in ("queued", "downloading", "done", "watch")]

    async def ask_all():
        items = missing()
        if not items:
            ui.notify("Không còn bài thiếu nào để tải.", type="info")
            return
        folder = await run.io_bound(webdl.target_dir, S.cfg, artist)
        with ui.dialog() as dlg, T.card("q-pa-lg").style("width:480px;max-width:100%"):
            ui.label(f"Tải {len(items)} bài còn thiếu?").classes("sec-title")
            ui.label(f"Lưu vào {folder}").classes("break")
            ui.label(f"Mất khoảng {max(1, round(len(items) * 20 / 60))} phút, app chạy ẩn nên bạn cứ dùng máy bình thường. "
                     "Muốn dừng thì bấm Dừng ở bảng tiến trình.").classes("muted")
            n_hand = sum(d["status"] == "new" and not webdl.supported(d["url"]) for d in st.rows)
            if n_hand:
                ui.label(f"Không gồm {n_hand} bài phải tải trong Chrome của bạn (nút Mở & hứng).").classes("muted")
            with ui.row().classes("w-full justify-end gap-2 q-mt-md"):
                T.btn("Để sau", on_click=dlg.close)
                T.btn(f"Tải {len(items)} bài", "download", lambda: dlg.submit(True), kind="primary")
        if await dlg:
            await do_web(items)
        dlg.delete()

    async def do_web(items: list[dict]):
        items = [d for d in items if st.web.get(d["id"], ("",))[0] not in ("queued", "downloading", "done")]
        if not items:
            return
        if S.busy and not st.web_running:
            ui.notify("Đang có tác vụ khác chạy, đợi xong đã nhé.", type="warning")
            return

        def mark(d: dict, state: str, note: str = ""):
            st.web[d["id"]] = (state, note)
            S.dl_ver += 1
        for d in items:
            st.watch.pop(d["id"], None)
            mark(d, "queued")
        st.queue.extend(items)
        if st.web_running:                      # đang tải -> chỉ thêm vào hàng chờ
            ui.notify(f"Đã thêm {len(items)} bài vào hàng chờ tải.", type="info")
            return

        async def job():
            st.web_running = True
            S.cancel = asyncio.Event()
            total = done = 0
            try:
                folder = await run.io_bound(webdl.target_dir, S.cfg, artist)
                while st.queue and not S.cancel.is_set():
                    batch, st.queue = st.queue, []
                    total += len(batch)
                    S.task = f"Tải từ trang producer · {total} bài"
                    done += await run.io_bound(webdl.download, S.con, batch, folder, ctx.progress, S.cancel, mark)
            finally:
                st.web_running, st.queue = False, []
                for vid, (state, _) in list(st.web.items()):      # bài chưa tới lượt -> trả lại như cũ
                    if state in ("queued", "downloading"):
                        st.web[vid] = ("", "")
                S.dl_ver += 1
                await reload(ctx.progress)
            ui.notify(f"Đã tải {done}/{total} bài vào {folder}", type="positive" if done == total else "warning", multi_line=True)
        await ctx.guard("Tải từ trang producer", job)

    # ---------------------------------------------------------------- hứng file tải bằng trình duyệt của người dùng
    async def on_watch(e):
        d = st.by_id.get(e.args)
        if not d or st.web.get(d["id"], ("",))[0] in ("queued", "downloading"):
            return
        idle = not st.watch
        st.watch[d["id"]] = time.monotonic() + webdl.WATCH_SECS
        st.web[d["id"]] = ("watch", "Đang chờ file xuất hiện trong thư mục Downloads")
        S.dl_ver += 1
        ui.notify("Bạn tải bài này trong tab vừa mở, app sẽ tự chuyển file về thư mục nhạc.", type="info")
        if idle:
            background_tasks.create(watcher(webdl.snapshot(webdl.downloads_dir())), name="tiktok_watch")

    async def watcher(before: dict):
        """Canh Downloads: file nhạc mới, đã tải xong và trùng tên với bài đang chờ thì chuyển về thư mục nghệ sĩ."""
        src, last = webdl.downloads_dir(), dict(before)
        while st.watch:
            await asyncio.sleep(1.5)
            now = await run.io_bound(webdl.snapshot, src)
            for path, stat in now.items():
                if before.get(path) == stat or last.get(path) != stat:      # file cũ, hoặc còn đang ghi
                    continue
                name = os.path.basename(path)
                score, vid = max(((webdl.name_score(name, [st.by_id[v]["title"], st.by_id[v]["page_title"]]), v)
                                  for v in st.watch if v in st.by_id), default=(0, None))
                if not score:
                    continue
                st.watch.pop(vid)
                try:
                    folder = await run.io_bound(webdl.target_dir, S.cfg, artist)
                    dest = await run.io_bound(webdl.claim_download, S.con, path, vid, folder)
                    st.web[vid] = ("done", "")
                    ctx.progress(f"✔ Đã chuyển {dest.name} về {folder}")
                    st.src_ver = -1                    # tick() so lại khi app rảnh
                except Exception as x:  # noqa: BLE001 - lỗi một file không được làm chết vòng canh
                    st.web[vid] = ("error", str(x))
                    ctx.progress(f"✖ Không chuyển được {os.path.basename(path)}: {x}")
                S.dl_ver += 1
            last = now
            for vid in [v for v, end in st.watch.items() if time.monotonic() > end]:
                st.watch.pop(vid)
                st.web[vid] = ("", "")
                S.dl_ver += 1

    async def dl_web(e):
        d = st.by_id.get(e.args)
        if d:
            await do_web([d])

    def render(reset_page: bool = False):
        q = core.norm_name(f_q.value or "")
        c = {s: sum(d["status"] == s for d in st.rows) for s in ("new", "maybe", "have")}
        n_fresh = sum(d["fresh"] for d in st.rows)
        rows = [d for d in st.rows if (f_status.value == "all" or d["status"] == f_status.value)
                and (not f_fresh.value or d["fresh"])
                and (not q or q in core.norm_name(d["title"]) or q in core.norm_name(d["local"]))]
        pager.set(rows, reset_page=reset_page)
        f_status.set_options({"new": f"Thiếu · {c['new']}", "maybe": f"Cần nghe lại · {c['maybe']}",
                              "have": f"Đã có · {c['have']}", "all": "Tất cả"}, value=f_status.value)
        f_fresh.text = f"Chỉ bài vừa quét · {n_fresh}"
        f_fresh.set_visibility(n_fresh > 0 or bool(f_fresh.value))
        shown.text = f"{T.fmt_int(len(rows))} bài"
        n_miss = len(missing())
        b_all.text = f"Tải hết {n_miss} bài thiếu"
        b_all.set_visibility(n_miss > 0)
        last = core.meta_get(S.con, f"tiktok_scan:{channel}")
        summary.text = (f"@{channel}: thiếu {c['new']} bài, {c['maybe']} bài cần nghe lại, đã có {c['have']}. "
                        f"Quét lần cuối: {(last or 'chưa')[:16]}." if st.rows else
                        f"Chưa quét kênh @{channel}. Lần đầu đọc cả kênh và dò mọi link nên mất khoảng 3 phút, các lần sau nhanh hơn nhiều.")
        ctx.on_count(c["new"])

    for el in (f_status, f_q, f_fresh):
        el.on_value_change(lambda _: render(reset_page=True))

    # ---------------------------------------------------------------- nút trong bảng
    def play_local(e):
        d = st.by_id.get(e.args)
        if d and d["local_path"]:
            ctx.play_lib(d["local_path"], [x["local_path"] for x in pager.all if x["local_path"]])

    def play_tg(e):
        d = st.by_id.get(e.args)
        if d and d["tg"] in S.by_id:
            ctx.play(d["tg"])
        else:
            ui.notify("Bài này không còn trong kết quả quét Telegram.", type="warning")

    async def dl_tg(e):
        d = st.by_id.get(e.args)
        if d:
            await ctx.do_download([{"id": d["tg"]}])

    async def on_mark(e):
        vid, mark = str(e.args.get("id")), e.args.get("mark")
        if vid in st.by_id and mark in ("have", "new", None):
            tiktok.set_mark(S.con, vid, mark)
            await reload()

    table.on("play_local", play_local)
    table.on("play_tg", play_tg)
    table.on("dl_tg", dl_tg)
    table.on("dl_web", dl_web)
    table.on("watch", on_watch)
    table.on("mark", on_mark)

    async def tick():
        if seen["ver"] != st.ver:
            seen["ver"] = st.ver
            render()
        if seen["dl_ver"] != S.dl_ver:
            seen["dl_ver"] = S.dl_ver
            pager.render()
        # thư viện / kết quả Telegram vừa đổi (đối chiếu xong, tải xong) -> so lại ngầm
        if st.src_ver != S.ver and S.results and not S.busy and not st.loading:
            await reload()

    render()
    ui.timer(0.8, tick)
    return SimpleNamespace(render=render)
