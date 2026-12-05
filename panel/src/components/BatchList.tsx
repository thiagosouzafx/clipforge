import { Ban, Check, CheckCheck, Circle, MessageSquare, PenLine, X } from "lucide-react";
import { CleanButton } from "./CleanButton";
import { RenderPanel } from "./RenderPanel";
import type { Batch, Clip, ClipStatus } from "../api";
import { fmtTime } from "../api";
import { cn } from "../lib";
import { Button } from "./ui/button";
import { SectionLabel } from "./ui/section";

export const STATUS_META: Record<ClipStatus, { label: string; icon: typeof Circle; color: string }> = {
  pendente: { label: "Pendente", icon: Circle, color: "text-muted" },
  editado: { label: "Editado, aguardando aprovação", icon: PenLine, color: "text-fg" },
  aprovado: { label: "Aprovado", icon: Check, color: "text-approved" },
  ajuste_pedido: { label: "Ajuste pedido", icon: MessageSquare, color: "text-adjust" },
  descartado: { label: "Descartado", icon: X, color: "text-discarded" },
  rejeitado: { label: "Rejeitado pela curadoria · você decide", icon: Ban, color: "text-discarded" },
  renderizado: { label: "Renderizado", icon: CheckCheck, color: "text-approved" },
};

export function StatusIcon({ status, className }: { status: ClipStatus; className?: string }) {
  const meta = STATUS_META[status];
  const Icon = meta.icon;
  return <Icon aria-label={meta.label} className={cn("size-3.5 shrink-0", meta.color, className)} strokeWidth={2.25} />;
}

interface Props {
  batch: Batch;
  selectedId: string | null;
  onSelect: (clip: Clip) => void;
  onRender: () => void;
  onRefresh: () => void;
  busy: boolean;
}

export function BatchList({ batch, selectedId, onSelect, onRender, onRefresh, busy }: Props) {
  const { progress, render } = batch;
  const waiting = batch.clips.filter((c) => c.status === "aprovado").length;
  const pct = progress.total ? (progress.approved / progress.total) * 100 : 0;

  return (
    <aside className="flex min-h-0 flex-col border-r border-border bg-surface">
      <SectionLabel
        className="mt-1"
        right={
          <span className="normal-case tracking-normal tabular-nums">
            <span className="text-fg">{progress.approved}</span>/{progress.total} aprovados
          </span>
        }
      >
        Lote
      </SectionLabel>
      <div className="mx-4 mb-2 h-1 rounded-full bg-border">
        <div className="h-1 rounded-full bg-approved transition-[width]" style={{ width: `${pct}%` }} />
      </div>

      <ol className="min-h-0 flex-1 overflow-y-auto px-2 pb-2">
        {batch.clips.map((clip, i) => {
          const active = clip.id === selectedId;
          return (
            <li key={clip.id}>
              <button
                onClick={() => onSelect(clip)}
                title={clip.title}
                className={cn(
                  "group flex h-9 w-full items-center gap-2.5 rounded-[6px] border-l-2 px-2 text-left",
                  active ? "border-accent bg-surface-2" : "border-transparent hover:bg-surface-2/60",
                  clip.status === "descartado" && "opacity-55",
                  clip.status === "rejeitado" && "opacity-70",
                )}
              >
                <StatusIcon status={clip.status} />
                <span className="w-5 shrink-0 text-[12px] text-muted tabular-nums">{String(i + 1).padStart(2, "0")}</span>
                <span className={cn("min-w-0 flex-1 truncate", active ? "text-fg" : "text-fg/85", clip.status === "descartado" && "line-through")}>
                  {clip.title}
                </span>
                <span className="shrink-0 text-[12px] text-muted tabular-nums">{fmtTime(clip.duration, false)}</span>
              </button>
            </li>
          );
        })}
      </ol>

      <div className="border-t border-border p-3">
        <RenderPanel initial={render} onFinished={onRefresh} />
        {!render?.running && (
          <Button className="mt-2 w-full" variant={waiting ? "primary" : "secondary"} disabled={!waiting || busy} onClick={onRender}>
            Renderizar aprovados
            {waiting > 0 && <span className="tabular-nums">({waiting})</span>}
          </Button>
        )}
        <div className="mt-2">
          <CleanButton disabled={Boolean(render?.running) || busy} />
        </div>
      </div>
    </aside>
  );
}
