import { forwardRef, type ButtonHTMLAttributes } from "react";
import { cn } from "../../lib";

type Variant = "primary" | "secondary" | "ghost" | "danger";
type Size = "sm" | "md";

const variants: Record<Variant, string> = {
  primary: "bg-accent text-bg font-medium hover:brightness-110 disabled:bg-surface-2 disabled:text-muted",
  secondary: "bg-surface-2 text-fg border border-border hover:border-muted disabled:text-muted",
  ghost: "text-muted hover:text-fg hover:bg-surface-2",
  danger: "bg-surface-2 text-discarded border border-border hover:border-discarded",
};

const sizes: Record<Size, string> = {
  sm: "h-7 px-2 gap-1.5 text-[12px]",
  md: "h-8 px-3 gap-2 text-[13px]",
};

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant;
  size?: Size;
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant = "secondary", size = "md", ...props }, ref) => (
    <button
      ref={ref}
      className={cn(
        "inline-flex items-center justify-center rounded-[6px] whitespace-nowrap transition-colors select-none",
        "disabled:cursor-not-allowed",
        variants[variant],
        sizes[size],
        className,
      )}
      {...props}
    />
  ),
);
Button.displayName = "Button";
