import { FolderOpen, Loader2, Play, RotateCcw, Square } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { RenderStatus } from "../api";
import { api } from "../api";
import { cn } from "../lib";
import { Button } from "./ui/button";

function fmtEta(s: number | null | undefined): string {
  if (s == null || !isFinite(s)) return "—";
  const m = Math.floor(s / 60);
  const r = Math.round(s % 60);
  return m >= 60 ? `${Math.floor(m / 60)}h${String(m % 60).padStart(2, "0")}` : m ? `${m}m${String(r).padStart(2, "0")}s` : `${r}s`;
}

function Bar({ pct, className }: { pct: number; className?: string }) {
  return (
    <div className="h-1.5 rounded-full bg-border">
      <div className={cn("h-1.5 rounded-full transition-[width] duration-500", className)} style={{ width: `${Math.max(0, Math.min(100, pct))}%` }} />
    </div>
  );
}

/** Painel de render: progresso real (frames), etapa, ETA, miniatura ao vivo, cancelar e abrir a pasta de entrega. */
export function RenderPanel({ initial, onFinished }: { initial: RenderStatus | null; onFinished: () => void }) {
  const [st, setSt] = useState<RenderStatus | null>(initial);
  const [tick, setTick] = useState(0);
  const [cancelling, setCancelling] = useState(false);
  const [retrying, setRetrying] = useState(false);
  useEffect(() => setSt(initial), [initial]);
  // Ref: o pai re-renderiza a cada 150 ms (playhead); a função muda e não pode reiniciar o polling.
  const finished = useRef(onFinished);
  finished.current = onFinished;
  const running = Boolean(st?.running);

  useEffect(() => {
    if (!running) return;
    let alive = true;
    const t = setInterval(async () => {
      try {
        const s = await api.renderStatus();
        if (!alive) return;
        setSt(s);
        setTick((n) => n + 1);
        if (!s.running) finished.current();
      } catch {
        /* painel reiniciando: tenta de novo no próximo tick */
      }
    }, 1000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [running]);

  if (!st) return null;
  const p = st.progress;
  const outputs = st.outputs ?? [];

  const retry = async () => {
    setRetrying(true);
    try {
      setSt(await api.renderApproved());
    } catch (e) {
      setSt({ ...st, error: e instanceof Error ? e.message : String(e) });
    } finally {
      setRetrying(false);
    }
  };

  const cancel = async () => {
    if (!window.confirm("Cancelar o render? Os cortes já prontos ficam na pasta de entrega.")) return;
    setCancelling(true);
    try {
      setSt(await api.renderCancel());
      finished.current();
    } finally {
      setCancelling(false);
    }
  };

  return (
    <div className="space-y-2.5">
      {running && (
        <>
          <div className="flex items-center justify-between text-[12px]">
            <span className="flex items-center gap-2 text-fg">
              <Loader2 className="size-3.5 animate-spin text-accent" />
              {p ? `Corte ${p.index}/${p.total}` : "Iniciando…"}
            </span>
            <span className="text-muted tabular-nums">{p ? `${p.batch_pct.toFixed(0)}% do lote` : ""}</span>
          </div>
          {p && (
            <>
              <div className="flex gap-2.5">
                <div className="aspect-[9/16] w-[54px] shrink-0 overflow-hidden rounded-[4px] border border-border bg-black">
                  {p.thumb && <img src={`/render-thumb?t=${tick >> 1}`} alt="" className="size-full object-cover" />}
                </div>
                <div className="min-w-0 flex-1 space-y-1.5">
                  <div className="truncate text-[12px] text-fg" title={p.title ?? ""}>{p.title ?? p.clip_id}</div>
                  <div className="flex justify-between text-[12px] text-muted tabular-nums">
                    <span className="capitalize">{p.stage}</span>
                    <span className="text-fg">{p.pct.toFixed(1)}%</span>
                  </div>
                  <Bar pct={p.pct} className="bg-accent" />
                  <div className="text-[11px] text-muted tabular-nums">
                    {p.frames_total ? `${p.frames_done}/${p.frames_total} frames` : " "}
                    {p.render_fps ? ` · ${p.render_fps.toFixed(1)} fps` : ""}
                  </div>
                </div>
              </div>
              <Bar pct={p.batch_pct} className="bg-approved" />
              <div className="flex justify-between text-[11px] text-muted tabular-nums">
                <span>Corte: {fmtEta(p.eta_clip_s)}</span>
                <span>Lote: {fmtEta(p.eta_batch_s)}</span>
                <span>{fmtEta(p.elapsed_s)} decorridos</span>
              </div>
            </>
          )}
          <Button className="w-full" variant="secondary" disabled={cancelling} onClick={cancel}>
            <Square className="size-3" /> {cancelling ? "Cancelando…" : "Cancelar"}
          </Button>
        </>
      )}
      {!running && st.finished_at && (
        <p className={cn("text-[12px]", st.cancelled ? "text-adjust" : st.returncode === 0 ? "text-muted" : "text-discarded")}>
          {st.cancelled
            ? `Render cancelado. ${outputs.length} corte(s) prontos ficaram na entrega.`
            : st.returncode === 0
              ? `Render concluído: ${st.done}/${st.total}${p ? ` em ${fmtEta(p.elapsed_s)}` : ""}.`
              : `Render falhou${st.failed.length ? ` em ${st.failed.join(", ")}` : ""}: ${st.error ?? "motivo no render-approved.log"}`}
        </p>
      )}
      {!running && st.finished_at && !st.cancelled && st.returncode !== 0 && (
        <Button className="w-full" disabled={retrying} onClick={retry}
          title="Cortes já renderizados vêm do cache: só o que falhou é feito de novo.">
          <RotateCcw className="size-3.5" /> {retrying ? "Recomeçando…" : "Tentar de novo"}
        </Button>
      )}
      {!running && st.clip_errors && Object.keys(st.clip_errors).length > 0 && (
        <ul className="space-y-0.5 text-[11px] text-discarded">
          {Object.entries(st.clip_errors).map(([cid, msg]) => (
            <li key={cid}>{cid}: {msg}</li>
          ))}
        </ul>
      )}
      {!running && outputs.length > 0 && (
        <ul className="max-h-40 space-y-0.5 overflow-y-auto">
          {outputs.map((o) => (
            <li key={o.id}>
              <a href={o.url} target="_blank" rel="noreferrer" title={o.path}
                className="flex items-center gap-2 rounded-[4px] px-1 py-0.5 text-[12px] text-fg/85 hover:bg-surface-2 hover:text-fg">
                <Play className="size-3 shrink-0 text-muted" />
                <span className="truncate">{o.title}</span>
              </a>
            </li>
          ))}
        </ul>
      )}
      {(outputs.length > 0 || running) && (
        <Button className="w-full" variant="secondary" onClick={() => void api.openFolder()} title={st.delivery_dir}>
          <FolderOpen className="size-3.5" /> Abrir pasta de entrega
        </Button>
      )}
    </div>
  );
}
