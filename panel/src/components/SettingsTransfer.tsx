import { Check, Copy, Download, FileUp, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api, type SettingsInspect } from "../api";
import { cn } from "../lib";
import { Button } from "./ui/button";

type Tab = "exportar" | "importar";

/**
 * Levar os ajustes para outro computador: um texto só (código CLIPFORGE1:…) com o visual padrão do projeto, os
 * ajustes de cada corte e as fontes que não vêm com o ClipForge. Copiar aqui, colar lá em Importar.
 */
export function SettingsTransfer({ open, onClose, onImported }: { open: boolean; onClose: () => void; onImported: (msg: string) => void }) {
  const [tab, setTab] = useState<Tab>("exportar");
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div role="dialog" aria-label="Exportar e importar ajustes" className="flex max-h-full w-[560px] max-w-full flex-col rounded-[8px] border border-border bg-surface shadow-xl">
        <div className="flex items-center justify-between border-b border-border px-4 py-2.5">
          <div className="flex gap-1">
            {(["exportar", "importar"] as Tab[]).map((t) => (
              <button
                key={t}
                onClick={() => setTab(t)}
                className={cn("h-7 rounded-[6px] px-3 text-[13px]", tab === t ? "bg-surface-2 text-fg" : "text-muted hover:text-fg")}
              >
                {t === "exportar" ? "Exportar" : "Importar"}
              </button>
            ))}
          </div>
          <button aria-label="Fechar" onClick={onClose} className="text-muted hover:text-fg">
            <X className="size-4" />
          </button>
        </div>
        <div className="min-h-0 overflow-y-auto p-4">{tab === "exportar" ? <ExportTab /> : <ImportTab onImported={onImported} />}</div>
      </div>
    </div>
  );
}

function ExportTab() {
  const [data, setData] = useState<Awaited<ReturnType<typeof api.settingsExport>> | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const area = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    api.settingsExport().then(setData).catch((e: Error) => setErr(e.message));
  }, []);
  if (err) return <p className="text-[12px] text-discarded">{err}</p>;
  if (!data) return <p className="text-[12px] text-muted">Montando o código…</p>;
  const s = data.summary;
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(data.code);
    } catch {
      area.current?.select();
      document.execCommand("copy");
    }
    setCopied(true);
    window.setTimeout(() => setCopied(false), 2500);
  };
  const download = () => {
    const url = URL.createObjectURL(new Blob([data.code], { type: "text/plain" }));
    const a = Object.assign(document.createElement("a"), { href: url, download: `ajustes-clipforge-${s.job}.txt` });
    a.click();
    URL.revokeObjectURL(url);
  };
  const parts = [
    s.visual ? `o visual padrão do projeto (${s.preset})` : null,
    s.clips ? `os ajustes de ${s.clips} ${s.clips === 1 ? "corte" : "cortes"}` : null,
    s.fonts.length ? `${s.fonts.length === 1 ? "1 fonte" : `${s.fonts.length} fontes`} que não vêm com o ClipForge` : null,
  ].filter(Boolean);
  return (
    <div className="space-y-3">
      <p className="text-[13px] text-fg">
        Este código leva {parts.length ? parts.join(", ").replace(/, ([^,]*)$/, " e $1") : "o visual deste lote"}: cortes, hook, ênfases,
        frases, capa, fontes, cores, movimento, zoom, emendas, pausas e palavras corrigidas ou ocultas.
      </p>
      <textarea
        ref={area}
        readOnly
        value={data.code}
        onFocus={(e) => e.currentTarget.select()}
        rows={5}
        className="w-full resize-none rounded-[6px] border border-border bg-bg px-3 py-2 font-mono text-[11px] break-all text-muted focus:outline-none"
      />
      <div className="flex items-center gap-2">
        <Button variant="primary" onClick={copy}>
          {copied ? <Check className="size-4" /> : <Copy className="size-4" />}
          {copied ? "Copiado" : "Copiar código"}
        </Button>
        <Button onClick={download}>
          <Download className="size-4" /> Salvar como arquivo
        </Button>
        <span className="ml-auto text-[12px] text-muted tabular-nums">{Math.round(data.chars / 1000)} mil caracteres</span>
      </div>
      <p className="text-[12px] text-muted">
        No outro computador, abra o painel, clique em Exportar / importar ajustes › Importar e cole. Os cortes só entram num lote do mesmo
        vídeo; num vídeo diferente vale o visual. Imagens inseridas nos cortes não vão no código.
      </p>
    </div>
  );
}

const STATE_LABEL: Record<string, string> = {
  muda: "muda",
  igual: "já igual",
  renderizado: "renderizado, fica como está",
  nao_preparado: "ainda não preparado",
};

function ImportTab({ onImported }: { onImported: (msg: string) => void }) {
  const [code, setCode] = useState("");
  const [info, setInfo] = useState<SettingsInspect | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [visual, setVisual] = useState(true);
  const [clips, setClips] = useState(true);
  const [visualAll, setVisualAll] = useState(false);
  const file = useRef<HTMLInputElement>(null);

  useEffect(() => {
    setInfo(null);
    setErr(null);
    if (!code.trim()) return;
    const t = window.setTimeout(() => {
      api
        .settingsInspect(code)
        .then((i) => {
          setInfo(i);
          setVisualAll(!i.same_source);
        })
        .catch((e: Error) => setErr(e.message));
    }, 250);
    return () => window.clearTimeout(t);
  }, [code]);

  const go = async () => {
    if (!info) return;
    setBusy(true);
    setErr(null);
    try {
      const r = await api.settingsImport(code, { visual, clips, visual_all: visualAll });
      const bits = [
        r.preset ? "visual padrão do projeto atualizado" : null,
        r.clips.length ? `${r.clips.length} ${r.clips.length === 1 ? "corte ajustado" : "cortes ajustados"}` : null,
        r.visual_all.length ? `visual aplicado em ${r.visual_all.length} ${r.visual_all.length === 1 ? "corte" : "cortes"}` : null,
        r.fonts.length ? `${r.fonts.length === 1 ? "1 fonte instalada" : `${r.fonts.length} fontes instaladas`}` : null,
      ].filter(Boolean);
      onImported(bits.length ? `Importado: ${bits.join(", ")}.` : "Nada mudou: os ajustes já eram iguais.");
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const changing = info?.clips.filter((c) => c.state === "muda") ?? [];
  const nothing = info && !(visual && info.visual) && !(clips && changing.length) && !(visualAll && info.visual);
  return (
    <div className="space-y-3">
      <textarea
        autoFocus
        value={code}
        onChange={(e) => setCode(e.target.value)}
        rows={5}
        placeholder="Cole aqui o código que começa com CLIPFORGE1:"
        className="w-full resize-none rounded-[6px] border border-border bg-bg px-3 py-2 font-mono text-[11px] break-all text-fg placeholder:font-sans placeholder:text-[13px] placeholder:text-muted focus:border-adjust focus:outline-none"
      />
      <div className="flex items-center gap-2">
        <Button size="sm" onClick={() => file.current?.click()}>
          <FileUp className="size-3.5" /> Abrir arquivo
        </Button>
        <input
          ref={file}
          type="file"
          accept=".txt,text/plain"
          className="hidden"
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) void f.text().then(setCode);
            e.target.value = "";
          }}
        />
      </div>
      {err && <p className="text-[12px] text-discarded">{err}</p>}
      {info && (
        <div className="space-y-3">
          <p className="text-[12px] text-muted">
            Exportado do lote {info.job}
            {info.exported_at ? ` em ${new Date(info.exported_at).toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" })}` : ""}.
            {info.same_source ? " Mesmo vídeo deste lote." : " É de outro vídeo: os cortes não entram, só o visual."}
          </p>
          {info.visual && (
            <Check2 checked={visual} onChange={setVisual} label={`Visual padrão do projeto (${info.preset})`}
              hint="Vale para os próximos lotes e para o “Restaurar padrão”." />
          )}
          {info.same_source && (
            <Check2
              checked={clips}
              onChange={setClips}
              disabled={!changing.length}
              label={changing.length ? `Ajustes de ${changing.length} ${changing.length === 1 ? "corte" : "cortes"}` : "Ajustes dos cortes: todos já iguais"}
              hint="Bordas, hook, ênfases, frases, capa, estilo, movimento, zoom e palavras. Ctrl+Z desfaz."
            />
          )}
          {info.same_source && clips && info.clips.length > 0 && (
            <ul className="max-h-36 space-y-0.5 overflow-y-auto rounded-[6px] border border-border px-3 py-2 text-[12px]">
              {info.clips.map((c) => (
                <li key={c.id} className="flex justify-between gap-3">
                  <span className={cn("truncate", c.state === "muda" ? "text-fg" : "text-muted")}>{c.title}</span>
                  <span className={cn("shrink-0", c.state === "renderizado" ? "text-adjust" : "text-muted")}>{STATE_LABEL[c.state]}</span>
                </li>
              ))}
            </ul>
          )}
          {info.rendered > 0 && clips && (
            <p className="text-[12px] text-muted">
              Cortes renderizados não mudam. Para trazer os ajustes deles, reabra cada um (Reabrir para editar) e importe de novo.
            </p>
          )}
          {info.visual && (
            <Check2 checked={visualAll} onChange={setVisualAll} label="Usar este visual em todos os cortes deste lote"
              hint="Só nos que não estão renderizados; a imagem da capa de cada corte fica como está." />
          )}
          {info.new_fonts.length > 0 && (
            <p className="text-[12px] text-muted">Fontes que serão instaladas: {info.new_fonts.join(", ")}.</p>
          )}
          <Button variant="primary" disabled={busy || Boolean(nothing)} onClick={go}>
            {busy ? "Importando…" : "Importar"}
          </Button>
        </div>
      )}
    </div>
  );
}

function Check2({ checked, onChange, label, hint, disabled }: { checked: boolean; onChange: (v: boolean) => void; label: string; hint?: string; disabled?: boolean }) {
  return (
    <label className={cn("flex cursor-pointer items-start gap-2.5", disabled && "cursor-not-allowed opacity-50")}>
      <input type="checkbox" className="mt-0.5 accent-[var(--color-accent)]" checked={checked && !disabled} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
      <span>
        <span className="block text-[13px] text-fg">{label}</span>
        {hint && <span className="block text-[12px] text-muted">{hint}</span>}
      </span>
    </label>
  );
}
