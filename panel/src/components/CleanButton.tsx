import { Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../api";

/** "Limpar arquivos de trabalho (X GB)": apaga _trabalho/ (mídia regenerável). Raiz, edições e entrega/ ficam. */
export function CleanButton({ disabled }: { disabled: boolean }) {
  const [info, setInfo] = useState<{ bytes: number; human: string } | null>(null);
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const refresh = () => void api.cleanInfo().then(setInfo).catch(() => setInfo(null));
  useEffect(refresh, [disabled]);
  if (!info || info.bytes < 1024 * 1024) return msg ? <p className="text-[12px] text-muted">{msg}</p> : null;

  const run = async () => {
    setBusy(true);
    try {
      const r = await api.clean();
      setMsg(r.failed.length ? `Liberado ${r.freed}; ${r.failed.length} item(ns) em uso não saíram.` : `Liberado ${r.freed}.`);
    } catch (err) {
      setMsg((err as Error).message);
    } finally {
      setBusy(false);
      setConfirm(false);
      refresh();
    }
  };

  if (confirm)
    return (
      <div className="space-y-1.5 rounded-[6px] border border-border p-2 text-[12px]">
        <p className="text-fg">
          Apagar {info.human} de arquivos de trabalho? Proxies, masters e renders técnicos são refeitos quando
          precisar. Edições, histórico e a pasta de entrega ficam.
        </p>
        <div className="flex gap-2">
          <button disabled={busy} onClick={run} className="h-7 flex-1 rounded-[6px] bg-discarded/90 px-2 text-white disabled:opacity-50">
            {busy ? "Limpando…" : "Apagar"}
          </button>
          <button disabled={busy} onClick={() => setConfirm(false)} className="h-7 flex-1 rounded-[6px] border border-border px-2 text-muted hover:text-fg">
            Voltar
          </button>
        </div>
      </div>
    );
  return (
    <>
      <button
        disabled={disabled}
        onClick={() => setConfirm(true)}
        title={disabled ? "Indisponível com render rodando" : "Apaga _trabalho/ deste job"}
        className="flex h-7 w-full items-center justify-center gap-1.5 rounded-[6px] text-[12px] text-muted hover:bg-surface-2 hover:text-fg disabled:opacity-40"
      >
        <Trash2 className="size-3.5" /> Limpar arquivos de trabalho ({info.human})
      </button>
      {msg && <p className="text-[12px] text-muted">{msg}</p>}
    </>
  );
}
