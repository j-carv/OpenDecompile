import { useMemo } from "react";
import { computeLineDiff } from "@/lib/diff";
import { cn } from "@/lib/utils";

interface DiffViewProps {
  original: string;
  reconstructed: string;
}

export function DiffView({ original, reconstructed }: DiffViewProps) {
  const diff = useMemo(() => computeLineDiff(original, reconstructed), [original, reconstructed]);
  const added = diff.filter((d) => d.type === "add").length;
  const removed = diff.filter((d) => d.type === "del").length;

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
      <div className="flex h-8 shrink-0 items-center justify-between border-b border-border bg-surface/60 px-3 text-xs">
        <span className="font-medium text-muted-foreground">
          Unified diff (original vs reconstructed)
        </span>
        <span className="font-mono text-[11px] tabular-nums">
          <span className="text-success">+{added}</span>
          <span className="ml-2 text-destructive">-{removed}</span>
        </span>
      </div>
      <div className="code-scroll min-h-0 flex-1 overflow-auto bg-canvas/55 py-2 font-mono text-[12px] leading-[1.6]">
        {diff.map((line, idx) => (
          <div
            key={idx}
            className={cn(
              "flex whitespace-pre px-2",
              line.type === "add" && "bg-success-soft text-foreground",
              line.type === "del" && "bg-destructive-soft text-foreground",
              line.type === "same" && "text-secondary-foreground"
            )}
          >
            <span className="w-9 shrink-0 select-none pr-2 text-right text-[11px] tabular-nums text-subtle-foreground">
              {line.oldLine ?? ""}
            </span>
            <span className="w-9 shrink-0 select-none pr-2 text-right text-[11px] tabular-nums text-subtle-foreground">
              {line.newLine ?? ""}
            </span>
            <span
              className={cn(
                "w-4 shrink-0 select-none",
                line.type === "add"
                  ? "text-success"
                  : line.type === "del"
                    ? "text-destructive"
                    : "text-subtle-foreground"
              )}
            >
              {line.type === "add" ? "+" : line.type === "del" ? "-" : " "}
            </span>
            <span className="min-w-0 flex-1">{line.text}</span>
          </div>
        ))}
      </div>
    </div>
  );
}
