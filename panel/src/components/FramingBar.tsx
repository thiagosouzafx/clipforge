import { useState } from "react";
import { Button } from "./ui/button";

type Side = "left" | "right" | "auto";

/** Fixa quem aparece nos planos abertos, quando o automático segue a pessoa errada. */
export function FramingBar({ disabled, onPick }: { disabled: boolean; onPick: (side: Side, fromHere: boolean) => void }) {
  const [fromHere, setFromHere] = useState(false);
  return (
    <div
      className="flex flex-wrap items-center justify-center gap-1 px-2 pb-2 text-[12px] text-muted"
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
  );
}
