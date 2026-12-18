import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Volume2, X } from "lucide-react";
import { fmtTime, type Boundary, type BoundaryChoice, type TransitionEffect } from "../api";
import { cn } from "../lib";

const EFFECTS: { id: "auto" | TransitionEffect; label: string; title: string }[] = [
  { id: "auto", label: "Automática", title: "Volta à regra do corte (Movimento → Transições com som)" },
  { id: "off", label: "Sem", title: "Corte seco só neste ponto" },
  { id: "flash", label: "Flash", title: "Clarão branco com desfoque" },
  { id: "whip", label: "Chicote", title: "Passa para o lado com desfoque de movimento" },
  { id: "zoom", label: "Zoom", title: "Aproxima rápido na saída e volta na entrada (soco)" },
  { id: "glitch", label: "Glitch", title: "Tremida com cor e faixas digitais" },
  { id: "fade", label: "Preto", title: "Mergulho rápido no preto" },
];
export const EFFECT_NAME: Record<string, string> = { off: "sem", flash: "Flash", whip: "Chicote", zoom: "Zoom", glitch: "Glitch", fade: "Preto" };
const SOUND_OPTIONS: { id: string; label: string }[] = [
  { id: "auto", label: "Automático (combina com o efeito)" },
  { id: "whoosh", label: "Whoosh" },
  { id: "whoosh-longo", label: "Whoosh longo" },
  { id: "swish", label: "Swish" },
  { id: "estalo", label: "Estalo" },
  { id: "impacto", label: "Impacto" },
  { id: "glitch", label: "Glitch" },
  { id: "obturador", label: "Obturador" },
  { id: "zip", label: "Zip" },
  { id: "none", label: "Sem som" },
];
const AUTO_SOUND: Record<string, string> = { flash: "whoosh", whip: "swish", zoom: "impacto", glitch: "glitch", fade: "whoosh-longo" };
const KIND_NAME: Record<string, string> = { cut: "emenda", split: "divisão", camera: "troca de câmera", image: "imagem" };

export const boundaryTitle = (b: Boundary) => {
  const where = b.kinds.map((k) => KIND_NAME[k]).join(" + ");
  const now =
    b.state === "mark"
      ? `${EFFECT_NAME[b.effect ?? "flash"]} (escolhida)`
      : b.state === "off"
        ? "sem transição (tirada à mão)"
        : b.state === "auto"
          ? `${EFFECT_NAME[b.effect ?? "flash"]} (automática)`
          : "sem transição";
  return `${fmtTime(b.at)} · ${where} · ${now} — clique para escolher`;
};

/**
 * Escolha da transição de UMA emenda, como num editor de vídeo: abre em cima do ponto clicado na timeline.
 * O efeito vale só para este ponto; "Automática" devolve à regra do corte.
 */
export function BoundaryPicker({
  b,
  anchor,
  busy,
  onChoose,
  onClose,
  onSeek,
}: {
  b: Boundary;
  /** Posição do ponto na tela (px, coordenadas da janela). */
  anchor: { x: number; y: number };
  busy: boolean;
  onChoose: (c: BoundaryChoice) => void;
  onClose: () => void;
  onSeek: (outputSec: number) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [vol, setVol] = useState(b.volume ?? 35);
  useEffect(() => setVol(b.volume ?? 35), [b.volume, b.at]);
  const [left, setLeft] = useState(anchor.x - 150);
  useLayoutEffect(() => {
    const w = box.current?.offsetWidth ?? 300;
    setLeft(Math.max(8, Math.min(window.innerWidth - w - 8, anchor.x - w / 2)));
  }, [anchor.x]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    const onDown = (e: PointerEvent) => {
      const el = e.target as HTMLElement;
      if (!box.current?.contains(el) && !el.closest("[data-boundary]")) onClose();
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("pointerdown", onDown);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("pointerdown", onDown);
    };
  }, [onClose]);

  const chosen: "auto" | TransitionEffect = b.state === "mark" ? (b.effect ?? "flash") : b.state === "off" ? "off" : "auto";
  const mark = b.state === "mark";
  const sound = b.sound ?? "auto";
  const listen = () => {
    const snd = sound === "auto" ? AUTO_SOUND[b.effect ?? "flash"] : sound;
    if (!snd || snd === "none") return;
    const a = new Audio(`/sfx/transicoes/${snd}.mp3`);
    a.volume = Math.min(1, vol / 100 + 0.2);
    void a.play().catch(() => undefined);
  };
  const autoHint =
    b.state === "auto" || (b.state !== "mark" && b.effect)
      ? `Automática aqui: ${EFFECT_NAME[b.effect ?? "flash"]}`
      : "Automática aqui: nenhuma (regras em Movimento → Transições com som)";

  return (
    <div
      ref={box}
      role="dialog"
      aria-label="Transição da emenda"
      className="fixed z-50 w-[300px] space-y-2 rounded-[8px] border border-border bg-surface p-2.5 text-[12px] shadow-xl"
      style={{ left, bottom: window.innerHeight - anchor.y + 8 }}
    >
      <div className="flex items-center gap-2">
        <span className="font-medium text-fg">Transição em {fmtTime(b.at)}</span>
        <span className="truncate text-muted">{b.kinds.map((k) => KIND_NAME[k]).join(" + ")}</span>
        <button onClick={onClose} className="ml-auto text-muted hover:text-fg" aria-label="Fechar">
          <X className="size-3.5" />
        </button>
      </div>
      <div className="grid grid-cols-4 gap-1">
        {EFFECTS.map((e) => (
          <button
            key={e.id}
            disabled={busy}
            title={e.title}
            onClick={() => e.id !== chosen && onChoose({ effect: e.id })}
            className={cn(
              "h-7 rounded-[6px] border px-1 disabled:opacity-50",
              e.id === "auto" && "col-span-2",
              e.id === chosen ? "border-accent bg-surface-2 text-fg" : "border-border text-muted hover:text-fg",
            )}
          >
            {e.label}
          </button>
        ))}
      </div>
      <p className="text-[11px] text-muted">{chosen === "auto" ? autoHint : chosen === "off" ? "Corte seco neste ponto; os outros seguem como estão." : "Escolhida à mão: vale só neste ponto."}</p>
      {mark && (
        <>
          <div className="flex items-center gap-1.5">
            <span className="w-14 text-muted">Som</span>
            <select
              value={sound}
              disabled={busy}
              onChange={(e) => onChoose({ effect: b.effect ?? "flash", sound: e.target.value })}
              className="h-7 min-w-0 flex-1 rounded-[6px] border border-border bg-bg px-1 text-fg"
            >
              {SOUND_OPTIONS.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.label}
                </option>
              ))}
            </select>
            <button onClick={listen} className="text-muted hover:text-fg" title="Ouvir" aria-label="Ouvir o som">
              <Volume2 className="size-4" />
            </button>
          </div>
          <label className="flex items-center gap-1.5">
            <span className="w-14 text-muted">Volume</span>
            <input
              type="range"
              min={0}
              max={100}
              step={5}
              value={vol}
              disabled={busy}
              onChange={(e) => setVol(Number(e.target.value))}
              onPointerUp={() => vol !== b.volume && onChoose({ effect: b.effect ?? "flash", volume: vol })}
              onKeyUp={() => vol !== b.volume && onChoose({ effect: b.effect ?? "flash", volume: vol })}
              className="min-w-0 flex-1 accent-[#F5A524]"
              aria-label="Volume do som da transição"
            />
            <span className="w-9 text-right text-fg tabular-nums">{vol}%</span>
          </label>
        </>
      )}
      <button onClick={() => onSeek(Math.max(0, b.at - 1))} className="text-[11px] text-muted underline-offset-2 hover:text-fg hover:underline">
        Ver na prévia (1 s antes)
      </button>
    </div>
  );
}
