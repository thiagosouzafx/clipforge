import type { ReactNode } from "react";
import { cn } from "../../lib";

export function Kbd({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <kbd
      className={cn(
        "inline-flex h-[18px] min-w-[18px] items-center justify-center rounded-[4px] border border-current/30 px-1",
        "font-sans text-[11px] leading-none opacity-80",
        className,
      )}
    >
      {children}
    </kbd>
  );
}
