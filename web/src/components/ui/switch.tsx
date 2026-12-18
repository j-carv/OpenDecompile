import { cn } from "@/lib/utils";

export interface SwitchProps {
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
  disabled?: boolean;
  ariaLabel?: string;
  id?: string;
}

export function Switch({
  checked,
  onCheckedChange,
  disabled = false,
  ariaLabel,
  id,
}: SwitchProps) {
  return (
    <button
      id={id}
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={ariaLabel}
      disabled={disabled}
      onClick={() => onCheckedChange(!checked)}
      className={cn(
        "relative inline-flex h-5 w-9 shrink-0 items-center rounded-full border transition-colors duration-150 disabled:cursor-not-allowed disabled:opacity-50 cursor-pointer",
        checked
          ? "border-primary/80 bg-primary shadow-[0_0_12px_rgba(252,89,8,0.28)]"
          : "border-border-strong bg-canvas/80 hover:border-[#454d56]"
      )}
    >
      <span
        className={cn(
          "pointer-events-none block size-3.5 rounded-full shadow-sm transition-transform duration-150",
          checked ? "translate-x-[18px] bg-primary-foreground" : "translate-x-[2px] bg-muted-foreground"
        )}
      />
    </button>
  );
}
