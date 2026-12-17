import * as React from "react";
import { ChevronDown } from "lucide-react";
import { cn } from "@/lib/utils";

export interface NativeSelectProps extends React.SelectHTMLAttributes<HTMLSelectElement> {
  placeholder?: string;
}

export const NativeSelect = React.forwardRef<HTMLSelectElement, NativeSelectProps>(
  ({ className, children, placeholder, ...props }, ref) => (
    <div className={cn("relative inline-flex items-center", className)}>
      <select
        ref={ref}
        className="h-8 w-full appearance-none rounded-lg border border-input bg-surface pl-2.5 pr-7 text-[13px] text-foreground transition-colors duration-150 hover:border-border-strong disabled:opacity-50 cursor-pointer"
        {...props}
      >
        {placeholder !== undefined && <option value="">{placeholder}</option>}
        {children}
      </select>
      <ChevronDown
        className="pointer-events-none absolute right-2 size-3.5 text-muted-foreground"
        strokeWidth={1.75}
      />
    </div>
  )
);
NativeSelect.displayName = "NativeSelect";
