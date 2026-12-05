import { z } from "zod";

export const OpeningHookSchema = z.object({
  model: z.enum(["podcast", "impacto", "editorial", "minimal"]),
  lines: z.array(z.string().trim().min(1).max(42)).min(1).max(3),
  accentLine: z.number().int().min(0).max(2).optional(),
  label: z.string().trim().min(1).max(48).optional(),
}).refine((hook) => hook.accentLine === undefined || hook.accentLine < hook.lines.length);

export type OpeningHook = z.infer<typeof OpeningHookSchema>;

export const SfxRoleSchema = z.enum([
  "whoosh",
  "hit",
  "pop",
  "tick",
  "swell",
]);
export type SfxRole = z.infer<typeof SfxRoleSchema>;

export const SfxEventSchema = z.object({
  frame: z.number().int().nonnegative(),
  role: SfxRoleSchema,
  relDb: z.number().min(-30).max(0).optional(),
  gainDb: z.number().min(-36).max(0).optional(),
  label: z.string().max(64).optional(),
});

export const BehindPersonMatteOverlaySchema = z.object({
  cueIndex: z.number().int().nonnegative(),
  startFrame: z.number().int().nonnegative(),
  endFrame: z.number().int().positive(),
  matteSrc: z.string().optional(),
  fallback: z.boolean(),
  status: z.string().optional(),
  reason: z.string().optional(),
});
export type BehindPersonMatteOverlay = z.infer<typeof BehindPersonMatteOverlaySchema>;

export const EditStyleSchema = z.object({
  style: z.enum(['virada', 'evidencia', 'dialogo', 'relato', 'cadencia']),
  cues: z.array(z.object({
    startFrame: z.number().int().nonnegative(), endFrame: z.number().int().positive(),
    text: z.string().trim().min(1).max(40), cutawayFrame: z.number().int().nonnegative().optional(),
    behindPerson: z.boolean().optional(),
  })).min(1).max(12),
});
export type EditStyle = z.infer<typeof EditStyleSchema>;

export const CaptionPresetSchema = z.enum([
  "widescreen-clean",
  "karaoke-rise",
  "stacked",
  "scatter",
  "editorial-spotlight",
]);
export type CaptionPresetId = z.infer<typeof CaptionPresetSchema>;

export const CaptionConfigSchema = z.object({
  fontSize: z.number().positive().optional(),
  accentColor: z.string().min(1).max(32).optional(),
  outlineColor: z.string().min(1).max(32).optional(),
  maxCharsPerLine: z.number().int().min(8).max(48).optional(),
  maxLines: z.number().int().min(1).max(3).optional(),
  position: z.enum(["auto", "bottom", "lower-middle", "center", "top"]).optional(),
  showPencilOutline: z.boolean().optional(),
  textTransform: z.enum(["none", "uppercase"]).optional(),
});
export type CaptionConfig = z.infer<typeof CaptionConfigSchema>;

export const EmphasisRoleSchema = z.enum([
  "core",
  "negation",
  "contrast",
  "number",
  "accent",
]);
export type EmphasisRole = z.infer<typeof EmphasisRoleSchema>;

export const EmphasisWordSchema = z.object({
  segmentId: z.number().int().nonnegative(),
  wordIndex: z.number().int().nonnegative(),
  word: z.string().trim().min(1).max(64),
  sourceStart: z.number().nonnegative(),
  role: EmphasisRoleSchema.optional(),
  sfx: z.boolean().optional(),
  sfxRole: SfxRoleSchema.optional(),
  sfxRelDb: z.number().min(-30).max(0).optional(),
});
export type EmphasisWord = z.infer<typeof EmphasisWordSchema>;

export const ClipReviewPropsSchema = z.object({
  clipId: z.string().describe("Identificador canônico do corte"),
  title: z.string().describe("Título editorial do candidato"),
  theme: z.string().describe("Tema central / arco teológico"),
  version: z.number().describe("Versão do corte"),
  adjudicatedVerdict: z.string().describe("Veredito consolidado da auditoria cega ou calibração"),

  // Media source reference
  videoSrc: z.string().describe("Caminho do arquivo proxy servido pelo Remotion"),
  proxyHeadroomStart: z.number().describe("Timestamp de início do proxy no sermão original (segundos)"),
  proxyHeadroomEnd: z.number().describe("Timestamp de término do proxy no sermão original (segundos)"),

  // Interactive timeline boundaries in Studio
  inPointSeconds: z.number().describe("Ponto de entrada do corte (segundos no sermão)"),
  outPointSeconds: z.number().describe("Ponto de saída do corte (segundos no sermão)"),

  // Visual / Review Controls
  showSubtitles: z.boolean().describe("Exibir legendas sincronizadas na tela"),
  subtitleFontSize: z.number().min(18).max(64).describe("Tamanho da fonte das legendas (px)"),
  showHud: z.boolean().describe("Exibir overlay técnico com timecodes"),
  aspectRatio: z.enum(["16:9", "9:16"]).describe("Modo de exibição (16:9 original ou 9:16 guia vertical)"),

  // Metadata verification
  originalNominalStart: z.number().describe("Início nominal catalogado no sermão (s)"),
  originalNominalEnd: z.number().describe("Término nominal catalogado no sermão (s)"),
  humanDecision: z.string().describe("Status da decisão humana (estritamente pending)"),

  // Enquadramento Estático e Transições de Câmera (Fim do Jitter)
  staticCameraX: z.number().optional().describe("Posição horizontal fixa da câmera (ex: 955.0 para Dra. Bruna)"),
  containSource: z.boolean().optional(),
  openingHook: OpeningHookSchema.optional(),
  coverFrame: z.number().int().nonnegative().optional(),
  editStyle: EditStyleSchema.optional(),
  captionPreset: CaptionPresetSchema.optional(),
  captionConfig: CaptionConfigSchema.optional(),
  emphasisWords: z.array(EmphasisWordSchema).max(24).optional(),
  sfxEnabled: z.boolean().optional(),
  sfxProfile: z.enum(["sober", "subtle", "dynamic"]).optional(),
  sfxEvents: z.array(SfxEventSchema).max(32).optional(),
  sfxSrc: z.string().optional(),
  behindPerson: z.union([z.boolean(), z.object({ enabled: z.boolean() })]).optional(),
  mattingOverlays: z.array(BehindPersonMatteOverlaySchema).optional(),
  subtitleSegments: z.array(z.any()).optional(),
  scenes: z.array(z.any()).optional().describe("Cenas com enquadramentos fixos e cortes secos"),
});

export type ClipReviewProps = z.infer<typeof ClipReviewPropsSchema>;

export const PodcastTwoPersonPropsSchema = ClipReviewPropsSchema.passthrough();
export const PodcastFixedIndividualPropsSchema = ClipReviewPropsSchema.passthrough();

export interface ActiveSpeakerScene {
  startSeconds?: number;
  endSeconds?: number;
  startFrame?: number;
  endFrame?: number;
  speaker: "guest" | "host" | "wide";
  cameraX: number; // 955.0 para guest, 340.0 para host, 960.0 para wide
  confidence?: number;
  label?: string;
}

export const PodcastActiveSpeakerPropsSchema = ClipReviewPropsSchema.passthrough();

export interface PodcastActiveSpeakerProps extends ClipReviewProps {
  guestCameraX?: number;
  hostCameraX?: number;
  wideCameraX?: number;
  speakerScenes?: any[];
  topHeightPercent?: number;
  bottomHeightPercent?: number;
  topCropScale?: number;
  topCropOffsetY?: number;
}

export interface FramingSegment {
  startSeconds: number;
  endSeconds: number;
  startFrame?: number;
  endFrame?: number;
  sourceShotType: "guest_closeup" | "host_closeup" | "wide_two_shot";
  layout: "individual_full_vertical" | "active_speaker_plus_wide";
  activeSpeaker: "guest" | "host" | "unknown";
  speakerDetectionRequired: boolean;
  cameraX: number;
  confidence?: number;
  label?: string;
}

export const PodcastAdaptivePropsSchema = ClipReviewPropsSchema.extend({
  segments: z.array(z.any()).optional(),
  guestHorizontalOffsetPx: z.number().optional(),
  splitSubtitleTop: z.string().optional(),
  closedShotLayout: z.enum(["full_vertical", "split"]).optional(),
  guestCameraX: z.number().optional(),
  wideGuestCameraX: z.number().optional(),
  wideHostCameraX: z.number().optional(),
  wideCenterCameraX: z.number().optional(),
  topHeightPercent: z.number().optional(),
  bottomHeightPercent: z.number().optional(),
  topCropScale: z.number().optional(),
  topCropOffsetY: z.number().optional(),
});

export type PodcastAdaptiveProps = z.infer<typeof PodcastAdaptivePropsSchema>;

export interface WordTiming {
  word: string;
  start: number;
  end: number;
  probability?: number;
}

export interface SubtitleSegment {
  id: number;
  start: number;
  end: number;
  text: string;
  words?: WordTiming[];
}
