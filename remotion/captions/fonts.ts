import { useEffect, useState } from "react";
import { continueRender, delayRender } from "remotion";
import { fontSrc } from "../fontSrc";

export type CaptionFontGroup =
  | "widescreen"
  | "poppins"
  | "playfair"
  | "lora"
  | "inter"
  | "all";

interface FontFaceSpec {
  family: string;
  src: string;
  weight: string;
  style: "normal" | "italic";
}

const FONT_GROUPS: Record<Exclude<CaptionFontGroup, "all">, FontFaceSpec[]> = {
  widescreen: [
    {
      family: "Widescreen Ex SemiBold",
      src: "fonts/Widescreen-Ex-SemiBold.ttf",
      weight: "600",
      style: "normal",
    },
  ],
  poppins: [
    {
      family: "Poppins",
      src: "fonts/poppins/Poppins-Regular.ttf",
      weight: "400",
      style: "normal",
    },
    {
      family: "Poppins",
      src: "fonts/poppins/Poppins-SemiBold.ttf",
      weight: "600",
      style: "normal",
    },
    {
      family: "Poppins",
      src: "fonts/poppins/Poppins-Bold.ttf",
      weight: "700",
      style: "normal",
    },
    {
      family: "Poppins",
      src: "fonts/poppins/Poppins-BoldItalic.ttf",
      weight: "700",
      style: "italic",
    },
    {
      family: "Poppins",
      src: "fonts/poppins/Poppins-ExtraBold.ttf",
      weight: "800",
      style: "normal",
    },
    {
      family: "Poppins",
      src: "fonts/poppins/Poppins-Black.ttf",
      weight: "900",
      style: "normal",
    },
    {
      family: "Poppins",
      src: "fonts/poppins/Poppins-BlackItalic.ttf",
      weight: "900",
      style: "italic",
    },
  ],
  playfair: [
    {
      family: "Playfair Display",
      src: "fonts/playfair/PlayfairDisplay.ttf",
      weight: "400 900",
      style: "normal",
    },
    {
      family: "Playfair Display",
      src: "fonts/playfair/PlayfairDisplay-Italic.ttf",
      weight: "400 900",
      style: "italic",
    },
  ],
  lora: [
    {
      family: "Lora",
      src: "fonts/lora/Lora.ttf",
      weight: "400 700",
      style: "normal",
    },
    {
      family: "Lora",
      src: "fonts/lora/Lora-Italic.ttf",
      weight: "400 700",
      style: "italic",
    },
  ],
  inter: [
    {
      family: "Inter",
      src: "fonts/inter/Inter.ttf",
      weight: "100 900",
      style: "normal",
    },
  ],
};

const groupPromises = new Map<string, Promise<void>>();
const loadedGroups = new Set<string>();

async function loadFontFace(spec: FontFaceSpec): Promise<void> {
  if (typeof FontFace === "undefined" || typeof document === "undefined") {
    return;
  }
  const face = new FontFace(spec.family, fontSrc(spec.src.replace(/^fonts\//, "")), {
    weight: spec.weight,
    style: spec.style,
  });
  const loaded = await face.load();
  document.fonts.add(loaded);
}

export function ensureCaptionFontsLoaded(groups: CaptionFontGroup[]): Promise<void> {
  const expanded = groups.includes("all")
    ? (Object.keys(FONT_GROUPS) as Exclude<CaptionFontGroup, "all">[])
    : (groups as Exclude<CaptionFontGroup, "all">[]);

  const uniqueGroups = Array.from(new Set(expanded)).sort();
  const tasks = uniqueGroups.map((group) => {
    const existing = groupPromises.get(group);
    if (existing) {
      return existing;
    }
    const promise = Promise.all(
      (FONT_GROUPS[group] || []).map((spec) =>
        loadFontFace(spec).catch((err) => {
          console.warn(`[ClipForge Fonts] Falha ao carregar ${spec.src}:`, err);
        }),
      ),
    ).then(async () => {
      if (typeof document !== "undefined" && document.fonts?.ready) {
        await document.fonts.ready;
      }
      loadedGroups.add(group);
    });
    groupPromises.set(group, promise);
    return promise;
  });

  return Promise.all(tasks).then(() => undefined);
}

/** Garante carregamento das fontes locais antes de medir largura ou renderizar o frame. */
export function useCaptionFonts(groups: CaptionFontGroup[]): boolean {
  const key = Array.from(new Set(groups)).sort().join(",");
  const [ready, setReady] = useState<boolean>(() =>
    groups.every((g) => loadedGroups.has(g)),
  );

  useEffect(() => {
    if (ready) {
      return;
    }
    const handle = delayRender(`Carregando fontes locais: ${key}`);
    let active = true;
    ensureCaptionFontsLoaded(groups)
      .then(() => {
        if (active) {
          setReady(true);
        }
      })
      .finally(() => {
        continueRender(handle);
      });
    return () => {
      active = false;
    };
  }, [key, ready]);

  return ready;
}
