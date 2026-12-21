"""Theme, CSS/JS dùng chung và vài thành phần UI nhỏ cho app NiceGUI."""
from __future__ import annotations

import math
from typing import Callable

from nicegui import ui

COLORS = dict(primary="#6d4aff", secondary="#64748b", accent="#ec4899", positive="#12b76a",
              negative="#f04438", warning="#f79009", info="#0ea5e9", dark="#12141a", dark_page="#0a0b0f")

HEAD = r"""
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Be+Vietnam+Pro:wght@400;500;600;700&display=swap" rel="stylesheet">
<style>
:root{
  --bg:#f4f5f9; --surface:#ffffff; --surface-2:#f7f8fb; --surface-3:#eef0f5; --border:#e6e8ef; --border-strong:#d4d8e2;
  --text:#101828; --muted:#667085; --faint:#98a2b3;
  --brand:#6d4aff; --brand-2:#ec4899; --brand-soft:rgba(109,74,255,.09); --brand-text:#5a37f0;
  --ok:#079455; --ok-bg:rgba(18,183,106,.12); --warn:#b54708; --warn-bg:rgba(247,144,9,.14);
  --bad:#d92d20; --bad-bg:rgba(240,68,56,.11); --info:#0b7ab8; --info-bg:rgba(14,165,233,.12);
  --shadow:0 1px 2px rgba(16,24,40,.04),0 1px 3px rgba(16,24,40,.05);
  --shadow-lg:0 18px 40px -12px rgba(16,24,40,.22);
  --r:16px; --r-sm:10px; --nav-w:240px;
}
body.body--dark{
  --bg:#0a0b0f; --surface:#12141a; --surface-2:#171a21; --surface-3:#1e222b; --border:#23272f; --border-strong:#30353f;
  --text:#e9ebf1; --muted:#8e97a8; --faint:#5e6676;
  --brand:#8b72ff; --brand-soft:rgba(139,114,255,.14); --brand-text:#a996ff;
  --ok:#47cd89; --ok-bg:rgba(71,205,137,.13); --warn:#fdb022; --warn-bg:rgba(253,176,34,.13);
  --bad:#f97066; --bad-bg:rgba(249,112,102,.13); --info:#5cc8f5; --info-bg:rgba(92,200,245,.13);
  --shadow:none; --shadow-lg:0 22px 50px -10px rgba(0,0,0,.65);
}
html,body{background:var(--bg);color:var(--text)}
body{font-family:"Be Vietnam Pro",Inter,system-ui,-apple-system,"Segoe UI",sans-serif;font-size:14px;
     -webkit-font-smoothing:antialiased}
.nicegui-content{padding:0}
::selection{background:rgba(109,74,255,.25)}
*{scrollbar-width:thin;scrollbar-color:var(--border-strong) transparent}

/* ---------- layout ---------- */
.page{width:100%;max-width:1440px;margin:0 auto;padding:28px 32px 140px}
@media(max-width:700px){.page{padding:18px 14px 140px}}
.app-header{background:color-mix(in srgb,var(--bg) 80%,transparent)!important;backdrop-filter:blur(14px);
            color:var(--text)!important;border-bottom:1px solid var(--border);height:58px}
.app-drawer{background:var(--surface)!important;border-right:1px solid var(--border)}
.brand-logo{width:32px;height:32px;border-radius:10px;display:flex;align-items:center;justify-content:center;color:#fff;
            background:linear-gradient(135deg,var(--brand) 0%,var(--brand-2) 100%);box-shadow:0 6px 16px -6px rgba(109,74,255,.7)}
.brand-name{font-size:16px;font-weight:700;letter-spacing:-.01em}
.nav-cap{font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:.08em;color:var(--faint);padding:14px 24px 6px}
.nav-item{border-radius:10px;margin:1px 12px;min-height:40px;color:var(--muted);font-weight:500;padding:6px 12px}
.nav-item .q-focus-helper{display:none}
.nav-item .q-icon{color:var(--faint);font-size:20px}
.nav-item:hover{background:var(--surface-2);color:var(--text)}
.nav-item.active{background:var(--brand-soft);color:var(--brand-text);font-weight:600}
.nav-item.active .q-icon{color:var(--brand-text)}
.nav-count{font-size:11px;font-weight:600;padding:1px 7px;border-radius:999px;background:var(--ok-bg);color:var(--ok)}
.q-page-sticky{z-index:3000}
.acct .q-btn__content>:not(.q-icon){max-width:220px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
@media(max-width:600px){.acct .q-btn__content>:not(.q-icon){max-width:0}.acct .q-icon{margin:0}.brand-name{font-size:14px}}

/* ---------- typography ---------- */
.h-title{font-size:24px;font-weight:700;letter-spacing:-.02em;line-height:1.2}
.h-sub{font-size:13px;color:var(--muted);line-height:1.5}
.sec-title{font-size:15px;font-weight:600;letter-spacing:-.005em}
.muted{color:var(--muted)}
.faint{color:var(--faint)}
.small{font-size:12px}
.mono{font-family:ui-monospace,"JetBrains Mono",SFMono-Regular,Menlo,monospace;font-size:12px}
.num-tab{font-variant-numeric:tabular-nums}
.break{white-space:normal;word-break:break-word}

/* ---------- cards ---------- */
.card{background:var(--surface)!important;border:1px solid var(--border);border-radius:var(--r)!important;
      box-shadow:var(--shadow)!important;color:var(--text)}
.card-flat{background:var(--surface-2);border:1px solid var(--border);border-radius:12px}
.tile{cursor:pointer;transition:border-color .15s ease,transform .15s ease;padding:18px 20px}
.tile:hover{border-color:var(--border-strong);transform:translateY(-1px)}
.num{font-size:28px;font-weight:700;line-height:1.1;letter-spacing:-.02em;font-variant-numeric:tabular-nums}
.lbl{font-size:12.5px;color:var(--muted)}
.ico{width:40px;height:40px;border-radius:12px;display:flex;align-items:center;justify-content:center;flex:none}
.empty{padding:64px 16px;text-align:center}
.empty .q-icon{opacity:.55}
.hint{display:flex;gap:10px;align-items:flex-start;padding:12px 14px;border-radius:12px;background:var(--surface-2);
      border:1px solid var(--border);font-size:13px;color:var(--muted)}
.hint b{color:var(--text);font-weight:600}
.hint.warn{background:var(--warn-bg);border-color:transparent;color:var(--text)}
.hint.brand{background:var(--brand-soft);border-color:transparent;color:var(--text)}
.folder-row{border:1px solid var(--border);border-radius:12px;padding:6px 6px 6px 12px;background:var(--surface-2)}
.step-dot{width:28px;height:28px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-weight:600;font-size:13px;flex:none}

/* ---------- controls ---------- */
.q-btn{border-radius:10px;font-weight:600;letter-spacing:0}
.q-btn.q-btn--round{border-radius:50%}
.q-btn--unelevated.bg-primary{box-shadow:0 1px 2px rgba(16,24,40,.1),inset 0 1px 0 rgba(255,255,255,.12)}
.q-btn.muted{color:var(--muted)}
.q-btn.muted:hover{color:var(--text)}
.q-btn.btn-soft{color:var(--text)}
.q-btn.btn-soft:before{border-color:var(--border-strong)!important}
.q-btn.btn-soft .q-icon{color:var(--muted)}
.q-btn.btn-soft:hover{background:var(--surface-2)}
.q-field--outlined .q-field__control{border-radius:10px;background:var(--surface)}
.q-field--outlined .q-field__control:before{border-color:var(--border-strong)}
.q-field--dense .q-field__control,.q-field--dense .q-field__marginal{min-height:38px;height:auto}
.q-field__native,.q-field__input{color:var(--text)}
.q-menu{border-radius:12px!important;border:1px solid var(--border);box-shadow:var(--shadow-lg)!important;background:var(--surface)}
.q-tooltip{font-size:12px;border-radius:8px;background:#1d2030;padding:6px 10px;max-width:360px}
.q-dialog__inner>.card{box-shadow:var(--shadow-lg)!important}
.q-linear-progress{border-radius:99px}
.q-slider__track{border-radius:99px}

/* segmented filter */
.seg{background:var(--surface-2);border:1px solid var(--border);border-radius:12px;padding:3px;gap:2px;flex-wrap:wrap}
.seg .q-btn{border-radius:9px;color:var(--muted);font-weight:500;padding:4px 12px;min-height:30px;font-size:13px}
.seg .q-btn:before{box-shadow:none!important}
.seg .q-btn[aria-pressed="true"]{font-weight:600;box-shadow:0 1px 3px rgba(109,74,255,.35)}

/* pills */
.pill{display:inline-flex;align-items:center;gap:4px;padding:1px 8px;border-radius:999px;font-size:11.5px;font-weight:600;
      line-height:19px;white-space:nowrap;background:var(--surface-3);color:var(--muted)}
.pill.ok{background:var(--ok-bg);color:var(--ok)} .pill.warn{background:var(--warn-bg);color:var(--warn)}
.pill.bad{background:var(--bad-bg);color:var(--bad)} .pill.info{background:var(--info-bg);color:var(--info)}
.pill.brand{background:var(--brand-soft);color:var(--brand-text)}
.pill.outline{background:transparent;border:1px solid var(--border-strong)}
.fmt{display:inline-block;font-size:10.5px;font-weight:700;letter-spacing:.04em;padding:1px 6px;border-radius:6px;
     background:var(--surface-2);border:1px solid var(--border);color:var(--muted)}
.fmt.lossless{color:#0e9384;background:rgba(21,183,158,.10);border-color:rgba(21,183,158,.28)}
body.body--dark .fmt.lossless{color:#5fe0c8}

/* ---------- tables ---------- */
.q-table__card{background:transparent!important;box-shadow:none!important;color:inherit!important}
.q-table{color:var(--text)}
.q-table thead tr{height:40px}
.q-table thead th{font-size:11px;font-weight:600;color:var(--muted);text-transform:uppercase;letter-spacing:.05em}
.q-table tbody td{font-size:13px}
.q-table th,.q-table td,.q-table__bottom{border-color:var(--border)!important}
.q-table tbody tr:not(.selected):hover>td{background:var(--surface-2)}
.q-table tbody tr.selected>td{background:var(--brand-soft)}
.q-table tbody tr.selected td:after{background:transparent!important}
.q-table__bottom{font-size:12px;color:var(--muted)}
.q-table tbody tr.is-playing>td{background:var(--brand-soft)}
.cell-in .q-field__control{padding:0 6px;border-radius:8px}
.cell-in input::placeholder{color:var(--faint);opacity:.8}
.cell-in .q-field__control:hover{background:var(--surface-2)}
.cell-in.q-field--focused .q-field__control{background:var(--surface);box-shadow:0 0 0 2px var(--brand)}
.selbar{position:sticky;top:66px;z-index:5;border-radius:12px;padding:6px 8px 6px 14px;color:#fff;
        background:linear-gradient(90deg,var(--brand),#8f5cff);box-shadow:0 10px 24px -12px rgba(109,74,255,.8)}

/* ---------- task panel ---------- */
.taskpanel{width:400px;max-width:calc(100vw - 32px);box-shadow:var(--shadow-lg)!important}
body.ms-playing .taskpanel{margin-bottom:96px}

/* ---------- player ---------- */
.ms-bar{position:fixed;left:0;right:0;bottom:0;z-index:2500;display:none;padding:10px 20px;
        background:color-mix(in srgb,var(--surface) 90%,transparent);backdrop-filter:blur(16px);
        border-top:1px solid var(--border);box-shadow:0 -12px 30px -18px rgba(16,24,40,.25)}
@media(min-width:900px){.ms-bar{left:var(--nav-w)}}
body.ms-playing .ms-bar{display:block}
body.ms-playing .page{padding-bottom:200px}
.ms-grid{display:grid;grid-template-columns:minmax(200px,1fr) minmax(300px,1.25fr) minmax(200px,1fr);gap:20px;align-items:center}
@media(max-width:1100px){.ms-grid{grid-template-columns:1fr;gap:6px}}
.ms-cover{width:48px;height:48px;border-radius:12px;flex:none;display:flex;align-items:flex-end;justify-content:center;gap:3px;
          padding-bottom:12px;background:linear-gradient(135deg,var(--brand),var(--brand-2))}
.ms-cover span{width:4px;height:6px;border-radius:2px;background:rgba(255,255,255,.9)}
body.ms-is-playing .ms-cover span{animation:ms-eq 1s ease-in-out infinite}
.ms-cover span:nth-child(2){animation-delay:-.4s!important}.ms-cover span:nth-child(3){animation-delay:-.7s!important}
.ms-cover span:nth-child(4){animation-delay:-.2s!important}
@keyframes ms-eq{0%,100%{height:5px}50%{height:22px}}
.ms-transport{display:flex;align-items:center;justify-content:center;gap:6px}
.ms-tbtn{width:36px;height:36px;border-radius:50%;border:0;background:transparent;color:var(--muted);cursor:pointer;
         display:flex;align-items:center;justify-content:center}
.ms-tbtn:hover{background:var(--surface-3);color:var(--text)}
.ms-tbtn.play{width:42px;height:42px;background:var(--text);color:var(--surface)}
.ms-tbtn.play:hover{transform:scale(1.05);background:var(--text);color:var(--surface)}
.ms-tbtn .material-icons{font-size:22px}.ms-tbtn.play .material-icons{font-size:26px}
.ms-time{display:flex;align-items:center;gap:10px;font-size:11.5px;color:var(--muted);font-variant-numeric:tabular-nums}
.ms-time span{width:38px;text-align:center}
input.ms-range{-webkit-appearance:none;appearance:none;flex:1;height:4px;border-radius:99px;cursor:pointer;outline:none;
  background:linear-gradient(90deg,var(--brand) 0,var(--brand) var(--p,0%),var(--surface-3) var(--p,0%));}
input.ms-range::-webkit-slider-thumb{-webkit-appearance:none;width:12px;height:12px;border-radius:50%;background:#fff;
  box-shadow:0 0 0 1px rgba(0,0,0,.15),0 1px 3px rgba(0,0,0,.3);opacity:0;transition:opacity .1s}
input.ms-range:hover::-webkit-slider-thumb{opacity:1}
input.ms-range::-moz-range-thumb{width:12px;height:12px;border:0;border-radius:50%;background:#fff;box-shadow:0 1px 3px rgba(0,0,0,.3)}
input.ms-range.vol{flex:none;width:84px}
.ms-err{color:var(--bad);font-size:12px}
.ms-keys{font-size:12px;line-height:1.9}
.ms-keys kbd{border:1px solid rgba(255,255,255,.3);border-bottom-width:2px;border-radius:5px;padding:0 5px;font-family:inherit;
             font-size:11px;margin-right:2px}
.ms-seg .q-btn{min-height:26px;padding:2px 10px;font-size:12px}
</style>
<script>
window.msPlayer = {
  active: false, dragging: false,
  el() { return document.getElementById('ms-audio'); },
  init() {
    const a = this.el(); if (!a || a._msInit) return; a._msInit = true;
    const v = parseFloat(localStorage.getItem('msVol')); a.volume = isFinite(v) ? v : 1;
    ['timeupdate', 'loadedmetadata', 'durationchange'].forEach(ev => a.addEventListener(ev, () => this.sync()));
    ['play', 'pause', 'ended', 'emptied'].forEach(ev => a.addEventListener(ev, () => this.state()));
    a.addEventListener('error', () => { if (a.getAttribute('src'))
      document.querySelectorAll('.ms-err').forEach(x => x.textContent = 'Không phát được – trình duyệt không hỗ trợ định dạng này hoặc lỗi kết nối.'); });
    this.volUi();
  },
  fmt(t) { if (!isFinite(t) || t < 0) return '0:00'; t = Math.floor(t); return Math.floor(t / 60) + ':' + String(t % 60).padStart(2, '0'); },
  sync() {
    const a = this.el(); if (!a) return;
    const d = a.duration, s = document.getElementById('ms-seek');
    if (s && !this.dragging) { const p = d ? a.currentTime / d * 100 : 0; s.value = p * 10; s.style.setProperty('--p', p + '%'); }
    const c = document.getElementById('ms-cur'), e = document.getElementById('ms-dur');
    if (c && !this.dragging) c.textContent = this.fmt(a.currentTime);
    if (e) e.textContent = this.fmt(d);
  },
  state() {
    const a = this.el(), on = !!(a && a.getAttribute('src') && !a.paused);
    document.body.classList.toggle('ms-is-playing', on);
    const i = document.getElementById('ms-play-ic'); if (i) i.textContent = on ? 'pause' : 'play_arrow';
  },
  show(on) {
    this.init(); document.body.classList.toggle('ms-playing', on); this.active = on;
    const a = this.el(); if (!on && a) { a.pause(); a.removeAttribute('src'); a.load(); this.state(); }
  },
  load(src, keep) {
    this.init(); const a = this.el(); if (!a) return;
    const t = keep ? a.currentTime : 0;
    document.querySelectorAll('.ms-err').forEach(x => x.textContent = '');
    a.src = src;
    if (t > 0) a.addEventListener('loadedmetadata', () => { a.currentTime = Math.min(t, Math.max(0, (a.duration || t) - 1)); }, {once: true});
    this.show(true); this.sync();
    a.play().catch(() => {});
  },
  toggle() { const a = this.el(); if (a && a.getAttribute('src')) { a.paused ? a.play() : a.pause(); } },
  seekPct(p) { const a = this.el(); if (a && isFinite(a.duration)) a.currentTime = a.duration * p; },
  skip(s) { const a = this.el(); if (a) a.currentTime = Math.max(0, a.currentTime + s); },
  seekInput(el) {
    this.dragging = true; el.style.setProperty('--p', (el.value / 10) + '%');
    const a = this.el(), c = document.getElementById('ms-cur');
    if (a && c && isFinite(a.duration)) c.textContent = this.fmt(a.duration * el.value / 1000);
  },
  seekCommit(el) { const a = this.el(); if (a && isFinite(a.duration)) a.currentTime = a.duration * el.value / 1000; this.dragging = false; },
  setVol(el) { const a = this.el(); if (!a) return; a.volume = el.value / 100; a.muted = false; localStorage.setItem('msVol', a.volume); this.volUi(); },
  mute() { const a = this.el(); if (a) { a.muted = !a.muted; this.volUi(); } },
  volUi() {
    const a = this.el(), r = document.getElementById('ms-vol'), i = document.getElementById('ms-vol-ic'); if (!a) return;
    const v = a.muted ? 0 : a.volume;
    if (r) { r.value = v * 100; r.style.setProperty('--p', (v * 100) + '%'); }
    if (i) i.textContent = v === 0 ? 'volume_off' : v < .5 ? 'volume_down' : 'volume_up';
  },
};
document.addEventListener('keydown', (e) => {
  if (!window.msPlayer.active || e.ctrlKey || e.metaKey || e.altKey) return;
  const t = e.target;
  if (t && (/^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) && t.type !== 'range' || t.isContentEditable)) return;
  const k = e.key.toLowerCase();
  const map = {n: 'next', j: 'next', arrowdown: 'next', p: 'prev', k: 'prev', arrowup: 'prev',
               d: 'download', x: 'ignore', c: 'compare', escape: 'close'};
  if (k === ' ') { e.preventDefault(); msPlayer.toggle(); }
  else if (k === 'arrowright') { e.preventDefault(); msPlayer.skip(15); }
  else if (k === 'arrowleft') { e.preventDefault(); msPlayer.skip(-15); }
  else if (k.length === 1 && k >= '1' && k <= '9') { msPlayer.seekPct(+k / 10); }
  else if (map[k]) { e.preventDefault(); emitEvent('ms_key', map[k]); }
});
</script>
"""

PLAYER_TRANSPORT = """
<div class="ms-transport">
  <button class="ms-tbtn" title="Lùi 15 giây (←)" onclick="msPlayer.skip(-15)"><i class="material-icons">replay_10</i></button>
  <button class="ms-tbtn" title="Bài trước (P)" onclick="emitEvent('ms_key','prev')"><i class="material-icons">skip_previous</i></button>
  <button class="ms-tbtn play" title="Phát / dừng (Space)" onclick="msPlayer.toggle()"><i id="ms-play-ic" class="material-icons">play_arrow</i></button>
  <button class="ms-tbtn" title="Bài tiếp (N)" onclick="emitEvent('ms_key','next')"><i class="material-icons">skip_next</i></button>
  <button class="ms-tbtn" title="Tới 30 giây (→ = 15 giây)" onclick="msPlayer.skip(30)"><i class="material-icons">forward_30</i></button>
</div>
<div class="ms-time">
  <span id="ms-cur">0:00</span>
  <input id="ms-seek" class="ms-range" type="range" min="0" max="1000" value="0"
         oninput="msPlayer.seekInput(this)" onchange="msPlayer.seekCommit(this)">
  <span id="ms-dur">0:00</span>
</div>
<audio id="ms-audio" preload="auto"></audio>
"""

PLAYER_VOLUME = """
<div class="row items-center no-wrap" style="gap:4px">
  <button class="ms-tbtn" title="Tắt / bật tiếng" onclick="msPlayer.mute()"><i id="ms-vol-ic" class="material-icons">volume_up</i></button>
  <input id="ms-vol" class="ms-range vol" type="range" min="0" max="100" value="100" oninput="msPlayer.setVol(this)">
</div>
"""


def apply() -> None:
    ui.add_head_html(HEAD)
    ui.colors(**COLORS)


# ---------------------------------------------------------------------------- thành phần nhỏ
def card(classes: str = ""):
    return ui.card().classes(f"card {classes}")


def section_header(title: str, sub: str | None = None):
    with ui.column().classes("gap-0") as col:
        ui.label(title).classes("sec-title")
        if sub:
            ui.label(sub).classes("h-sub")
    return col


def page_header(title: str, sub: str = ""):
    """Tiêu đề trang; trả về hàng bên phải để đặt nút (dùng với `with`)."""
    with ui.row().classes("w-full items-end justify-between q-mb-lg gap-3"):
        with ui.column().classes("gap-1"):
            ui.label(title).classes("h-title")
            sub_lbl = ui.label(sub).classes("h-sub")
        actions = ui.row().classes("gap-2 items-center")
    actions.sub = sub_lbl  # type: ignore[attr-defined]
    return actions


def seg(options: dict, value, **kw) -> ui.toggle:
    return ui.toggle(options, value=value, **kw).props("no-caps unelevated dense toggle-color=primary").classes("seg")


def btn(label: str | None = None, icon: str | None = None, on_click=None, kind: str = "soft", size: str = ""):
    """kind: primary | soft (viền nhạt) | flat | danger."""
    b = ui.button(label or "", icon=icon, on_click=on_click)
    props = {"primary": "unelevated no-caps color=primary", "soft": "outline no-caps",
             "flat": "flat no-caps", "danger": "unelevated no-caps color=negative"}[kind]
    if size:
        props += f" size={size}"
    b.props(props)
    if kind == "soft":
        b.classes("btn-soft")
        b.props(remove="color")     # Quasar text-primary (trong @layer, !important) sẽ đè màu nếu để lại
    return b


def search_input(placeholder: str, width: str = "w-72", debounce: int = 250) -> ui.input:
    i = ui.input(placeholder=placeholder).props(f"outlined dense clearable debounce={debounce}").classes(width)
    with i.add_slot("prepend"):
        ui.icon("search", size="18px").classes("faint")
    return i


def fmt_int(n: int | float) -> str:
    return f"{int(n):,}".replace(",", ".")


def fmt_num(x: float, digits: int = 1) -> str:
    """Số kiểu Việt: 1.124,5"""
    return f"{x:,.{digits}f}".replace(",", "\0").replace(".", ",").replace("\0", ".")


def fmt_size(mb: float) -> str:
    return f"{fmt_num(mb / 1000, 1)} GB" if mb >= 1000 else f"{fmt_num(mb, 0)} MB"


# ---------------------------------------------------------------------------- phân trang phía server
class Pager:
    """Chỉ gửi trang đang xem của bảng xuống trình duyệt (bảng có hàng chục nghìn dòng vẫn nhẹ).

    rows: danh sách đã lọc (dict trên server). view(row) -> dict gửi xuống (thêm cờ hiển thị).
    Sắp xếp làm ở server theo cột được bấm."""

    def __init__(self, table: ui.table, view: Callable[[dict], dict] | None = None, per_page: int = 50,
                 sort_keys: dict[str, Callable[[dict], object]] | None = None):
        self.t = table
        self.view = view or (lambda r: r)
        self.sort_keys = sort_keys or {}
        self.all: list[dict] = []
        self._sorted_by: tuple | None = None
        table._props["pagination"] = {"page": 1, "rowsPerPage": per_page, "sortBy": None, "descending": False,
                                      "rowsNumber": 0}
        table.on("request", self._on_request, ["pagination"])

    @property
    def pg(self) -> dict:
        return self.t._props["pagination"]

    def _on_request(self, e) -> None:
        p = (e.args or {}).get("pagination") or {}
        self.pg.update(page=int(p.get("page") or 1), rowsPerPage=int(p.get("rowsPerPage") or 0),
                       sortBy=p.get("sortBy"), descending=bool(p.get("descending")))
        self._sort()
        self.render()

    def _sort(self) -> None:
        sb, desc = self.pg.get("sortBy"), self.pg.get("descending")
        if not sb:
            return
        key = self.sort_keys.get(sb)
        if key is None:
            def key(r, f=sb):
                v = r.get(f)
                return (v is None or v == "", v.lower() if isinstance(v, str) else (v if v is not None else 0))
        self.all.sort(key=key, reverse=bool(desc))

    def set(self, rows: list[dict], *, reset_page: bool = False) -> None:
        self.all = rows
        if reset_page:
            self.pg["page"] = 1
        self._sort()
        self.render()

    def page_rows(self) -> list[dict]:
        rpp = self.pg.get("rowsPerPage") or 0
        if not rpp:
            return self.all
        pages = max(1, math.ceil(len(self.all) / rpp))
        self.pg["page"] = min(max(1, self.pg.get("page") or 1), pages)
        i = (self.pg["page"] - 1) * rpp
        return self.all[i:i + rpp]

    def render(self) -> None:
        self.pg["rowsNumber"] = len(self.all)
        self.t._props["rows"] = [self.view(r) for r in self.page_rows()]
        self.t.update()
