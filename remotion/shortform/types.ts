import { z } from "zod";

export interface ShortformWord {
  text: string;
  startMs: number;
  endMs: number;
  timestampMs?: number;
  confidence?: number;
  emphasized?: boolean;
  emphRole?: string;
  /** Quebra a linha depois desta palavra (antes de uma frase em destaque). */
  breakAfter?: boolean;
}

export interface StackedCueWord {
  text: string;
  fromMs: number;
  toMs: number;
}

export interface StackedCue {
  i: number;
  startMs: number;
  endMs: number;
  preset: "STACK_MIXED" | "SOLO_OUTLINE" | "SOLO_BIG";
  exit: "blur_up" | "abrupt";
  styleOffset: number;
  lineStyles: number[];
  lineBoost: boolean[];
  lineEmph: boolean[];
  lines: StackedCueWord[][];
}

export interface ShortformEditData {
  style?: {
    edit?: string;
    headline?: string;
    captions?: string;
    accent?: string;
    elements?: Record<string, boolean>;
    note?: string;
  };
  hook?: {
    text?: string;
    lines?: string[];
    label?: string;
    style?: string;
    accent?: string;
    endSec?: number;
    enabled?: boolean;
    accentLine?: number;
    /** Ajustes do painel (presentation.textStyle.hook). */
    look?: import("./textStyle").HookLook;
  };
  captionStyle?: string;
  captionsEnabled?: boolean;
  captionConfig?: {
    accent?: string;
    fontSize?: number;
    /** Ajustes do painel (presentation.textStyle.captions). */
    look?: import("./textStyle").CaptionLook;
  };
  soundtrack?: {
    enabled?: boolean;
    file?: string;
    volume?: number;
  } | null;
  elements?: Record<string, boolean>;
  split?: {
    enabled?: boolean;
    mode?: string;
    position?: "top" | "bottom";
  } | null;
  zoomCuts?: Array<{
    start: number;
    end: number;
    scale?: number;
    /** Ponto de ancoragem: rosto (tracking), centro, terço superior ou livre (x/y em % do quadro 9:16). */
    anchor?: "face" | "center" | "upper" | "free";
    x?: number;
    y?: number;
    /** seco = punch-in instantâneo; suave = rampa curta. */
    curve?: "seco" | "suave";
    /** Ênfase marcada: segura o zoom pelo trecho inteiro. */
    hold?: boolean;
    /**
     * Efeito da ênfase: pulso (entra e sai animado, o padrão), fixo (corte seco para o zoom e de volta),
     * entrada (só a entrada animada; a saída é seca), empurrao (aproximação lenta e contínua pelo trecho todo),
     * impacto (punch rápido com leve tremor no início).
     */
    effect?: "pulso" | "fixo" | "entrada" | "empurrao" | "impacto";
    /** Duração da entrada animada, em ms (pulso/entrada/impacto). */
    inMs?: number;
    /** Curva da entrada: suave (ease-out), linear, forte (ease-out expo) ou elastico (passa e volta). */
    easing?: "suave" | "linear" | "forte" | "elastico";
  }>;
  inserts?: Array<{ ref?: string; src: string; start: number; end: number; label?: string }>;
  behind?: Array<{ ref?: string; kind?: "words" | "image"; words?: string[]; src?: string; start: number; dur: number }>;
  wordAccents?: Array<{ ref: string; text: string; start: number; end: number }>;
  /** Frases em destaque (segundos de saída) e o estilo delas (presentation.textStyle.phrase). */
  phrases?: Array<{ start: number; end: number }>;
  phraseLook?: Record<string, unknown>;
  /** Capa: visual próprio sobre o do hook + enquadramento da imagem (imgScale, imgX, imgY) e degradê (shade). */
  coverLook?: Record<string, unknown>;
  splitInserts?: Array<{ ref?: string; src?: string; label?: string; start: number; end: number }>;
  splitVideos?: Array<{ ref?: string; src?: string; label?: string; start: number; end: number }>;
}

export interface ShortformTrackPoint {
  t: number;
  cx: number;
  cy: number;
}

export const ShortformPropsSchema = z.object({
  clipId: z.string(),
  title: z.string().optional(),
  videoSrc: z.string(),
  inPointSeconds: z.number().default(0),
  outPointSeconds: z.number().default(15),
  proxyHeadroomStart: z.number().default(0),
  staticCameraX: z.number().optional(),
  scenes: z.array(z.any()).optional(),
  containSource: z.boolean().optional(),
  captions: z.array(z.any()).optional(),
  cues: z.array(z.any()).optional(),
  editData: z.any().optional(),
  track: z.array(z.any()).optional(),
  mattingOverlays: z.array(z.any()).optional(),
  cutFrames: z.array(z.number()).optional(),
  sfxSrc: z.string().optional(),
  isPortraitSource: z.boolean().optional(),
  /** Capa: o quadro limpo (sem legenda, hook animado nem inserts) com o hook diagramado dentro da área 3:4. */
  coverMode: z.boolean().optional(),
  /**
   * Prévia ao vivo (painel de revisão): toca os trechos direto do proxy, sem cut.mp4.
   * Cada item é um intervalo da fonte já sem os silêncios; src é uma URL HTTP (não passa por staticFile).
   * O render final não usa este campo: ele toca o cut.mp4 montado do mesmo edl.json.
   */
  segments: z
    .array(z.object({ src: z.string(), fromSec: z.number(), durSec: z.number() }))
    .optional(),
  /** Trilha de áudio da prévia (J/L-cut: o corte da imagem é deslocado em relação ao do áudio). */
  audioSegments: z
    .array(z.object({ src: z.string(), fromSec: z.number(), durSec: z.number() }))
    .optional(),
});

export type ShortformProps = z.infer<typeof ShortformPropsSchema>;
