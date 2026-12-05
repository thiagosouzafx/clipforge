import { delayRender, continueRender, cancelRender, staticFile } from "remotion";
import React, { useEffect, useState } from "react";

/**
 * Padrão Visual Oficial de Legendas do ClipForge
 * Tipografia: Widescreen Ex SemiBold (Dalton Maag)
 */

export const CAPTION_PRESET = {
  // 1. Tipografia Oficial
  fontFamily: "'Widescreen Ex SemiBold', 'Widescreen Ex', -apple-system, BlinkMacSystemFont, sans-serif",
  fontWeight: "normal" as const, // Utiliza o peso natural da fonte SemiBold (evita faux-bold/Black simulado)
  fontStyle: "normal" as const,
  letterSpacing: "1px",
  lineHeight: 1.25,
  textTransform: "uppercase" as const,

  // 2. Aparência das Palavras (Hierarquia de Karaokê Sutil com Escala Fixa)
  colors: {
    text: "#FFFFFF",
    opacityActive: 1.0,
    opacitySpoken: 0.85,
    opacityFuture: 0.45,
    scaleActive: 1.0, // Escala fixa: sem salto de tamanho na palavra ativa
    scaleNormal: 1.0,
    transition: "opacity 0.06s ease-out, color 0.06s ease-out",
  },

  // 3. Regras de Agrupamento e Silêncio
  timing: {
    maxWordsPerBlock: 2,
    holdDurationSeconds: 0.150, // 150 ms de hold protetor ao final dos blocos
  },

  // 4. Camada Visual Independente: Gradiente Vertical para Contraste
  // Exclusivamente duas paradas de cor: transparente até 49.48% (Y = 950 px) e 62% na base
  contrastGradient:
    "linear-gradient(180deg, rgba(0, 0, 0, 0) 49.48%, rgba(0, 0, 0, 0.62) 100%)",
  contrastGradientLandscape:
    "linear-gradient(180deg, rgba(0, 0, 0, 0) 70%, rgba(0, 0, 0, 0.62) 100%)",

  // 5. Layout & Posicionamento
  layout: {
    vertical: {
      top: "57.8125%", // Y = 1110 px em 1080x1920 (1110 / 1920 = 57.8125%)
      maxWidth: "calc(100% - 120px)", // 60 px de margem lateral em 1080x1920
      padding: "0 60px",
      defaultFontSize: 26, // Tamanho de referência oficial para 1080x1920
    },
    landscape: {
      top: "84%", // Proporcional para widescreen 16:9
      maxWidth: "calc(100% - 160px)",
      padding: "0 80px",
      defaultFontSize: 22, // Escala proporcional para 1280x720
    },
  },
};

let fontLoadPromise: Promise<void> | null = null;

/**
 * Garante que a fonte Widescreen Ex SemiBold seja registrada e carregada no navegador.
 * Usa delayRender() do Remotion para aguardar o carregamento antes de capturar frames.
 */
export function useWidescreenFont() {
  const [fontLoaded, setFontLoaded] = useState(false);

  useEffect(() => {
    if (typeof document === "undefined") {
      setFontLoaded(true);
      return;
    }

    const handle = delayRender("Loading Widescreen Ex SemiBold font");

    if (!fontLoadPromise) {
      const fontUrl = staticFile("fonts/Widescreen-Ex-SemiBold.ttf");
      const f1 = new FontFace("Widescreen Ex SemiBold", `url('${fontUrl}') format('truetype')`, {
        weight: "normal",
        style: "normal",
        display: "block",
      });
      const f2 = new FontFace("Widescreen Ex SemiBold", `url('${fontUrl}') format('truetype')`, {
        weight: "600",
        style: "normal",
        display: "block",
      });
      const f3 = new FontFace("Widescreen Ex", `url('${fontUrl}') format('truetype')`, {
        weight: "normal",
        style: "normal",
        display: "block",
      });
      const f4 = new FontFace("Widescreen Ex", `url('${fontUrl}') format('truetype')`, {
        weight: "600",
        style: "normal",
        display: "block",
      });

      fontLoadPromise = Promise.all([
        f1.load().then((f) => document.fonts.add(f)),
        f2.load().then((f) => document.fonts.add(f)),
        f3.load().then((f) => document.fonts.add(f)),
        f4.load().then((f) => document.fonts.add(f)),
      ])
        .then(() => {});
    }

    fontLoadPromise.then(() => {
      setFontLoaded(true);
      continueRender(handle);
    }).catch((error) => cancelRender(error));
  }, []);

  return fontLoaded;
}
