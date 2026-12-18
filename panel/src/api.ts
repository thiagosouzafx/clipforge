export type ClipStatus = "pendente" | "editado" | "aprovado" | "ajuste_pedido" | "descartado" | "rejeitado" | "renderizado";

export interface StyleOption {
  id: string;
  name: string;
  image?: string | null;
}

export interface ClipStyle {
  edit: string;
  headline: string;
  captions: string;
  accent: string;
  elements: Record<string, boolean>;
  note: string;
}

export interface Review {
  role: "A" | "B" | "C";
  status: "passa" | "revisar" | "rejeitar" | "blocked";
  note: string;
}

export interface Clip {
  id: string;
  version: number;
  title: string;
  start: number;
  end: number;
  duration: number;
  hook: string;
  hook_lines: string[];
  hook_accent_line: number | null;
  hook_label: string | null;
  cover_frame: number | null;
  central_idea: string;
  ending: string;
  voice: string | null;
  voice_label: string | null;
  reviews: Review[];
  status: ClipStatus;
  adjust_notes: string[];
  preview: { url: string | null; kind: "final" | "cut" | null };
  style: ClipStyle;
  style_options: { captions: StyleOption[]; headlines: StyleOption[] };
  dressed: boolean;
  edited_after_approval: boolean;
  text_style: TextStyle;
  history?: History;
  zoom?: ZoomCfg;
  zoom_segments?: ZoomSegment[];
  joins?: Joins;
  images?: ClipImage[];
  transitions?: TransitionsCfg;
  soundtrack?: SoundtrackCfg | null;
}

/** Trilha sonora do corte (presentation.soundtrack). offset = segundos da trilha onde o corte começa. */
export interface SoundtrackCfg {
  track?: string;
  file: string;
  enabled?: boolean;
  offset?: number;
  volume?: number;
  duration?: number;
  fadeIn?: number;
  fadeOut?: number;
}

export interface SoundtrackItem {
  id: string;
  name: string;
  duration: number;
  file: string;
  folder: string;
}

export type ImageLayout = "top" | "bottom" | "full";

/** Imagem da tela dividida (start/end já em segundos do corte editado). */
export interface ClipImage {
  id: string;
  src: string;
  layout: ImageLayout;
  start: number | null;
  end: number | null;
  credit?: string;
  license?: string;
  page?: string;
  origin?: string;
  query?: string;
}

export type TransitionEffect = "off" | "flash" | "whip" | "zoom" | "glitch" | "fade";

export interface TransitionsCfg {
  effect: TransitionEffect;
  sound: string;
  volume: number;
  at: { images: boolean; cameras: boolean; cuts: boolean };
  marks: { source: number; effect?: TransitionEffect; sound?: string; volume?: number }[];
  /** Automáticas tiradas uma a uma (tempo de fonte). */
  skip?: { source: number }[];
}

/** Transição já calculada para a prévia (segundos do corte). */
export interface TransitionPoint {
  at: number;
  effect: TransitionEffect;
  kind: "mark" | "images" | "cameras" | "cuts";
}

export interface ImageCandidate {
  source: string;
  url: string;
  thumb: string;
  page?: string;
  credit?: string;
  license?: string;
  track?: string;
  width?: number;
  height?: number;
}

export interface ImageSource {
  id: string;
  name: string;
  ready: boolean;
  needs: string[];
}

export interface ImageSearch {
  items: ImageCandidate[];
  errors: Record<string, string>;
  query: string;
  sources: ImageSource[];
}

export interface TextLook {
  font?: string;
  emphFont?: string;
  uppercase?: boolean;
  shadow?: boolean;
  stroke?: number;
  glow?: boolean;
  box?: boolean;
  boxOpacity?: number;
  emphColor?: string;
  /** Mesclagem (mix-blend-mode) da parte base e da ênfase / linha de destaque. */
  blend?: BlendMode;
  emphBlend?: BlendMode;
}

export type BlendMode =
  | "normal" | "multiply" | "screen" | "overlay" | "darken" | "lighten" | "color-dodge" | "color-burn"
  | "hard-light" | "soft-light" | "difference" | "exclusion" | "hue" | "saturation" | "color" | "luminosity";

export type PhraseAnim = "palavra" | "subir" | "pop" | "fade" | "impacto";
export type { MotionSpec } from "../../remotion/shortform/motion";
import type { MotionSpec } from "../../remotion/shortform/motion";

/** Frase em destaque: estilo próprio para as frases marcadas na transcrição (tecla F). */
export interface PhraseLook extends TextLook {
  color?: string;
  scale?: number;
  y?: number;
  /** Legado: vale só sem `motion`. */
  anim?: PhraseAnim;
  motion?: MotionSpec;
  align?: "left" | "center" | "right" | "justify";
  perLine?: number;
}

export interface CaptionLook extends TextLook {
  y?: number;
  align?: "left" | "center" | "right";
  maxWidth?: number;
  scale?: number;
  wordsPerLine?: number;
}

export interface HookLook extends TextLook {
  align?: "left" | "center" | "right" | "justify";
  y?: number;
  maxWidth?: number;
  scale?: number;
  startSec?: number;
  endSec?: number;
  anim?: "subir" | "fade" | "pop" | "nenhuma";
  motion?: MotionSpec;
  labelShow?: boolean;
  labelPos?: "above" | "below";
  labelBg?: string;
  labelColor?: string;
  labelFont?: string;
  labelUppercase?: boolean;
  /** Esconde a legenda (e as frases em destaque) enquanto o hook está na tela. */
  hideCaptions?: boolean;
}

/** Capa (thumbnail): o que falta herda do hook; imgScale/imgX/imgY enquadram a imagem; shade = degradê. */
export interface CoverLook extends Omit<HookLook, "startSec" | "endSec" | "anim" | "motion"> {
  imgScale?: number;
  imgX?: number;
  imgY?: number;
  shade?: number;
}

export interface TextStyle {
  hook?: HookLook;
  captions?: CaptionLook;
  phrase?: PhraseLook;
  cover?: CoverLook;
}

/** Patch de tipografia: null volta o campo ao padrão do estilo. */
export type LookPatch<T> = { [K in keyof T]?: T[K] | null };
export interface TextStylePatch {
  hook?: LookPatch<HookLook>;
  captions?: LookPatch<CaptionLook>;
  phrase?: LookPatch<PhraseLook>;
  cover?: LookPatch<CoverLook>;
}

export interface FontInfo {
  path: string;
  label: string;
  /** google: baixada do Google Fonts; substituta: fonte local ausente, mostrada com a substituta. */
  source?: "google" | "substituta";
}

export interface GoogleFamily {
  family: string;
  category: string;
  weights: number[];
  italic: boolean;
}

/** Props da ShortformComposition (as mesmas do render) mais a duração em frames. */
export type PlayerProps = Record<string, unknown> & {
  durationInFrames: number;
  editData: { hook?: { lines?: string[]; enabled?: boolean } } & Record<string, unknown>;
};

export interface Word {
  seg: number;
  wi: number;
  text: string;
  start: number;
  end: number;
  state: "in" | "cut" | "out";
  t: number | null;
  emph: boolean;
  /** Dentro de uma frase em destaque. */
  phrase?: boolean;
  /** Texto corrigido à mão no painel. */
  fixed?: boolean;
  /** Oculta na legenda (o vídeo e os tempos não mudam). */
  hidden?: boolean;
  /** Por que está fora do corte (só em state "cut"). */
  cut?: "silence" | "manual";
}

export interface Gap {
  start: number;
  end: number;
  dur: number;
  kind: "silence" | "manual";
  /** Tempo da junção no resultado. */
  t: number;
  /** Borda ajustada à mão (o slider de pausas não sobrescreve). */
  adjusted?: boolean;
}

export type ZoomMode = "off" | "cuts" | "marked";
export type ZoomAnchor = "face" | "center" | "upper" | "free";
export interface ZoomCfg {
  mode: ZoomMode;
  anchor: ZoomAnchor;
  x?: number;
  y?: number;
  intensity: number;
  curve: "seco" | "suave";
  /** Efeito da ênfase no vídeo. */
  effect?: ZoomEffect;
  /** Duração da entrada animada (ms). */
  inMs?: number;
  easing?: ZoomEasing;
  /** Alterna ênfase e plano normal a cada emenda (pausa ou palavra removida). */
  alternate?: boolean;
}
export type ZoomEffect = "pulso" | "fixo" | "entrada" | "empurrao" | "impacto";
export type ZoomEasing = "suave" | "linear" | "forte" | "elastico";
export interface ZoomSegment {
  sourceStart: number;
  sourceEnd: number;
  anchor?: ZoomAnchor;
  x?: number;
  y?: number;
  intensity?: number;
}
export interface Joins {
  mode: "none" | "j" | "l";
  ms: number;
}

export interface ClipWords {
  clip_id: string;
  ranges: { start: number; end: number }[];
  window: [number, number];
  words: Word[];
  gaps: Gap[];
  total: number;
  silences: { enabled: boolean; min_pause_ms: number; min_keep_ms?: number; ignored?: number };
  edited_at: string | null;
  /** Pontos de emenda onde dá para escolher a transição (clique na timeline). */
  boundaries?: Boundary[];
  /** J/L-cut aplicado em cada emenda (pode ser menor que o pedido: fala no trecho cortado ou bloco curto). */
  joins?: JoinsSummary;
}

export interface JoinItem {
  at: number;
  source: number;
  contiguous: boolean;
  want_ms: number;
  ms: number;
  why: "fala" | "curto" | "bloco" | "antigo" | null;
}

export interface JoinsSummary {
  mode: Joins["mode"];
  ms: number;
  total: number;
  full: number;
  items: JoinItem[];
}

/** Emenda da timeline com o estado da transição dela (at = s do corte; source = s da fonte). */
export interface Boundary {
  at: number;
  source: number;
  kinds: ("cut" | "split" | "camera" | "image")[];
  state: "mark" | "auto" | "off" | "none";
  effect?: TransitionEffect;
  sound?: string;
  volume?: number;
}

export type BoundaryChoice = { effect: "auto" | TransitionEffect; sound?: string; volume?: number };

export interface Wave {
  peaksPerSec: number;
  max: number[];
  start: number;
}

export interface History {
  undo: number;
  redo: number;
  undoLabel: string | null;
  redoLabel: string | null;
}

export interface EditResult {
  ok: boolean;
  props: PlayerProps;
  words: ClipWords;
  history?: History;
  label?: string;
}

export interface RenderStatus {
  running: boolean;
  started_at: string | null;
  finished_at: string | null;
  returncode: number | null;
  total: number;
  done: number;
  failed: string[];
  current: string | null;
  cancelled?: boolean;
  progress?: RenderProgress | null;
  outputs?: { id: string; title: string; url: string; path: string }[];
  delivery_dir?: string;
  error?: string | null;
  clip_errors?: Record<string, string>;
}

/** render-progress.json: progresso real por frame, escrito pelo produtor a cada ~0,5 s. */
export interface RenderProgress {
  updated_at: number;
  started_at: number;
  total: number;
  index: number;
  clip_id: string | null;
  title: string | null;
  stage: string;
  pct: number;
  batch_pct: number;
  frames_done: number;
  frames_total: number;
  render_fps: number | null;
  eta_clip_s: number | null;
  eta_batch_s: number | null;
  done: string[];
  failed: string[];
  elapsed_s: number;
  thumb: boolean;
  finished: boolean;
  delivery: string | null;
}

export interface Batch {
  project_id: string;
  job: string;
  clips: Clip[];
  progress: { total: number; approved: number } & Record<ClipStatus, number>;
  render: RenderStatus | null;
}

export interface SettingsPart {
  id: string;
  section: string;
  label: string;
}

export interface SettingsCatalog {
  sections: { id: string; label: string; hint: string; items: SettingsPart[] }[];
}

export interface SettingsExport {
  code: string;
  chars: number;
  catalog: SettingsCatalog;
  /** Quantos cortes têm cada item (visual/fontes: 1 = existe). */
  available: Record<string, number>;
  clip_list: { id: string; title: string; rendered: boolean }[];
  summary: {
    job: string;
    preset: string;
    visual: boolean;
    clips: number;
    parts: string[];
    fonts: string[];
    images: number;
    images_skipped: string[];
    images_mb: number;
  };
}

export interface SettingsInspect {
  job: string;
  exported_at: string | null;
  same_source: boolean;
  version: number;
  preset: string | null;
  visual: boolean;
  catalog: SettingsCatalog;
  available: Record<string, number>;
  images: number;
  clips_in_code: number;
  clips: { from: string; id: string; title: string; state: "muda" | "igual" | "renderizado" | "nao_preparado"; parts: string[] }[];
  change: number;
  rendered: number;
  fonts: string[];
  new_fonts: string[];
}

async function call<T>(path: string, body?: unknown): Promise<T> {
  const res = await fetch(path, body === undefined ? undefined : {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data as T;
}

export const api = {
  batch: () => call<Batch>("/api/batch"),
  renderStatus: () => call<RenderStatus>("/api/render-status"),
  approve: (id: string) => call("/api/approve-clip", { clip_id: id, note: "Aprovado no painel de revisão." }),
  requestChange: (id: string, note: string) => call("/api/request-change", { id, note }),
  discard: (id: string, undo = false) => call("/api/discard", { id, undo }),
  renderApproved: () => call<RenderStatus>("/api/render-approved", {}),
  renderCancel: () => call<RenderStatus>("/api/render-cancel", {}),
  openFolder: () => call<{ ok: boolean; path: string }>("/api/open-folder", {}),
  cleanInfo: () => call<{ bytes: number; human: string; running: boolean }>("/api/clean-info"),
  clean: () => call<{ freed: string; failed: string[] }>("/api/clean", {}),
  selectClip: (id: string) => call("/api/select-clip", { clip_id: id }),
  props: (id: string) => call<PlayerProps>(`/api/clip-props/${encodeURIComponent(id)}`),
  words: (id: string) => call<ClipWords>(`/api/clip-words/${encodeURIComponent(id)}`),
  wave: (id: string) => call<Wave>(`/api/clip-wave/${encodeURIComponent(id)}`),
  soundtracks: () => call<{ tracks: SoundtrackItem[]; folders: string[] }>("/api/soundtracks"),
  soundtrackWave: (ref: string) => call<Wave & { duration: number }>(`/api/soundtrack-wave/${encodeURIComponent(ref)}`),
  visualScope: (id: string) =>
    call<{ change: { id: string; title: string }[]; approved: string[] }>(`/api/visual-scope/${encodeURIComponent(id)}`),
  fonts: () => call<{ fonts: FontInfo[] }>("/api/fonts"),
  googleFonts: (q: string) => call<{ families: GoogleFamily[] }>(`/api/fonts/google?q=${encodeURIComponent(q)}`),
  googleFontGet: (family: string, weight: number, italic = false) =>
    call<{ path: string; fonts: FontInfo[] }>("/api/fonts/google", { family, weight, italic }),
  settingsExport: (parts?: string[], clips?: string[]) => call<SettingsExport>("/api/settings-export", { parts, clips }),
  settingsInspect: (code: string, parts?: string[]) => call<SettingsInspect>("/api/settings-inspect", { code, parts }),
  settingsImport: (code: string, opts: { visual_all: boolean; parts: string[]; only: string[] }) =>
    call<{
      ok: boolean;
      fonts: string[];
      images: string[];
      preset: string | null;
      clips: string[];
      visual_all: string[];
      skipped_rendered: number;
    }>(
      "/api/settings-import",
      { code, ...opts },
    ),
  searchImages: (query: string, sources?: string[]) => call<ImageSearch>("/api/images/search", { query, sources }),
  edit: (action: string, id: string, body: Record<string, unknown> = {}) =>
    call<EditResult>(`/api/clip/${action}`, { id, ...body }),
};

export function fmtTime(sec: number, withFraction = true): string {
  const s = Math.max(0, sec);
  const m = Math.floor(s / 60);
  const rest = s - m * 60;
  const whole = Math.floor(rest);
  const base = `${String(m).padStart(2, "0")}:${String(whole).padStart(2, "0")}`;
  return withFraction ? `${base}.${String(Math.floor((rest - whole) * 100)).padStart(2, "0")}` : base;
}

export function fmtDuration(sec: number): string {
  return `${sec.toFixed(1).replace(".", ",")} s`;
}

/** Aplica um patch (null remove o campo) sobre o textStyle atual. */
export function mergeTextStyle(cur: TextStyle, patch: TextStylePatch): TextStyle {
  const out: TextStyle = { ...cur };
  for (const part of ["hook", "captions", "phrase", "cover"] as const) {
    const p = patch[part];
    if (!p) continue;
    const merged: Record<string, unknown> = { ...(cur[part] ?? {}) };
    for (const [k, v] of Object.entries(p)) {
      if (v === null || v === undefined) delete merged[k];
      else merged[k] = v;
    }
    out[part] = merged as never;
  }
  return out;
}

/** Junta patches pendentes (para um único POST com debounce), mantendo os null. */
export function mergePatch(a: TextStylePatch, b: TextStylePatch): TextStylePatch {
  return {
    ...(a.hook || b.hook ? { hook: { ...(a.hook ?? {}), ...(b.hook ?? {}) } } : {}),
    ...(a.captions || b.captions ? { captions: { ...(a.captions ?? {}), ...(b.captions ?? {}) } } : {}),
    ...(a.phrase || b.phrase ? { phrase: { ...(a.phrase ?? {}), ...(b.phrase ?? {}) } } : {}),
    ...(a.cover || b.cover ? { cover: { ...(a.cover ?? {}), ...(b.cover ?? {}) } } : {}),
  };
}

/** Prévia instantânea: a mesma tipografia nas props da composição, antes do backend responder. */
export function withTextStyle(props: PlayerProps, ts: TextStyle): PlayerProps {
  const ed = (props.editData ?? {}) as Record<string, any>;
  return {
    ...props,
    editData: {
      ...ed,
      hook: ts.hook ? { ...(ed.hook ?? {}), look: ts.hook } : ed.hook,
      captionConfig: ts.captions ? { ...(ed.captionConfig ?? {}), look: ts.captions } : ed.captionConfig,
      phraseLook: ts.phrase ?? ed.phraseLook,
      coverLook: ts.cover ?? ed.coverLook,
    },
  };
}
