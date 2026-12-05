import * as T from "@radix-ui/react-tooltip";
import type { ReactNode } from "react";

export const TooltipProvider = T.Provider;

export function Tooltip({ content, children }: { content: ReactNode; children: ReactNode }) {
  return (
    <T.Root delayDuration={300}>
      <T.Trigger asChild>{children}</T.Trigger>
      <T.Portal>
        <T.Content
          side="top"
          sideOffset={6}
          className="z-50 rounded-[6px] border border-border bg-surface-2 px-2 py-1 text-[12px] text-fg"
        >
          {content}
        </T.Content>
      </T.Portal>
    </T.Root>
  );
}
