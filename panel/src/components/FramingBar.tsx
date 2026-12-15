import { useState } from "react";
import { Button } from "./ui/button";

type Side = "left" | "right" | "auto";

/** Correção manual de quem aparece nos planos abertos. Fica guardada num menu avançado: o enquadramento
 *  automático decide sozinho; isto é só para o caso raro em que ele erra. */
export function FramingBar({ disabled, onPick }: { disabled: boolean; onPick: (side: Side, fromHere: boolean) => void }) {
  const [fromHere, setFromHere] = useState(false);
  return (
    <details className="px-2 pb-2 text-[12px] text-muted">
      <summary className="cursor-pointer select-none text-center">Avançado: corrigir o enquadramento</summary>
    <div
      className="flex flex-wrap items-center justify-center gap-1 pt-1"
      title="Vale para os planos com duas pessoas; plano fechado não muda. Ctrl+Z desfaz."
    >
      <span>Quem aparece:</span>
      {([["left", "Esquerda"], ["right", "Direita"], ["auto", "Auto"]] as const).map(([side, label]) => (
        <Button key={side} size="sm" disabled={disabled} onClick={() => onPick(side, fromHere)}>
          {label}
        </Button>
      ))}
      <label className="ml-1 flex items-center gap-1">
        <input type="checkbox" checked={fromHere} onChange={(e) => setFromHere(e.target.checked)} />
        daqui em diante
      </label>
    </div>
    </details>
  );
}
