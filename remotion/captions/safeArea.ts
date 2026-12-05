import type React from "react";
import { interpolate } from "remotion";

export type SafeAreaLayoutMode =
  | "full_vertical"
  | "split_adaptive"
  | "split_two_person"
  | "trim_16x9"
  | "landscape_16x9";

export type PreferredCaptionPosition =
  | "auto"
  | "bottom"
  | "lower-middle"
  | "center"
  | "top";

export interface SafeAreaInput {
  width: number;
  height: number;
  aspectRatio: "16:9" | "9:16";
  layoutMode?: SafeAreaLayoutMode;
  customTop?: string;
  hookVisible?: boolean;
  accentVisible?: boolean;
  preferredPosition?: PreferredCaptionPosition;
  presetPreferredPosition?: PreferredCaptionPosition;
  /** Altura disponível quando renderizado dentro de uma faixa já posicionada (ex.: PodcastAdaptive split). */
  containerBoundHeight?: number;
}

export interface SafeAreaBox {
  leftPx: number;
  rightPx: number;
  maxWidthPx: number;
  anchorBottomPx?: number;
  verticalAlign: "bottom" | "middle" | "top";
  containerStyle: React.CSSProperties;
}

/** Calcula a zona segura da legenda evitando colisão com Hook, EditAccent, split seams e bordas de UI social. */
export function areaSegura(input: SafeAreaInput): SafeAreaBox {
  const {
    width,
    height,
    aspectRatio,
    layoutMode,
    customTop,
    hookVisible = false,
    accentVisible = false,
    preferredPosition = "auto",
    presetPreferredPosition = "bottom",
  } = input;

  const isVertical = aspectRatio === "9:16" && height > width;
  const resolvedPref =
    preferredPosition !== "auto" ? preferredPosition : presetPreferredPosition;

  // 1. Modo 16:9 (TrimPreview, revisão horizontal ou grade paisagem)
  if (!isVertical || layoutMode === "trim_16x9" || layoutMode === "landscape_16x9") {
    const sideMargin = Math.max(48, Math.round(width * 0.08));
    const maxWidthPx = Math.max(240, width - sideMargin * 2);
    const bottomPx = Math.max(28, Math.round(height * 0.065));
    return {
      leftPx: sideMargin,
      rightPx: sideMargin,
      maxWidthPx,
      verticalAlign: "bottom",
      containerStyle: {
        position: "absolute",
        left: sideMargin,
        right: sideMargin,
        bottom: bottomPx,
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        justifyContent: "flex-end",
        pointerEvents: "none",
        zIndex: 60,
      },
    };
  }

  // Margem horizontal segura em 9:16 (protege bordas laterais de Reels/Shorts/TikTok e mantém centro óptico)
  const horizontalMargin = Math.round(width * 0.083); // ~90px em 1080w -> 900px úteis
  const maxWidthPx = Math.max(260, width - horizontalMargin * 2);

  // 2. Layouts de podcast divididos com slot ou linha de costura explícita
  if (layoutMode === "split_adaptive" || customTop) {
    if (customTop === "0%") {
      return {
        leftPx: horizontalMargin,
        rightPx: horizontalMargin,
        maxWidthPx,
        verticalAlign: "top",
        containerStyle: {
          position: "absolute",
          left: horizontalMargin,
          right: horizontalMargin,
          top: "0%",
          transform: "translateY(0%)",
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          justifyContent: "flex-start",
          pointerEvents: "none",
          zIndex: 60,
        },
      };
    }

    if (customTop) {
      return {
        leftPx: horizontalMargin,
        rightPx: horizontalMargin,
        maxWidthPx,
        verticalAlign: "middle",
        containerStyle: {
          position: "absolute",
          left: horizontalMargin,
          right: horizontalMargin,
          top: customTop,
          transform: "translateY(-50%)",
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          justifyContent: "center",
          pointerEvents: "none",
          zIndex: 60,
        },
      };
    }
  }

  // 3. Layout vertical padrão (1080x1920 ou proporcional em comparações lado a lado)
  const scaleY = height / 1920;

  // Coordenada do OpeningHookOverlay: ~y=1190..1490 em 1920h -> área inferior livre começa em ~y=1530 (bottom <= 370)
  // Coordenada do EditAccent: top='46%' (~y=883..1020 em 1920h) -> área inferior segura abaixo de y=1120
  let bottomRatio = 0.185; // ~355px do fundo em 1920h (zona clássica confortável acima da barra social)

  if (resolvedPref === "top") {
    return {
      leftPx: horizontalMargin,
      rightPx: horizontalMargin,
      maxWidthPx,
      verticalAlign: "top",
      containerStyle: {
        position: "absolute",
        left: horizontalMargin,
        right: horizontalMargin,
        top: Math.round(230 * scaleY),
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        justifyContent: "flex-start",
        pointerEvents: "none",
        zIndex: 60,
      },
    };
  }

  if (resolvedPref === "center") {
    // Logo acima do OpeningHook (~y=1190) quando o hook está ativo; caso contrário centro-baixo limpo
    if (hookVisible) {
      bottomRatio = 0.405; // ~778px do fundo em 1920h -> base da legenda em y~1142 (48px acima do hook)
    } else if (accentVisible) {
      bottomRatio = 0.21;
    } else {
      bottomRatio = 0.34;
    }
  } else if (resolvedPref === "lower-middle") {
    if (hookVisible) {
      bottomRatio = 0.405; // posiciona logo acima do OpeningHook (y<=1142), abaixo do rosto
    } else if (accentVisible) {
      bottomRatio = 0.20;
    } else {
      bottomRatio = 0.23; // ~440px em 1920h (y~1320..1480)
    }
  } else {
    // "bottom"
    bottomRatio = hookVisible ? 0.405 : 0.185;
  }

  // Garante mínimo de margem inferior acima dos metadados/CTA de Reels/Shorts (11% da altura = ~210px)
  const bottomPx = Math.round(
    interpolate(bottomRatio, [0.11, 0.45], [height * 0.11, height * 0.45], {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
    }),
  );

  return {
    leftPx: horizontalMargin,
    rightPx: horizontalMargin,
    maxWidthPx,
    anchorBottomPx: bottomPx,
    verticalAlign: "bottom",
    containerStyle: {
      position: "absolute",
      left: horizontalMargin,
      right: horizontalMargin,
      bottom: bottomPx,
      display: "flex",
      flexDirection: "column",
      alignItems: "center",
      justifyContent: "flex-end",
      pointerEvents: "none",
      zIndex: 60,
    },
  };
}
