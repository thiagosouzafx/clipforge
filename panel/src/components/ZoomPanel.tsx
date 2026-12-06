import { isOut } from "../lib";
import { useEffect, useState } from "react";
import type { Clip, ZoomAnchor, ZoomCfg, ZoomEasing, ZoomEffect, ZoomMode } from "../api";
import { cn } from "../lib";
import { Row, Segmented, Slider } from "./TextPanel";

export interface ZoomHandlers {
  onZoom: (patch: Partial<ZoomCfg>) => void;
  /** Liga o modo "clicar na prévia define o ponto" (âncora livre). */
  onPickPoint: (on: boolean) => void;
}

const MODES: { id: ZoomMode; label: string; title: string }[] = [
  { id: "off", label: "Desligado", title: "Sem ênfase no vídeo" },
  { id: "marked", label: "Ligado", title: "Trechos marcados com Z e, se escolhido, intercalado nas emendas" },
];

const EFFECTS: { id: ZoomEffect; label: string; title: string }[] = [
  { id: "pulso", label: "Pulso", title: "Aproxima animado e volta animado no fim do trecho" },
  { id: "fixo", label: "Fixo", title: "Corte seco para o zoom e de volta, sem animação" },
  { id: "entrada", label: "Entrada", title: "Só a entrada é animada; a saída é seca" },
  { id: "empurrao", label: "Empurrão", title: "Aproximação lenta e contínua durante o trecho inteiro (dramático)" },
  { id: "impacto", label: "Impacto", title: "Punch rápido que passa um pouco do ponto, com um tremor curto (punchline)" },
];

const EASINGS: { id: ZoomEasing; label: string; title: string }[] = [
  { id: "suave", label: "Suave", title: "Começa rápido e desacelera (ease-out)" },
  { id: "linear", label: "Linear", title: "Velocidade constante" },
  { id: "forte", label: "Forte", title: "Arranque bem rápido e assenta devagar (ease-out expo)" },
  { id: "elastico", label: "Elástico", title: "Passa um pouco do ponto e volta" },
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
  const z: ZoomCfg = clip.zoom ?? { mode: "cuts", anchor: "face", intensity: 25, curve: "suave", effect: "fixo" };
  const [inten, setInten] = useState(z.intensity);
  useEffect(() => setInten(z.intensity), [clip.id, z.intensity]);
  const effect: ZoomEffect = z.effect ?? (z.curve === "seco" ? "fixo" : "pulso");
  const animated = effect !== "fixo";
  const [inMs, setInMs] = useState(z.inMs ?? 250);
  useEffect(() => setInMs(z.inMs ?? 250), [clip.id, z.inMs]);
  const locked = busy || isOut(clip.status) || clip.status === "renderizado";
  const marked = clip.zoom_segments?.length ?? 0;
  const mode: ZoomMode = z.mode === "cuts" ? "marked" : z.mode;
  const alternate = Boolean(z.alternate) || z.mode === "cuts";
  return (
    <div className="space-y-2.5 px-4 pb-5">
      <Segmented value={mode} options={MODES} disabled={locked} onChange={(m) => handlers.onZoom({ mode: m })} />
      <label className="flex cursor-pointer items-start gap-2 text-[12px] text-fg">
        <input
          type="checkbox"
          className="mt-0.5 accent-[#F5A524]"
          disabled={locked}
          checked={mode !== "off" && alternate}
          onChange={(e) => handlers.onZoom({ alternate: e.target.checked })}
        />
        <span>
          Intercalar nas emendas
          <span className="block text-muted">
            Depois de cada pausa ou palavra removida, alterna entre ênfase e plano normal: o corte fica disfarçado
            (combina com o J-cut).
          </span>
        </span>
      </label>
      {mode === "marked" && (
        <p className="text-[12px] text-muted">
          {marked ? `${marked} trecho${marked > 1 ? "s" : ""} marcado${marked > 1 ? "s" : ""}.` : "Nenhum trecho marcado."} Selecione
          palavras ou um trecho na linha do tempo e aperte <kbd className="rounded-[3px] border border-border px-1 text-fg">Z</kbd>.
        </p>
      )}
      {mode !== "off" && (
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
          <div className="text-[12px] text-muted">Efeito da ênfase</div>
          <Segmented value={effect} options={EFFECTS} disabled={locked} onChange={(effect) => handlers.onZoom({ effect })} />
          <p className="text-[12px] text-muted">{EFFECTS.find((e) => e.id === effect)?.title}</p>
          {animated && (
            <>
              <Slider
                label={effect === "empurrao" ? "Duração mínima" : "Entrada"}
                value={inMs}
                min={60}
                max={1500}
                step={20}
                fmt={(v) => `${v} ms`}
                disabled={locked}
                onChange={setInMs}
                onCommit={() => inMs !== (z.inMs ?? 250) && handlers.onZoom({ inMs })}
              />
              {effect !== "empurrao" && effect !== "impacto" && (
                <Row label="Curva">
                  <Segmented
                    value={z.easing ?? "suave"}
                    options={EASINGS}
                    disabled={locked}
                    onChange={(easing) => handlers.onZoom({ easing })}
                  />
                </Row>
              )}
            </>
          )}
        </>
      )}
    </div>
  );
}
