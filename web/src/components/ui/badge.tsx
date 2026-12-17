import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const badgeVariants = cva(
  "inline-flex items-center rounded-md border px-1.5 py-0.5 text-xs font-medium leading-tight tabular-nums",
  {
    variants: {
      variant: {
        neutral: "border-border bg-surface text-secondary-foreground",
        accent: "border-primary/30 bg-primary-soft text-primary",
        success: "border-success/25 bg-success-soft text-success",
        destructive: "border-destructive/25 bg-destructive-soft text-destructive",
        warning: "border-warning/25 bg-warning-soft text-warning",
      },
    },
    defaultVariants: {
      variant: "neutral",
    },
  }
);

export interface BadgeProps
  extends React.HTMLAttributes<HTMLSpanElement>,
    VariantProps<typeof badgeVariants> {}

export function Badge({ className, variant, ...props }: BadgeProps) {
  return <span className={cn(badgeVariants({ variant }), className)} {...props} />;
}
