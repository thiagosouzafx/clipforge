import type { ReactNode } from "react";
import { cn } from "../../lib";

export function SectionLabel({ children, right, className }: { children: ReactNode; right?: ReactNode; className?: string }) {
  return (
    <div className={cn("flex h-8 items-center justify-between px-4 text-[11px] font-medium uppercase tracking-[0.06em] text-muted", className)}>
      <span>{children}</span>
      {right}
    </div>
  );
}
