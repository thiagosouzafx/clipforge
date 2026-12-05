/* Two structural constraints of the timeline gutter, learned the hard way.
   These live here and not in SKILL.md: they matter to whoever EDITS this file,
   not to an agent using the skill, and the skill prompt is resent every turn.

   **Nothing in the ancestor chain of `.track-label` may have `overflow:hidden`** —
   the gutter mask rides `position:sticky` there, and an overflow ancestor makes a
   new scroll container and strands it. That rules out the usual max-height
   accordion; the reveal animates the blocks instead.
   **The panel's `pointerdown` must ignore the gutter.** It falls through to a
   scrub branch that calls `setPointerCapture` on the panel, which retargets the
   following click — a real click on a gutter control was swallowed entirely (while
   a programmatic `.click()` worked, which is what makes it confusing to diagnose)
   and the needle jumped to 0, since the gutter sits left of t=0.
*/
/* ClipForge Studio preview — interactive editing timeline & live 9:16 preview.
 * Everything per-session comes from /api/state (state.json, edl.json) + /gen/*
 * (waveform, thumbs) + /media/* (video, captions, caption-cues, edit-data).
 * User adjustments are POSTed to /api/save or applied immediately via /api/apply-nle
 * and /api/apply-style.
 *
 * Three interaction rules worth knowing before editing this file:
 *  - Tracks are identified by ICON only (ICON.captions/video/audio/inserts/music),
 *    painted into .tl-chip cards. LABEL_W must stay in sync with .track-label's
 *    width. The gutter masks the lanes with .track-label::before painted in
 *    --panel-bg (the panel is a solid surface for exactly this reason), pinned by
 *    native position:sticky. #gutterLine is the divider, pinned by a scroll-driven
 *    CSS timeline on `translate`. Do NOT re-drive either from a JS scroll handler
 *    or a clip-path animation — both lag a frame and the column visibly breathes
 *    while scrolling. JS only publishes --max-scroll (on zoom/resize).
 *  - Correction markers: M (or the transport button) drops an IN, the next M closes
 *    the range and opens the note editor. They ride in S.notes and ship as
 *    payload.notes on save; watch_edits.py turns each save into a chat notification.
 *  - Zoom: the slider is anchored on the needle, trackpad pinch (wheel+ctrlKey)
 *    on the pointer. Both go through applyZoom(pps, t, anchorX) — never on scroll 0.
 *  - Layout follows the SOURCE aspect: portrait clips get body.portrait (player
 *    right at full column height, transport+timeline left), landscape keeps the
 *    stacked layout. #stage keeps the split from swallowing anything below it.
 *  - Timecode uses a MONOSPACE stack: Poppins ships no tabular figures, so
 *    `font-variant-numeric: tabular-nums` silently does nothing and every digit
 *    change resized the readout, shoving the whole transport row sideways.
 *  - No glows anywhere — depth shadows are fine, coloured halos are not.
 *  - The style gate (STYLE_CATALOG → #styleSetup) stands BETWEEN the phases: when
 *    state.awaitingStyle is true it replaces the stage entirely, so the choice of
 *    editing style / caption style / edit elements cannot be skipped. It saves to
 *    <edit>/preview_style.json (never preview_edits.json — different screens,
 *    different moments, one would clobber the other).
 */
'use strict';

// ---------- dom ----------
const $ = (id) => document.getElementById(id);
const video = $('video');
const panel = $('timelinePanel');
const timelineEl = $('timeline');
const rulerCv = $('ruler');
const waveCv = $('wave');
const laneVideo = $('laneVideo');
const laneAudio = $('laneAudio');
const laneCaptions = $('laneCaptions');
const insertTracksEl = $('insertTracks');
const needle = $('needle');
const tooltip = $('tooltip');

// minimal solid icons (design-system consistent — no emoji)
const ICON = {
  play: '<svg viewBox="0 0 16 16"><path d="M4 2.2v11.6c0 .9 1 1.5 1.8 1L15 9.2c.8-.5.8-1.7 0-2.2L5.8 1.2C5 .7 4 1.3 4 2.2z"/></svg>',
  pause: '<svg viewBox="0 0 16 16"><rect x="3" y="2" width="3.6" height="12" rx="1"/><rect x="9.4" y="2" width="3.6" height="12" rx="1"/></svg>',
  vol: '<svg viewBox="0 0 16 16"><path d="M2 6v4h2.8L9 13.4V2.6L4.8 6H2z"/><path d="M11 5.2a3.4 3.4 0 0 1 0 5.6V9.4a2 2 0 0 0 0-2.8V5.2z"/></svg>',
  mute: '<svg viewBox="0 0 16 16"><path d="M2 6v4h2.8L9 13.4V2.6L4.8 6H2z"/><path d="M11.2 6.2l3.6 3.6m0-3.6l-3.6 3.6" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" fill="none"/></svg>',
  // track identity — icons replace text labels (data-icon in index.html)
  captions: '<svg viewBox="0 0 16 16"><rect x="1" y="3" width="14" height="10" rx="2.4" fill="none" stroke="currentColor" stroke-width="1.4"/><rect x="3.4" y="8.4" width="4.4" height="1.5" rx=".75"/><rect x="8.9" y="8.4" width="3.7" height="1.5" rx=".75"/></svg>',
  video: '<svg viewBox="0 0 16 16"><rect x="1" y="3" width="14" height="10" rx="2.4" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M6.5 5.9v4.2c0 .4.44.64.79.42l3.3-2.1a.5.5 0 0 0 0-.85l-3.3-2.1a.5.5 0 0 0-.79.43z"/></svg>',
  audio: '<svg viewBox="0 0 16 16"><path d="M2.4 6.2v3.6h2.4l3.5 2.8V3.4L4.8 6.2H2.4z"/><path d="M10.5 5.7a3.2 3.2 0 0 1 0 4.6" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/><path d="M12.4 3.9a5.7 5.7 0 0 1 0 8.2" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/></svg>',
  inserts: '<svg viewBox="0 0 16 16"><rect x="1.2" y="3.2" width="13.6" height="9.6" rx="2.2" fill="none" stroke="currentColor" stroke-width="1.4"/><circle cx="5.3" cy="6.6" r="1.15"/><path d="M2.6 11.7l3-2.9a1 1 0 0 1 1.34-.05l1.84 1.58 1.5-1.24a1 1 0 0 1 1.29.02l1.72 1.5" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  music: '<svg viewBox="0 0 16 16"><path d="M13.1 1.9 6.6 3.5a.8.8 0 0 0-.6.78v6.06a2.25 2.25 0 1 0 1.5 2.12V6.6l5-1.22v3.5a2.25 2.25 0 1 0 1.5 2.12V2.68a.8.8 0 0 0-.9-.78z"/></svg>',
  text: '<svg viewBox="0 0 16 16"><path d="M2 2.6h12v2.5h-1.5V4.1H8.75v8.1h1.6v1.3H5.65v-1.3h1.6V4.1H3.5v1H2V2.6z"/></svg>',
  notes: '<svg viewBox="0 0 16 16"><rect x="1.9" y="1.4" width="1.6" height="13.2" rx=".8"/><path d="M5 2.7h7.6a.6.6 0 0 1 .47.97L11.36 6l1.71 2.33a.6.6 0 0 1-.47.97H5V2.7z"/></svg>',
  flag: '<svg viewBox="0 0 16 16"><rect x="1.9" y="1.4" width="1.6" height="13.2" rx=".8"/><path d="M5 2.7h7.6a.6.6 0 0 1 .47.97L11.36 6l1.71 2.33a.6.6 0 0 1-.47.97H5V2.7z"/></svg>',
};

/* ---------- style catalog (the Fase 1 → Fase 2 gate) ----------
 * The one place that knows which Shortform looks ClipForge Studio can build.
 * session-level: a new editing style or caption style is a new entry here plus
 * its implementation in the track reference — never a per-session UI.
 * The user's pick ships to <edit>/preview_style.json; the skill reads it once,
 * at the gate, and builds Fase 2 from it.
 */
const STYLE_CATALOG = {
  edits: [
    {
      // First on purpose: defaultStyle() takes edits[0], so this is also the
      // default for every new project — a clean full-frame cut, with inserts as
      // something the user opts into.
      id: 'limpa',
      name: 'Limpa',
      mock: `<svg viewBox="0 0 66 118" xmlns="http://www.w3.org/2000/svg">
        <rect x=".5" y=".5" width="65" height="117" rx="7" fill="#0b0e13" stroke="rgba(255,255,255,.12)"/>
        <rect x="3" y="3" width="60" height="112" rx="5" fill="rgba(255,255,255,.05)"/>
        <circle cx="33" cy="48" r="13" fill="rgba(255,255,255,.16)"/>
        <path d="M12 115a21 21 0 0142 0z" fill="rgba(255,255,255,.16)"/>
        <rect x="14" y="14" width="38" height="4.4" rx="2.2" fill="rgba(255,255,255,.5)"/>
        <rect x="20" y="21.5" width="26" height="4.4" rx="2.2" fill="rgba(255,255,255,.3)"/>
        <rect x="12" y="74" width="42" height="11" rx="5.5" fill="#0b0e13" stroke="rgba(9,181,183,.65)"/>
        <rect x="16" y="78.5" width="12" height="2.4" rx="1.2" fill="rgba(9,181,183,.9)"/>
        <rect x="30" y="78.5" width="8" height="2.4" rx="1.2" fill="rgba(255,255,255,.5)"/>
        <rect x="40" y="78.5" width="10" height="2.4" rx="1.2" fill="rgba(255,255,255,.5)"/>
      </svg>`,
    },
    {
      id: 'split',
      name: 'Tela dividida',
      mock: `<svg viewBox="0 0 66 118" xmlns="http://www.w3.org/2000/svg">
        <rect x=".5" y=".5" width="65" height="117" rx="7" fill="#0b0e13" stroke="rgba(255,255,255,.12)"/>
        <rect x="3" y="3" width="60" height="36" rx="5" fill="rgba(255,119,19,.16)"/>
        <circle cx="17" cy="15" r="3.6" fill="rgba(255,119,19,.6)"/>
        <path d="M6 36l11-11a2 2 0 013 0l7 7 5-4a2 2 0 013 0l11 8" fill="none" stroke="rgba(255,119,19,.6)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
        <path d="M3 40.5h60" stroke="rgba(255,255,255,.5)" stroke-width="1.2"/>
        <rect x="3" y="42" width="60" height="73" rx="5" fill="rgba(255,255,255,.05)"/>
        <circle cx="33" cy="70" r="12" fill="rgba(255,255,255,.16)"/>
        <path d="M15 115a18 18 0 0136 0z" fill="rgba(255,255,255,.16)"/>
        <rect x="12" y="35" width="42" height="11" rx="5.5" fill="#0b0e13" stroke="rgba(9,181,183,.65)"/>
        <rect x="16" y="39.5" width="12" height="2.4" rx="1.2" fill="rgba(9,181,183,.9)"/>
        <rect x="30" y="39.5" width="8" height="2.4" rx="1.2" fill="rgba(255,255,255,.5)"/>
        <rect x="40" y="39.5" width="10" height="2.4" rx="1.2" fill="rgba(255,255,255,.5)"/>
      </svg>`,
    },
    {
      id: 'split2',
      name: 'Tela dividida 2',
      mock: `<svg viewBox="0 0 66 118" xmlns="http://www.w3.org/2000/svg">
        <rect x=".5" y=".5" width="65" height="117" rx="7" fill="#0b0e13" stroke="rgba(255,255,255,.12)"/>
        <rect x="3" y="3" width="60" height="65" rx="5" fill="rgba(255,255,255,.05)"/>
        <circle cx="33" cy="24" r="11" fill="rgba(255,255,255,.16)"/>
        <path d="M16 68a17 17 0 0134 0z" fill="rgba(255,255,255,.16)"/>
        <path d="M3 69.5h60" stroke="rgba(255,255,255,.5)" stroke-width="1.2"/>
        <rect x="3" y="71" width="60" height="44" rx="5" fill="rgba(255,119,19,.16)"/>
        <circle cx="17" cy="83" r="3.6" fill="rgba(255,119,19,.6)"/>
        <path d="M6 111l11-11a2 2 0 013 0l7 7 5-4a2 2 0 013 0l11 8" fill="none" stroke="rgba(255,119,19,.6)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
        <rect x="12" y="58" width="42" height="11" rx="5.5" fill="#0b0e13" stroke="rgba(9,181,183,.65)"/>
        <rect x="16" y="62.5" width="12" height="2.4" rx="1.2" fill="rgba(9,181,183,.9)"/>
        <rect x="30" y="62.5" width="8" height="2.4" rx="1.2" fill="rgba(255,255,255,.5)"/>
        <rect x="40" y="62.5" width="10" height="2.4" rx="1.2" fill="rgba(255,255,255,.5)"/>
      </svg>`,
    },
  ],
  // No names on purpose: the sample headline IS the label. Ids and geometry
  // mirror HL_STYLES in the template's Main.tsx — keep the two in step.
  headlines: [
    {id: 'outline', name: 'Contorno', hl: 'outline'},
    {id: 'card', name: 'Cartão', hl: 'card'},
    {id: 'realce', name: 'Realce', hl: 'realce'},
    {id: 'misto', name: 'Misto', hl: 'misto'},
    // Last on purpose: defaultStyle() takes headlines[0]. `hlbox` only so the
    // card matches the height of its siblings in this row.
    {id: 'none', name: 'Nenhum', none: true, hlbox: true},
  ],
  captions: [
    {id: 'karaoke', name: 'Karaokê', demo: 'karaoke'},
    {id: 'stacked', name: 'Empilhado', demo: 'stacked'},
    {id: 'scatter', name: 'Disperso', demo: 'scatter'},
    {id: 'simples', name: 'Simples', stat: 'simples'},
    {id: 'serifada', name: 'Serifada', stat: 'serifada'},
    {id: 'classica', name: 'Clássica', stat: 'classica'},
    {id: 'none', name: 'Sem legenda', none: true},
  ],
  elements: [
    {
      id: 'tracking',
      name: 'Movimento de tracking',
      def: false,
      icon: '<svg viewBox="0 0 16 16"><path d="M2 5.6V3.4A1.4 1.4 0 013.4 2h2.2M10.4 2h2.2A1.4 1.4 0 0114 3.4v2.2M14 10.4v2.2a1.4 1.4 0 01-1.4 1.4h-2.2M5.6 14H3.4A1.4 1.4 0 012 12.6v-2.2" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/><circle cx="8" cy="8" r="2.1"/></svg>',
    },
    {
      id: 'zoomAuto',
      name: 'Automação de zoom in',
      def: true,
      icon: '<svg viewBox="0 0 16 16"><circle cx="7" cy="7" r="4.6" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M10.6 10.6L14 14" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" fill="none"/><path d="M7 5.1v3.8M5.1 7h3.8" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" fill="none"/></svg>',
    },
    {
      id: 'zoomCuts',
      name: 'Zoom in e out nos cortes',
      def: true,
      icon: '<svg viewBox="0 0 16 16"><rect x="1.2" y="3.4" width="6" height="9.2" rx="1.6" fill="none" stroke="currentColor" stroke-width="1.4"/><rect x="9.6" y="1.9" width="5.2" height="12.2" rx="1.6" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M8.4 8h.7" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/></svg>',
    },
    {
      id: 'flashCut',
      name: 'Flash na transição',
      def: false,
      icon: '<svg viewBox="0 0 16 16"><path d="M3 13.2L13 3.2" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" fill="none"/><path d="M6.6 14L9.4 11.2" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" fill="none" opacity=".55"/><path d="M6.6 4.8L3.8 2" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" fill="none" opacity=".55"/></svg>',
    },
    {
      id: 'musicAI',
      name: 'Trilha sonora com IA',
      // OFF by default, unlike the other two defaults-on. Those are free; this
      // is the only element in the catalog that needs an account. Pre-ticked, it
      // walked every first-time user into a signup they never asked for, at the
      // exact moment they expected a finished video. The checkbox is still right
      // there and says what it does — that is discovery enough.
      def: false,
      icon: '<svg viewBox="0 0 16 16"><path d="M12.6 1.6L6.9 3a.7.7 0 00-.55.68v5.6a2 2 0 101.35 1.9V5.9l4.4-1.05v2.9a2 2 0 101.35 1.9V2.3a.7.7 0 00-.85-.7z"/><path d="M2.4 2.2l.6 1.5 1.5.6-1.5.6-.6 1.5-.6-1.5-1.5-.6 1.5-.6z"/></svg>',
    },
  ],
};

/* ---------- caption previews: the template's animation, not an impression ----
 * Every number here is lifted from the render (Main.tsx Karaoke/Word and
 * StackedCaptions.tsx STACK_MIXED) and scaled by boxWidth/1080, so the preview
 * shows the real proportions, the real faces and the real motion. If the
 * template's caption look changes, change it HERE too — a preview that lies
 * about the style is worse than no preview.
 */
// The "Nenhum" preview. Deliberately not an empty box: an empty card reads as
// "still loading" next to five that render real type. A struck-through frame
// reads as a choice.
const NONE_MARK = '<svg viewBox="0 0 64 34" style="width:64px;height:34px">'
  + '<rect x="1" y="1" width="62" height="32" rx="5" fill="none" '
  + 'stroke="rgba(255,255,255,.22)" stroke-width="1.5" stroke-dasharray="4 3"/>'
  + '<path d="M14 24L50 10" stroke="rgba(255,255,255,.28)" stroke-width="1.5" '
  + 'stroke-linecap="round"/></svg>';

const CAP_TEXT = 'É assim que sua legenda irá aparecer';
const FPS_REF = 30; // the template's reference fps for frame-based timings

// cubic-bezier solver — the stacked style eases on bezier(.16,1,.3,1)
function bez(x1, y1, x2, y2) {
  const cx = 3 * x1, bx = 3 * (x2 - x1) - cx, ax = 1 - cx - bx;
  const cy = 3 * y1, by = 3 * (y2 - y1) - cy, ay = 1 - cy - by;
  const fx = (t) => ((ax * t + bx) * t + cx) * t;
  const dfx = (t) => (3 * ax * t + 2 * bx) * t + cx;
  return (x) => {
    let t = x;
    for (let i = 0; i < 6; i++) {
      const e = fx(t) - x;
      if (Math.abs(e) < 1e-4) break;
      const d = dfx(t);
      if (Math.abs(d) < 1e-6) break;
      t -= e / d;
    }
    return ((ay * t + by) * t + cy) * t;
  };
}
const easeOutCubic = (t) => 1 - Math.pow(1 - t, 3); // Easing.out(Easing.cubic)
const easeStack = bez(0.16, 1, 0.3, 1);
const clamp01 = (v) => (v < 0 ? 0 : v > 1 ? 1 : v);

let capAnims = []; // step(nowSeconds) per visible caption demo

// Karaoke: lines of ≤3 words (captions.maxWords), Poppins 900 white, each word
// rises 34px and fades in over 7 frames; the line is replaced by the next one.
function buildKaraokeDemo(host) {
  const s = host.clientWidth / 1080;
  host.innerHTML = '';
  const wrap = el('div', 'cap-demo', host);
  const words = CAP_TEXT.split(' ');
  const lines = [];
  for (let i = 0; i < words.length; i += 3) lines.push(words.slice(i, i + 3));

  const STEP = 0.26, ENTER = 7 / FPS_REF, HOLD = 0.6;
  const rise = 34 * s;
  const built = [];
  let t = 0;
  for (const ln of lines) {
    const box = el('div', 'kar-line', wrap);
    box.style.fontSize = `${61 * s}px`;
    const spans = ln.map((w) => {
      const sp = el('span', '', box);
      sp.textContent = w;
      sp.style.marginRight = `${18 * s}px`;
      return sp;
    });
    const start = t;
    t = start + (ln.length - 1) * STEP + ENTER + HOLD;
    built.push({ box, spans, start, end: t });
  }
  const cycle = t + 0.3;

  return (now) => {
    const p = now % cycle;
    for (const L of built) {
      const on = p >= L.start && p < L.end;
      L.box.style.display = on ? '' : 'none';
      if (!on) continue;
      L.spans.forEach((sp, j) => {
        const e = easeOutCubic(clamp01((p - (L.start + j * STEP)) / ENTER));
        sp.style.opacity = e;
        sp.style.translate = `0px ${((1 - e) * rise).toFixed(2)}px`;
      });
    }
  };
}

// Stacked: one cue, lines cycling the STACK_MIXED styles (bold-italic gradient →
// regular small → Playfair italic orange). Words rise 46px with a blur that
// resolves; the cue leaves with the blur_up exit.
const STK_LINES = [
  { words: ['É', 'assim'], style: 0 },
  { words: ['que', 'sua', 'legenda'], style: 1 },
  { words: ['irá', 'aparecer'], style: 2 },
];
function buildStackedDemo(host) {
  const s = host.clientWidth / 1080;
  host.innerHTML = '';
  const wrap = el('div', 'cap-demo', host);
  const cue = el('div', 'stk-cue', wrap);

  const STEP = 0.2, ENTER = 8 / FPS_REF, HOLD = 0.8, EXIT = 7 / FPS_REF;
  const rise = 46 * s, blurIn = 5 * s, upY = 55 * s, cueBlur = 14 * s;
  const shadow = `drop-shadow(0 ${(5 * s).toFixed(2)}px ${(9 * s).toFixed(2)}px rgba(0,0,0,0.5))`;
  const all = [];
  let idx = 0;
  for (const L of STK_LINES) {
    const row = el('div', 'stk-line', cue);
    let size = 69;
    if (L.style === 1) size = Math.round(size * 0.72);
    if (L.style === 2) size = Math.round(size * 0.95);
    row.style.fontSize = `${size * s}px`;
    L.words.forEach((w, i) => {
      // the face/gradient belongs to the WORD, like the template's `...ls` spread
      const sp = el('span', `s${L.style}`, row);
      sp.textContent = w + (i < L.words.length - 1 ? ' ' : '');
      all.push({ sp, start: idx * STEP });
      idx++;
    });
  }
  const exitStart = (idx - 1) * STEP + ENTER + HOLD;
  // short gap after the exit: side by side with the karaoke card, a preview that
  // sits blank for half a second reads as broken rather than as a cue boundary
  const cycle = exitStart + EXIT + 0.15;

  return (now) => {
    const p = now % cycle;
    const ex = clamp01((p - exitStart) / EXIT);
    cue.style.opacity = 1 - ex;
    cue.style.translate = `0px ${(-upY * ex).toFixed(2)}px`;
    cue.style.filter = ex > 0.02 ? `blur(${(cueBlur * ex).toFixed(2)}px)` : '';
    for (const w of all) {
      const e = easeStack(clamp01((p - w.start) / ENTER));
      const eb = (1 - e) * blurIn;
      w.sp.style.opacity = e;
      w.sp.style.translate = `0px ${((1 - e) * rise).toFixed(2)}px`;
      w.sp.style.filter = `${eb > 0.06 ? `blur(${eb.toFixed(2)}px) ` : ''}${shadow}`;
    }
  };
}

/* ---------- headline previews: the template's own hook styles ----------------
 * Same contract as the caption demos — these render what `HookInner` renders,
 * scaled from 1080-wide. The two-line break and the size fit run the SAME
 * algorithm as the template (balance by measured width, then fit to safeW), so
 * the preview shows the real break at the real size, not an approximation.
 * HL_STYLES exists on both sides; change one, change the other.
 */
const HEADLINE_TEXT = 'É assim que vai ficar a sua headline';
const HL_MIN = 28;
const HL_STYLES = {
  outline: { weights: [800, 800], cap: 51, safeW: 900, lh: 1.02 },
  card: { weights: [900, 900], cap: 46, safeW: 820, lh: 1.06 },
  realce: { weights: [900, 900], cap: 48, safeW: 830, lh: 1.04 },
  misto: { weights: [400, 900], cap: 55, safeW: 900, lh: 0.98 },
};

// Measured in RENDER units (1080-wide), scaled to the box only at the end — the
// template's letterSpacing is -1px at 1080, which is NOT proportional once the
// preview shrinks it, so measuring in preview px would break the fit.
let hlMeter = null;
function measureType(text, size, weight, family, tracking) {
  if (!text) return 0;
  if (!hlMeter) {
    hlMeter = document.createElement('span');
    hlMeter.style.cssText =
      'position:absolute;left:-9999px;top:0;visibility:hidden;white-space:pre;';
    document.body.appendChild(hlMeter);
  }
  hlMeter.style.fontFamily = family || "'Poppins',sans-serif";
  hlMeter.style.letterSpacing = `${tracking == null ? -1 : tracking}px`;
  hlMeter.style.fontSize = `${size}px`;
  hlMeter.style.fontWeight = String(weight);
  hlMeter.textContent = text;
  return hlMeter.offsetWidth;
}
const hlWidth = (text, size, weight) => measureType(text, size, weight);

// Balance by MEASURED width, not word count: "É assim que vai" and "ficar a sua
// headline" are 4 and 3 words but nearly the same width — counting words breaks
// the line in the wrong place.
function hlTwoLines(text, weights) {
  const words = text.trim().split(/\s+/).filter(Boolean);
  if (words.length < 2) return [words[0] || '', ''];
  let best = [words[0], words.slice(1).join(' ')];
  let bestDiff = Infinity;
  for (let i = 1; i < words.length; i++) {
    const a = words.slice(0, i).join(' ');
    const b = words.slice(i).join(' ');
    const d = Math.abs(hlWidth(a, 100, weights[0]) - hlWidth(b, 100, weights[1]));
    if (d < bestDiff) { bestDiff = d; best = [a, b]; }
  }
  return best;
}

function hlFit(lines, S) {
  const widest = (size) =>
    Math.max(hlWidth(lines[0], size, S.weights[0]), hlWidth(lines[1], size, S.weights[1]));
  let size = Math.floor((S.safeW / Math.max(1, widest(100))) * 100);
  size = Math.floor((S.safeW / Math.max(1, widest(size))) * size);
  return Math.max(HL_MIN, Math.min(size, S.cap));
}

function buildHeadlineDemo(host, styleId) {
  const s = host.clientWidth / 1080;
  const S = HL_STYLES[styleId];
  host.innerHTML = '';
  const wrap = el('div', 'cap-demo', host);
  const raw = styleId === 'card' ? HEADLINE_TEXT.toUpperCase() : HEADLINE_TEXT;
  const lines = hlTwoLines(raw, S.weights);
  const size = hlFit(lines, S) * s;
  const box = el('div', `hl-demo hl-${styleId}`, wrap);
  box.style.lineHeight = String(S.lh);
  box.style.letterSpacing = `${-1 * s}px`;

  if (styleId === 'realce') {
    for (const l of lines) {
      if (!l) continue;
      const b = el('div', 'hl-block', box);
      b.style.fontSize = `${size}px`;
      b.style.borderRadius = `${12 * s}px`;
      b.textContent = l;
    }
    return;
  }
  if (styleId === 'card') {
    box.style.borderRadius = `${24 * s}px`;
    box.style.padding = `${28 * s}px ${46 * s}px`;
  }
  if (styleId === 'outline') {
    box.style.webkitTextStroke = `${7 * s}px #000`;
  }
  lines.forEach((l, i) => {
    if (!l) return;
    const d = el('div', '', box);
    d.style.fontSize = `${size}px`;
    d.style.fontWeight = String(S.weights[i]);
    // var(), not a literal — an inline colour would beat the accent variable and
    // this preview would keep painting orange while the others followed the pick
    if (styleId === 'misto') d.style.color = i === 1 ? 'var(--hl-accent)' : '#fff';
    d.textContent = l;
  });
}

// Scatter ("disperso"): serif, lowercase, one word at a time, off-white with a
// slight darkening toward the baseline. Ordinary words FADE only — no movement;
// the one highlighted word resolves out of a blur and dissolves back into it.
// Mirrors ScatterCaptions.tsx: same line rules, same SPREAD, same hash.
const SCAT = { base: 58, hiScale: 1.62, gap: 12, spread: 0.45, safeW: 820 };
const scatHash = (n) => { const x = Math.sin(n * 127.1 + 311.7) * 43758.5453; return x - Math.floor(x); };

function buildScatterDemo(host) {
  const s = host.clientWidth / 1080;
  host.innerHTML = '';
  const wrap = el('div', 'cap-demo', host);
  const cue = el('div', 'scat-cue', wrap);

  const words = CAP_TEXT.toLowerCase().split(' ');
  // highlight = longest word of the cue, and only if it carries weight (>6)
  let hiIdx = -1, hiLen = 6;
  words.forEach((w, i) => { if (w.length > hiLen) { hiLen = w.length; hiIdx = i; } });

  // ragged lines of 3–4 words; the highlighted word takes a line of its own
  const lines = [];
  let line = [];
  words.forEach((w, i) => {
    if (i === hiIdx) {
      if (line.length) lines.push(line);
      lines.push([{ w, i, hi: true }]);
      line = [];
      return;
    }
    line.push({ w, i, hi: false });
    if (line.length >= (scatHash(31 + i) > 0.5 ? 4 : 3)) { lines.push(line); line = []; }
  });
  if (line.length) lines.push(line);

  const STEP = 0.22, ENTER = 7 / FPS_REF, HI_ENTER = 10 / FPS_REF, HOLD = 0.9, EXIT = 8 / FPS_REF;
  const all = [];
  lines.forEach((ln, li) => {
    const row = el('div', 'scat-line', cue);
    row.style.gap = `${SCAT.gap * s}px`;
    let w = 0;
    for (const it of ln) {
      const sp = el('span', it.hi ? 'hi' : '', row);
      sp.textContent = it.w;
      sp.style.fontSize = `${(it.hi ? SCAT.base * SCAT.hiScale : SCAT.base) * s}px`;
      all.push({ sp, start: it.i * STEP, hi: it.hi });
      w += sp.offsetWidth + SCAT.gap * s;
    }
    const room = Math.max(0, (SCAT.safeW * s - w) / 2) * SCAT.spread;
    row.style.translate = `${((scatHash(17 + li * 5 + 3) * 2 - 1) * room).toFixed(1)}px 0px`;
  });

  const exitStart = (words.length - 1) * STEP + ENTER + HOLD;
  const cycle = exitStart + EXIT + 0.35;
  const blurIn = 26 * s, blurOut = 30 * s;

  return (now) => {
    const p = now % cycle;
    const out = clamp01((p - exitStart) / EXIT);
    for (const w of all) {
      const t = easeOutCubic(clamp01((p - w.start) / (w.hi ? HI_ENTER : ENTER)));
      w.sp.style.opacity = t * (1 - out);
      if (w.hi) {
        const b = (1 - t) * blurIn + out * blurOut;
        w.sp.style.filter = b > 0.1 ? `blur(${b.toFixed(2)}px)` : '';
      }
    }
  };
}

/* ---------- the three STATIC caption styles ---------------------------------
 * No animation, so no entry in capAnims — built once and left alone. Mirrors
 * SIMPLE_VARIANTS in SimpleCaptions.tsx, including the rule that matters most:
 * lines are grouped by MEASURED WIDTH, capped at maxWords. That is why a long
 * word ends up alone and short ones ride together.
 */
const STATIC_VARIANTS = {
  simples: {family: "'Poppins',sans-serif", weight: 600, size: 66, maxWords: 3, lines: 1, sx: 0.9, sy: 0.9, tracking: -3, maxW: 860},
  serifada: {family: "'Libre Baskerville',serif", weight: 700, size: 67, maxWords: 3, lines: 1, sx: 1, sy: 1, tracking: -1, maxW: 860},
  classica: {family: "'Inter',sans-serif", weight: 500, size: 42, maxWords: 14, lines: 2, sx: 1, sy: 1, tracking: 0, maxW: 840},
};
const ORPHAN_PT = /^(o|a|os|as|e|é|de|do|da|em|no|na|um|uma|que|se|ao|à|por|com)$/i;

function buildStaticDemo(host, id) {
  const V = STATIC_VARIANTS[id];
  const s = host.clientWidth / 1080;
  host.innerHTML = '';
  const wrap = el('div', 'cap-demo', host);
  const words = CAP_TEXT.split(' ');
  const wOf = (ws) => measureType(ws.join(' '), V.size, V.weight, V.family, V.tracking) * V.sx;

  // the WHOLE sentence, cut into cues exactly as the render would
  const cues = [];
  let cur = [];
  for (const w of words) {
    const trial = [...cur, w];
    if (cur.length && (trial.length > V.maxWords || wOf(trial) > V.maxW * V.lines)) {
      cues.push(cur);
      cur = [w];
    } else {
      cur = trial;
    }
  }
  if (cur.length) cues.push(cur);

  const boxes = cues.map((cue) => {
    let lines = [cue];
    if (V.lines === 2 && cue.length > 1) {
      let best = 1, bestScore = Infinity;
      for (let i = 1; i < cue.length; i++) {
        const score = Math.abs(wOf(cue.slice(0, i)) - wOf(cue.slice(i))) + (ORPHAN_PT.test(cue[i - 1]) ? 200 : 0);
        if (score < bestScore) { bestScore = score; best = i; }
      }
      lines = [cue.slice(0, best), cue.slice(best)];
    }
    const box = el('div', 'stat-demo', wrap);
    box.style.fontFamily = V.family;
    box.style.fontWeight = String(V.weight);
    box.style.fontSize = `${V.size * s}px`;
    box.style.letterSpacing = `${V.tracking * s}px`;
    box.style.transform = V.sx === 1 && V.sy === 1 ? '' : `scale(${V.sx}, ${V.sy})`;
    for (const ln of lines) el('div', '', box).textContent = ln.join(' ');
    return box;
  });

  // A style with no animation still has a RHYTHM — the cues replacing each other
  // is what the viewer sees. So the card plays the whole sentence, cue by cue,
  // on hard cuts. A single-cue style (the two-line "classica" fits the sentence
  // whole) has nothing to step through and stays still.
  if (boxes.length < 2) return null;
  const HOLD = 0.95;
  const cycle = boxes.length * HOLD;
  return (now) => {
    const i = Math.floor((now % cycle) / HOLD);
    boxes.forEach((b, k) => { b.style.display = k === i ? '' : 'none'; });
  };
}

const CAP_BUILDERS = { karaoke: buildKaraokeDemo, stacked: buildStackedDemo, scatter: buildScatterDemo };

const LABEL_W = 48; // .track-label width (content x offset of lanes)
const MIN_SEG = 0.2; // s
const THUMB_EVERY = 2.0;

// ---------- state ----------
let S = {
  state: {}, // state.json
  rendered: [], // ranges as rendered (from edl.json) — the video's truth
  draft: [], // user-editable copy [{source,start,end,beat,removed,orig:{start,end}}]
  videoDuration: 0,
  fps: 24,
  captions: [], // grouped caption lines [{text,start,end}] (rendered space)
  rawWords: [], // captions.json word array with emphasized flags
  cues: [], // caption-cues.json stacked cues
  editData: null, // edit-data.json content (phase 2)
  insertsDraft: [], // editable inserts [{kind,label,start,end,ref,orig}]
  wave: null,
  thumbCount: 0,
  tab: 1,
  pps: 10, // px per second (zoom)
  minPps: 4,
  selected: -1, // selected clip index (draft)
  lastSig: '', // change detection
  savedPending: false,
  notes: [], // correction markers [{id,start,end,text}] — draft-timeline seconds
  pendingIn: null, // an IN is open, waiting for its OUT
  editingNote: null, // id of the note the editor is bound to
  style: null, // current picks {edit, captions, elements:{…}, note}
  jcut: null, // jcut_timeline from edl.json — real output positions per take
  clips: [], // batch clips from ClipForge state
  activeClipId: '', // selected clip_id
  applying: false, // NLE render in flight
  renderingMp4: false, // Fase 2 Remotion render in flight
  approving: false, // Approval request in flight
  autoSplitting: false, // Optional silence auto-split in flight
  addingAsset: false, // Adding B-roll / Behind asset
  previewForceLive: false, // Override rendered MP4 to preview live overlays
  jcutOpen: localStorage.getItem('clipforge.jcutOpen') === '1',
};

function defaultStyle() {
  const elements = {};
  for (const e of STYLE_CATALOG.elements) elements[e.id] = !!e.def;
  return {
    edit: STYLE_CATALOG.edits[0].id,
    headline: STYLE_CATALOG.headlines[0].id,
    captions: STYLE_CATALOG.captions[0].id,
    accent: ACCENT_DEFAULT,
    elements,
    note: '',
  };
}

const fmt = (t) => {
  if (!isFinite(t) || t < 0) t = 0;
  const m = Math.floor(t / 60);
  const s = t - m * 60;
  return `${m}:${s.toFixed(2).padStart(5, '0')}`;
};
const el = (tag, cls, parent) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (parent) parent.appendChild(e);
  return e;
};

// ---------- draft layout (output-timeline positions) ----------
/* Per-take J-cut geometry, in seconds. `lead` is how far the take's sound runs
 * ahead of its picture; `tail` is what was trimmed off its end. Both are fixed
 * frame counts, so they survive the user trimming a take in the UI. */
function jcutGeom(i) {
  if (S.draft.length !== S.rendered.length) {
    const d = S.draft[i];
    const ji = d && typeof d.jcutIdx === 'number' ? d.jcutIdx : -1;
    const j = ji >= 0 && S.jcut && S.jcut[ji];
    if (!j) return { lead: 0, tail: 0 };
    return {
      lead: d._splitSide === 'right' ? 0 : Math.max(0, (j.video_start_in_output || 0) - (j.audio_start_in_output || 0)),
      tail: d._splitSide === 'left' ? 0 : (j.tail_trim_frames || 0) / (S.fps || 30),
    };
  }
  const j = S.jcut && S.jcut[i];
  if (!j) return { lead: 0, tail: 0 };
  return {
    lead: Math.max(0, (j.video_start_in_output || 0) - (j.audio_start_in_output || 0)),
    tail: (j.tail_trim_frames || 0) / (S.fps || 30),
  };
}

/* The draft timeline has to model the J-cut, not just sum the ranges: a take's
 * picture is shorter than its range by the lead it gives up plus the tail it had
 * trimmed. Summing raw ranges made the ruler read 8.07s over a 7.60s render, and
 * every clip after the first sat late by the accumulated lead. Each item also
 * carries its AUDIO placement (aout/adur), which is what the A1/A2 lanes draw —
 * derived here so the lanes follow the user's trims instead of going stale. */
function draftLayout() {
  let t = 0;
  let at = 0;
  return S.draft.map((r, i) => {
    if (r.removed) return { ...r, out: t, dur: 0, aout: at, adur: 0 };
    const g = jcutGeom(i);
    const span = r.end - r.start;
    const adur = Math.max(0, span - g.tail);
    const dur = Math.max(0, adur - g.lead);
    const item = { ...r, out: t, dur, aout: Math.max(0, at - g.lead), adur, lead: g.lead };
    t += dur;
    at = item.aout + adur;
    return item;
  });
}
function renderedLayout() {
  // Under a J-cut the rendered positions come from render.py, not from summing
  // the ranges — the takes overlap in sound and the picture of each one starts
  // a few frames in. Summing here would place every clip after the first too late.
  if (S.jcut && S.jcut.length === S.rendered.length) {
    return S.rendered.map((r, i) => ({
      ...r,
      out: S.jcut[i].video_start_in_output,
      dur: S.jcut[i].video_duration,
    }));
  }
  let t = 0;
  return S.rendered.map((r) => {
    const dur = r.end - r.start;
    const item = { ...r, out: t, dur };
    t += dur;
    return item;
  });
}
const draftTotal = () => draftLayout().reduce((a, r) => a + r.dur, 0);

// draft time → rendered time (for scrubbing the old render while editing)
function draftToRendered(t) {
  const dl = draftLayout();
  const rl = renderedLayout();
  for (let i = dl.length - 1; i >= 0; i--) {
    const d = dl[i];
    if (d.removed || t < d.out) continue;
    const off = Math.min(t - d.out, (rl[i]?.dur ?? d.dur) - 0.02);
    return (rl[i]?.out ?? d.out) + Math.max(0, off);
  }
  return Math.min(t, S.videoDuration);
}
// rendered time → draft time (needle position during playback)
function renderedToDraft(t) {
  const dl = draftLayout();
  const rl = renderedLayout();
  for (let i = rl.length - 1; i >= 0; i--) {
    const r = rl[i];
    if (t < r.out) continue;
    if (dl[i]?.removed) return dl[i].out; // playing removed material → park at its slot
    const off = Math.min(t - r.out, dl[i]?.dur ?? r.dur);
    return (dl[i]?.out ?? r.out) + off;
  }
  return t;
}

// ---------- dirty tracking ----------
function edlDirty() {
  if (S.draft.length !== S.rendered.length) return true;
  return S.draft.some((r) => r._split || r.removed || r.start !== r.orig.start || r.end !== r.orig.end);
}
function insertsDirty() {
  return S.insertsDraft.some((c) => c.start !== c.orig.start || c.end !== c.orig.end);
}
function dirtyCount() {
  let n = S.draft.filter((r) => r._split || r.removed || r.start !== r.orig.start || r.end !== r.orig.end).length;
  n += S.insertsDraft.filter((c) => c.start !== c.orig.start || c.end !== c.orig.end).length;
  n += S.notes.length; // each correction marker is an unsaved adjustment too
  return n;
}
function refreshHeader() {
  const n = dirtyCount();
  const canApply = edlDirty() || insertsDirty();
  const hasFinal = Boolean(S.state.finalVideo && !S.state.finalStale);
  $('dirtyPill').classList.toggle('hidden', n === 0);
  $('dirtyCount').textContent = n;
  $('btnSave').classList.toggle('hidden', n === 0);
  $('btnDiscard').classList.toggle('hidden', n === 0);
  $('btnApplyNle').classList.toggle('hidden', !canApply);
  $('btnApplyNle').disabled = S.applying;
  $('btnApplyNle').textContent = S.applying ? 'Aplicando...' : 'Aplicar na Timeline';
  const btnAuto = $('btnAutoSplit');
  if (btnAuto) {
    btnAuto.classList.toggle('hidden', S.tab !== 1);
    btnAuto.disabled = S.autoSplitting || !S.draft.length;
    btnAuto.textContent = S.autoSplitting ? 'Analisando silêncios...' : '✂ Auto-cortar pausas';
  }
  const composer = $('insertComposer');
  if (composer) composer.classList.toggle('hidden', S.tab !== 2);
  const btnToggle = $('btnTogglePreview');
  if (btnToggle) {
    btnToggle.classList.toggle('hidden', !(S.tab === 2 && hasFinal));
    btnToggle.textContent = S.previewForceLive ? 'Ver MP4 Renderizado' : 'Prévia Ao Vivo';
  }
  const btnApprove = $('btnApproveClip');
  if (btnApprove) {
    const activeClip = (S.clips || []).find((c) => c.id === S.activeClipId);
    const isApproved = Boolean(activeClip && activeClip.human_decision === 'approved' && n === 0);
    btnApprove.classList.toggle('hidden', !S.activeClipId);
    btnApprove.classList.toggle('done', isApproved);
    btnApprove.disabled = S.approving;
    btnApprove.textContent = S.approving ? 'Aprovando...' : (isApproved ? '✓ Aprovado' : '✓ Aprovar Corte');
  }
  const btnRenderF2 = $('btnRenderFase2');
  if (btnRenderF2) {
    btnRenderF2.classList.toggle('hidden', S.tab !== 2);
    btnRenderF2.disabled = S.renderingMp4;
    btnRenderF2.textContent = S.renderingMp4 ? 'Renderizando MP4...' : (hasFinal ? 'Re-renderizar MP4' : 'Renderizar MP4');
  }
  const btnOpenMp4 = $('btnOpenMp4');
  if (btnOpenMp4) {
    btnOpenMp4.classList.toggle('hidden', !hasFinal);
    if (S.state.finalOutputPath) btnOpenMp4.title = `Salvo em: ${S.state.finalOutputPath}`;
  }
  $('savedPill').classList.toggle('hidden', !(S.savedPending && n === 0));
}

// ---------- data loading ----------
async function pollNow() {
  const res = await fetch('/api/state');
  const data = await res.json();
  S.lastSig = JSON.stringify([data.clipId, data.clips && data.clips.length, data.state, data.edl, data.mtimes, data.videoDuration]);
  await applyState(data);
}

async function poll() {
  try {
    const res = await fetch('/api/state');
    const data = await res.json();
    const sig = JSON.stringify([data.clipId, data.clips && data.clips.length, data.state, data.edl, data.mtimes, data.videoDuration]);
    if (sig !== S.lastSig) {
      const hadEdits = dirtyCount() > 0;
      if (!hadEdits) {
        S.lastSig = sig;
        await applyState(data);
      } else {
        toast('Novo estado disponível — salve ou descarte seus ajustes para atualizar', 4000);
      }
    }
  } catch (e) { /* server restarting; keep polling */ }
  setTimeout(poll, 2000);
}

async function applyState(data) {
  S.state = data.state || {};
  S.mtimes = data.mtimes || {};
  S.videoDuration = data.videoDuration || 0;
  S.fps = S.state.fps || 24;
  S.savedPending = !!data.hasPendingEdits;

  $('projectName').textContent = S.state.project || 'ClipForge Studio';
  $('stateMessage').textContent = S.state.message || '';

  S.clips = Array.isArray(data.clips) ? data.clips : [];
  S.activeClipId = data.clipId || S.state.clipId || (S.clips[0] && S.clips[0].id) || '';
  if (!S.state.finalVideo || S.state.finalStale) S.previewForceLive = false;
  const sel = $('clipSelector');
  if (sel) {
    sel.classList.toggle('hidden', S.clips.length === 0);
    sel.innerHTML = '';
    for (const c of S.clips) {
      const opt = document.createElement('option');
      opt.value = c.id;
      const preset = c.captionPreset ? ` · ${c.captionPreset}` : '';
      const dur = c.durationSec ? ` (${Number(c.durationSec).toFixed(1)}s)` : '';
      opt.textContent = `${c.title || c.id}${dur}${preset}`;
      if (c.id === S.activeClipId) opt.selected = true;
      sel.appendChild(opt);
    }
  }
  renderBatchBar();

  const ranges = (data.edl && data.edl.ranges) || [];
  // J-cut timeline, written by render.py. Under a J-cut the picture of every take
  // after the first starts a few frames into itself, so the rendered clip is
  // SHORTER than end-start and the takes do not simply abut. Without this the
  // filmstrip and the needle drift a little further at each junction.
  S.jcut = (data.edl && data.edl.jcut_timeline) || null;
  S.rendered = ranges.map((r) => ({ source: r.source, start: +r.start, end: +r.end, beat: r.beat || '' }));
  S.draft = S.rendered.map((r, idx) => ({ ...r, removed: false, orig: { start: r.start, end: r.end }, origIdx: idx, jcutIdx: idx }));
  S.selected = -1;

  // style picks: the skill's copy wins, so applying a change (or reopening the
  // session) shows what is actually rendered — not a stale local selection
  S.style = { ...defaultStyle(), ...(S.state.style || {}) };
  S.style.elements = { ...defaultStyle().elements, ...((S.state.style || {}).elements || {}) };
  $('setupNote').value = S.style.note || '';
  // the skill opened the gate → land the user on the Estilo tab
  if (S.state.awaitingStyle) S.tab = 'style';

  const hasVideo = S.videoDuration > 0;
  $('playerWrap').classList.toggle('hidden', !hasVideo);
  $('editorCol').classList.toggle('hidden', !hasVideo);

  if (hasVideo) {
    updateVideoSrc();
    loadWave();
    loadThumbsMeta();
  }

  // phase 2 data
  const tab2 = document.querySelector('[data-tab="2"]');
  tab2.disabled = (S.state.phase || 1) < 2;
  // Estilo opens when the catalog applies to this job: the skill asked for a
  // pick, or one is already recorded. Before that there is nothing to choose.
  const tabS = document.querySelector('[data-tab="style"]');
  tabS.disabled = !S.state.awaitingStyle && !S.state.style;
  if (tabS.disabled && S.tab === 'style') S.tab = 1;
  document.querySelectorAll('.tab').forEach((x) => {
    x.classList.toggle('active', String(x.dataset.tab) === String(S.tab));
  });
  S.captions = [];
  S.rawWords = [];
  S.cues = [];
  S.editData = null;
  S.insertsDraft = [];
  if ((S.state.phase || 1) >= 2) {
    if (S.state.captions) {
      try {
        const caps = await (await fetch(`/media/${S.state.captions}?v=${Date.now()}`)).json();
        S.rawWords = Array.isArray(caps) ? caps : [];
        S.captions = groupCaptions(S.rawWords);
      } catch (e) { /* absent yet */ }
    }
    try {
      const cuePath = S.state.cues || 'caption-cues.json';
      const cuesData = await (await fetch(`/media/${cuePath}?v=${Date.now()}`)).json();
      S.cues = Array.isArray(cuesData) ? cuesData : [];
    } catch (e) { /* optional */ }
    if (S.state.editData) {
      try {
        S.editData = await (await fetch(`/media/${S.state.editData}?v=${Date.now()}`)).json();
        buildInsertsDraft();
      } catch (e) { /* absent yet */ }
    }
  }

  fitZoom();
  applyOrientation();
  renderAll();
  renderSetup();
  renderManualAssets();
  refreshHeader();
  updateLiveShortformPreview();
}

function renderBatchBar() {
  const bar = $('batchBar');
  if (!bar) return;
  const clips = S.clips || [];
  bar.classList.toggle('hidden', clips.length === 0);
  if (!clips.length) {
    bar.innerHTML = '';
    return;
  }
  bar.innerHTML = '';
  for (const c of clips) {
    const card = el('button', `batch-card${c.id === S.activeClipId ? ' active' : ''}`, bar);
    card.type = 'button';
    card.dataset.clipId = c.id;
    const dur = c.durationSec ? `${Number(c.durationSec).toFixed(1)}s` : '—';
    const takes = c.takes_count > 1 ? ` · ${c.takes_count} takes` : '';
    const preset = (c.shortform_style && c.shortform_style.captions) || c.captionPreset || 'padrão';
    const statusCls = c.final_video_available && c.render_status === 'passed'
      ? 'ready'
      : (c.human_decision === 'approved' ? 'approved' : '');
    const statusText = c.final_video_available && c.render_status === 'passed'
      ? 'MP4 Pronto'
      : (c.human_decision === 'approved' ? '✓ Aprovado' : 'Pendente');
    const notesBadge = c.nle_notes_count > 0 ? `<span class="batch-badge notes">${c.nle_notes_count} nota(s)</span>` : '';
    card.innerHTML = `
      <span class="batch-title">${c.title || c.id}</span>
      <span class="batch-meta">${dur}${takes} · ${preset}</span>
      <span class="batch-badge ${statusCls}">${statusText}</span>
      ${notesBadge}
    `;
    card.addEventListener('click', () => selectClipById(c.id));
  }
}

function renderManualAssets() {
  const host = $('manualAssetList');
  if (!host) return;
  host.innerHTML = '';
  const ed = S.editData || {};
  const entries = [];
  (ed.inserts || []).forEach((it) => {
    if (String(it.ref || '').startsWith('manual-')) entries.push({ ref: it.ref, kind: 'Insert', t: it.start, label: it.label || (it.src || '').split('/').pop() });
  });
  (ed.behind || []).forEach((it) => {
    if (String(it.ref || '').startsWith('manual-')) {
      const txt = it.kind === 'words' ? (it.words || []).join(' ') : (it.src || '').split('/').pop();
      entries.push({ ref: it.ref, kind: 'Atrás', t: it.start, label: txt });
    }
  });
  (ed.splitInserts || []).forEach((it) => {
    if (String(it.ref || '').startsWith('manual-')) entries.push({ ref: it.ref, kind: 'Split', t: it.start, label: it.label || (it.src || '').split('/').pop() });
  });
  (ed.splitVideos || []).forEach((it) => {
    if (String(it.ref || '').startsWith('manual-')) entries.push({ ref: it.ref, kind: 'Split Vídeo', t: it.start, label: it.label || (it.src || '').split('/').pop() });
  });
  for (const item of entries) {
    const pill = el('span', 'manual-pill', host);
    const txt = document.createElement('span');
    txt.textContent = `${item.kind} @ ${Number(item.t || 0).toFixed(1)}s: ${item.label || item.ref}`;
    const rm = document.createElement('button');
    rm.type = 'button';
    rm.textContent = '×';
    rm.title = 'Remover camada';
    rm.addEventListener('click', async () => {
      const res = await fetch('/api/remove-visual-asset', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ clip_id: S.activeClipId, ref: item.ref }),
      });
      if ((await res.json()).ok) {
        S.lastSig = '';
        await pollNow();
        toast('Camada removida', 1800);
      }
    });
    pill.appendChild(txt);
    pill.appendChild(rm);
  }
}

// Fase 1 plays the clean cut; Fase 2 plays the Phase-2 render (state.finalVideo)
// when it is fresh and live preview isn't forced. Keeps the playback position.
function updateVideoSrc() {
  const useFinal = Boolean(S.tab === 2 && S.state.finalVideo && !S.state.finalStale && !S.previewForceLive);
  const rel = useFinal ? S.state.finalVideo : (S.state.video || 'cut.mp4');
  // The final video lives next to the sources (../<pasta>_final.mp4), outside
  // edit/ — served by its own route, since the browser collapses "/media/../".
  const v = useFinal ? ((S.mtimes && S.mtimes.finalVideo) || 0) : ((S.mtimes && S.mtimes.video) || 0);
  const vsrc = rel.startsWith('../') ? `/final?v=${v}` : `/media/${rel}?v=${v}`;
  if (video.dataset.src === vsrc) return;
  const t = video.currentTime;
  const wasPlaying = !video.paused && !video.ended;
  video.dataset.src = vsrc;
  video.src = vsrc;
  video.currentTime = t;
  if (wasPlaying) video.play();
}

function groupCaptions(caps) {
  // mirror the template: lines of ≤3 words, break on punctuation
  const lines = [];
  let cur = [];
  for (const w of caps) {
    cur.push(w);
    if (cur.length >= 3 || /[.,!?…]$/.test(w.text)) { lines.push(cur); cur = []; }
  }
  if (cur.length) lines.push(cur);
  return lines.map((line) => ({
    text: line.map((w) => w.text.replace(/[.,!?…]+$/, '')).join(' '),
    start: line[0].startMs / 1000,
    end: line[line.length - 1].endMs / 1000,
  }));
}

function buildInsertsDraft() {
  const d = S.editData;
  const list = [];
  if (d.hook && d.hook.enabled) {
    list.push({ kind: 'hook', label: `HOOK — ${(d.hook.lines || []).join(' / ')}`, start: 0, end: d.hook.endSec || 4 });
  }
  (d.inserts || []).forEach((it, i) => {
    list.push({ kind: 'insert', label: (it.src || '').split('/').pop(), start: +it.start, end: +it.end, ref: i });
  });
  // split-layout images (CustomGraphics reads the same array) — they are images
  // like any other insert, so they belong on the image track, not in code
  (d.splitInserts || []).forEach((it, i) => {
    list.push({
      kind: 'split',
      label: it.label || (it.src || '').split('/').pop(),
      start: +it.start, end: +it.end, ref: i,
    });
  });
  // split-layout VIDEO bands — same seam and geometry as splitInserts, but the
  // band plays a clip (generated b-roll, screen capture). Its own array because
  // the renderer mounts it with a different component; on the timeline it is an
  // image-track element like any other.
  (d.splitVideos || []).forEach((it, i) => {
    list.push({
      kind: 'splitvideo',
      label: it.label || (it.src || '').split('/').pop(),
      start: +it.start, end: +it.end, ref: i,
    });
  });
  (d.behind || []).forEach((b, i) => {
    const labelTxt = (b.words || []).map((w) => (typeof w === 'string' ? w : (w.t || ''))).filter(Boolean).join(' ');
    list.push({ kind: 'behind', label: `BEHIND ${b.kind !== 'image' ? labelTxt : (b.src || '').split('/').pop()}`, start: +b.start, end: +b.start + +b.dur, ref: i });
  });
  // held single words in the caption's own visual language (a keyword the viewer
  // must type, an emphasis beat) — text, so they ride the text track next to the
  // hook rather than the image track
  (d.wordAccents || []).forEach((w, i) => {
    list.push({ kind: 'word', label: w.text, start: +w.start, end: +w.end, ref: i });
  });
  // bespoke scenes (src/cenas/*.tsx) declare their window here, so the user can
  // see and retime them like any insert — code never hides a graphic's timing
  (d.cenas || []).forEach((c, i) => {
    list.push({ kind: 'cena', label: `CENA ${c.nome || i + 1}`, start: +c.start, end: +c.end, ref: i });
  });
  S.insertsDraft = list.map((c) => ({ ...c, orig: { start: c.start, end: c.end } }));
}

async function loadWave() {
  try {
    S.wave = await (await fetch('/gen/waveform.json')).json();
    drawWave();
  } catch (e) { S.wave = null; }
}
async function loadThumbsMeta() {
  try {
    const meta = await (await fetch('/gen/thumbs/meta.json')).json();
    S.thumbCount = meta.count || 0;
    renderClips();
  } catch (e) { S.thumbCount = 0; }
}

// ---------- zoom / layout ----------
function contentWidth() { return LABEL_W + Math.max(draftTotal(), S.videoDuration, 1) * S.pps + 14; }
function fitZoom() {
  const avail = panel.clientWidth - LABEL_W - 40;
  const total = Math.max(draftTotal(), S.videoDuration, 1);
  S.minPps = Math.max(1, avail / total);
  S.pps = S.minPps;
  $('zoom').value = 0;
}
const MAX_PPS = 200;

// Zoom keeping `t` (seconds) parked at `anchorX` (px from the panel's left edge).
function applyZoom(pps, t, anchorX) {
  S.pps = Math.min(MAX_PPS, Math.max(S.minPps, pps));
  const span = Math.log(MAX_PPS / S.minPps);
  $('zoom').value = span > 0 ? Math.round((100 * Math.log(S.pps / S.minPps)) / span) : 0;
  renderAll();
  panel.scrollLeft = Math.max(0, LABEL_W + t * S.pps - anchorX);
  drawRuler();
  drawWave();
  positionNeedle();
}

// Trackpad pinch arrives as a wheel event with ctrlKey set. Anchored on the
// pointer (a direct gesture zooms where the fingers are); the slider stays
// anchored on the needle.
panel.addEventListener('wheel', (e) => {
  if (!e.ctrlKey) return; // plain two-finger scrolling stays untouched
  e.preventDefault();
  const pr = panel.getBoundingClientRect();
  const anchorX = e.clientX - pr.left;
  const t = (panel.scrollLeft + anchorX - LABEL_W) / S.pps;
  applyZoom(S.pps * Math.exp(-e.deltaY * 0.01), Math.max(0, t), anchorX);
}, { passive: false });

function setZoom(v) { // slider 0..100 → minPps..200, anchored on the needle
  const t = renderedToDraft(video.currentTime || 0);
  // viewport x of the needle before the zoom; if it is off-screen, pull it to
  // the middle so zooming always lands on the playhead the user is looking at
  const xBefore = LABEL_W + t * S.pps - panel.scrollLeft;
  const visible = xBefore >= LABEL_W && xBefore <= panel.clientWidth;
  const anchor = visible ? xBefore : LABEL_W + (panel.clientWidth - LABEL_W) / 2;
  applyZoom(S.minPps * Math.pow(MAX_PPS / S.minPps, v / 100), t, anchor);
}

// Lanes are clipped at the gutter (and the divider is positioned) by a
// scroll-driven CSS timeline, so both stay pinned to scrollLeft with zero lag.
// All JS has to publish is the scroll RANGE, which only changes on zoom/resize.
function updateScrollRange() {
  const max = Math.max(0, panel.scrollWidth - panel.clientWidth);
  timelineEl.style.setProperty('--max-scroll', `${max}px`);
}

// ---------- rendering ----------
function renderAll() {
  timelineEl.style.width = `${contentWidth()}px`;
  renderClips();
  renderJcutAudio();
  renderChips();
  renderNotes();
  drawRuler();
  drawWave();
  updateScrollRange();
  positionNeedle();
}

// ---------- correction markers ----------
function renderNotes() {
  const lane = $('laneNotes');
  lane.innerHTML = '';
  for (const n of S.notes) {
    const chip = el('div', 'note-chip', lane);
    chip.style.left = `${n.start * S.pps}px`;
    chip.style.width = `${Math.max((n.end - n.start) * S.pps, 10)}px`;
    chip.textContent = n.text || '(sem descrição)';
    chip.title = `${fmt(n.start)} → ${fmt(n.end)}\n${n.text || ''}\n\nclique para editar`;
    chip.dataset.id = n.id;
  }
  if (S.pendingIn != null) {
    const p = el('div', 'note-pending', lane);
    p.style.left = `${S.pendingIn * S.pps}px`;
  }
  const btn = $('btnMark');
  btn.classList.toggle('armed', S.pendingIn != null);
  $('markText').textContent = S.pendingIn != null ? 'OUT' : 'IN';
}

function toggleMark() {
  const t = renderedToDraft(video.currentTime || 0);
  if (S.pendingIn == null) {
    S.pendingIn = t;
    renderNotes();
    toast('IN marcado — leve a agulha ao fim do trecho e marque o OUT', 2600);
    return;
  }
  const start = Math.min(S.pendingIn, t);
  const end = Math.max(S.pendingIn, t);
  if (end - start < 0.05) {
    toast('Trecho curto demais — afaste a agulha do IN', 2200);
    return;
  }
  S.pendingIn = null;
  const note = { id: `n${Date.now()}`, start, end, text: '' };
  S.notes.push(note);
  S.notes.sort((a, b) => a.start - b.start);
  renderNotes();
  openNoteEditor(note.id, true);
}

function openNoteEditor(id, isNew) {
  const n = S.notes.find((x) => x.id === id);
  if (!n) return;
  S.editingNote = id;
  $('noteRange').textContent = `${fmt(n.start)} → ${fmt(n.end)}`;
  $('noteText').value = n.text || '';
  $('noteDelete').classList.toggle('hidden', !!isNew);
  // centred over the timeline (where the user's eyes are), then clamped so a
  // short timeline panel cannot push the editor off-screen
  const ed = $('noteEditor');
  ed.classList.remove('hidden');
  const p = panel.getBoundingClientRect();
  const h = ed.offsetHeight;
  const w = ed.offsetWidth;
  const cy = Math.min(
    Math.max(p.top + p.height / 2, h / 2 + 12),
    window.innerHeight - h / 2 - 12,
  );
  const cx = Math.min(Math.max(p.left + p.width / 2, w / 2 + 12), window.innerWidth - w / 2 - 12);
  ed.style.left = `${cx}px`;
  ed.style.top = `${cy}px`;
  $('noteText').focus();
}

function closeNoteEditor() {
  // a brand-new marker with no text is not worth keeping
  const n = S.notes.find((x) => x.id === S.editingNote);
  if (n && !n.text.trim()) S.notes = S.notes.filter((x) => x.id !== n.id);
  S.editingNote = null;
  $('noteEditor').classList.add('hidden');
  renderNotes();
  refreshHeader();
}

// ---------- style setup ----------
const styleName = (group, id) => (STYLE_CATALOG[group].find((o) => o.id === id) || {}).name || '—';
// the accent is a free colour, not a named entry in a list — it names itself
const accentName = (hex) => String(hex || ACCENT_DEFAULT).toUpperCase();
const normHex = (v) => {
  let s = String(v || '').trim().replace(/^#/, '');
  if (/^[0-9a-f]{3}$/i.test(s)) s = s.split('').map((c) => c + c).join(''); // #abc → #aabbcc
  return /^[0-9a-f]{6}$/i.test(s) ? `#${s.toLowerCase()}` : null;
};

/* Which styles actually paint the accent. Kept as data because the honest UI
 * note depends on it: with `karaoke` + `outline` picked, nothing on screen uses
 * the colour, and saying so beats letting the user wonder why the previews did
 * not move. Mirrors the template — update both together. */
const ACCENT_USERS = {headlines: ['realce', 'misto'], captions: ['stacked']};
const ACCENT_DEFAULT = '#ff5200';

function applyAccent() {
  $('styleSetup').style.setProperty('--hl-accent', S.style.accent || ACCENT_DEFAULT);
}

/* One spectral swatch (the OS picker) plus a hex field — no preset row. A grid of
 * canned colours competes with the style cards for attention and still never has
 * the brand colour the user actually wants. */
function renderAccents() {
  const host = $('optAccent');
  host.innerHTML = '';
  const cur = normHex(S.style.accent) || ACCENT_DEFAULT;

  const custom = el('label', 'swatch custom', host);
  custom.title = 'Escolher cor';
  custom.style.setProperty('--swatch-fill', cur);
  const inp = el('input', '', custom);
  inp.type = 'color';
  inp.value = cur;

  const field = el('div', 'hex-field', host);
  el('span', 'hex-hash', field).textContent = '#';
  const hex = el('input', 'hex-input', field);
  hex.type = 'text';
  hex.spellcheck = false;
  hex.maxLength = 7;
  hex.value = cur.slice(1).toUpperCase();
  hex.setAttribute('aria-label', 'Cor de destaque em hexadecimal');

  const commit = (v, {fromHexField} = {}) => {
    const n = normHex(v);
    if (!n) return false;
    S.style.accent = n;
    custom.style.setProperty('--swatch-fill', n);
    inp.value = n;
    if (!fromHexField) hex.value = n.slice(1).toUpperCase();
    applyAccent();   // live — no full rebuild, so dragging the picker stays smooth
    updateAccentNote();
    updateSummary();
    return true;
  };

  inp.addEventListener('input', () => commit(inp.value));
  // typing: accept as soon as it parses, but never fight the user mid-keystroke
  hex.addEventListener('input', () => {
    field.classList.toggle('bad', !normHex(hex.value) && hex.value.trim() !== '');
    commit(hex.value, {fromHexField: true});
  });
  // leaving an unparseable value snaps back rather than silently keeping the old
  // colour behind text that says something else
  hex.addEventListener('blur', () => {
    field.classList.remove('bad');
    hex.value = (normHex(S.style.accent) || ACCENT_DEFAULT).slice(1).toUpperCase();
  });
  hex.addEventListener('keydown', (e) => { if (e.key === 'Enter') hex.blur(); });

  updateAccentNote();
}

const accentUsed = () =>
  ACCENT_USERS.headlines.includes(S.style.headline)
  || ACCENT_USERS.captions.includes(S.style.captions);

function updateAccentNote() {
  const where = [
    ACCENT_USERS.headlines.includes(S.style.headline) && 'na headline',
    ACCENT_USERS.captions.includes(S.style.captions) && 'na legenda',
  ].filter(Boolean);
  $('accentNote').textContent = where.length
    ? `aplicada ${where.join(' e ')}`
    : 'os estilos escolhidos não usam destaque';
}

/* Separate from renderSetup so the live colour drag can refresh it without
 * rebuilding every demo. Skipping it there left the footer naming the previous
 * colour while the previews already showed the new one. */
function updateSummary() {
  const on = STYLE_CATALOG.elements.filter((e) => S.style.elements[e.id]);
  const accentBit = accentUsed() ? ` · destaque ${accentName(S.style.accent)}` : '';
  $('setupSummary').textContent =
    `${styleName('edits', S.style.edit)} · headline ${styleName('headlines', S.style.headline)}` +
    ` · legenda ${styleName('captions', S.style.captions)}${accentBit} · ` +
    (on.length ? on.map((e) => e.name).join(', ') : 'sem elementos extras');
}

// The Estilo tab. It sits BETWEEN the phases and is always reachable once the
// catalog applies to this job: changing the caption style after Fase 2 exists,
// or ticking one more element and re-rendering, is normal editing — not a
// decision the user gets exactly one shot at.
let wasShowing = false; // gate was up on the previous render (for the re-fit)

function renderSetup() {
  const show = S.tab === 'style';
  $('styleSetup').classList.toggle('hidden', !show);
  const hasVideo = S.videoDuration > 0;
  $('stage').classList.toggle('hidden', show || !hasVideo);
  $('emptyState').classList.toggle('hidden', hasVideo || show);

  if (!show) {
    capAnims = []; // stop stepping demos that are not on screen
    // the timeline was display:none while the tab was up, so its panel had no
    // width to fit against — re-fit once it is back on screen
    if (wasShowing && hasVideo) requestAnimationFrame(() => { fitZoom(); renderAll(); });
    wasShowing = false;
    return;
  }
  if (!wasShowing) $('styleSetup').scrollTop = 0; // open at the top, always
  wasShowing = true;

  $('setupGo').textContent = S.state.awaitingStyle
    ? 'Confirmar e visualizar Fase 2'
    : 'Aplicar e visualizar Fase 2';

  capAnims = [];
  const radios = (host, group, chosen) => {
    const opts = STYLE_CATALOG[group];
    host.innerHTML = '';
    for (const o of opts) {
      const card = el('div', `opt${o.id === chosen ? ' on' : ''}`, host);
      card.dataset.group = group;
      card.dataset.id = o.id;
      // headline previews are two short lines — they do not need the caption
      // box's height, and with four groups on one screen that height is scarce
      const kind = o.mock ? 'frame' : (o.hl || o.hlbox) ? 'cap hlbox' : 'cap';
      const prev = el('div', `opt-preview ${kind}`, card);
      if (o.demo) capAnims.push(CAP_BUILDERS[o.demo](prev));
      else if (o.hl) buildHeadlineDemo(prev, o.hl);
      else if (o.stat) {
        const step = buildStaticDemo(prev, o.stat);
        if (step) capAnims.push(step);
      }
      else if (o.none) prev.innerHTML = NONE_MARK;
      else prev.innerHTML = o.mock || '';
      // Only the abstract mockups get a title. A card that renders the real
      // caption or the real headline is already labelled — by itself.
      if (o.mock || o.none) el('div', 'opt-name', card).textContent = o.name;
      el('div', 'opt-mark', card);
    }
    // the ghost only earns its space where there is a single option to explain
    if (opts.length < 2) el('div', 'opt ghost', host).textContent = 'mais estilos em breve';
  };
  // set BEFORE the demos are built: buildHeadlineDemo reads the accent through
  // var(), so the variable has to be in place when the previews first paint
  applyAccent();

  radios($('optEdit'), 'edits', S.style.edit);
  radios($('optHeadline'), 'headlines', S.style.headline);
  radios($('optCaptions'), 'captions', S.style.captions);
  renderAccents();

  const host = $('optElements');
  host.innerHTML = '';
  for (const e of STYLE_CATALOG.elements) {
    const on = !!S.style.elements[e.id];
    const row = el('div', `chk${on ? ' on' : ''}`, host);
    row.dataset.id = e.id;
    el('div', 'chk-box', row);
    el('div', 'chk-ico', row).innerHTML = e.icon || '';
    el('div', 'chk-name', row).textContent = e.name;
  }

  updateSummary();
}

$('styleSetup').addEventListener('click', (e) => {
  // the accent controls manage themselves (live, no rebuild) — keep the card
  // handler off them, or a click in the hex field would count as a style pick
  if (e.target.closest('#optAccent')) return;
  const opt = e.target.closest('.opt:not(.ghost)');
  if (opt) {
    const key = {edits: 'edit', headlines: 'headline', captions: 'captions'}[opt.dataset.group];
    S.style[key] = opt.dataset.id;
    renderSetup();
    return;
  }
  const chk = e.target.closest('.chk');
  if (chk) {
    S.style.elements[chk.dataset.id] = !S.style.elements[chk.dataset.id];
    renderSetup();
  }
});

$('setupGo').addEventListener('click', async () => {
  S.style.note = $('setupNote').value.trim();
  const rerender = !S.state.awaitingStyle;
  const payload = {
    // a save with Fase 2 already on disk is a RE-RENDER request, not a first
    // pick — the skill has to know which of the two it is looking at
    type: 'style-setup',
    clip_id: S.activeClipId,
    rerender,
    edit: S.style.edit,
    editName: styleName('edits', S.style.edit),
    headline: S.style.headline,
    headlineName: styleName('headlines', S.style.headline),
    captions: S.style.captions,
    captionsName: styleName('captions', S.style.captions),
    accent: S.style.accent,
    accentName: accentName(S.style.accent),
    // whether the picked styles actually paint it — so the skill does not go
    // hunting for an accent in a look that has none
    accentUsed: accentUsed(),
    elements: { ...S.style.elements },
    elementNames: STYLE_CATALOG.elements
      .filter((e) => S.style.elements[e.id])
      .map((e) => e.name),
    note: S.style.note,
  };
  const res = await fetch('/api/save', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if ((await res.json()).ok) {
    try {
      const appRes = await fetch('/api/apply-style', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const appData = await appRes.json();
      if (appData && appData.state) {
        S.lastSig = '';
        await pollNow();
      }
    } catch (e) { /* fallback: preview_style.json already saved */ }
    S.savedPending = false;
    S.tab = 2;
    document.querySelectorAll('.tab').forEach((t) => t.classList.toggle('active', String(t.dataset.tab) === '2'));
    applyOrientation();
    updateVideoSrc();
    renderAll();
    renderSetup();
    refreshHeader();
    updateLiveShortformPreview();
    toast('Estilo aplicado — prévia 9:16 ativa na Fase 2!', 2600);
  } else {
    toast('Erro ao enviar — o servidor está de pé?', 4000);
  }
});

function renderClips() {
  laneVideo.innerHTML = '';
  const dl = draftLayout();
  const rl = renderedLayout();
  const editable = S.tab === 1;
  dl.forEach((r, i) => {
    if (r.removed && r.dur === 0) {
      // removed: show a slim ghost at its slot
      const g = el('div', 'clip removed', laneVideo);
      g.style.left = `${r.out * S.pps}px`;
      g.style.width = `${Math.max((r.orig.end - r.orig.start) * S.pps * 0.4, 34)}px`;
      g.dataset.i = i;
      g.title = 'clique e pressione delete para restaurar';
      return;
    }
    const c = el('div', 'clip', laneVideo);
    c.style.left = `${r.out * S.pps}px`;
    c.style.width = `${Math.max(r.dur * S.pps, 8)}px`;
    c.dataset.i = i;
    if (i === S.selected) c.classList.add('selected');
    if (r.start !== r.orig.start || r.end !== r.orig.end) c.classList.add('dirty');

    // filmstrip from the rendered cut
    const srcIdx = typeof r.origIdx === 'number' ? r.origIdx : i;
    const refRl = rl[srcIdx];
    const refOrig = S.rendered[srcIdx];
    if (S.thumbCount > 0 && refRl) {
      const strip = el('div', 'thumbs', c);
      const splitShift = refOrig ? Math.max(0, r.start - refOrig.start) : 0;
      const first = Math.floor((refRl.out + splitShift) / THUMB_EVERY);
      const n = Math.ceil(r.dur / THUMB_EVERY) + 1;
      for (let k = 0; k < n; k++) {
        const idx = first + k + 1; // ffmpeg %04d is 1-based
        if (idx > S.thumbCount) break;
        const img = el('img', '', strip);
        img.src = `/gen/thumbs/${String(idx).padStart(4, '0')}.jpg`;
        img.style.width = `${THUMB_EVERY * S.pps}px`;
        img.style.objectFit = 'cover';
      }
    }
    const lab = el('div', 'clip-label', c);
    lab.textContent = `${r.beat || r.source} `;
    const dur = el('div', 'clip-dur', c);
    dur.textContent = `${r.dur.toFixed(2)}s`;

    if (editable) {
      el('div', 'handle l', c).dataset.i = i;
      el('div', 'handle r', c).dataset.i = i;
    }
  });
}

/* J-cut audio lanes.
 * The point is legibility, not decoration: on one lane an overlap is invisible,
 * because two blocks that overlap in time just look like one continuous block.
 * Alternating takes across A1/A2 is what makes the "J" readable — exactly how it
 * reads in a video editor's timeline. The overlap itself gets a marker on the incoming block, so
 * the user can see how many frames of voice arrive before the picture.
 */
function renderJcutAudio() {
  const t1 = $('trkAudioA1'), t2 = $('trkAudioA2');
  const l1 = $('laneAudioA1'), l2 = $('laneAudioA2');
  const btn = $('jcutToggle');
  l1.innerHTML = ''; l2.innerHTML = '';

  const has = !!(S.jcut && S.jcut.length && S.tab !== 'style');
  // the caret only appears when there is a J-cut to expand; otherwise the chip
  // stays an ordinary track icon
  btn.classList.toggle('disclose', has);
  btn.disabled = !has;
  btn.setAttribute('aria-expanded', String(has && S.jcutOpen));
  btn.title = !has ? 'Áudio (mix)'
    : S.jcutOpen ? 'Áudio (mix) — recolher as faixas do J-cut (A1/A2)'
                 : 'Áudio (mix) — expandir as faixas do J-cut (A1/A2)';

  const on = has && S.jcutOpen;
  t1.classList.toggle('hidden', !on);
  t2.classList.toggle('hidden', !on);
  if (!on) return;

  // drawn off the DRAFT layout so the blocks move with the user's trims
  draftLayout().forEach((r, i) => {
    if (r.removed && r.adur === 0) return;
    const lane = i % 2 === 0 ? l1 : l2;
    const b = el('div', 'ablock', lane);
    b.style.left = `${r.aout * S.pps}px`;
    b.style.width = `${Math.max(r.adur * S.pps, 6)}px`;
    el('div', 'ablock-label', b).textContent = r.beat || r.source || '';

    // the lead: sound already playing while the previous take is still on screen
    if (r.lead > 1e-6) {
      const ov = el('div', 'ablock-lead', b);
      ov.style.width = `${r.lead * S.pps}px`;
    }
    const tf = (S.jcut[i] || {}).tail_trim_frames || 0;
    let tip = `${r.beat || r.source}\náudio ${r.adur.toFixed(2)}s`;
    if (r.lead > 1e-6) {
      tip += `\nJ-cut: ${Math.round(r.lead * S.fps)}f (${Math.round(r.lead * 1000)}ms) `
           + 'de voz antes da imagem';
    }
    if (tf) tip += `\ncauda aparada ${tf}f`;
    b.title = tip;
  });
}

function renderChips() {
  const phase2 = S.tab === 2;
  $('trkCaptions').classList.toggle('hidden', !phase2);
  insertTracksEl.classList.toggle('hidden', !phase2);
  insertTracksEl.innerHTML = '';
  if (!phase2) return;

  laneCaptions.innerHTML = '';
  for (const c of S.captions) {
    const start = renderedToDraft(c.start);
    const end = renderedToDraft(c.end);
    const chip = el('div', 'chip caption', laneCaptions);
    chip.style.left = `${start * S.pps}px`;
    chip.style.width = `${Math.max((end - start) * S.pps, 6)}px`;
    chip.textContent = c.text;
    chip.title = c.text;
  }

  // TEXT and IMAGE get their own tracks — a headline and a photo are different
  // kinds of edit, and mixing them on one lane hid the images entirely.
  const isText = (c) => c.kind === 'hook' || c.kind === 'word';
  const groups = [
    { icon: 'text', cls: 'teal', items: S.insertsDraft.map((c, i) => ({ c, i })).filter(({ c }) => isText(c)) },
    { icon: 'inserts', cls: 'orange', items: S.insertsDraft.map((c, i) => ({ c, i })).filter(({ c }) => !isText(c)) },
  ];

  for (const g of groups) {
    if (!g.items.length) continue;
    // overlapping elements stack onto extra lanes within the same group
    const order = [...g.items].sort((a, b) => a.c.start - b.c.start || a.c.end - b.c.end);
    const trackEnd = [];
    const assign = new Map();
    for (const { c, i } of order) {
      let t = trackEnd.findIndex((end) => c.start >= end - 1e-6);
      if (t < 0) { t = trackEnd.length; trackEnd.push(0); }
      trackEnd[t] = c.end;
      assign.set(i, t);
    }
    const lanes = [];
    for (let t = 0; t < Math.max(trackEnd.length, 1); t++) {
      const trk = el('div', 'track', insertTracksEl);
      const lab = el('div', 'track-label', trk);
      // only the first lane of a group carries the icon; the rest are continuations
      if (t === 0) el('span', `tl-chip ${g.cls}`, lab).innerHTML = ICON[g.icon];
      lanes.push(el('div', 'lane', trk));
    }
    for (const { c, i } of g.items) {
      const chip = el('div', `chip insert ${isText(c) ? 'hook' : ''}`, lanes[assign.get(i) ?? 0]);
      chip.style.left = `${c.start * S.pps}px`;
      chip.style.width = `${Math.max((c.end - c.start) * S.pps, 10)}px`;
      chip.textContent = c.label;
      chip.title = c.label;
      chip.dataset.i = i;
      if (c.start !== c.orig.start || c.end !== c.orig.end) chip.classList.add('dirty');
      el('div', 'handle l', chip).dataset.i = i;
      el('div', 'handle r', chip).dataset.i = i;
    }
  }

  // soundtrack → its own read-only track, one chip spanning the whole video
  const st = S.editData && S.editData.soundtrack;
  if (st && st.enabled) {
    const trk = el('div', 'track', insertTracksEl);
    el('span', 'tl-chip olive', el('div', 'track-label', trk)).innerHTML = ICON.music;
    const lane = el('div', 'lane', trk);
    const chip = el('div', 'chip music', lane);
    const dur = S.editData.durationSec || S.videoDuration || draftTotal();
    chip.style.left = '0px';
    chip.style.width = `${Math.max(dur * S.pps, 10)}px`;
    const name = (st.file || 'trilha.mp3').split('/').pop();
    const vol = st.volume != null ? `  ·  vol ${st.volume}` : '';
    chip.textContent = `${name}${vol}`;
    chip.title = chip.textContent;
  }
}

// ---------- canvases (viewport-sized, redrawn on scroll) ----------
function canvasSetup(cv, lane) {
  const dpr = window.devicePixelRatio || 1;
  const w = panel.clientWidth;
  const h = lane.clientHeight;
  cv.width = w * dpr;
  cv.height = h * dpr;
  cv.style.width = `${w}px`;
  cv.style.height = `${h}px`;
  cv.style.position = 'absolute';
  // lanes start LABEL_W into the scrolled content — offset the viewport-sized
  // canvas so it covers exactly the visible strip of the lane
  const left = Math.max(0, panel.scrollLeft - LABEL_W);
  cv.style.left = `${left}px`;
  const ctx = cv.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  return { ctx, w, h, x0: left };
}

function drawRuler() {
  const { ctx, w, h, x0 } = canvasSetup(rulerCv, rulerCv.parentElement);
  const laneX0 = x0; // canvas positioned at scrollLeft within lane coords
  const t0 = laneX0 / S.pps;
  const t1 = (laneX0 + w) / S.pps;
  // tick step: nice value ≥ 60px apart
  const steps = [0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120];
  const step = steps.find((s) => s * S.pps >= 56) || 300;
  ctx.font = '600 9.5px Poppins, sans-serif';
  ctx.fillStyle = 'rgba(139,148,163,0.9)';
  ctx.strokeStyle = 'rgba(255,255,255,0.14)';
  for (let t = Math.floor(t0 / step) * step; t <= t1; t += step) {
    if (t < 0) continue;
    const x = t * S.pps - laneX0;
    ctx.beginPath();
    ctx.moveTo(x, h - 7);
    ctx.lineTo(x, h);
    ctx.stroke();
    ctx.fillText(fmt(t), x + 3, h - 9);
    // minor ticks
    const minor = step / 5;
    for (let m = 1; m < 5; m++) {
      const xm = (t + m * minor) * S.pps - laneX0;
      ctx.beginPath();
      ctx.moveTo(xm, h - 3.5);
      ctx.lineTo(xm, h);
      ctx.stroke();
    }
  }
}

function drawWave() {
  if (!S.wave) return;
  const { ctx, w, h, x0 } = canvasSetup(waveCv, laneAudio);
  const mid = h / 2;
  ctx.strokeStyle = 'rgba(168,194,43,0.06)';
  ctx.beginPath(); ctx.moveTo(0, mid); ctx.lineTo(w, mid); ctx.stroke();
  ctx.fillStyle = 'rgba(168,194,43,0.75)';
  const pps = S.wave.peaksPerSec;
  for (let px = 0; px < w; px++) {
    const tDraft = (x0 + px) / S.pps;
    if (tDraft > draftTotal()) break;
    const tRend = draftToRendered(tDraft);
    const idx = Math.floor(tRend * pps);
    if (idx < 0 || idx >= S.wave.max.length) continue;
    const hi = (S.wave.max[idx] / 100) * (mid - 2);
    const lo = (S.wave.min[idx] / 100) * (mid - 2);
    ctx.fillRect(px, mid - hi, 1, Math.max(1, hi - lo));
  }
}

// Vertical sources get the split layout (player right, editor left) — stacked,
// a 9:16 clip is tiny above a full-width timeline. Driven off the decoded frame
// size, so it works for cut.mp4 and the Phase-2 render alike.
function applyOrientation() {
  const w = video.videoWidth;
  const h = video.videoHeight;
  const liveVertical = S.tab === 2;
  const portrait = liveVertical || (w > 0 && h > 0 && h > w);
  if (portrait === document.body.classList.contains('portrait')) {
    updateLiveShortformPreview();
    return;
  }
  document.body.classList.toggle('portrait', portrait);
  // the timeline's width just changed — re-fit after layout settles
  requestAnimationFrame(() => { fitZoom(); renderAll(); updateLiveShortformPreview(); });
}
video.addEventListener('loadedmetadata', applyOrientation);

let _sfLastKey = '';
function _splitTwoHookLines(text) {
  const words = String(text || '').trim().split(/\s+/).filter(Boolean);
  if (words.length <= 2) return [words.join(' ')];
  const half = Math.ceil(words.length / 2);
  return [words.slice(0, half).join(' '), words.slice(half).join(' ')];
}

function _renderHookLive(hook, nowSec, accent) {
  const elHook = $('sfHook');
  if (!elHook) return;
  const show = Boolean(hook && hook.enabled !== false && hook.text && hook.style !== 'none' && nowSec <= (hook.endSec || 4.2));
  if (!show) {
    elHook.classList.add('hidden');
    return;
  }
  elHook.classList.remove('hidden');
  const lines = (Array.isArray(hook.lines) && hook.lines.length) ? hook.lines : _splitTwoHookLines(hook.text);
  const mode = hook.style || 'outline';
  const key = JSON.stringify([mode, accent, hook.label || '', lines]);
  if (elHook.dataset.key === key) return;
  elHook.dataset.key = key;

  let html = '';
  if (hook.label) {
    html += `<span class="sf-hook-pill" style="border:1px solid ${accent}88">${hook.label}</span>`;
  }
  lines.forEach((ln, li) => {
    const isAccent = li === lines.length - 1;
    if (mode === 'card') {
      html += `<span style="display:inline-block;background:${isAccent ? accent : 'rgba(12,15,22,0.9)'};color:#fff;padding:0.75cqw 2cqw;border-radius:1.1cqw;border:${isAccent ? 'none' : '1.5px solid rgba(255,255,255,0.22)'};box-shadow:0 8px 24px rgba(0,0,0,0.45)">${ln}</span>`;
    } else if (mode === 'realce') {
      html += `<span style="display:inline-block;background:${isAccent ? accent : '#fff'};color:${isAccent ? '#fff' : '#0b0e14'};padding:0.45cqw 1.65cqw;border-radius:0.75cqw">${ln}</span>`;
    } else if (mode === 'misto') {
      html += `<span style="display:inline-block;font-family:${isAccent ? "'Playfair Display',Georgia,serif" : "'Poppins',sans-serif"};font-style:${isAccent ? 'italic' : 'normal'};color:${isAccent ? accent : '#fff'};text-shadow:0 4px 18px rgba(0,0,0,0.92)">${ln}</span>`;
    } else {
      html += `<span style="display:inline-block;color:${isAccent ? accent : '#fff'};-webkit-text-stroke:0.28cqw rgba(8,10,16,0.95);paint-order:stroke fill;text-shadow:0 5px 20px rgba(0,0,0,0.9)">${ln}</span>`;
    }
  });
  elHook.innerHTML = html;
}

function _renderCapLive(nowMs, styleMode, accent) {
  const elCap = $('sfCap');
  if (!elCap) return;
  if (styleMode === 'none') {
    delete elCap.dataset.key;
    if (elCap.innerHTML) elCap.innerHTML = '';
    return;
  }
  let html = '';
  if (styleMode === 'stacked' && S.cues.length) {
    const cue = S.cues.find((c) => nowMs >= c.startMs && nowMs <= c.endMs);
    if (cue) {
      html = (cue.lines || []).map((ln, li) => {
        const st = (cue.lineStyles || [])[li] ?? 0;
        const boost = Boolean((cue.lineBoost || [])[li]) || cue.preset === 'SOLO_BIG';
        const emph = Boolean((cue.lineEmph || [])[li]);
        const isOutline = cue.preset === 'SOLO_OUTLINE' && ln.length === 1;
        const sz = boost ? 6.8 : st === 1 ? 4.8 : st === 2 ? 6.5 : 6.1;
        const rowHtml = ln.map((w) => {
          const spoken = nowMs >= w.fromMs;
          const op = spoken ? 1 : 0.72;
          const styleAttr = (st === 2 || emph)
            ? `font-family:'Playfair Display',Georgia,serif;font-style:italic;font-weight:900;font-size:${(sz * 1.04).toFixed(2)}cqw;color:${accent};text-shadow:0 4px 20px ${accent}55,0 3px 14px rgba(0,0,0,0.88)`
            : st === 1
            ? `font-family:'Poppins',sans-serif;font-weight:600;font-size:${sz}cqw;color:rgba(255,255,255,0.9);text-shadow:0 3px 12px rgba(0,0,0,0.85)`
            : `font-family:'Poppins',sans-serif;font-style:${st === 0 ? 'italic' : 'normal'};font-weight:900;font-size:${sz}cqw;color:#fff;text-shadow:0 4px 18px rgba(0,0,0,0.9)`;
          const svgRing = isOutline
            ? `<svg viewBox="0 0 124 48" preserveAspectRatio="none" style="position:absolute;left:-12%;top:-16%;width:124%;height:132%;overflow:visible;pointer-events:none;z-index:-1"><path d="M 8,24 C 3,9 32,3 62,3 C 98,4 119,12 117,24 C 116,37 90,44 55,43 C 20,42 4,34 6,21 C 9,10 36,5 63,6" fill="none" stroke="#39E508" stroke-width="3.2" stroke-linecap="round" vector-effect="non-scaling-stroke"/></svg>`
            : '';
          return `<span class="sf-cap-word" style="opacity:${op};${styleAttr}">${svgRing}${w.text}</span>`;
        }).join('');
        return `<div class="sf-cap-row">${rowHtml}</div>`;
      }).join('');
    }
  } else if (S.rawWords.length) {
    // Group <=3 words (karaoke/simples/serifada/classica/scatter)
    const maxW = styleMode === 'scatter' ? 2 : styleMode === 'karaoke' ? 3 : 4;
    const chunks = [];
    let cur = [];
    for (const w of S.rawWords) {
      cur.push(w);
      if (cur.length >= maxW || /[.,!?…]$/.test(w.text)) {
        chunks.push({ words: cur, startMs: cur[0].startMs, endMs: cur[cur.length - 1].endMs + 280 });
        cur = [];
      }
    }
    if (cur.length) chunks.push({ words: cur, startMs: cur[0].startMs, endMs: cur[cur.length - 1].endMs + 320 });
    const active = chunks.find((c) => nowMs >= c.startMs && nowMs <= c.endMs);
    if (active) {
      const fam = styleMode === 'scatter' || styleMode === 'serifada' ? "'Lora',Georgia,serif"
        : styleMode === 'classica' ? "'Inter',sans-serif" : "'Poppins',sans-serif";
      const baseCqw = styleMode === 'karaoke' ? 5.6 : styleMode === 'classica' ? 4.4 : 5.0;
      const rowHtml = active.words.map((w) => {
        const spoken = nowMs >= w.startMs;
        const em = Boolean(w.emphasized);
        const col = em ? accent : spoken ? '#fff' : 'rgba(255,255,255,0.72)';
        const fz = em ? (baseCqw * 1.1).toFixed(2) : baseCqw;
        const st = em && styleMode !== 'classica' ? 'italic' : (styleMode === 'serifada' ? 'italic' : 'normal');
        const fw = em || styleMode === 'karaoke' ? 900 : 700;
        const tr = styleMode === 'classica' ? 'uppercase' : 'none';
        return `<span class="sf-cap-word" style="font-family:${fam};font-size:${fz}cqw;font-weight:${fw};font-style:${st};text-transform:${tr};color:${col};text-shadow:0 4px 18px rgba(0,0,0,0.92)">${w.text}</span>`;
      }).join('');
      html = `<div class="sf-cap-row">${rowHtml}</div>`;
    }
  }
  const key = `${styleMode}|${accent}|${html}`;
  if (elCap.dataset.key !== key) {
    elCap.dataset.key = key;
    elCap.innerHTML = html;
  }
}

function _mediaUrl(src) {
  const s = String(src || '').trim();
  if (!s) return '';
  if (/^(https?:|blob:|data:)/i.test(s)) return s;
  return `/media/${s.replace(/^\/+/, '')}`;
}

function _isVideoUrl(src) {
  return /\.(mp4|mov|webm|mkv)(\?.*)?$/i.test(src || '');
}

function _mountMediaInto(box, src, keyTag) {
  if (!box || !src) return;
  const full = _mediaUrl(src);
  const key = `${keyTag}:${full}`;
  if (box.dataset.mediaKey === key) return;
  box.dataset.mediaKey = key;
  box.innerHTML = _isVideoUrl(src)
    ? `<video src="${full}" autoplay muted loop playsinline></video>`
    : `<img src="${full}" alt="">`;
}

function updateLiveShortformPreview() {
  const frameEl = $('playerFrame');
  const overlayEl = $('previewOverlay');
  if (!frameEl || !overlayEl) return;

  const isPhase2 = S.tab === 2;
  const hasFinalMp4 = Boolean(isPhase2 && S.state.finalVideo && !S.state.finalStale && !S.previewForceLive);

  frameEl.classList.toggle('shortform-live', isPhase2);
  overlayEl.classList.toggle('hidden', !isPhase2);
  if (!isPhase2) {
    video.style.cssText = '';
    return;
  }

  const badge = $('sfModeBadge');
  if (badge) badge.textContent = hasFinalMp4 ? 'MP4 FINAL RENDERIZADO' : 'PRÉVIA AO VIVO 9:16';

  if (hasFinalMp4) {
    video.style.cssText = 'width:100%;height:100%;object-fit:contain;';
    $('sfHook')?.classList.add('hidden');
    $('sfSplit')?.classList.add('hidden');
    $('sfInsert')?.classList.add('hidden');
    if ($('sfBehind')) { $('sfBehind').innerHTML = ''; delete $('sfBehind').dataset.mediaKey; }
    if ($('sfCap')) $('sfCap').innerHTML = '';
    return;
  }

  const nowSec = renderedToDraft(video.currentTime || 0);
  const nowMs = nowSec * 1000;
  const ed = S.editData || {};
  const styleCfg = S.style || ed.style || {};
  const elems = styleCfg.elements || ed.elements || {};
  const accent = (ed.captionConfig && ed.captionConfig.accent) || styleCfg.accent || '#ff7713';
  const capStyle = (S.style && S.style.captions) || ed.captionStyle || 'stacked';

  // Camera crop (16:9 -> 9:16 matching Remotion ShortformComposition)
  const vw = video.videoWidth || 1920;
  const vh = video.videoHeight || 1080;
  if (vw > vh * 1.1) {
    const fps = S.fps || 30;
    const f = Math.round(nowSec * fps);
    let camX = ed.staticCameraX ?? S.state.staticCameraX ?? 955;
    const scenes = ed.scenes || S.state.scenes;
    if (Array.isArray(scenes) && scenes.length) {
      const sc = scenes.find((x) => f >= x.startFrame && f < x.endFrame);
      if (sc) camX = sc.cameraX;
    }
    const widthPct = ((16 / 9) / (9 / 16)) * 100; // 316.049%
    const rawLeft = 50 - (camX / 1920) * widthPct;
    const clampedLeft = Math.max(100 - widthPct, Math.min(0, rawLeft));

    let zoomScale = 1.0;
    if (elems.zoomAuto !== false && S.videoDuration > 0) {
      zoomScale += 0.045 * Math.min(1, nowSec / Math.max(2, S.videoDuration));
    }
    if (elems.zoomCuts !== false && Array.isArray(ed.zoomCuts)) {
      const zc = ed.zoomCuts.find((z) => nowSec >= z.start && nowSec <= z.end);
      if (zc) zoomScale *= (zc.scale || 1.1);
    }
    video.style.cssText = `position:absolute;top:0;height:100%;width:${widthPct.toFixed(3)}%;left:${clampedLeft.toFixed(3)}%;object-fit:fill;transform:scale(${zoomScale.toFixed(4)});transform-origin:50% 42%;`;
  } else {
    video.style.cssText = 'width:100%;height:100%;object-fit:cover;';
  }

  // Hook, Split, Insert (B-roll), Behind (words or image), Captions
  const hookObj = {
    ...(ed.hook || {}),
    style: (S.style && S.style.headline) || (ed.hook && ed.hook.style) || 'outline',
    accent,
  };
  _renderHookLive(hookObj, nowSec, accent);

  const elInsert = $('sfInsert');
  if (elInsert) {
    const insHit = (ed.inserts || []).find((it) => it.src && nowSec >= it.start && nowSec <= it.end);
    if (insHit) {
      elInsert.classList.remove('hidden');
      _mountMediaInto(elInsert, insHit.src, 'insert');
    } else {
      elInsert.classList.add('hidden');
      if (elInsert.dataset.mediaKey) {
        delete elInsert.dataset.mediaKey;
        elInsert.innerHTML = '';
      }
    }
  }

  const elSplit = $('sfSplit');
  const editMode = (S.style && S.style.edit) || (ed.split && ed.split.mode) || 'limpa';
  if (elSplit) {
    if (editMode === 'split' || editMode === 'split2') {
      elSplit.classList.remove('hidden');
      const isTop = editMode === 'split';
      elSplit.style.top = isTop ? '0' : '58%';
      elSplit.style.height = isTop ? '34%' : '42%';
      elSplit.style.borderBottom = isTop ? `3px solid ${accent}` : 'none';
      elSplit.style.borderTop = !isTop ? `3px solid ${accent}` : 'none';
      const activeVid = (ed.splitVideos || []).find((c) => nowSec >= c.start && nowSec <= c.end);
      const activeCue = (ed.splitInserts || []).find((c) => nowSec >= c.start && nowSec <= c.end);
      const activeSrc = (activeVid && activeVid.src) || (activeCue && activeCue.src);
      if (activeSrc) {
        elSplit.classList.add('has-media');
        _mountMediaInto(elSplit, activeSrc, 'split');
      } else {
        elSplit.classList.remove('has-media');
        delete elSplit.dataset.mediaKey;
        elSplit.textContent = (activeCue && activeCue.label) || '';
      }
    } else {
      elSplit.classList.add('hidden');
    }
  }

  const elBehind = $('sfBehind');
  if (elBehind) {
    const bHit = (ed.behind || []).find((b) => nowSec >= b.start && nowSec <= b.start + b.dur);
    if (bHit && (bHit.kind === 'image' || bHit.src) && bHit.src) {
      const full = _mediaUrl(bHit.src);
      const k = `behind-img:${full}`;
      if (elBehind.dataset.mediaKey !== k) {
        elBehind.dataset.mediaKey = k;
        elBehind.innerHTML = _isVideoUrl(bHit.src)
          ? `<div class="sf-behind-media"><video src="${full}" autoplay muted loop playsinline></video></div>`
          : `<div class="sf-behind-media"><img src="${full}" alt=""></div>`;
      }
    } else if (bHit) {
      delete elBehind.dataset.mediaKey;
      elBehind.style.color = accent;
      elBehind.textContent = (bHit.words || []).map((w) => (typeof w === 'string' ? w : (w.t || ''))).filter(Boolean).join(' ');
    } else {
      delete elBehind.dataset.mediaKey;
      elBehind.textContent = '';
    }
  }

  _renderCapLive(nowMs, capStyle, accent);
}

// ---------- needle / playback sync ----------
function positionNeedle() {
  const tDraft = renderedToDraft(video.currentTime || 0);
  const x = LABEL_W + tDraft * S.pps;
  needle.style.left = `${x}px`;
  needle.style.visibility = x < panel.scrollLeft + LABEL_W ? 'hidden' : '';
  $('timeNow').textContent = fmt(tDraft);
  $('timeTotal').textContent = fmt(draftTotal() || S.videoDuration);
}
function rafLoop() {
  if (capAnims.length) {
    const now = performance.now() / 1000;
    for (const step of capAnims) step(now);
  }
  positionNeedle();
  updateLiveShortformPreview();
  if (!video.paused && !video.ended) {
    // keep needle visible
    const x = LABEL_W + renderedToDraft(video.currentTime) * S.pps;
    const right = panel.scrollLeft + panel.clientWidth;
    if (x > right - 80) panel.scrollLeft = x - panel.clientWidth * 0.25;
  }
  requestAnimationFrame(rafLoop);
}

function seekDraft(tDraft) {
  tDraft = Math.max(0, Math.min(tDraft, draftTotal() || S.videoDuration));
  video.currentTime = draftToRendered(tDraft);
  positionNeedle();
  updateLiveShortformPreview();
}

// ---------- interactions ----------
let drag = null; // {type:'scrub'|'trim'|'chip-trim'|'chip-move', ...}

panel.addEventListener('pointerdown', (e) => {
  // The gutter is chrome, not timeline. Without this guard a pointerdown on a
  // track icon fell through to the scrub branch below, which both yanked the
  // needle to 0 (the gutter is left of t=0, so it computes a negative time) and
  // called setPointerCapture on the panel — retargeting the following click and
  // swallowing it, so a real click on the A1/A2 disclosure never fired while a
  // programmatic .click() did.
  if (e.target.closest('.track-label') || e.target.closest('button')) return;

  const handle = e.target.closest('.handle');
  const clip = e.target.closest('.clip');
  const chip = e.target.closest('.chip.insert');

  if (handle && clip && S.tab === 1) {
    const i = +handle.dataset.i;
    drag = { type: 'trim', i, side: handle.classList.contains('l') ? 'l' : 'r', x0: e.clientX, r: { ...S.draft[i] } };
    try { panel.setPointerCapture(e.pointerId); } catch (err) { /* synthetic/touch */ }
    e.preventDefault();
    return;
  }
  if (handle && chip && S.tab === 2) {
    const i = +handle.dataset.i;
    drag = { type: 'chip-trim', i, side: handle.classList.contains('l') ? 'l' : 'r', x0: e.clientX, c: { ...S.insertsDraft[i] } };
    try { panel.setPointerCapture(e.pointerId); } catch (err) { /* synthetic/touch */ }
    e.preventDefault();
    return;
  }
  if (chip && S.tab === 2) {
    const i = +chip.dataset.i;
    drag = { type: 'chip-move', i, x0: e.clientX, c: { ...S.insertsDraft[i] } };
    try { panel.setPointerCapture(e.pointerId); } catch (err) { /* synthetic/touch */ }
    e.preventDefault();
    return;
  }
  if (clip) {
    S.selected = +clip.dataset.i;
    renderClips();
    return;
  }
  // background / ruler → scrub
  const rect = timelineEl.getBoundingClientRect();
  const t = (e.clientX - rect.left - LABEL_W) / S.pps;
  drag = { type: 'scrub' };
  seekDraft(t);
  try { panel.setPointerCapture(e.pointerId); } catch (err) { /* synthetic/touch */ }
});

panel.addEventListener('pointermove', (e) => {
  if (!drag) return;
  if (drag.type === 'scrub') {
    const rect = timelineEl.getBoundingClientRect();
    seekDraft((e.clientX - rect.left - LABEL_W) / S.pps);
    return;
  }
  const dt = (e.clientX - drag.x0) / S.pps;

  if (drag.type === 'trim') {
    const r = S.draft[drag.i];
    if (drag.side === 'l') {
      r.start = Math.min(Math.max(0, drag.r.start + dt), r.end - MIN_SEG);
    } else {
      r.end = Math.max(drag.r.end + dt, r.start + MIN_SEG);
      const srcDur = (S.state.sourceDurations || {})[r.source];
      if (srcDur) r.end = Math.min(r.end, srcDur);
    }
    renderClips();
    drawWave();
    refreshHeader();
    const d = drag.side === 'l' ? r.start - r.orig.start : r.end - r.orig.end;
    showTooltip(e, `${fmt(r.start)} → ${fmt(r.end)} <span class="delta">(${d >= 0 ? '+' : ''}${d.toFixed(2)}s)</span>`);
  } else if (drag.type === 'chip-trim') {
    const c = S.insertsDraft[drag.i];
    if (drag.side === 'l') c.start = Math.min(Math.max(0, drag.c.start + dt), c.end - 0.15);
    else c.end = Math.max(drag.c.end + dt, c.start + 0.15);
    renderChips();
    refreshHeader();
    showTooltip(e, `${fmt(c.start)} → ${fmt(c.end)}`);
  } else if (drag.type === 'chip-move') {
    const c = S.insertsDraft[drag.i];
    const dur = drag.c.end - drag.c.start;
    c.start = Math.max(0, drag.c.start + dt);
    c.end = c.start + dur;
    renderChips();
    refreshHeader();
    showTooltip(e, `${fmt(c.start)} → ${fmt(c.end)}`);
  }
});

['pointerup', 'pointercancel'].forEach((ev) =>
  panel.addEventListener(ev, () => { drag = null; hideTooltip(); })
);

// double-click a clip = reset it
laneVideo.addEventListener('dblclick', (e) => {
  const clip = e.target.closest('.clip');
  if (!clip) return;
  const r = S.draft[+clip.dataset.i];
  r.start = r.orig.start; r.end = r.orig.end; r.removed = false;
  renderAll(); refreshHeader();
});

// keyboard
document.addEventListener('keydown', (e) => {
  if (e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA') return;
  if (e.key === 'm' || e.key === 'M') {
    e.preventDefault();
    toggleMark();
    return;
  }
  if (e.key === 'Escape' && !$('helpModal').classList.contains('hidden')) {
    toggleHelp(false);
    return;
  }
  if (e.key === '?' || (e.key === '/' && e.shiftKey)) {
    e.preventDefault();
    toggleHelp($('helpModal').classList.contains('hidden'));
    return;
  }
  if (e.key === 'Escape' && S.pendingIn != null) {
    S.pendingIn = null;
    renderNotes();
    toast('IN cancelado', 1600);
    return;
  }
  if (e.code === 'Space') {
    e.preventDefault();
    video.paused ? video.play() : video.pause();
  } else if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
    const step = e.shiftKey ? 1 : 1 / S.fps;
    seekDraft(renderedToDraft(video.currentTime) + (e.key === 'ArrowRight' ? step : -step));
  } else if ((e.key === 'Delete' || e.key === 'Backspace') && S.selected >= 0 && S.tab === 1) {
    const r = S.draft[S.selected];
    r.removed = !r.removed;
    renderAll(); refreshHeader();
  } else if ((e.key === 's' || e.key === 'S') && S.tab === 1) {
    e.preventDefault();
    splitAtNeedle();
  }
});

function splitAtNeedle() {
  if (S.tab !== 1) {
    toast('A divisão de takes funciona na aba Fase 1 (Corte)', 2200);
    return;
  }
  const t = renderedToDraft(video.currentTime);
  const dl = draftLayout();
  let hitIdx = -1;
  for (let i = 0; i < dl.length; i++) {
    const d = dl[i];
    if (d.removed || d.dur <= 0) continue;
    if (t > d.out + MIN_SEG && t < d.out + d.dur - MIN_SEG) {
      hitIdx = i;
      break;
    }
  }
  if (hitIdx < 0) {
    toast('Posicione a agulha dentro de um take para dividir', 2200);
    return;
  }
  const r = S.draft[hitIdx];
  const d = dl[hitIdx];
  const g = jcutGeom(hitIdx);
  const splitSrc = +(r.start + g.lead + (t - d.out)).toFixed(3);
  if (splitSrc - r.start < MIN_SEG || r.end - splitSrc < MIN_SEG) {
    toast('Trecho muito curto para dividir aqui', 2200);
    return;
  }
  const baseBeat = (r.beat || 'take').replace(/\s*\([ab]\)$/i, '');
  const left = {
    source: r.source,
    start: r.start,
    end: splitSrc,
    beat: `${baseBeat} (a)`,
    removed: false,
    orig: { ...r.orig },
    origIdx: r.origIdx,
    jcutIdx: r.jcutIdx,
    _split: true,
    _splitSide: r._splitSide === 'right' ? 'right' : 'left',
  };
  const right = {
    source: r.source,
    start: splitSrc,
    end: r.end,
    beat: `${baseBeat} (b)`,
    removed: false,
    orig: { ...r.orig },
    origIdx: r.origIdx,
    jcutIdx: r.jcutIdx,
    _split: true,
    _splitSide: 'right',
  };
  S.draft.splice(hitIdx, 1, left, right);
  S.selected = hitIdx + 1;
  renderAll();
  refreshHeader();
  toast(`Take dividido em ${fmt(t)} — use as alças ou Delete`, 2400);
}

// clip switcher (ClipForge batch)
async function selectClipById(cid) {
  if (!cid || cid === S.activeClipId) return;
  if (dirtyCount() > 0 && !confirm('Há ajustes não aplicados neste corte. Trocar de corte mesmo assim?')) {
    if ($('clipSelector')) $('clipSelector').value = S.activeClipId;
    return;
  }
  try {
    const res = await fetch('/api/select-clip', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ clip_id: cid }),
    });
    if ((await res.json()).ok) {
      S.notes = [];
      S.pendingIn = null;
      S.editingNote = null;
      S.previewForceLive = false;
      S.lastSig = '';
      await pollNow();
      toast(`Corte ativo: ${cid}`, 1800);
    }
  } catch (err) {
    toast('Erro ao trocar de corte', 2400);
  }
}

const clipSelEl = $('clipSelector');
if (clipSelEl) {
  clipSelEl.addEventListener('change', () => selectClipById(clipSelEl.value));
}

// transport
$('btnPlay').innerHTML = ICON.play;
$('btnMute').innerHTML = ICON.vol;
$('btnSplit').addEventListener('click', splitAtNeedle);

const btnAutoSplitEl = $('btnAutoSplit');
if (btnAutoSplitEl) {
  btnAutoSplitEl.addEventListener('click', async () => {
    if (S.autoSplitting || !S.activeClipId) return;
    S.autoSplitting = true;
    refreshHeader();
    try {
      const res = await fetch('/api/auto-split', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ clip_id: S.activeClipId, min_pause: 0.45, apply: false }),
      });
      const out = await res.json();
      if (out.ok && Array.isArray(out.ranges) && out.ranges.length > 1) {
        S.draft = out.ranges.map((r, idx) => {
          const origIdx = Math.max(0, S.rendered.findIndex((o) => +r.start >= o.start - 0.15 && +r.end <= o.end + 0.15));
          return {
            source: r.source || 'main',
            start: +r.start,
            end: +r.end,
            beat: r.beat || `take ${idx + 1}`,
            removed: false,
            orig: { start: +r.start, end: +r.end },
            origIdx,
            jcutIdx: origIdx,
            _split: true,
          };
        });
        S.selected = 0;
        fitZoom();
        renderAll();
        refreshHeader();
        toast(`${out.ranges.length} takes sem pausas — revise ou clique em Aplicar na Timeline`, 3200);
      } else if (out.ok) {
        toast('Nenhuma pausa interna (>= 0.45s) — fala contínua mantida.', 2600);
      } else {
        toast(out.error || 'Falha ao detectar pausas', 3200);
      }
    } catch (err) {
      toast('Erro ao analisar pausas no áudio', 3000);
    } finally {
      S.autoSplitting = false;
      refreshHeader();
    }
  });
}

const btnTogglePreviewEl = $('btnTogglePreview');
if (btnTogglePreviewEl) {
  btnTogglePreviewEl.addEventListener('click', () => {
    S.previewForceLive = !S.previewForceLive;
    updateVideoSrc();
    refreshHeader();
    updateLiveShortformPreview();
  });
}

const btnApproveClipEl = $('btnApproveClip');
if (btnApproveClipEl) {
  btnApproveClipEl.addEventListener('click', async () => {
    if (S.approving || !S.activeClipId) return;
    if (dirtyCount() > 0) {
      toast('Aplique ou descarte os ajustes da timeline antes de aprovar.', 3200);
      return;
    }
    S.approving = true;
    refreshHeader();
    try {
      const res = await fetch('/api/approve-clip', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ clip_id: S.activeClipId }),
      });
      const out = await res.json();
      if (out.ok) {
        S.lastSig = '';
        await pollNow();
        toast('✓ Corte aprovado e marcado para o lote!', 2600);
      } else {
        toast(out.error || 'Erro ao aprovar corte', 3500);
      }
    } catch (err) {
      toast('Falha ao comunicar com /api/approve-clip', 3200);
    } finally {
      S.approving = false;
      refreshHeader();
    }
  });
}

const assetFileEl = $('assetFile');
if (assetFileEl) {
  assetFileEl.addEventListener('change', () => {
    const f = assetFileEl.files && assetFileEl.files[0];
    if ($('assetFileName')) $('assetFileName').textContent = f ? f.name : 'Escolher mídia';
  });
}

const btnSearchMediaEl = $('btnSearchMedia');
if (btnSearchMediaEl) {
  btnSearchMediaEl.addEventListener('click', async () => {
    const query = (($('assetText') && $('assetText').value) || '').trim();
    const resBox = $('mediaSearchResults');
    if (!query) {
      toast('Digite o tema na caixa ao lado (ex.: "urna eletrônica", "estúdio") para buscar.', 2800);
      return;
    }
    btnSearchMediaEl.disabled = true;
    btnSearchMediaEl.textContent = 'Buscando...';
    try {
      const res = await fetch('/api/search-media', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ clip_id: S.activeClipId, query, count: 4 }),
      });
      const out = await res.json();
      if (!out.ok || !Array.isArray(out.items) || !out.items.length) {
        if (resBox) resBox.classList.add('hidden');
        toast(out.error || 'Nenhuma imagem encontrada para essa busca.', 3000);
        return;
      }
      if (resBox) {
        resBox.innerHTML = '';
        resBox.classList.remove('hidden');
        for (const item of out.items) {
          const btn = el('button', 'media-pick', resBox);
          btn.type = 'button';
          btn.title = `${item.source}: ${item.credit || ''} — Clique para adicionar na agulha`;
          btn.innerHTML = `<img src="${item.preview_url}" alt=""><span>${item.source} · ${item.credit || 'ok'}</span>`;
          btn.addEventListener('click', async () => {
            const rawKind = ($('assetKind') && $('assetKind').value) || 'insert';
            const kind = rawKind === 'behind_word' ? 'behind_image' : rawKind;
            const durVal = parseFloat(($('assetDur') && $('assetDur').value) || '2.5') || 2.5;
            const startSec = +renderedToDraft(video.currentTime || 0).toFixed(3);
            const addRes = await fetch('/api/add-visual-asset', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({
                clip_id: S.activeClipId,
                kind,
                start: startSec,
                dur: durVal,
                label: query,
                src_path: item.src,
              }),
            });
            const addOut = await addRes.json();
            if (addOut.ok) {
              S.previewForceLive = false;
              S.lastSig = '';
              await pollNow();
              toast(`Imagem (${item.source}) inserida em ${startSec.toFixed(1)}s!`, 2600);
            } else {
              toast(addOut.error || 'Falha ao inserir imagem', 3000);
            }
          });
        }
      }
    } catch (err) {
      toast('Erro na busca de imagens online.', 3000);
    } finally {
      btnSearchMediaEl.disabled = false;
      btnSearchMediaEl.textContent = 'Buscar B-roll';
    }
  });
}

const btnAddAssetEl = $('btnAddAsset');
if (btnAddAssetEl) {
  btnAddAssetEl.addEventListener('click', async () => {
    if (S.addingAsset || !S.activeClipId) return;
    const kind = ($('assetKind') && $('assetKind').value) || 'insert';
    const textVal = (($('assetText') && $('assetText').value) || '').trim();
    const durVal = parseFloat(($('assetDur') && $('assetDur').value) || '2.5') || 2.5;
    const fileObj = assetFileEl && assetFileEl.files && assetFileEl.files[0];
    const startSec = +renderedToDraft(video.currentTime || 0).toFixed(3);

    if ((kind === 'insert' || kind === 'behind_image') && !fileObj) {
      toast('Selecione uma imagem ou vídeo em "Escolher mídia".', 2800);
      return;
    }
    if (kind === 'behind_word' && !textVal) {
      toast('Digite a palavra/frase para exibir Atrás da Pessoa.', 2800);
      return;
    }
    if (kind === 'split' && !fileObj && !textVal) {
      toast('Informe um título ou escolha uma imagem/vídeo para o Split.', 2800);
      return;
    }

    S.addingAsset = true;
    btnAddAssetEl.disabled = true;
    try {
      let dataBase64 = null;
      if (fileObj) {
        dataBase64 = await new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(reader.result);
          reader.onerror = () => reject(new Error('Falha ao ler arquivo'));
          reader.readAsDataURL(fileObj);
        });
      }
      const res = await fetch('/api/add-visual-asset', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          clip_id: S.activeClipId,
          kind,
          start: startSec,
          dur: durVal,
          label: textVal,
          filename: fileObj ? fileObj.name : null,
          data_base64: dataBase64,
        }),
      });
      const out = await res.json();
      if (out.ok) {
        if ($('assetText')) $('assetText').value = '';
        if (assetFileEl) assetFileEl.value = '';
        if ($('assetFileName')) $('assetFileName').textContent = 'Escolher mídia';
        S.previewForceLive = false;
        S.lastSig = '';
        await pollNow();
        toast(`Camada (${kind}) adicionada em ${startSec.toFixed(1)}s!`, 2600);
      } else {
        toast(out.error || 'Erro ao adicionar camada', 3500);
      }
    } catch (err) {
      toast('Falha ao enviar mídia para o corte', 3200);
    } finally {
      S.addingAsset = false;
      btnAddAssetEl.disabled = false;
    }
  });
}
$('btnPlay').addEventListener('click', () => {
  video.paused ? video.play() : video.pause();
});
video.addEventListener('play', () => { $('btnPlay').innerHTML = ICON.pause; });
video.addEventListener('pause', () => { $('btnPlay').innerHTML = ICON.play; });
video.addEventListener('ended', () => { $('btnPlay').innerHTML = ICON.play; });
$('btnMute').addEventListener('click', () => {
  video.muted = !video.muted;
  $('btnMute').innerHTML = video.muted ? ICON.mute : ICON.vol;
});
$('zoom').addEventListener('input', (e) => setZoom(+e.target.value));

// ---------- correction markers: button, chips, editor ----------
$('markIcon').innerHTML = ICON.flag;
$('btnMark').addEventListener('click', toggleMark);
$('laneNotes').addEventListener('click', (e) => {
  const chip = e.target.closest('.note-chip');
  if (chip) openNoteEditor(chip.dataset.id, false);
});
$('noteOk').addEventListener('click', () => {
  const n = S.notes.find((x) => x.id === S.editingNote);
  if (n) {
    n.text = $('noteText').value.trim();
    if (!n.text) { toast('Escreva o ajuste desejado', 2000); return; }
  }
  S.editingNote = null;
  $('noteEditor').classList.add('hidden');
  renderNotes();
  refreshHeader();
});
$('noteDelete').addEventListener('click', () => {
  S.notes = S.notes.filter((x) => x.id !== S.editingNote);
  S.editingNote = null;
  $('noteEditor').classList.add('hidden');
  renderNotes();
  refreshHeader();
});
$('noteClose').addEventListener('click', closeNoteEditor);

// ---------- help modal (the old footer hint strip) ----------
function toggleHelp(open) {
  $('helpModal').classList.toggle('hidden', !open);
  $('helpBackdrop').classList.toggle('hidden', !open);
}
$('btnHelp').addEventListener('click', () => toggleHelp($('helpModal').classList.contains('hidden')));
$('helpClose').addEventListener('click', () => toggleHelp(false));
$('helpBackdrop').addEventListener('click', () => toggleHelp(false));
$('noteText').addEventListener('keydown', (e) => {
  if (e.key === 'Escape') { e.stopPropagation(); closeNoteEditor(); }
  if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); $('noteOk').click(); }
});
$('btnFit').addEventListener('click', () => { fitZoom(); renderAll(); });
panel.addEventListener('scroll', () => requestAnimationFrame(() => { drawRuler(); drawWave(); positionNeedle(); }));
// renderSetup too: the caption demos bake their scale from the box width, so a
// resize (or the short-pane media query kicking in) has to rebuild them
window.addEventListener('resize', () => { fitZoom(); renderAll(); renderSetup(); });

// tabs
document.querySelectorAll('.tab').forEach((tab) =>
  tab.addEventListener('click', () => {
    if (tab.disabled) return;
    document.querySelectorAll('.tab').forEach((t) => t.classList.remove('active'));
    tab.classList.add('active');
    S.tab = tab.dataset.tab === 'style' ? 'style' : +tab.dataset.tab;
    S.selected = -1;
    applyOrientation();
    updateVideoSrc(); // Fase 2 plays the Phase-2 render when available
    renderAll();
    renderSetup();
    refreshHeader();
    updateLiveShortformPreview();
  })
);

const btnRenderF2El = $('btnRenderFase2');
if (btnRenderF2El) {
  btnRenderF2El.addEventListener('click', async () => {
    if (S.renderingMp4) return;
    S.renderingMp4 = true;
    refreshHeader();
    toast('Renderizando MP4 vertical via Remotion... aguarde', 5000);
    try {
      const res = await fetch('/api/render-fase2', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ clip_id: S.activeClipId }),
      });
      const out = await res.json();
      if (out.ok) {
        S.lastSig = '';
        await pollNow();
        updateVideoSrc();
        toast(`MP4 salvo em: ${out.output}`, 7000);
      } else {
        toast(out.error || 'Erro ao renderizar Fase 2', 8000);
      }
    } catch (err) {
      toast('Falha na requisição /api/render-fase2', 6000);
    } finally {
      S.renderingMp4 = false;
      refreshHeader();
    }
  });
}

// ---------- save / discard / apply ----------
$('btnSave').addEventListener('click', async () => {
  const payload = { type: 'timeline-edits', clip_id: S.activeClipId };
  if (edlDirty()) {
    payload.edl = {
      ranges: S.draft.filter((r) => !r.removed).map((r) => ({
        source: r.source, start: +r.start.toFixed(3), end: +r.end.toFixed(3), beat: r.beat,
      })),
      removed: S.draft.filter((r) => r.removed).map((r) => ({ source: r.source, beat: r.beat, start: r.orig.start, end: r.orig.end })),
      changes: S.draft.filter((r) => !r.removed && (r._split || r.start !== r.orig.start || r.end !== r.orig.end)).map((r) => ({
        source: r.source, beat: r.beat,
        from: { start: r.orig.start, end: r.orig.end },
        to: { start: +r.start.toFixed(3), end: +r.end.toFixed(3) },
      })),
    };
  }
  if (insertsDirty()) {
    payload.editData = {
      inserts: S.insertsDraft.filter((c) => c.kind === 'insert').map((c) => ({ ref: c.ref, start: +c.start.toFixed(3), end: +c.end.toFixed(3) })),
      splitInserts: S.insertsDraft.filter((c) => c.kind === 'split').map((c) => ({ ref: c.ref, label: c.label, start: +c.start.toFixed(3), end: +c.end.toFixed(3) })),
      splitVideos: S.insertsDraft.filter((c) => c.kind === 'splitvideo').map((c) => ({ ref: c.ref, label: c.label, start: +c.start.toFixed(3), end: +c.end.toFixed(3) })),
      hook: S.insertsDraft.filter((c) => c.kind === 'hook').map((c) => ({ endSec: +c.end.toFixed(3) }))[0] || null,
      behind: S.insertsDraft.filter((c) => c.kind === 'behind').map((c) => ({ ref: c.ref, start: +c.start.toFixed(3), dur: +(c.end - c.start).toFixed(3) })),
      wordAccents: S.insertsDraft.filter((c) => c.kind === 'word').map((c) => ({ ref: c.ref, text: c.label, start: +c.start.toFixed(3), end: +c.end.toFixed(3) })),
      cenas: S.insertsDraft.filter((c) => c.kind === 'cena').map((c) => ({ ref: c.ref, start: +c.start.toFixed(3), end: +c.end.toFixed(3) })),
    };
  }
  if (S.notes.length) {
    payload.notes = S.notes.map((n) => ({
      start: +n.start.toFixed(3),
      end: +n.end.toFixed(3),
      renderedStart: +draftToRendered(n.start).toFixed(3),
      renderedEnd: +draftToRendered(n.end).toFixed(3),
      phase: S.tab === 2 ? 2 : 1,
      text: n.text,
    }));
  }
  const res = await fetch('/api/save', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
  if ((await res.json()).ok) {
    S.savedPending = true;
    S.notes = [];
    S.pendingIn = null;
    S.draft = S.draft.filter((r) => !r.removed).map((r, i) => ({
      ...r, _split: false, orig: { start: r.start, end: r.end }, origIdx: i, jcutIdx: i,
    }));
    S.rendered = S.draft.map((r) => ({ source: r.source, start: r.start, end: r.end, beat: r.beat }));
    S.insertsDraft.forEach((c) => { c.orig = { start: c.start, end: c.end }; });
    renderAll(); refreshHeader();
    toast('Rascunho salvo!', 2000);
  } else {
    toast('Erro ao salvar — o servidor está de pé?', 4000);
  }
});

$('btnApplyNle').addEventListener('click', async () => {
  if (S.applying) return;
  const activeRanges = S.draft.filter((r) => !r.removed).map((r) => ({
    source: r.source,
    start: +r.start.toFixed(3),
    end: +r.end.toFixed(3),
    beat: r.beat || '',
  }));
  if (!activeRanges.length) {
    toast('Mantenha pelo menos um take antes de aplicar', 2600);
    return;
  }
  S.applying = true;
  refreshHeader();
  try {
    const res = await fetch('/api/apply-nle', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        clip_id: S.activeClipId,
        snap: true,
        edl: { ranges: activeRanges },
        notes: S.notes,
      }),
    });
    const out = await res.json();
    if (out.ok) {
      S.notes = [];
      S.pendingIn = null;
      S.savedPending = false;
      S.lastSig = '';
      await pollNow();
      toast('Corte reconstruído com J-cut e snap acústico!', 2800);
    } else {
      toast(out.error || 'Falha ao aplicar corte', 4000);
    }
  } catch (err) {
    toast('Erro ao comunicar com /api/apply-nle', 4000);
  } finally {
    S.applying = false;
    refreshHeader();
  }
});

$('btnDiscard').addEventListener('click', () => {
  S.draft = S.rendered.map((r, idx) => ({ ...r, removed: false, orig: { start: r.start, end: r.end }, origIdx: idx, jcutIdx: idx }));
  buildInsertsDraft();
  S.notes = [];
  S.pendingIn = null;
  S.editingNote = null;
  $('noteEditor').classList.add('hidden');
  S.selected = -1;
  renderAll(); refreshHeader();
  toast('Ajustes descartados', 2000);
});

// ---------- ui helpers ----------
function showTooltip(e, html) {
  tooltip.innerHTML = html;
  tooltip.style.left = `${e.clientX + 14}px`;
  tooltip.style.top = `${e.clientY - 34}px`;
  tooltip.classList.remove('hidden');
}
function hideTooltip() { tooltip.classList.add('hidden'); }
let toastTimer = null;
function toast(msg, ms) {
  const t = $('toast');
  t.textContent = msg;
  t.classList.remove('hidden');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.add('hidden'), ms || 3000);
}

// ---------- boot ----------
document.querySelectorAll('.tl-chip[data-icon]').forEach((c) => {
  c.innerHTML = ICON[c.dataset.icon] || '';
});

// A1/A2 accordion, folded into the audio track
$('jcutToggle').addEventListener('click', () => {
  if (!(S.jcut && S.jcut.length)) return;
  S.jcutOpen = !S.jcutOpen;
  localStorage.setItem('clipforge.jcutOpen', S.jcutOpen ? '1' : '0');
  renderJcutAudio();
  updateScrollRange();
  positionNeedle();
});

poll();
rafLoop();
// the headline fit is MEASURED, so it is wrong until Poppins is actually
// loaded — rebuild once the fonts land
if (document.fonts && document.fonts.ready) {
  document.fonts.ready.then(() => { if (S.style) renderSetup(); });
}
