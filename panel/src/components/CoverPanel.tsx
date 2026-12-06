import { RotateCcw } from "lucide-react";
import type { Clip, CoverLook, HookLook, LookPatch, TextStyle } from "../api";
import { fmtTime } from "../api";
import { ALIGN_OPTS_J, HOOK_CAPS, PillEditor, Row, Segmented, Slider, TypoBlock, isLocked, useFonts, type TextHandlers } from "./TextPanel";
import { Button } from "./ui/button";

/** Campos de texto da capa (o resto é enquadramento da imagem e degradê). */
const TEXT_FIELDS = [
  "font", "emphFont", "uppercase", "shadow", "stroke", "glow", "box", "boxOpacity", "emphColor", "blend", "emphBlend",
  "align", "y", "maxWidth", "scale", "labelShow", "labelPos", "labelBg", "labelColor", "labelFont", "labelUppercase",
] as const;
export const COVER_DEFAULT_Y = 57;

/**
 * Capa (thumbnail): frame, enquadramento da imagem (zoom e posição, também arrastando na prévia) e o texto com os
 * mesmos ajustes do hook. Sem ajuste próprio, o texto da capa segue o visual do hook; qualquer ajuste aqui vale só
 * para a capa. Editar qualquer coisa abre a prévia da capa.
 */
export function CoverPanel({
  clip,
  ts,
  busy,
  handlers,
  coverView,
  onCoverView,
  onCoverFrame,
}: {
  clip: Clip;
  ts: TextStyle;
  busy: boolean;
  handlers: TextHandlers;
  coverView: boolean;
  onCoverView: (on: boolean) => void;
  onCoverFrame: () => void;
}) {
  const fonts = useFonts();
  const locked = isLocked(clip, busy);
  const cover: CoverLook = ts.cover ?? {};
  const hook: HookLook = ts.hook ?? {};
  // O que a capa mostra: o hook com os ajustes próprios da capa por cima.
  const look = { ...hook, ...cover } as HookLook;
  const own = TEXT_FIELDS.some((k) => cover[k] !== undefined);
  const set = (p: LookPatch<CoverLook>, commit = true) => {
    if (!coverView) onCoverView(true);
    handlers.onText({ cover: p }, commit);
  };
  const caps = clip.hook_lines.length > 0 ? HOOK_CAPS[clip.style.headline] ?? HOOK_CAPS.outline : undefined;
  const accent = clip.style.accent || "#ff7713";
  const y = cover.y ?? COVER_DEFAULT_Y;
  const zoom = cover.imgScale ?? 1;
  // Mover só faz sentido com zoom: o deslocamento máximo é a sobra da imagem (sem faixa preta na borda).
  const room = Math.max(0.5, (zoom - 1) * 50);
  return (
    <div className="space-y-5">
      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <span className="text-fg tabular-nums">
            {clip.cover_frame != null ? fmtTime(clip.cover_frame / 30) : <span className="text-muted">frame não definido</span>}
          </span>
          <div className="flex gap-1.5">
            <Button size="sm" disabled={!clip.dressed} onClick={() => onCoverView(!coverView)}>
              {coverView ? "Voltar ao vídeo" : "Ver capa"}
            </Button>
            <Button size="sm" disabled={locked} onClick={onCoverFrame} title="Usa o frame atual do player como imagem da capa">
              Usar este frame
            </Button>
          </div>
        </div>
        <p className="text-[12px] text-muted">
          A capa é a thumbnail do vídeo. Rosto e texto dentro da área 3:4 tracejada (grade do perfil).
        </p>
      </div>

      <div className="space-y-2.5">
        <div className="flex items-center justify-between">
          <span className="text-[12px] text-muted">Imagem</span>
          <span className="text-[12px] text-muted">{coverView ? "arraste na prévia · role para zoom" : ""}</span>
        </div>
        <Slider label="Zoom" value={zoom} min={1} max={3} step={0.01} fmt={(v) => `${Math.round(v * 100)}%`}
          disabled={locked} onChange={(v) => set({ imgScale: v <= 1.001 ? null : v }, false)} onCommit={() => set({}, true)} />
        <Slider label="Horizontal" value={cover.imgX ?? 0} min={-room} max={room} step={0.5} fmt={(v) => `${v > 0 ? "+" : ""}${Math.round(v)}%`}
          disabled={locked} onChange={(v) => set({ imgX: v || null }, false)} onCommit={() => set({}, true)} />
        <Slider label="Vertical" value={cover.imgY ?? 0} min={-room} max={room} step={0.5} fmt={(v) => `${v > 0 ? "+" : ""}${Math.round(v)}%`}
          disabled={locked} onChange={(v) => set({ imgY: v || null }, false)} onCommit={() => set({}, true)} />
        <Slider label="Degradê" value={cover.shade ?? 1} min={0} max={1} step={0.05} fmt={(v) => `${Math.round(v * 100)}%`}
          disabled={locked} onChange={(v) => set({ shade: v === 1 ? null : v }, false)} onCommit={() => set({}, true)} />
        {(cover.imgScale || cover.imgX || cover.imgY || cover.shade !== undefined) && (
          <button
            disabled={locked}
            onClick={() => set({ imgScale: null, imgX: null, imgY: null, shade: null })}
            className="flex items-center gap-1 text-[12px] text-muted hover:text-fg disabled:opacity-50"
          >
            <RotateCcw className="size-3" /> Imagem original
          </button>
        )}
      </div>

      {caps ? (
        <>
          <div className="space-y-2.5">
            <div className="flex items-center justify-between">
              <span className="text-[12px] text-muted">Texto</span>
              {own ? (
                <button
                  disabled={locked}
                  onClick={() => set(Object.fromEntries(TEXT_FIELDS.map((k) => [k, null])) as LookPatch<CoverLook>)}
                  className="flex items-center gap-1 text-[12px] text-muted hover:text-fg disabled:opacity-50"
                  title="Volta a usar o mesmo visual do hook do vídeo"
                >
                  <RotateCcw className="size-3" /> Igual ao hook
                </button>
              ) : (
                <span className="text-[12px] text-muted">igual ao hook do vídeo</span>
              )}
            </div>
            <Row label="Âncora">
              <Segmented
                value={y < 30 ? "topo" : y < 50 ? "centro" : "base"}
                disabled={locked}
                onChange={(v) => set({ y: v === "base" ? null : v === "centro" ? 38 : 16 })}
                options={[
                  { id: "topo", label: "Topo" },
                  { id: "centro", label: "Centro" },
                  { id: "base", label: "Base" },
                ]}
              />
            </Row>
            <Slider label="Vertical" value={y} min={12.5} max={80} step={0.5} fmt={(v) => `${Math.round(v)}%`}
              disabled={locked} onChange={(v) => set({ y: v }, false)} onCommit={() => set({}, true)} />
            <Row label="Alinhar">
              <Segmented value={look.align ?? "center"} disabled={locked} onChange={(v) => set({ align: v })} options={ALIGN_OPTS_J} />
            </Row>
            <Slider label="Largura" value={cover.maxWidth ?? 86} min={40} max={92} step={1} fmt={(v) => `${v}%`}
              disabled={locked} onChange={(v) => set({ maxWidth: v }, false)} onCommit={() => set({}, true)} />
            <Slider label="Tamanho" value={cover.scale ?? 1.2} min={0.6} max={2.2} step={0.05}
              fmt={(v) => (cover.scale === undefined ? "auto" : `${Math.round(v * 100)}%`)}
              disabled={locked} onChange={(v) => set({ scale: v }, false)} onCommit={() => set({}, true)} />
          </div>
          <TypoBlock
            title="Letra"
            caps={caps}
            look={look}
            fonts={fonts}
            accent={accent}
            disabled={locked}
            onChange={(p, commit) => set(p as LookPatch<CoverLook>, commit)}
            blendLabels={["linhas", "destaque"]}
          />
          <PillEditor
            clip={clip}
            hook={look}
            fonts={fonts}
            disabled={locked}
            setHook={(p) => set(p as LookPatch<CoverLook>)}
            onLabel={handlers.onLabel}
          />
        </>
      ) : (
        <p className="text-[12px] text-muted">Este corte está sem hook: a capa sai só com a imagem.</p>
      )}
    </div>
  );
}
