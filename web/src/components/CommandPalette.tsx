import { useEffect, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  CornerDownLeft,
  Cpu,
  FileCode2,
  Search,
  Settings,
  SlidersHorizontal,
} from "lucide-react";
import { cn } from "@/lib/utils";

interface CommandPaletteProps {
  open: boolean;
  onClose: () => void;
  onNavigate: (
    route: "overview" | "samples" | "failures" | "batches" | "playground" | "settings"
  ) => void;
  onJumpSample: (jobKey: string) => void;
}

const NAV_COMMANDS = [
  { id: "overview" as const, label: "Go to Overview", icon: Activity },
  { id: "samples" as const, label: "Go to Samples", icon: FileCode2 },
  { id: "failures" as const, label: "Go to Failures", icon: AlertTriangle },
  { id: "batches" as const, label: "Go to Batches & Config", icon: SlidersHorizontal },
  { id: "playground" as const, label: "Go to Playground", icon: Cpu },
  { id: "settings" as const, label: "Go to Settings", icon: Settings },
];

export function CommandPalette({
  open,
  onClose,
  onNavigate,
  onJumpSample,
}: CommandPaletteProps) {
  const [query, setQuery] = useState("");
  const [index, setIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (open) {
      setQuery("");
      setIndex(0);
      window.setTimeout(() => inputRef.current?.focus(), 0);
    }
  }, [open]);

  if (!open) return null;

  const trimmed = query.trim();
  const filteredNav = NAV_COMMANDS.filter((c) =>
    c.label.toLowerCase().includes(trimmed.toLowerCase())
  );
  const items: Array<{ key: string; label: string; hint: string; action: () => void }> =
    filteredNav.map((c) => ({
      key: c.id,
      label: c.label,
      hint: "View",
      action: () => {
        onNavigate(c.id);
        onClose();
      },
    }));

  if (trimmed.length >= 3) {
    items.unshift({
      key: `jump:${trimmed}`,
      label: `Open sample "${trimmed}"`,
      hint: "job_key",
      action: () => {
        onJumpSample(trimmed);
        onClose();
      },
    });
  }

  const safeIdx = Math.min(index, Math.max(0, items.length - 1));

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-canvas/70 pt-[14vh] px-4"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        role="dialog"
        aria-label="Quick jump"
        className="island w-full max-w-md overflow-hidden shadow-2xl"
      >
        <div className="flex h-10 items-center gap-2 border-b border-border px-3">
          <Search className="size-3.5 shrink-0 text-subtle-foreground" strokeWidth={1.75} />
          <input
            ref={inputRef}
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setIndex(0);
            }}
            onKeyDown={(e) => {
              if (e.key === "Escape") {
                e.preventDefault();
                onClose();
              } else if (e.key === "ArrowDown") {
                e.preventDefault();
                setIndex((i) => Math.min(items.length - 1, i + 1));
              } else if (e.key === "ArrowUp") {
                e.preventDefault();
                setIndex((i) => Math.max(0, i - 1));
              } else if (e.key === "Enter" && items[safeIdx]) {
                e.preventDefault();
                items[safeIdx].action();
              }
            }}
            placeholder="Jump to view or paste a job_key..."
            className="h-full w-full bg-transparent text-xs text-foreground placeholder:text-subtle-foreground focus:outline-none"
          />
          <kbd className="rounded border border-border bg-surface px-1.5 py-0.5 font-mono text-[10px] text-subtle-foreground">
            esc
          </kbd>
        </div>
        <div className="max-h-64 overflow-y-auto p-1">
          {items.length === 0 ? (
            <p className="px-3 py-4 text-xs text-muted-foreground">No matches.</p>
          ) : (
            items.map((item, idx) => (
              <button
                key={item.key}
                type="button"
                onClick={item.action}
                onMouseEnter={() => setIndex(idx)}
                className={cn(
                  "flex w-full items-center justify-between gap-2 rounded-md px-2.5 py-2 text-left text-xs transition-colors duration-100 cursor-pointer",
                  idx === safeIdx ? "bg-selection text-foreground" : "text-muted-foreground"
                )}
              >
                <span className="truncate font-mono">{item.label}</span>
                <span className="flex shrink-0 items-center gap-1.5 text-[11px] text-subtle-foreground">
                  {item.hint}
                  {idx === safeIdx && <CornerDownLeft className="size-3" strokeWidth={1.75} />}
                </span>
              </button>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
