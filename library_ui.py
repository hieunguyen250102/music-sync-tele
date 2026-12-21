"""Trang "Dọn thư viện": đổi tên theo quy ước chung, lọc file trùng (có nghe so sánh), từ điển producer."""
from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace

from nicegui import run, ui

import core
import library as L
import ui_theme as T

KIND_PILL = {"bytes": "", "same": "brand", "reup": "bad", "near": "warn", "versions": "info"}
KIND_HELP = {
    "bytes": "Hai file giống nhau từng byte, chỉ khác tên/thư mục. Gợi ý giữ 1 bản.",
    "same": "Cùng một bản thu (khác bitrate/định dạng/tên). Gợi ý giữ bản chất lượng cao nhất.",
    "reup": "Âm thanh trùng nhưng tên ghi producer khác nhau – có thể là bản re-up đổi tên. Nghe rồi tự chọn.",
    "near": "Phần lớn giống nhau nhưng có khác biệt (bản fix, cắt/kéo dài, intro khác…). Nghe rồi tự chọn.",
    "versions": "Cùng tên bài + cùng producer nhưng âm thanh khác (V1/V2/Fix…). Nghe rồi tự chọn.",
}
ALL_DIRS = "(Mọi thư mục)"
TABLE_PROPS = ("flat dense separator=horizontal rows-per-page-label='Dòng mỗi trang' "
               ":rows-per-page-options='[25,50,100,200]' "
               ":pagination-label=\"(a, b, n) => a + '–' + b + ' / ' + n.toLocaleString('vi')\"")

FILE_SLOT = """
<q-td :props="props" style="min-width:290px;max-width:480px">
  <div class="small break" style="margin-bottom:4px" :class="props.row.playing ? 'text-primary' : 'muted'">
    <q-icon :name="props.row.playing ? 'graphic_eq' : 'folder'" size="13px" :class="props.row.playing ? '' : 'faint'"/>
    {{ props.row.folder || '(gốc)' }} / <span :style="props.row.playing ? '' : 'color:var(--text)'">{{ props.row.name }}</span>
  </div>
  <q-input v-model="props.row.new_name" dense outlined debounce="600" input-style="font-size:13px;font-weight:500"
           :color="props.row.changed ? 'primary' : 'positive'"
           @update:model-value="() => $parent.$emit('edit', {id: props.row.id, field: 'new_name', value: props.row.new_name})">
    <template v-slot:prepend><q-icon name="east" size="15px" class="faint"/></template>
    <template v-slot:append>
      <q-icon v-if="props.row.name_manual || props.row.source=='manual'" name="restart_alt" size="18px" class="cursor-pointer"
              @click="() => $parent.$emit('reset', props.row)"><q-tooltip>Bỏ phần sửa tay, dùng lại gợi ý tự động</q-tooltip></q-icon>
    </template>
  </q-input>
  <div v-if="!props.row.changed" class="small q-mt-xs" style="color:var(--ok)">✓ đã đúng chuẩn</div>
  <div v-else-if="props.row.notes" class="small q-mt-xs" style="color:var(--warn)">{{ props.row.notes }}</div>
</q-td>"""


def _input_slot(field: str, width: int, placeholder: str = "") -> str:
    return f"""
<q-td :props="props" style="min-width:{width}px">
  <q-input v-model="props.row.{field}" dense borderless debounce="600" placeholder="{placeholder}" class="cell-in"
           input-style="font-size:13px"
           @update:model-value="() => $parent.$emit('edit', {{id: props.row.id, field: '{field}', value: props.row.{field}}})"/>
</q-td>"""


CONF_SLOT = """
<q-td :props="props">
  <span :class="'pill ' + (props.row.conf=='high' ? 'ok' : props.row.conf=='medium' ? 'warn' : 'bad')">
    {{ props.row.conf=='high' ? 'Chắc' : props.row.conf=='medium' ? 'Xem lại' : 'Chưa chắc' }}</span>
  <div class="faint q-mt-xs" style="font-size:11px">{{ {rule:'tự động', ai:'AI', manual:'sửa tay'}[props.row.source] }}</div>
</q-td>"""

PLAY_SLOT = """
<q-td :props="props" auto-width>
  <q-btn flat round dense size="sm" :icon="props.row.playing ? 'graphic_eq' : 'play_arrow'" :color="props.row.playing ? 'primary' : ''"
         @click.stop="() => $parent.$emit('play', props.row)"><q-tooltip>Nghe</q-tooltip></q-btn>
</q-td>"""


def build(ctx: SimpleNamespace) -> SimpleNamespace:
    """ctx: S, guard(label, fn), progress, play_lib(path, queue, alts, title, sub), save_cfg(), go(key)."""
    S = ctx.S
    if not hasattr(S, "lib"):
        S.lib = SimpleNamespace(rows=[], by_id={}, prod=None, files=[], groups=None, ver=0)
    st = S.lib
    view = {"page": 1, "kind": "all", "playing": None}

    # ================================================================ header
    with T.page_header("Dọn thư viện", "Chuẩn hoá tên file theo một quy ước chung và lọc file trùng – "
                                       "mọi thay đổi đều hoàn tác được."):
        T.btn("Lịch sử / hoàn tác", "history", lambda: open_history())
        analyze_btn = T.btn("Phân tích thư viện", "manage_search", lambda: do_analyze(), kind="primary")
        analyze_btn.tooltip("Đọc lại mọi file trong thư mục nhạc và đề xuất tên chuẩn")

    with ui.tabs().props("no-caps align=left active-color=primary indicator-color=primary inline-label dense").classes(
            "w-full q-mb-md").style("border-bottom:1px solid var(--border)") as tabs:
        t_ren = ui.tab("rename", "Đổi tên chuẩn", icon="drive_file_rename_outline")
        t_dup = ui.tab("dups", "File trùng", icon="content_copy")
        t_dict = ui.tab("dict", "Từ điển producer", icon="badge")
    with ui.tab_panels(tabs, value=t_ren, animated=False).classes("w-full bg-transparent"):

        # ============================================================ ĐỔI TÊN
        with ui.tab_panel(t_ren).classes("q-pa-none"):
            with ui.element("div").classes("hint brand q-mb-md"):
                ui.icon("tips_and_updates", size="20px").style("color:var(--brand-text)")
                with ui.column().classes("gap-1").style("flex:1"):
                    ui.html("Quy ước: <b>Tên Bài (Producer Remix) [Phiên bản].mp3</b> – vd "
                            "<span class='mono'>Rất Lâu Rồi Mới Khóc (Noah x TuanThen Remix) [2022].wav</span>",
                            sanitize=False)
                    ui.label("Ca sĩ gốc chỉ ghi vào tag, file vẫn ở thư mục cũ. Sửa ô Tên bài / Producer / Bản thì tên "
                             "mới tự cập nhật; muốn đặt tên tuỳ ý thì gõ thẳng vào ô tên mới.").classes("muted small")
            with T.card("w-full q-pa-md"):
                with ui.row().classes("w-full items-center gap-3"):
                    f_mode = T.seg({"changed": "Cần đổi"}, "changed")
                    ui.space()
                    f_q = T.search_input("Tìm tên…", "w-52")
                    f_folder = ui.select([ALL_DIRS], value=ALL_DIRS, with_input=True).props(
                        "outlined dense options-dense").classes("w-44")
                with ui.row().classes("w-full items-center gap-2 q-mt-sm"):
                    shown = ui.label("").classes("muted small")
                    ui.label("·").classes("faint")
                    T.btn("Chọn mọi dòng “Chắc”", "done_all", lambda: select_sure(), kind="flat", size="sm")
                    T.btn("Chọn mọi dòng đang lọc", "select_all", lambda: select_all(), kind="flat", size="sm")
                    ui.space()
                    w_tags = ui.switch("Ghi cả tag", value=bool(S.cfg.get("write_tags", True))).props("dense")
                    w_tags.tooltip("Ghi tag Title = tên mới, Artist = producer, Original artist = ca sĩ gốc, "
                                   "lưu tên file cũ vào tag ORIGINAL_FILENAME")
                    ai_btn = T.btn("Nhờ AI", "auto_awesome", lambda: do_ai(), size="sm")
                    ai_btn.props("color=accent").classes(remove="btn-soft")
                    ai_btn.tooltip("Gửi các tên chưa chắc / thiếu dấu cho Gemini tách lại (cần key ở Cài đặt)")
                with ui.row().classes("selbar w-full items-center q-mt-sm no-wrap") as selbar:
                    ui.icon("check_circle", size="20px")
                    sel_lbl = ui.label("").style("font-weight:600")
                    ui.space()
                    ui.button("Đổi tên các file đã chọn", icon="drive_file_rename_outline",
                              on_click=lambda: do_rename(list(table.selected))).props(
                        "unelevated no-caps color=white text-color=primary")
                    ui.button(icon="close", on_click=lambda: clear_sel()).props("flat round dense color=white").tooltip("Bỏ chọn")
                selbar.set_visibility(False)

                columns = [
                    {"name": "play", "label": "", "field": "id"},
                    {"name": "file", "label": "Tên hiện tại → tên mới", "field": "name", "align": "left", "sortable": True},
                    {"name": "song", "label": "Tên bài", "field": "song", "align": "left", "sortable": True},
                    {"name": "producers", "label": "Producer", "field": "producers", "align": "left", "sortable": True},
                    {"name": "version", "label": "Bản", "field": "version", "align": "left"},
                    {"name": "singer", "label": "Ca sĩ (tag)", "field": "singer", "align": "left"},
                    {"name": "conf", "label": "", "field": "conf", "sortable": True},
                ]
                table = ui.table(rows=[], columns=columns, row_key="id", selection="multiple", pagination=50).classes(
                    "w-full q-mt-sm").props(TABLE_PROPS)
                pager = T.Pager(table, view=lambda r: {**r, "playing": r["path"] == view["playing"]},
                                sort_keys={"conf": lambda r: {"low": 0, "medium": 1, "high": 2}[r["conf"]]})
                table.add_slot("body-cell-play", PLAY_SLOT)
                table.add_slot("body-cell-file", FILE_SLOT)
                table.add_slot("body-cell-song", _input_slot("song", 150, "—"))
                table.add_slot("body-cell-producers", _input_slot("producers", 120, "—"))
                table.add_slot("body-cell-version", _input_slot("version", 64, "—"))
                table.add_slot("body-cell-singer", _input_slot("singer", 96, "—"))
                table.add_slot("body-cell-conf", CONF_SLOT)
                table.add_slot("no-data", """
                    <div class="full-width column items-center q-pa-xl muted">
                      <q-icon name="manage_search" size="44px" style="opacity:.5"/>
                      <div class="q-mt-sm">Bấm “Phân tích thư viện” để bắt đầu, hoặc đổi bộ lọc.</div>
                    </div>""")

        # ============================================================ FILE TRÙNG
        with ui.tab_panel(t_dup).classes("q-pa-none"):
            with ui.element("div").classes("hint brand q-mb-md"):
                ui.icon("fingerprint", size="20px").style("color:var(--brand-text)")
                with ui.column().classes("gap-1").style("flex:1"):
                    ui.html("So bằng <b>vân tay âm thanh</b>, không dựa vào tên file. Cùng bài nhưng khác producer "
                            "<b>không</b> bị coi là trùng.", sanitize=False)
                    ui.label("Bỏ tick “Giữ” ở bản không cần rồi bấm Áp dụng: bản đó được chuyển sang thư mục riêng "
                             "(không xoá) và hoàn tác được. Nghe từng bản bằng nút A/B/C, phím C để chuyển bản.").classes(
                        "muted small")
            with T.card("w-full q-pa-md"):
                with ui.row().classes("w-full items-center gap-3"):
                    d_kind = T.seg({"all": "Tất cả"}, "all")
                    ui.space()
                    d_info = ui.label("").classes("muted small")
                    bulk_btn = T.btn("Áp dụng cho mọi nhóm đang lọc", "done_all", lambda: apply_many())
                    bulk_btn.tooltip("Chuyển mọi bản đang bỏ tick “Giữ” trong các nhóm của bộ lọc hiện tại (một lần, "
                                     "hoàn tác được)")
                    bulk_btn.set_visibility(False)
                    T.btn("Quét trùng", "content_copy", lambda: do_dups(), kind="primary")

            @ui.refreshable
            def dup_list():
                groups = st.groups
                if groups is None:
                    with T.card("w-full q-mt-md"):
                        with ui.column().classes("empty items-center w-full"):
                            ui.icon("fingerprint", size="48px").classes("muted")
                            ui.label("Chưa quét file trùng").style("font-weight:600")
                            ui.label("Bấm “Quét trùng”. Lần đầu cần tính vân tay cho mọi file (vài phút), "
                                     "các lần sau chỉ tính file mới.").classes("muted small")
                    return
                gs = [g for g in groups if view["kind"] in ("all", g["kind"])]
                if not gs:
                    with T.card("w-full q-mt-md"):
                        with ui.column().classes("empty items-center w-full"):
                            ui.icon("task_alt", size="48px", color="positive")
                            ui.label("Không còn nhóm nào ở mục này.").classes("muted")
                    return
                per = 15
                pages = (len(gs) + per - 1) // per
                view["page"] = min(view["page"], pages)
                for g in gs[(view["page"] - 1) * per: view["page"] * per]:
                    group_card(g)
                if pages > 1:
                    with ui.row().classes("w-full justify-center q-mt-md"):
                        ui.pagination(1, pages, direction_links=True, value=view["page"],
                                      on_change=lambda e: (view.update(page=e.value), dup_list.refresh())).props(
                            "boundary-numbers max-pages=9 active-color=primary flat")

            dup_list()

        # ============================================================ TỪ ĐIỂN
        with ui.tab_panel(t_dict).classes("q-pa-none"):
            with ui.element("div").classes("hint brand q-mb-md"):
                ui.icon("badge", size="20px").style("color:var(--brand-text)")
                with ui.column().classes("gap-1").style("flex:1"):
                    ui.label("Mỗi producer một tên chuẩn, kèm các cách viết khác (viết tắt, không dấu, sai chính tả…).")
                    ui.label("App tự gom từ tên file và tên thư mục. Sửa tên chuẩn hoặc thêm cách viết rồi bấm Lưu. "
                             "Muốn gộp hai producer: đặt cùng một tên chuẩn.").classes("muted small")
            with T.card("w-full q-pa-md"):
                with ui.row().classes("w-full items-center gap-3"):
                    p_q = T.search_input("Lọc producer…", "w-60", 0)
                    p_info = ui.label("").classes("muted small")
                    ui.space()
                    T.btn("Thêm producer", "add", lambda: add_prod())
                    save_btn = T.btn("Lưu từ điển", "save", lambda: save_dict(), kind="primary")
                ptable = ui.table(rows=[], row_key="key", pagination=50, columns=[
                    {"name": "canon", "label": "Tên chuẩn", "field": "canon", "align": "left", "sortable": True},
                    {"name": "aliases", "label": "Cách viết khác (cách nhau dấu phẩy)", "field": "aliases", "align": "left"},
                    {"name": "files", "label": "Số file", "field": "files", "sortable": True},
                    {"name": "src", "label": "", "field": "src", "sortable": True},
                ]).classes("w-full q-mt-sm").props(TABLE_PROPS + " no-data-label='Chưa phân tích thư viện'")
                ptable.add_slot("body-cell-canon", """
                    <q-td :props="props" style="min-width:200px"><q-input v-model="props.row.canon" dense outlined debounce="300"
                      input-style="font-weight:600" @update:model-value="() => $parent.$emit('pedit', props.row)"/></q-td>""")
                ptable.add_slot("body-cell-aliases", """
                    <q-td :props="props" style="min-width:420px"><q-input v-model="props.row.aliases" dense borderless
                      debounce="300" class="cell-in" input-style="font-size:13px"
                      @update:model-value="() => $parent.$emit('pedit', props.row)"/></q-td>""")
                ptable.add_slot("body-cell-files", """<q-td :props="props" class="num-tab">{{ props.value }}</q-td>""")
                ptable.add_slot("body-cell-src", """
                    <q-td :props="props"><span :class="'pill ' + (props.row.src=='user' ? 'ok' : '')">
                      {{ props.row.src=='user' ? 'đã xác nhận' : 'tự động' }}</span></q-td>""")
                ptable.bind_filter_from(p_q, "value")

    # ================================================================ đổi tên: logic
    def counts() -> dict:
        c = {"changed": 0, "unsure": 0, "marks": 0, "manual": 0, "ok": 0, "all": len(st.rows)}
        for r in st.rows:
            c["changed"] += r["changed"]
            c["unsure"] += r["conf"] != "high"
            c["marks"] += r["no_marks"]
            c["manual"] += r["source"] in ("manual", "ai")
            c["ok"] += not r["changed"]
        return c

    def match(r: dict, mode: str) -> bool:
        return {"changed": r["changed"], "unsure": r["conf"] != "high", "marks": r["no_marks"],
                "manual": r["source"] in ("manual", "ai"), "ok": not r["changed"], "all": True}[mode]

    def update_counts():
        c = counts()
        f = T.fmt_int
        f_mode.set_options({"changed": f"Cần đổi · {f(c['changed'])}", "unsure": f"Chưa chắc · {f(c['unsure'])}",
                            "marks": f"Thiếu dấu · {f(c['marks'])}", "manual": f"Sửa tay / AI · {f(c['manual'])}",
                            "ok": f"Đã chuẩn · {f(c['ok'])}", "all": f"Tất cả · {f(c['all'])}"}, value=f_mode.value or "changed")
        shown.text = f"{T.fmt_int(len(pager.all))} file đang lọc"
        ai_btn.set_enabled(bool(st.rows))

    def render_rows(keep_sel: bool = False):
        mode = f_mode.value or "changed"
        q = core.norm_name(f_q.value or "")
        fo = f_folder.value
        rows = [r for r in st.rows if match(r, mode) and (not fo or fo == ALL_DIRS or r["folder"] == fo)
                and (not q or q in core.norm_name(r["name"] + " " + r["new_name"]))]
        if not keep_sel:
            table.selected = []
        pager.set(rows, reset_page=not keep_sel)
        update_counts()
        on_select()

    def set_rows(rows: list[dict]):
        st.rows = rows
        st.by_id = {r["id"]: r for r in rows}
        folders = sorted({r["folder"] for r in rows if r["folder"]}, key=str.lower)
        f_folder.set_options([ALL_DIRS, *folders], value=f_folder.value if f_folder.value in folders else ALL_DIRS)
        render_rows()
        refresh_dict()

    for el in (f_mode, f_q, f_folder):
        el.on_value_change(lambda _: render_rows())

    def on_select(_=None):
        n = len(table.selected)
        selbar.set_visibility(n > 0)
        sel_lbl.text = f"Đã chọn {T.fmt_int(n)} file"

    table.on_select(on_select)

    def set_selected(rows: list[dict]):
        table.selected = [{"id": r["id"]} for r in rows]
        table.update()
        on_select()

    def clear_sel():
        set_selected([])

    def select_sure():
        set_selected([r for r in pager.all if r["conf"] == "high" and r["changed"]])
        if not table.selected:
            ui.notify("Không có dòng “Chắc” nào cần đổi trong bộ lọc này.", type="info")

    def select_all():
        set_selected(pager.all)

    async def do_analyze():
        async def job():
            rows, prod, files = await run.io_bound(L.analyze, S.cfg, S.con, ctx.progress)
            st.prod, st.files = prod, files
            set_rows(rows)
            c = counts()
            ctx.progress(f"{c['changed']} file cần đổi tên · {c['unsure']} chưa chắc · {c['marks']} thiếu dấu", 1.0)
        await ctx.guard("Phân tích thư viện", job)

    def file_of(path: str):
        return next((f for f in st.files if f.path == path), None)

    def recompute(r: dict):
        p = L._parsed_from(r, st.prod, "manual")
        if not r["name_manual"]:
            r["new_name"] = L.build_name(p, r["ext"])
        r["producers"] = " x ".join(p.producers)
        r["conf"], r["source"], r["notes"] = "high", "manual", ""
        r["changed"] = r["new_name"] != r["name"]
        r["no_marks"] = bool(r["song"]) and not L.has_marks(r["song"]) and L.looks_vietnamese(r["song"])

    def on_edit(e):
        r = st.by_id.get(e.args["id"])
        if r is None or st.prod is None:
            return
        field, value = e.args["field"], (e.args.get("value") or "").strip()
        if r.get(field) == value:
            return
        r[field] = value
        if field == "new_name":
            r["name_manual"] = bool(value) and value != L.build_name(L._parsed_from(r, st.prod, "manual"), r["ext"])
        recompute(r)
        L.save_edit(S.con, r)
        pager.render()           # giữ dòng tại chỗ (không lọc lại) để sửa tiếp không bị nhảy
        update_counts()

    def on_reset(e):
        r = st.by_id.get(e.args["id"])
        f = file_of(r["path"]) if r else None
        if r is None or f is None:
            return
        L.drop_edit(S.con, r["path"])
        p = L.parse_name(f.name, f.folder, st.prod)
        fixed = L.restore_marks(p.song, L.accent_corpus(S.con, st.files))
        if fixed:
            p.song = fixed
        r.update(L.make_row(f, p))
        pager.render()
        update_counts()

    table.on("edit", on_edit)
    table.on("reset", on_reset)
    table.on("play", lambda e: play_row(e.args["id"]))

    def play_row(rid: str):
        r = st.by_id.get(rid)
        if not r:
            return
        queue = [x["path"] for x in pager.all]
        metas = {x["path"]: (x["name"], f"{x['folder'] or '(gốc)'} → {x['new_name']}") for x in pager.all}
        ctx.play_lib(r["path"], queue, None, metas=metas)

    def on_play(path: str | None):
        """Gọi từ thanh nghe nhạc mỗi khi đổi bài: tô sáng dòng / bản đang phát."""
        old, view["playing"] = view["playing"], path
        if old == path:
            return
        paths = {old, path} - {None}
        idx = next((i for i, r in enumerate(pager.all) if r["path"] == path), None) if path else None
        if idx is not None and pager.pg.get("rowsPerPage"):
            pager.pg["page"] = idx // pager.pg["rowsPerPage"] + 1      # nghe tiếp sang trang sau -> lật trang theo
        if idx is not None or any(r["path"] in paths for r in table.rows):
            pager.render()
        if st.groups and any(m["path"] in paths for g in shown_groups() for m in g["members"]):
            dup_list.refresh()

    async def do_ai():
        if not L.gemini_keys(S.cfg):
            ui.notify("Chưa có Gemini API key – nhập ở trang Cài đặt (lấy miễn phí tại aistudio.google.com/apikey).",
                      type="warning", multi_line=True)
            ctx.go("settings")
            return
        todo = [r for r in st.rows if r["source"] == "rule" and (r["conf"] != "high" or r["no_marks"])]
        if not todo:
            ui.notify("Không còn dòng nào cần AI xử lý.", type="info")
            return

        async def job():
            S.cancel = asyncio.Event()
            n = await run.io_bound(L.ai_fill, S.cfg, S.con, st.rows, st.prod, ctx.progress, S.cancel)
            rows, prod, files = await run.io_bound(L.analyze, S.cfg, S.con, ctx.progress)
            st.prod, st.files = prod, files
            set_rows(rows)
            f_mode.set_value("manual")
            ctx.progress(f"AI đã xử lý {n} tên – xem ở mục “Sửa tay / AI”, kiểm tra lại trước khi đổi tên.", 1.0)
        await ctx.guard(f"Nhờ AI xử lý {len(todo)} tên", job)

    def mixxx_blocked(paths: list[str]) -> bool:
        refs = L.mixxx_refs(paths)
        if refs and L.mixxx_running():
            ui.notify(f"{len(refs)} file đang có trong thư viện Mixxx. Hãy tắt Mixxx trước để app cập nhật đường dẫn "
                      "(giữ nguyên cue/playlist) rồi thử lại.", type="warning", multi_line=True, close_button=True)
            return True
        return False

    async def do_rename(sel: list[dict]):
        items = [st.by_id[r["id"]] for r in sel if r.get("id") in st.by_id]
        items = [r for r in items if r["changed"] or w_tags.value]
        if not items:
            ui.notify("Các file đã chọn đều đã đúng tên.", type="info")
            return
        targets: dict[str, list] = {}
        for r in items:
            k = os.path.join(os.path.dirname(r["path"]), r["new_name"]).lower()
            targets.setdefault(k, []).append(r)
        clash = sum(len(v) - 1 for v in targets.values() if len(v) > 1)
        unsure = sum(1 for r in items if r["conf"] != "high")
        if mixxx_blocked([r["path"] for r in items]):
            return
        n_mixxx = len(L.mixxx_refs(r["path"] for r in items))
        with ui.dialog() as dlg, T.card("q-pa-lg").style("width:640px;max-width:100%"):
            ui.label(f"Đổi tên {T.fmt_int(len(items))} file?").classes("sec-title").style("font-size:18px")
            ui.label("File vẫn ở thư mục cũ. Có thể hoàn tác trong “Lịch sử / hoàn tác”.").classes("muted")
            with ui.scroll_area().classes("w-full q-mt-md card-flat").style("height:min(260px,40vh)"):
                for r in items[:200]:
                    with ui.column().classes("gap-0 q-py-xs w-full").style("border-bottom:1px solid var(--border)"):
                        ui.label(r["name"]).classes("muted small break").style("text-decoration:line-through")
                        ui.label(r["new_name"]).classes("small break").style("font-weight:600")
                if len(items) > 200:
                    ui.label(f"… và {len(items) - 200} file khác").classes("muted small q-mt-xs")
            with ui.column().classes("w-full gap-2 q-mt-md"):
                if w_tags.value:
                    with ui.element("div").classes("hint"):
                        ui.icon("sell", size="18px")
                        ui.label("Ghi cả tag: Title, Artist (producer), Original artist (ca sĩ), tên file cũ.")
                if unsure:
                    with ui.element("div").classes("hint warn"):
                        ui.icon("help", size="18px").style("color:var(--warn)")
                        ui.label(f"{unsure} file chưa chắc tách đúng – nên xem lại trước.")
                if clash:
                    with ui.element("div").classes("hint warn"):
                        ui.icon("warning", size="18px").style("color:var(--warn)")
                        ui.label(f"{clash} file sẽ trùng tên với nhau → thêm hậu tố (2), (3)… Nên xem tab “File trùng” trước.")
                if n_mixxx:
                    with ui.element("div").classes("hint brand"):
                        ui.icon("album", size="18px").style("color:var(--brand-text)")
                        ui.label(f"{n_mixxx} file có trong Mixxx: app cập nhật đường dẫn trong Mixxx (sao lưu DB trước) "
                                 "để giữ cue/playlist.")
            with ui.row().classes("w-full justify-end gap-2 q-mt-lg"):
                T.btn("Huỷ", on_click=lambda: dlg.submit(False), kind="flat")
                T.btn(f"Đổi tên {T.fmt_int(len(items))} file", "check", lambda: dlg.submit(True), kind="primary")
        ok = await dlg
        dlg.delete()
        if not ok:
            return
        S.cfg["write_tags"] = bool(w_tags.value)
        ctx.save_cfg()

        async def job():
            res = await run.io_bound(L.apply_renames, S.con, items, bool(w_tags.value), ctx.progress)
            for e in res["errors"][:20]:
                ctx.progress("⚠ " + e)
            rows, prod, files = await run.io_bound(L.analyze, S.cfg, S.con, ctx.progress)
            st.prod, st.files = prod, files
            set_rows(rows)
            st.groups = None
            dup_counts()
            dup_list.refresh()
            msg = f"Đã đổi tên {res['done']} file" + (f" · {len(res['errors'])} lỗi (xem Nhật ký)" if res["errors"] else "")
            if res["mixxx"]:
                msg += f" · cập nhật {res['mixxx']} bài trong Mixxx"
            ctx.progress(msg, 1.0)
            ui.notify(msg, type="positive" if not res["errors"] else "warning")
        await ctx.guard("Đổi tên file", job)

    # ================================================================ file trùng: logic
    def shown_groups() -> list[dict]:
        return [g for g in st.groups or [] if view["kind"] in ("all", g["kind"])]

    def dup_counts():
        c = {"all": len(st.groups or [])}
        for g in st.groups or []:
            c[g["kind"]] = c.get(g["kind"], 0) + 1
        opts = {"all": f"Tất cả · {c['all']}"}
        for k in ("bytes", "same", "reup", "near", "versions"):
            if c.get(k):
                opts[k] = f"{L.KIND_LABEL[k]} · {c[k]}"
        d_kind.set_options(opts, value=view["kind"] if view["kind"] in opts else "all")
        view["kind"] = d_kind.value
        extra = sum(len(g["members"]) - 1 for g in st.groups or [] if g["kind"] in ("bytes", "same"))
        d_info.text = f"~{extra} file thừa chắc chắn" if st.groups else ""
        update_bulk()

    def update_bulk():
        n = sum(1 for g in shown_groups() if any(not m["keep"] for m in g["members"])
                and any(m["keep"] for m in g["members"]))
        bulk_btn.set_visibility(n > 0)
        bulk_btn.text = f"Áp dụng cho {n} nhóm đang lọc"

    d_kind.on_value_change(lambda e: (view.update(kind=e.value, page=1), dup_list.refresh(), update_bulk()))

    def set_keep(m: dict, value: bool):
        m["keep"] = value
        update_bulk()

    def group_card(g: dict):
        for m in g["members"]:
            m.setdefault("suggest", m["keep"] and g["kind"] in ("bytes", "same"))
        with T.card("w-full q-mt-md").style("padding:14px 16px"):
            with ui.row().classes("w-full items-center no-wrap gap-2"):
                ui.label(g["label"]).classes(f"pill {KIND_PILL[g['kind']]}")
                ui.label(f"{len(g['members'])} file").classes("muted small")
                ui.icon("help_outline", size="16px").classes("faint cursor-pointer").tooltip(KIND_HELP[g["kind"]])
                ui.space()
                T.btn("Không phải trùng", "block", lambda g=g: not_dup(g), kind="flat", size="sm").classes("muted").props(remove="color").tooltip(
                    "Giữ tất cả và không hiện nhóm này nữa")
                T.btn("Áp dụng", "check", lambda g=g: apply_group(g), kind="primary", size="sm").tooltip(
                    "Chuyển các bản bỏ tick “Giữ” sang thư mục file trùng")
            for i, m in enumerate(g["members"]):
                letter = chr(65 + i)
                playing = m["path"] == view["playing"]
                with ui.row().classes("w-full items-center no-wrap gap-3 q-mt-sm").style(
                        "border-top:1px solid var(--border);padding-top:8px" +
                        (";background:var(--brand-soft);border-radius:10px" if playing else "")):
                    ui.checkbox("Giữ", value=m["keep"], on_change=lambda e, m=m: set_keep(m, e.value)).props("dense")
                    ui.button(letter, on_click=lambda g=g, m=m: play_member(g, m)).props(
                        f"round dense unelevated size=sm {'color=primary' if playing else 'color=grey-6'}").tooltip(
                        "Nghe bản này (phím C để chuyển A/B/C, giữ nguyên vị trí)")
                    with ui.column().classes("gap-0").style("flex:1;min-width:0"):
                        with ui.row().classes("items-center gap-2 no-wrap"):
                            ui.label(m["name"]).classes("break").style("font-weight:500;font-size:13.5px" +
                                                                       (";color:var(--brand-text)" if playing else ""))
                            if m.get("suggest"):
                                ui.label("gợi ý giữ").classes("pill ok").tooltip("Chất lượng tốt nhất trong nhóm")
                        sub = [m["folder"] or "(gốc)"]
                        if m["producers"]:
                            sub.append("producer: " + m["producers"])
                        if m["sim"] and i:
                            sub.append(m["sim"] + " so với A")
                        ui.label(" · ".join(sub)).classes("muted small")
                    ui.label((m["ext"] or "?").upper()).classes("fmt" + (" lossless" if m["lossless"] else ""))
                    ui.label(f"{m['kbps']} kbps" if m["kbps"] else "").classes("muted small num-tab").style(
                        "width:72px;text-align:right")
                    ui.label(m["duration"]).classes("muted small num-tab").style("width:42px;text-align:right")
                    ui.label(f"{m['size_mb']} MB").classes("muted small num-tab").style("width:64px;text-align:right")
                    with ui.element("div").style("width:100px;text-align:right"):
                        if m.get("mixxx"):
                            ui.label(f"Mixxx · {m['cues']} cue").classes("pill info").tooltip(
                                f"Có trong thư viện Mixxx ({m['cues']} cue, {m['playlists']} lần trong playlist)")

    def play_member(g: dict, m: dict):
        paths = [x["path"] for x in g["members"]]
        metas = {x["path"]: (f"{chr(65 + i)}. {x['name']}",
                             f"{L.KIND_LABEL[g['kind']]} · {x['ext'].upper()} {x['kbps']} kbps · {x['folder'] or '(gốc)'}")
                 for i, x in enumerate(g["members"])}
        ctx.play_lib(m["path"], paths, paths, metas=metas)

    async def do_dups():
        if not st.rows:
            await do_analyze()
            if not st.rows:
                return

        async def job():
            S.cancel = asyncio.Event()
            groups = await run.io_bound(L.scan_duplicates, S.cfg, S.con, st.rows, st.files, ctx.progress, S.cancel)
            st.groups = groups
            view["page"] = 1
            dup_counts()
            dup_list.refresh()
            ctx.progress(f"Tìm thấy {len(groups)} nhóm nghi trùng", 1.0)
        tabs.set_value(t_dup)
        await ctx.guard("Quét file trùng", job)

    def drop_groups(moved: set[str], done: list[dict]):
        """Bỏ file đã chuyển khỏi các nhóm; nhóm chỉ còn 1 file hoặc đã xử lý thì ẩn."""
        done_ids = {id(g) for g in done}
        out = []
        for g in st.groups or []:
            g["members"] = [m for m in g["members"] if m["path"] not in moved]
            if id(g) not in done_ids and len(g["members"]) >= 2:
                out.append(g)
        st.groups = out
        dup_counts()
        dup_list.refresh()

    def not_dup(g: dict):
        L.ignore_group(S.con, [m["path"] for m in g["members"]])
        drop_groups(set(), [g])
        ui.notify("Đã ghi nhớ – nhóm này sẽ không hiện lại.", type="info")

    async def move_groups(groups: list[dict], label: str):
        move = [m["path"] for g in groups for m in g["members"] if not m["keep"]]
        if not move:
            return
        if mixxx_blocked(move):
            return

        async def job():
            res = await run.io_bound(L.move_duplicates, S.con, S.cfg, move, ctx.progress)
            for e in res["errors"]:
                ctx.progress("⚠ " + e)
            for g in groups:
                keep = [m["path"] for m in g["members"] if m["keep"]]
                if len(keep) >= 2:
                    L.ignore_group(S.con, keep)
            moved = set(res["moved"])
            st.rows = [r for r in st.rows if r["path"] not in moved]
            st.by_id = {r["id"]: r for r in st.rows}
            st.files = [f for f in st.files if f.path not in moved]
            drop_groups(moved, groups)
            render_rows(keep_sel=True)
            ctx.progress(f"Đã chuyển {res['done']} file sang {res['dest']}", 1.0)
            ui.notify(f"Đã chuyển {res['done']} file sang {res['dest']} (hoàn tác ở “Lịch sử”)", type="positive",
                      multi_line=True)
        await ctx.guard(label, job)

    async def apply_group(g: dict):
        move = [m for m in g["members"] if not m["keep"]]
        if not move:
            ui.notify("Đang giữ tất cả. Nếu đúng là các bản khác nhau, bấm “Không phải trùng”.", type="info")
            return
        if len(move) == len(g["members"]):
            ui.notify("Phải giữ lại ít nhất một bản.", type="warning")
            return
        await move_groups([g], "Chuyển file trùng")

    async def apply_many():
        groups = [g for g in shown_groups() if any(not m["keep"] for m in g["members"])
                  and any(m["keep"] for m in g["members"])]
        if not groups:
            return
        n = sum(1 for g in groups for m in g["members"] if not m["keep"])
        mb = sum(m["size_mb"] or 0 for g in groups for m in g["members"] if not m["keep"])
        kinds = sorted({L.KIND_LABEL[g["kind"]] for g in groups})
        with ui.dialog() as dlg, T.card("q-pa-lg").style("width:520px;max-width:100%"):
            ui.label(f"Chuyển {n} file từ {len(groups)} nhóm?").classes("sec-title").style("font-size:18px")
            ui.label(f"Khoảng {mb:,.0f} MB, sang {L.dup_root(S.cfg)} (không xoá). Hoàn tác được trong một lần.").classes(
                "muted q-mt-xs break")
            ui.label("Loại nhóm: " + ", ".join(kinds)).classes("muted small q-mt-sm")
            if any(g["kind"] not in ("bytes", "same") for g in groups):
                with ui.element("div").classes("hint warn q-mt-md"):
                    ui.icon("hearing", size="18px").style("color:var(--warn)")
                    ui.label("Có nhóm không phải bản giống hệt – chỉ áp dụng nếu bạn đã nghe và tự bỏ tick.")
            with ui.row().classes("w-full justify-end gap-2 q-mt-lg"):
                T.btn("Huỷ", on_click=lambda: dlg.submit(False), kind="flat")
                T.btn(f"Chuyển {n} file", "drive_file_move", lambda: dlg.submit(True), kind="primary")
        ok = await dlg
        dlg.delete()
        if ok:
            await move_groups(groups, f"Chuyển file trùng ({len(groups)} nhóm)")

    # ================================================================ từ điển: logic
    pstate = {"rows": [], "dirty": set()}

    def refresh_dict():
        if st.prod is None:
            return
        cnt = L.producer_counts(st.rows)
        rows = []
        user = S.cfg.get("producers") or {}
        for src, d in (("user", user), ("auto", st.prod.auto)):
            for canon, aliases in d.items():
                if src == "auto" and canon in user:
                    continue
                rows.append({"key": f"{src}:{canon}", "canon": canon, "orig": canon,
                             "aliases": ", ".join(aliases or []), "files": cnt.get(canon, 0), "src": src})
        rows.sort(key=lambda r: (-r["files"], r["canon"].lower()))
        pstate["rows"] = rows
        pstate["dirty"] = set()
        ptable.rows = rows
        ptable.update()
        update_dict_info()

    def update_dict_info():
        n_user = sum(1 for r in pstate["rows"] if r["src"] == "user")
        dirty = len(pstate["dirty"])
        p_info.text = (f"{len(pstate['rows'])} producer · {n_user} đã xác nhận"
                       + (f" · {dirty} thay đổi chưa lưu" if dirty else ""))
        save_btn.props(f"color={'warning' if dirty else 'primary'}")

    def on_pedit(e):
        r = next((x for x in pstate["rows"] if x["key"] == e.args["key"]), None)
        if r:
            r["canon"] = (e.args.get("canon") or "").strip()
            r["aliases"] = e.args.get("aliases") or ""
            pstate["dirty"].add(r["key"])
            update_dict_info()

    ptable.on("pedit", on_pedit)

    def add_prod():
        if st.prod is None:
            ui.notify("Bấm “Phân tích thư viện” trước.", type="warning")
            return
        k = f"user:new{len(pstate['rows'])}"
        pstate["rows"].insert(0, {"key": k, "canon": "", "orig": "", "aliases": "", "files": 0, "src": "user"})
        pstate["dirty"].add(k)
        ptable.rows = pstate["rows"]
        ptable.update()
        p_q.set_value("")
        update_dict_info()

    async def save_dict():
        if st.prod is None:
            ui.notify("Bấm “Phân tích thư viện” trước.", type="warning")
            return
        user: dict[str, list[str]] = {}
        canon_by_key: dict[str, str] = {}
        for r in pstate["rows"]:
            if r["src"] != "user" and r["key"] not in pstate["dirty"]:
                continue
            canon = r["canon"].strip()
            if not canon:
                continue
            aliases = [a.strip() for a in r["aliases"].split(",") if a.strip()]
            if r["orig"] and r["orig"] != canon:
                aliases.append(r["orig"])
            canon = canon_by_key.setdefault(L.pkey(canon), canon)       # cùng tên chuẩn -> gộp
            lst = user.setdefault(canon, [])
            for a in aliases:
                if a != canon and a not in lst:
                    lst.append(a)
        S.cfg["producers"] = user
        ctx.save_cfg()
        ui.notify(f"Đã lưu {len(user)} producer – đang phân tích lại…", type="positive")
        await do_analyze()

    # ================================================================ lịch sử
    async def open_history():
        L.lib_db(S.con)
        bs = L.batches(S.con, 50)
        with ui.dialog() as dlg, T.card("q-pa-lg").style("width:640px;max-width:100%"):
            with ui.row().classes("w-full items-center no-wrap"):
                T.section_header("Lịch sử thay đổi", "Hoàn tác trả lại tên / vị trí cũ, tag cũ và đường dẫn trong Mixxx")
                ui.space()
                ui.button(icon="close", on_click=lambda: dlg.submit(None)).props("flat round dense").classes("muted").props(remove="color")
            with ui.row().classes("folder-row w-full items-center no-wrap q-mt-md"):
                ui.icon("folder_special", color="orange", size="18px")
                ui.label(f"File trùng được chuyển sang: {L.dup_root(S.cfg)}").classes("mono muted ellipsis")
            if not bs:
                with ui.column().classes("empty items-center w-full").style("padding:36px"):
                    ui.icon("history", size="40px").classes("muted")
                    ui.label("Chưa có thay đổi nào.").classes("muted")
            with ui.scroll_area().classes("w-full q-mt-sm").style("height:min(420px,55vh)" if bs else "height:0"):
                for b in bs:
                    undone = b["undone"] >= b["n"]
                    with ui.row().classes("w-full items-center no-wrap q-py-sm gap-3").style(
                            "border-bottom:1px solid var(--border)" + (";opacity:.55" if undone else "")):
                        with ui.element("div").classes("ico").style(
                                "width:34px;height:34px;background:var(--brand-soft);color:var(--brand-text)"):
                            ui.icon("drive_file_rename_outline" if b["kind"] == "rename" else "drive_file_move", size="18px")
                        with ui.column().classes("gap-0").style("flex:1"):
                            ui.label(("Đổi tên " if b["kind"] == "rename" else "Chuyển file trùng ")
                                     + f"{b['n']} file").style("font-weight:600")
                            ui.label(b["ts"]).classes("muted small")
                        if undone:
                            ui.label("đã hoàn tác").classes("pill")
                        else:
                            T.btn("Hoàn tác", "undo", lambda b=b: dlg.submit(b["batch"]), size="sm")
        batch = await dlg
        dlg.delete()
        if not batch:
            return
        paths = [r["new_path"] for r in S.con.execute("SELECT new_path FROM lib_ops WHERE batch=?", (batch,))]
        if mixxx_blocked(paths):
            return

        async def job():
            res = await run.io_bound(L.undo_batch, S.con, batch)
            for e in res["errors"]:
                ctx.progress("⚠ " + e)
            await run.io_bound(core.refresh_local, S.cfg, S.con, ctx.progress)
            rows, prod, files = await run.io_bound(L.analyze, S.cfg, S.con, ctx.progress)
            st.prod, st.files = prod, files
            set_rows(rows)
            st.groups = None
            dup_counts()
            dup_list.refresh()
            ui.notify(f"Đã hoàn tác {res['done']} file", type="positive")
        await ctx.guard("Hoàn tác", job)

    if st.rows:
        set_rows(st.rows)
        if st.groups is not None:
            dup_counts()
    else:
        update_counts()
    return SimpleNamespace(analyze=do_analyze, on_play=on_play)
