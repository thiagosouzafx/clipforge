import { useEffect, useState } from "react";
import type { Clip, ZoomAnchor, ZoomCfg, ZoomMode } from "../api";
import { cn } from "../lib";
import { Row, Segmented, Slider } from "./TextPanel";

export interface ZoomHandlers {
  onZoom: (patch: Partial<ZoomCfg>) => void;
  /** Liga o modo "clicar na prévia define o ponto" (âncora livre). */
  onPickPoint: (on: boolean) => void;
}

const MODES: { id: ZoomMode; label: string; title: string }[] = [
  { id: "off", label: "Desligado", title: "Sem punch-in" },
  { id: "cuts", label: "Todas as emendas", title: "Punch-in alternado em cada emenda (o comportamento antigo)" },
  { id: "marked", label: "Só marcados", title: "Só nos trechos marcados como ênfase na linha do tempo (tecla Z)" },
];

const ANCHORS: { id: ZoomAnchor; label: string; title: string }[] = [
  { id: "face", label: "Rosto", title: "Segue o rosto pelo tracking" },
  { id: "center", label: "Centro", title: "Centro do quadro" },
  { id: "upper", label: "Terço sup.", title: "Terço superior do quadro" },
  { id: "free", label: "Livre", title: "Clique na prévia para definir o ponto" },
];

/** Inspector · Zoom: modo global, âncora, intensidade e curva. A ênfase por trecho é marcada na linha do tempo. */
export function ZoomPanel({
  clip,
  busy,
  picking,
  handlers,
}: {
  clip: Clip;
  busy: boolean;
  picking: boolean;
  handlers: ZoomHandlers;
}) {
  const z: ZoomCfg = clip.zoom ?? { mode: "cuts", anchor: "face", intensity: 10, curve: "suave" };
  const [inten, setInten] = useState(z.intensity);
  useEffect(() => setInten(z.intensity), [clip.id, z.intensity]);
  const locked = busy || clip.status === "descartado" || clip.status === "renderizado";
  const marked = clip.zoom_segments?.length ?? 0;
  return (
    <div className="space-y-2.5 px-4 pb-5">
      <Segmented value={z.mode} options={MODES} disabled={locked} onChange={(mode) => handlers.onZoom({ mode })} />
      {z.mode === "marked" && (
        <p className="text-[12px] text-muted">
          {marked ? `${marked} trecho${marked > 1 ? "s" : ""} com ênfase.` : "Nenhum trecho marcado."} Selecione um trecho na
          linha do tempo e aperte <kbd className="rounded-[3px] border border-border px-1 text-fg">Z</kbd>.
        </p>
      )}
      {z.mode !== "off" && (
        <>
          <Row label="Âncora">
            <Segmented value={z.anchor} options={ANCHORS} disabled={locked} onChange={(anchor) => handlers.onZoom({ anchor })} />
          </Row>
          {z.anchor === "free" && (
            <Row label="Ponto">
              <div className="flex items-center gap-2">
                <button
                  disabled={locked}
                  onClick={() => handlers.onPickPoint(!picking)}
                  className={cn(
                    "h-7 rounded-[6px] border px-2.5 text-[12px] disabled:opacity-50",
                    picking ? "border-accent bg-surface-2 text-fg" : "border-border text-muted hover:text-fg",
                  )}
                >
                  {picking ? "Clique na prévia…" : "Definir na prévia"}
                </button>
                <span className="text-[12px] text-muted tabular-nums">
                  {Math.round(z.x ?? 50)}% × {Math.round(z.y ?? 40)}%
                </span>
              </div>
            </Row>
          )}
          <Slider
            label="Intensidade"
            value={inten}
            min={2}
            max={40}
            step={1}
            fmt={(v) => `${v}%`}
            disabled={locked}
            onChange={setInten}
            onCommit={() => inten !== z.intensity && handlers.onZoom({ intensity: inten })}
          />
          <Row label="Curva">
            <Segmented
              value={z.curve}
              options={[
                { id: "suave", label: "Suave", title: "Rampa curta de entrada e saída" },
                { id: "seco", label: "Seco", title: "Punch-in instantâneo" },
              ]}
              disabled={locked}
              onChange={(curve) => handlers.onZoom({ curve })}
            />
          </Row>
        </>
      )}
    </div>
  );
}
