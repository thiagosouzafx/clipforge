import { isOut } from "../lib";
import { AlertTriangle, Check, X } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import type { Clip, ClipStyle, Review, StyleOption, TextStyle } from "../api";
import { TextPanel, type TextHandlers } from "./TextPanel";
import { ZoomPanel, type ZoomHandlers } from "./ZoomPanel";
import { fmtDuration, fmtTime } from "../api";
import { cn } from "../lib";
import { Button } from "./ui/button";
import { SectionLabel } from "./ui/section";

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-[72px_1fr] gap-3 py-1.5">
      <dt className="pt-px text-[12px] text-muted">{label}</dt>
      <dd className="m-0 text-fg">{children}</dd>
    </div>
  );
}

const REVIEW_ICON: Record<Review["status"], { icon: typeof Check; label: string; cls: string }> = {
  passa: { icon: Check, label: "passa", cls: "text-fg" },
  revisar: { icon: AlertTriangle, label: "revisar", cls: "text-accent" },
  rejeitar: { icon: X, label: "rejeitar", cls: "text-muted" },
  blocked: { icon: X, label: "bloqueado", cls: "text-muted" },
};

function Editorial({ clip }: { clip: Clip }) {
  return (
    <div className="px-4 pb-4">
      <h2 className="mb-1 text-[14px] font-semibold leading-snug text-fg">{clip.title}</h2>
      <p className="mb-3 text-[12px] text-muted tabular-nums">
        {fmtTime(clip.start, false)} – {fmtTime(clip.end, false)} · {fmtDuration(clip.duration)} · v{clip.version}
      </p>

      {clip.adjust_notes.length > 0 && (
        <div className="mb-3 rounded-[6px] border border-adjust/40 bg-adjust/10 px-3 py-2">
          <div className="mb-1 text-[12px] font-medium text-adjust">Ajuste pedido</div>
          {clip.adjust_notes.map((n, i) => (
            <p key={i} className="text-fg">{n}</p>
          ))}
        </div>
      )}

      <dl className="m-0">
        <Field label="Hook">“{clip.hook}”</Field>
        <Field label="Ideia">{clip.central_idea}</Field>
        <Field label="Fim">“{clip.ending}”</Field>
        <Field label="Voz">{clip.voice_label ?? <span className="text-muted">Corte comum</span>}</Field>
      </dl>

      <div className="mt-3 border-t border-border pt-3">
        <div className="mb-1.5 text-[12px] text-muted">Pareceres</div>
        <ul className="space-y-1.5">
          {clip.reviews.map((r) => {
            const meta = REVIEW_ICON[r.status] ?? REVIEW_ICON.revisar;
            const Icon = meta.icon;
            return (
              <li key={r.role} className="grid grid-cols-[20px_64px_1fr] items-start gap-1">
                <span className="font-semibold text-fg">{r.role}</span>
                <span className={cn("flex items-center gap-1 text-[12px]", meta.cls)}>
                  <Icon className="size-3.5" strokeWidth={2.25} />
                  {meta.label}
                </span>
                <span className="text-[12px] text-muted">{r.note}</span>
              </li>
            );
          })}
        </ul>
      </div>
    </div>
  );
}

/** Miniatura funcional do preset quando não há amostra Remotion renderizada. */
function Mock({ kind, id }: { kind: "captions" | "headlines"; id: string }) {
  const base = "flex size-full flex-col items-center justify-center gap-0.5 text-center leading-tight";
  if (id === "none") return <div className={cn(base, "text-muted")}>—</div>;
  if (kind === "captions") {
    switch (id) {
      case "karaoke":
        return (
          <div className={cn(base, "font-bold uppercase text-[11px]")}>
            <span>
              o <span className="text-accent">futuro</span> de
            </span>
          </div>
        );
      case "stacked":
        return (
          <div className={cn(base, "font-extrabold uppercase text-[12px]")}>
            <span>o futuro</span>
            <span className="text-[14px]">de Deus</span>
          </div>
        );
      case "scatter":
        return (
          <div className={cn(base, "font-bold uppercase text-[11px]")}>
            <span className="-translate-x-3">o futuro</span>
            <span className="translate-x-3 text-[13px]">de Deus</span>
          </div>
        );
      case "serifada":
        return <div className={cn(base, "font-serif italic text-[13px]")}>o futuro de Deus</div>;
      default:
        return <div className={cn(base, "text-[11px] font-medium")}>o futuro de Deus</div>;
    }
  }
  switch (id) {
    case "outline":
      return (
        <div
          className={cn(base, "font-extrabold uppercase text-[12px] text-bg")}
          style={{ textShadow: "1px 0 #EDEDEF, -1px 0 #EDEDEF, 0 1px #EDEDEF, 0 -1px #EDEDEF" }}
        >
          O futuro
        </div>
      );
    case "card":
      return (
        <div className={base}>
          <span className="rounded-[3px] bg-fg px-1.5 py-0.5 text-[11px] font-extrabold uppercase text-bg">O futuro</span>
        </div>
      );
    case "realce":
      return (
        <div className={cn(base, "font-extrabold uppercase text-[12px]")}>
          <span className="bg-accent px-1 text-bg">O futuro</span>
        </div>
      );
    default:
      return (
        <div className={cn(base, "uppercase text-[11px]")}>
          <span className="font-light">o futuro</span>
          <span className="font-extrabold">de Deus</span>
        </div>
      );
  }
}

function PresetGrid({
  kind,
  options,
  value,
  disabled,
  onPick,
}: {
  kind: "captions" | "headlines";
  options: StyleOption[];
  value: string;
  disabled: boolean;
  onPick: (id: string) => void;
}) {
  return (
    <div className="grid grid-cols-3 gap-2">
      {options.map((o) => {
        const active = o.id === value;
        return (
          <button
            key={o.id}
            disabled={disabled}
            onClick={() => !active && onPick(o.id)}
            className={cn(
              "flex flex-col overflow-hidden rounded-[6px] border text-left transition-colors disabled:cursor-wait",
              active ? "border-accent" : "border-border hover:border-muted",
            )}
          >
            <div className="h-[64px] w-full bg-bg text-fg">
              {o.image ? <img src={o.image} alt="" className="size-full object-cover" /> : <Mock kind={kind} id={o.id} />}
            </div>
            <div className={cn("h-7 border-t px-2 text-[12px] leading-7", active ? "border-accent text-fg" : "border-border text-muted")}>
              {o.name}
            </div>
          </button>
        );
      })}
    </div>
  );
}

const ELEMENTS: { id: string; name: string }[] = [
  { id: "tracking", name: "Enquadramento automático (rosto e quem fala)" },
  { id: "zoomAuto", name: "Aproximação lenta" },
  { id: "flashCut", name: "Flash e whoosh nos cortes (SFX)" },
];

function HookEditor({ clip, busy, onSave }: { clip: Clip; busy: boolean; onSave: (lines: string[], accent: number) => void }) {
  const [lines, setLines] = useState<string[]>(clip.hook_lines);
  const [accent, setAccent] = useState<number>(clip.hook_accent_line ?? 0);
  useEffect(() => {
    setLines(clip.hook_lines.length ? clip.hook_lines : [""]);
    setAccent(clip.hook_accent_line ?? 0);
  }, [clip.id, clip.hook_lines.join("|"), clip.hook_accent_line]);
  const dirty = lines.join("|") !== clip.hook_lines.join("|") || accent !== (clip.hook_accent_line ?? 0);
  return (
    <div className="space-y-1.5">
      {lines.map((line, i) => (
        <div key={i} className="flex items-center gap-2">
          <button
            onClick={() => setAccent(i)}
            aria-label={`Linha ${i + 1} em destaque`}
            title="Linha em destaque"
            className={cn("size-3.5 shrink-0 rounded-full border", accent === i ? "border-accent bg-accent" : "border-border hover:border-muted")}
          />
          <input
            value={line}
            maxLength={32}
            onChange={(e) => setLines(lines.map((l, j) => (j === i ? e.target.value.toUpperCase() : l)))}
            onKeyDown={(e) => e.key === "Enter" && dirty && onSave(lines, accent)}
            className="h-7 min-w-0 flex-1 rounded-[6px] border border-border bg-bg px-2 text-[12px] uppercase text-fg focus:border-accent focus:outline-none"
          />
          {lines.length > 1 && (
            <button className="text-[12px] text-muted hover:text-fg" onClick={() => setLines(lines.filter((_, j) => j !== i))} aria-label="Remover linha">
              ×
            </button>
          )}
        </div>
      ))}
      <div className="flex items-center justify-between pt-1">
        <button
          className="text-[12px] text-muted hover:text-fg disabled:opacity-40"
          disabled={lines.length >= 3}
          onClick={() => setLines([...lines, ""])}
        >
          + linha
        </button>
        <Button size="sm" variant={dirty ? "primary" : "secondary"} disabled={!dirty || busy} onClick={() => onSave(lines, accent)}>
          Salvar hook
        </Button>
      </div>
    </div>
  );
}

export interface StyleHandlers {
  onStyle: (patch: Partial<ClipStyle>) => void;
  onHook: (lines: string[], accentLine: number) => void;
  onCover: () => void;
  /** Prévia da capa desenhada (hook diagramado na área 3:4) no lugar do vídeo. */
  coverView: boolean;
  onCoverView: (on: boolean) => void;
}

function StylePanel({ clip, busy, handlers }: { clip: Clip; busy: boolean; handlers: StyleHandlers }) {
  const { captions, headlines } = clip.style_options;
  const locked = busy || isOut(clip.status) || clip.status === "renderizado";
  const els = clip.style.elements || {};
  return (
    <div className="space-y-5 px-4 pb-6">
      <div>
        <div className="mb-2 text-[12px] text-muted">Legenda</div>
        <PresetGrid kind="captions" options={captions} value={clip.style.captions} disabled={locked}
          onPick={(id) => handlers.onStyle({ captions: id })} />
      </div>
      {headlines.length > 0 && (
        <div>
          <div className="mb-2 text-[12px] text-muted">Hook na tela</div>
          <PresetGrid kind="headlines" options={headlines} value={clip.style.headline} disabled={locked}
            onPick={(id) => handlers.onStyle({ headline: id })} />
          {clip.style.headline !== "none" && (
            <div className="mt-3">
              <HookEditor clip={clip} busy={locked} onSave={handlers.onHook} />
            </div>
          )}
        </div>
      )}
      <div>
        <div className="mb-1.5 text-[12px] text-muted">Movimento e efeitos</div>
        <ul className="space-y-0.5">
          {ELEMENTS.map((el) => (
            <li key={el.id}>
              <label className="flex h-7 cursor-pointer items-center gap-2 text-fg">
                <input
                  type="checkbox"
                  className="accent-[#F5A524]"
                  disabled={locked}
                  checked={Boolean(els[el.id])}
                  onChange={(e) => handlers.onStyle({ elements: { ...els, [el.id]: e.target.checked } })}
                />
                {el.name}
              </label>
            </li>
          ))}
        </ul>
      </div>
      <div>
        <div className="mb-1.5 text-[12px] text-muted">Capa</div>
        <div className="flex items-center justify-between">
          <span className="text-fg tabular-nums">
            {clip.cover_frame != null ? fmtTime(clip.cover_frame / 30) : <span className="text-muted">não definida</span>}
          </span>
          <div className="flex gap-1.5">
            <Button size="sm" disabled={!clip.dressed} onClick={() => handlers.onCoverView(!handlers.coverView)}>
              {handlers.coverView ? "Voltar ao vídeo" : "Ver capa"}
            </Button>
            <Button size="sm" disabled={locked} onClick={handlers.onCover}>
              Usar este frame
            </Button>
          </div>
        </div>
        <p className="mt-1.5 text-[12px] text-muted">
          A capa é o frame escolhido sem legenda, com o hook diagramado. Rosto e texto ficam dentro da área 3:4 (a grade do
          perfil), marcada em tracejado na prévia.
        </p>
      </div>
    </div>
  );
}

export interface VisualHandlers {
  onUndo: () => void;
  onRedo: () => void;
  onApplyAll: () => void;
  onSaveDefault: () => void;
  scope: () => Promise<{ change: { id: string; title: string }[]; approved: string[] }>;
}

/** Topo do inspector: copia TODO o visual deste corte para o lote, com confirmação inline. */
function VisualBar({ clip, busy, handlers }: { clip: Clip; busy: boolean; handlers: VisualHandlers }) {
  const [scope, setScope] = useState<{ change: { id: string; title: string }[]; approved: string[] } | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setScope(null);
    setError(null);
  }, [clip.id]);
  const locked = busy || !clip.dressed || isOut(clip.status);
  const h = clip.history;
  return (
    <div className="space-y-2 border-b border-border px-4 py-3">
      <div className="flex items-center justify-between text-[12px] text-muted">
        <span>Histórico deste corte</span>
        <div className="flex gap-1">
          <button
            className="rounded-[6px] px-2 py-0.5 hover:bg-bg hover:text-fg disabled:opacity-40 disabled:hover:bg-transparent"
            disabled={busy || !h?.undo}
            onClick={handlers.onUndo}
            title={h?.undo ? `Desfazer ${h.undoLabel ?? "ajuste"} (Ctrl+Z)` : "Nada para desfazer"}
          >
            ↶ Desfazer{h?.undo ? ` · ${h.undo}` : ""}
          </button>
          <button
            className="rounded-[6px] px-2 py-0.5 hover:bg-bg hover:text-fg disabled:opacity-40 disabled:hover:bg-transparent"
            disabled={busy || !h?.redo}
            onClick={handlers.onRedo}
            title={h?.redo ? `Refazer ${h.redoLabel ?? "ajuste"} (Ctrl+Shift+Z)` : "Nada para refazer"}
          >
            ↷ Refazer{h?.redo ? ` · ${h.redo}` : ""}
          </button>
        </div>
      </div>
      <div className="flex gap-2">
        <Button
          size="sm"
          className="flex-1"
          disabled={locked || loading}
          onClick={async () => {
            setLoading(true);
            setError(null);
            try {
              setScope(await handlers.scope());
            } catch (err) {
              setError((err as Error).message);
            } finally {
              setLoading(false);
            }
          }}
        >
          Usar este visual em todos os cortes
        </Button>
        <Button size="sm" variant="ghost" disabled={locked} onClick={handlers.onSaveDefault} title="Grava em presets/ivp-culto.yaml">
          Salvar como padrão do projeto
        </Button>
      </div>
      {error && <p className="text-[12px] text-discarded">{error}</p>}
      {scope && (
        <div className="rounded-[6px] border border-border bg-bg px-3 py-2 text-[12px]">
          {scope.change.length === 0 ? (
            <div className="flex items-center justify-between">
              <span className="text-muted">Os outros cortes já usam este visual.</span>
              <button className="text-muted hover:text-fg" onClick={() => setScope(null)}>
                Fechar
              </button>
            </div>
          ) : (
            <>
              <p className="text-fg">
                {scope.change.length} corte{scope.change.length > 1 ? "s" : ""} vão receber estilo, fontes, cores, efeitos,
                posições e pill deste corte. Texto do hook, ênfases e bordas não mudam.
              </p>
              {scope.approved.length > 0 && (
                <p className="mt-1 text-accent">
                  {scope.approved.length} já aprovado{scope.approved.length > 1 ? "s" : ""} volta
                  {scope.approved.length > 1 ? "m" : ""} para aprovação:{" "}
                  {scope.change.filter((c) => scope.approved.includes(c.id)).map((c) => c.title).join(", ")}.
                </p>
              )}
              <div className="mt-2 flex gap-2">
                <Button
                  size="sm"
                  variant="primary"
                  disabled={busy}
                  onClick={() => {
                    setScope(null);
                    handlers.onApplyAll();
                  }}
                >
                  Aplicar a {scope.change.length}
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setScope(null)}>
                  Cancelar
                </Button>
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}

export function Inspector({
  clip,
  busy,
  handlers,
  ts,
  textHandlers,
  visualHandlers,
  zoomHandlers,
  picking,
}: {
  clip: Clip;
  busy: boolean;
  handlers: StyleHandlers;
  ts: TextStyle;
  textHandlers: TextHandlers;
  visualHandlers: VisualHandlers;
  zoomHandlers: ZoomHandlers;
  picking: boolean;
}) {
  return (
    <aside className="flex min-h-0 flex-col overflow-y-auto border-l border-border bg-surface">
      <VisualBar clip={clip} busy={busy} handlers={visualHandlers} />
      <SectionLabel className="mt-1">Editorial</SectionLabel>
      <Editorial clip={clip} />
      <div className="border-t border-border" />
      <SectionLabel className="mt-1">Estilo</SectionLabel>
      <StylePanel clip={clip} busy={busy} handlers={handlers} />
      <div className="border-t border-border" />
      <SectionLabel className="mt-1">Zoom</SectionLabel>
      <ZoomPanel clip={clip} busy={busy} picking={picking} handlers={zoomHandlers} />
      <div className="border-t border-border" />
      <SectionLabel className="mt-1">Texto</SectionLabel>
      <TextPanel clip={clip} ts={ts} busy={busy} handlers={textHandlers} />
    </aside>
  );
}
