import { Check, ChevronDown, ChevronRight, Copy, Download, FileUp, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, type SettingsCatalog, type SettingsExport, type SettingsInspect } from "../api";
import { cn } from "../lib";
import { Button } from "./ui/button";

type Tab = "exportar" | "importar";
const BIG = 200_000; // acima disso o código não aparece na caixa (trava o navegador): copiar ou salvar arquivo

/**
 * Levar os ajustes para outro computador: um código CLIPFORGE1:… (ou .txt) com o que o usuário marcar na lista: o
 * visual padrão do projeto, cada tipo de ajuste dos cortes e as fontes. Importar mostra o que veio e aplica só o marcado.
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
      <div role="dialog" aria-label="Exportar e importar ajustes" className="flex max-h-full w-[640px] max-w-full flex-col rounded-[8px] border border-border bg-surface shadow-xl">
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

/** Lista de tudo o que dá para levar, por seção, com marcar tudo / limpar por seção e no geral. */
function PartsChecklist({
  catalog,
  available,
  selected,
  onChange,
  note,
  disabledSections = [],
}: {
  catalog: SettingsCatalog;
  available: Record<string, number>;
  selected: Set<string>;
  onChange: (s: Set<string>) => void;
  note: (section: string, id: string, n: number) => string;
  disabledSections?: string[];
}) {
  const usable = (sec: string, id: string) => !disabledSections.includes(sec) && (available[id] ?? 0) > 0;
  const all = catalog.sections.flatMap((s) => s.items.filter((i) => usable(s.id, i.id)).map((i) => i.id));
  const set = (ids: string[], on: boolean) => {
    const next = new Set(selected);
    ids.forEach((id) => (on ? next.add(id) : next.delete(id)));
    onChange(next);
  };
  const count = all.filter((id) => selected.has(id)).length;
  return (
    <div className="space-y-2">
      <div className="flex items-center gap-2 text-[12px]">
        <span className="text-muted">
          {count} de {all.length} marcados
        </span>
        <button onClick={() => set(all, true)} className="ml-auto text-fg underline-offset-2 hover:underline">
          Selecionar todas
        </button>
        <button onClick={() => set(all, false)} className="text-muted underline-offset-2 hover:text-fg hover:underline">
          Limpar
        </button>
      </div>
      {catalog.sections.map((sec) => {
        const ids = sec.items.filter((i) => usable(sec.id, i.id)).map((i) => i.id);
        const on = ids.filter((id) => selected.has(id)).length;
        const off = disabledSections.includes(sec.id);
        return (
          <fieldset key={sec.id} className={cn("rounded-[6px] border border-border px-3 py-2", off && "opacity-60")}>
            <legend className="px-1">
              <label className={cn("flex items-center gap-2 text-[13px] font-medium text-fg", ids.length ? "cursor-pointer" : "cursor-not-allowed")}>
                <input
                  type="checkbox"
                  className="accent-[var(--color-accent)]"
                  disabled={!ids.length}
                  checked={ids.length > 0 && on === ids.length}
                  ref={(el) => {
                    if (el) el.indeterminate = on > 0 && on < ids.length;
                  }}
                  onChange={(e) => set(ids, e.target.checked)}
                />
                {sec.label}
              </label>
            </legend>
            <p className="mb-1.5 text-[11px] text-muted">{sec.hint}</p>
            <div className="grid gap-x-4 gap-y-1 sm:grid-cols-1">
              {sec.items.map((it) => {
                const n = available[it.id] ?? 0;
                const ok = usable(sec.id, it.id);
                return (
                  <label key={it.id} className={cn("flex items-start gap-2 text-[12px]", ok ? "cursor-pointer text-fg" : "cursor-not-allowed text-muted")}>
                    <input
                      type="checkbox"
                      className="mt-0.5 accent-[var(--color-accent)]"
                      disabled={!ok}
                      checked={ok && selected.has(it.id)}
                      onChange={(e) => set([it.id], e.target.checked)}
                    />
                    <span className="min-w-0 flex-1">{it.label}</span>
                    <span className="shrink-0 text-[11px] text-muted tabular-nums">{note(sec.id, it.id, n)}</span>
                  </label>
                );
              })}
            </div>
          </fieldset>
        );
      })}
    </div>
  );
}

/** Lista de cortes com marcar/desmarcar (fechada por padrão). */
function ClipChooser({
  rows,
  chosen,
  onChange,
  label,
}: {
  rows: { id: string; title: string; right?: string; disabled?: boolean; dim?: boolean }[];
  chosen: Set<string>;
  onChange: (s: Set<string>) => void;
  label: string;
}) {
  const [openList, setOpenList] = useState(false);
  const usable = rows.filter((r) => !r.disabled).map((r) => r.id);
  const n = usable.filter((id) => chosen.has(id)).length;
  return (
    <div className="rounded-[6px] border border-border">
      <div className="flex items-center gap-2 px-3 py-1.5 text-[12px]">
        <button onClick={() => setOpenList((v) => !v)} className="flex items-center gap-1 text-fg">
          {openList ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}
          {label}: {n} de {usable.length}
        </button>
        {openList && (
          <>
            <button onClick={() => onChange(new Set(usable))} className="ml-auto text-fg underline-offset-2 hover:underline">
              Todos
            </button>
            <button onClick={() => onChange(new Set())} className="text-muted underline-offset-2 hover:text-fg hover:underline">
              Nenhum
            </button>
          </>
        )}
      </div>
      {openList && (
        <ul className="max-h-44 space-y-0.5 overflow-y-auto border-t border-border px-3 py-1.5 text-[12px]">
          {rows.map((r) => (
            <li key={r.id}>
              <label className={cn("flex items-center gap-2", r.disabled ? "cursor-not-allowed text-muted" : "cursor-pointer")}>
                <input
                  type="checkbox"
                  className="accent-[var(--color-accent)]"
                  disabled={r.disabled}
                  checked={!r.disabled && chosen.has(r.id)}
                  onChange={(e) => {
                    const next = new Set(chosen);
                    if (e.target.checked) next.add(r.id);
                    else next.delete(r.id);
                    onChange(next);
                  }}
                />
                <span className={cn("min-w-0 flex-1 truncate", r.dim ? "text-muted" : "text-fg")}>{r.title}</span>
                {r.right && <span className="shrink-0 text-muted">{r.right}</span>}
              </label>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

function ExportTab() {
  const [base, setBase] = useState<SettingsExport | null>(null);
  const [data, setData] = useState<SettingsExport | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [parts, setParts] = useState<Set<string> | null>(null);
  const [clips, setClips] = useState<Set<string> | null>(null);
  const [loading, setLoading] = useState(false);
  const area = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    api
      .settingsExport()
      .then((d) => {
        setBase(d);
        setData(d);
        setParts(new Set(Object.entries(d.available).filter(([, n]) => n > 0).map(([k]) => k)));
        setClips(new Set(d.clip_list.map((c) => c.id)));
      })
      .catch((e: Error) => setErr(e.message));
  }, []);
  // Remonta o código quando a seleção muda.
  const first = useRef(true);
  useEffect(() => {
    if (!parts || !clips) return;
    if (first.current) {
      first.current = false;
      return;
    }
    setLoading(true);
    const t = window.setTimeout(() => {
      api
        .settingsExport([...parts], [...clips])
        .then(setData)
        .catch((e: Error) => setErr(e.message))
        .finally(() => setLoading(false));
    }, 300);
    return () => window.clearTimeout(t);
  }, [parts, clips]);

  if (err) return <p className="text-[12px] text-discarded">{err}</p>;
  if (!base || !data || !parts || !clips) return <p className="text-[12px] text-muted">Lendo os ajustes deste lote…</p>;
  const s = data.summary;
  const nothing = !parts.size || (![...parts].some((p) => !p.startsWith("c_")) && !clips.size);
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
  const clipParts = [...parts].some((p) => p.startsWith("c_"));
  return (
    <div className="space-y-3">
      <p className="text-[13px] text-fg">Marque o que vai no código. No outro computador, em Importar, dá para escolher de novo o que aplicar.</p>
      <PartsChecklist
        catalog={base.catalog}
        available={base.available}
        selected={parts}
        onChange={setParts}
        note={(sec, id, n) => (sec === "clips" ? (n ? `em ${plural(n, "corte", "cortes")}` : "nenhum corte tem") : sec === "visual" && !n ? "não salvo" : "")}
      />
      {clipParts && base.clip_list.length > 0 && (
        <ClipChooser
          label="Cortes"
          rows={base.clip_list.map((c) => ({ id: c.id, title: c.title, right: c.rendered ? "renderizado" : undefined }))}
          chosen={clips}
          onChange={setClips}
        />
      )}
      {s.images_skipped.length > 0 && (
        <p className="text-[12px] text-adjust">
          {plural(s.images_skipped.length, "imagem ficou", "imagens ficaram")} de fora (passou de 30 MB). Exporte menos cortes de cada vez para levar todas.
        </p>
      )}
      {data.chars < BIG ? (
        <textarea
          ref={area}
          readOnly
          value={nothing ? "" : data.code}
          placeholder="Marque ao menos um item."
          onFocus={(e) => e.currentTarget.select()}
          rows={4}
          className={cn(
            "w-full resize-none rounded-[6px] border border-border bg-bg px-3 py-2 font-mono text-[11px] break-all text-muted focus:outline-none",
            loading && "opacity-50",
          )}
        />
      ) : (
        <p className="rounded-[6px] border border-border bg-bg px-3 py-2 text-[12px] text-muted">
          Código grande ({(data.chars / 1e6).toFixed(1).replace(".", ",")} milhões de caracteres
          {s.images ? `, com ${plural(s.images, "imagem", "imagens")}` : ""}): prefira <b className="text-fg">Salvar como arquivo</b> e abrir o .txt no
          outro computador.
        </p>
      )}
      <div className="flex items-center gap-2">
        <Button variant="primary" onClick={copy} disabled={nothing || loading}>
          {copied ? <Check className="size-4" /> : <Copy className="size-4" />}
          {copied ? "Copiado" : "Copiar código"}
        </Button>
        <Button onClick={download} disabled={nothing || loading}>
          <Download className="size-4" /> Salvar como arquivo
        </Button>
        <span className="ml-auto text-[12px] text-muted tabular-nums">
          {loading ? "Montando…" : `${s.clips ? plural(s.clips, "corte", "cortes") + " · " : ""}${Math.max(1, Math.round(data.chars / 1000))} mil caracteres`}
        </span>
      </div>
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
  const [first, setFirst] = useState<SettingsInspect | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [parts, setParts] = useState<Set<string>>(new Set());
  const [skip, setSkip] = useState<Set<string>>(new Set());
  const [visualAll, setVisualAll] = useState(false);
  const file = useRef<HTMLInputElement>(null);

  // Código novo: lê o que veio e marca tudo.
  useEffect(() => {
    setInfo(null);
    setFirst(null);
    setErr(null);
    if (!code.trim()) return;
    const t = window.setTimeout(() => {
      api
        .settingsInspect(code)
        .then((i) => {
          setFirst(i);
          setInfo(i);
          setParts(new Set(Object.entries(i.available).filter(([k, n]) => n > 0 && (i.same_source || !k.startsWith("c_"))).map(([k]) => k)));
          setSkip(new Set());
          setVisualAll(!i.same_source);
        })
        .catch((e: Error) => setErr(e.message));
    }, 250);
    return () => window.clearTimeout(t);
  }, [code]);
  // Seleção mudou: o que muda em cada corte com os itens marcados.
  const key = useMemo(() => [...parts].sort().join(","), [parts]);
  useEffect(() => {
    if (!first) return;
    const t = window.setTimeout(() => {
      api
        .settingsInspect(code, [...parts])
        .then(setInfo)
        .catch((e: Error) => setErr(e.message));
    }, 250);
    return () => window.clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, first]);

  const changing = info?.clips.filter((c) => c.state === "muda") ?? [];
  const chosen = changing.filter((c) => !skip.has(c.from));
  const vis = [...parts].some((p) => p.startsWith("v_"));
  const clipSel = [...parts].some((p) => p.startsWith("c_"));
  const go = async () => {
    if (!info) return;
    setBusy(true);
    setErr(null);
    try {
      const r = await api.settingsImport(code, { visual_all: visualAll && vis, parts: [...parts], only: chosen.map((c) => c.from) });
      const bits = [
        r.preset ? "visual padrão do projeto atualizado" : null,
        r.clips.length ? plural(r.clips.length, "corte ajustado", "cortes ajustados") : null,
        r.visual_all.length ? `visual aplicado em ${plural(r.visual_all.length, "corte", "cortes")}` : null,
        r.fonts.length ? plural(r.fonts.length, "fonte instalada", "fontes instaladas") : null,
        r.images.length ? plural(r.images.length, "imagem trazida", "imagens trazidas") : null,
      ].filter(Boolean);
      onImported(bits.length ? `Importado: ${bits.join(", ")}.` : "Nada mudou: os ajustes já eram iguais.");
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const nothing = info && !vis && !(clipSel && chosen.length) && !(parts.has("f_fonts") && info.new_fonts.length);
  const partLabel = (id: string) => first?.catalog.sections.flatMap((s) => s.items).find((i) => i.id === id)?.label.split(":")[0] ?? id;

  return (
    <div className="space-y-3">
      <textarea
        autoFocus
        value={code.length > BIG ? `${code.slice(0, 2000)}…` : code}
        onChange={(e) => setCode(e.target.value)}
        readOnly={code.length > BIG}
        rows={4}
        placeholder="Cole aqui o código que começa com CLIPFORGE1: (ou abra o arquivo .txt)"
        className="w-full resize-none rounded-[6px] border border-border bg-bg px-3 py-2 font-mono text-[11px] break-all text-fg placeholder:font-sans placeholder:text-[13px] placeholder:text-muted focus:border-adjust focus:outline-none"
      />
      <div className="flex items-center gap-2">
        <Button size="sm" onClick={() => file.current?.click()}>
          <FileUp className="size-3.5" /> Abrir arquivo
        </Button>
        {code && (
          <Button size="sm" variant="ghost" onClick={() => setCode("")}>
            Limpar
          </Button>
        )}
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
      {first && info && (
        <div className="space-y-3">
          <p className="text-[12px] text-muted">
            Exportado do lote {first.job}
            {first.exported_at ? ` em ${new Date(first.exported_at).toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" })}` : ""}.
            {first.same_source ? " Mesmo vídeo deste lote." : " É de outro vídeo: os ajustes de cada corte não entram, só o visual e as fontes."}
            {first.version < 2 ? " Código da versão anterior: traz tudo o que tinha." : ""} Marque o que aplicar; o que não veio no código aparece apagado.
          </p>
          <PartsChecklist
            catalog={first.catalog}
            available={first.available}
            selected={parts}
            onChange={setParts}
            disabledSections={first.same_source ? [] : ["clips"]}
            note={(sec, id, n) =>
              sec === "clips" ? (n ? `em ${plural(n, "corte", "cortes")}` : "não veio") : sec === "fonts" ? (n ? plural(n, "fonte", "fontes") : "não veio") : n ? "" : "não veio"
            }
          />
          {first.same_source && clipSel && info.clips.length > 0 && (
            <ClipChooser
              label="Cortes que mudam"
              rows={info.clips.map((c) => ({
                id: c.from,
                title: c.title,
                disabled: c.state !== "muda",
                dim: c.state !== "muda",
                right: c.state === "muda" ? c.parts.map(partLabel).join(", ") : STATE_LABEL[c.state],
              }))}
              chosen={new Set(changing.filter((c) => !skip.has(c.from)).map((c) => c.from))}
              onChange={(s) => setSkip(new Set(changing.filter((c) => !s.has(c.from)).map((c) => c.from)))}
            />
          )}
          {info.rendered > 0 && clipSel && (
            <p className="text-[12px] text-muted">
              Cortes renderizados não mudam. Para trazer os ajustes deles, reabra cada um (Reabrir para editar) e importe de novo.
            </p>
          )}
          {vis && (
            <Check2
              checked={visualAll}
              onChange={setVisualAll}
              label="Usar também o visual nos cortes deste lote"
              hint="Só nos que não estão renderizados; a imagem da capa e as transições escolhidas por emenda de cada corte ficam."
            />
          )}
          {parts.has("f_fonts") && info.new_fonts.length > 0 && <p className="text-[12px] text-muted">Fontes que serão instaladas: {info.new_fonts.join(", ")}.</p>}
          <div className="flex items-center gap-2">
            <Button variant="primary" disabled={busy || Boolean(nothing)} onClick={go}>
              {busy ? "Importando…" : "Importar"}
            </Button>
            <span className="text-[12px] text-muted">
              {clipSel && first.same_source ? `${plural(chosen.length, "corte muda", "cortes mudam")}. ` : ""}Ctrl+Z desfaz os cortes; o preset anterior fica guardado em
              _trabalho/importacoes.
            </span>
          </div>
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
