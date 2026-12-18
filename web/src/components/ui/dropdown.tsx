import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";
import { createPortal } from "react-dom";
import { Check, ChevronDown, Loader2, Plus, RefreshCw, Search, Sparkles } from "lucide-react";
import { cn } from "@/lib/utils";

export interface SelectOption {
  value: string;
  label: string;
  description?: string;
  badge?: string;
  mono?: boolean;
}

interface PopoverPos {
  top: number;
  left: number;
  width: number;
  openUp: boolean;
}

function usePopoverPosition(
  triggerRef: React.RefObject<HTMLElement | null>,
  open: boolean,
  minWidth = 0
): PopoverPos | null {
  const [pos, setPos] = useState<PopoverPos | null>(null);

  const update = useCallback(() => {
    const el = triggerRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const width = Math.max(rect.width, minWidth);
    const spaceBelow = window.innerHeight - rect.bottom;
    const spaceAbove = rect.top;
    const openUp = spaceBelow < 280 && spaceAbove > spaceBelow;
    const maxLeft = Math.max(8, window.innerWidth - width - 8);
    const left = Math.min(Math.max(8, rect.left), maxLeft);
    setPos({
      top: openUp ? rect.top - 6 : rect.bottom + 6,
      left,
      width: Math.min(width, window.innerWidth - 16),
      openUp,
    });
  }, [triggerRef, minWidth]);

  useLayoutEffect(() => {
    if (!open) {
      setPos(null);
      return;
    }
    update();
    window.addEventListener("resize", update);
    window.addEventListener("scroll", update, true);
    return () => {
      window.removeEventListener("resize", update);
      window.removeEventListener("scroll", update, true);
    };
  }, [open, update]);

  return pos;
}

export interface SelectProps {
  value: string;
  onValueChange: (value: string) => void;
  options: SelectOption[];
  placeholder?: string;
  ariaLabel?: string;
  className?: string;
  triggerClassName?: string;
  menuMinWidth?: number;
  disabled?: boolean;
  size?: "sm" | "default";
}

export function Select({
  value,
  onValueChange,
  options,
  placeholder = "Select...",
  ariaLabel,
  className,
  triggerClassName,
  menuMinWidth = 0,
  disabled = false,
  size = "default",
}: SelectProps) {
  const [open, setOpen] = useState(false);
  const [activeIdx, setActiveIdx] = useState(-1);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const pos = usePopoverPosition(triggerRef, open, menuMinWidth);

  const selected = useMemo(
    () => options.find((o) => o.value === value) ?? null,
    [options, value]
  );

  useEffect(() => {
    if (!open) return;
    const idx = options.findIndex((o) => o.value === value);
    setActiveIdx(idx >= 0 ? idx : 0);
  }, [open, options, value]);

  useEffect(() => {
    if (!open) return;
    function onPointerDown(e: MouseEvent) {
      const target = e.target as Node;
      if (triggerRef.current?.contains(target) || menuRef.current?.contains(target)) return;
      setOpen(false);
    }
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, [open]);

  function commit(nextValue: string) {
    onValueChange(nextValue);
    setOpen(false);
    triggerRef.current?.focus();
  }

  function handleKeyDown(e: KeyboardEvent<HTMLButtonElement>) {
    if (disabled) return;
    if (!open) {
      if (e.key === "ArrowDown" || e.key === "ArrowUp" || e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        setOpen(true);
      }
      return;
    }
    if (e.key === "Escape") {
      e.preventDefault();
      setOpen(false);
    } else if (e.key === "ArrowDown") {
      e.preventDefault();
      setActiveIdx((i) => (i + 1) % Math.max(1, options.length));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActiveIdx((i) => (i - 1 + options.length) % Math.max(1, options.length));
    } else if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      const opt = options[activeIdx];
      if (opt) commit(opt.value);
    }
  }

  return (
    <div className={cn("relative inline-flex min-w-0", className)}>
      <button
        ref={triggerRef}
        type="button"
        role="combobox"
        aria-expanded={open}
        aria-haspopup="listbox"
        aria-label={ariaLabel}
        disabled={disabled}
        onClick={() => setOpen((o) => !o)}
        onKeyDown={handleKeyDown}
        className={cn(
          "group inline-flex w-full min-w-0 items-center justify-between gap-2 rounded-lg border border-input bg-surface px-3 text-left text-sm text-foreground shadow-[inset_0_1px_0_rgba(255,255,255,0.03)] transition-all duration-150 hover:border-border-strong hover:bg-surface-hover/70 disabled:cursor-not-allowed disabled:opacity-50 cursor-pointer",
          size === "sm" ? "h-8 px-2.5 text-xs" : "h-9",
          open && "border-primary/60 bg-surface-hover/80 ring-2 ring-primary/15",
          triggerClassName
        )}
      >
        <span className="flex min-w-0 flex-1 items-center gap-2 truncate">
          {selected ? (
            <>
              <span className={cn("truncate", selected.mono && "font-mono text-[13px]")}>
                {selected.label}
              </span>
              {selected.badge && (
                <span className="shrink-0 rounded border border-border-strong/80 bg-canvas/70 px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide text-muted-foreground">
                  {selected.badge}
                </span>
              )}
            </>
          ) : (
            <span className="truncate text-subtle-foreground">{placeholder}</span>
          )}
        </span>
        <ChevronDown
          className={cn(
            "size-4 shrink-0 text-muted-foreground transition-transform duration-150 group-hover:text-foreground",
            open && "rotate-180 text-primary"
          )}
          strokeWidth={1.75}
        />
      </button>

      {open &&
        pos &&
        createPortal(
          <div
            ref={menuRef}
            role="listbox"
            style={{
              position: "fixed",
              top: pos.openUp ? undefined : pos.top,
              bottom: pos.openUp ? window.innerHeight - pos.top : undefined,
              left: pos.left,
              width: pos.width,
              zIndex: 100,
            }}
            className="dropdown-menu overflow-hidden rounded-xl border border-border-strong bg-[#141820] shadow-[0_18px_50px_rgba(0,0,0,0.65),inset_0_1px_0_rgba(255,255,255,0.05)]"
          >
            <div className="code-scroll max-h-[280px] overflow-y-auto p-1.5">
              {options.length === 0 ? (
                <div className="px-3 py-4 text-center text-xs text-subtle-foreground">
                  No options
                </div>
              ) : (
                options.map((opt, idx) => {
                  const isSelected = opt.value === value;
                  const isActive = idx === activeIdx;
                  return (
                    <button
                      key={opt.value}
                      type="button"
                      role="option"
                      aria-selected={isSelected}
                      onMouseEnter={() => setActiveIdx(idx)}
                      onClick={() => commit(opt.value)}
                      className={cn(
                        "flex w-full items-start justify-between gap-2.5 rounded-lg px-2.5 py-2 text-left transition-colors duration-100 cursor-pointer",
                        isSelected
                          ? "bg-primary/12 text-foreground"
                          : isActive
                            ? "bg-surface-hover text-foreground"
                            : "text-secondary-foreground"
                      )}
                    >
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-2">
                          <span
                            className={cn(
                              "truncate text-sm",
                              opt.mono && "font-mono text-[13px]",
                              isSelected && "font-medium text-foreground"
                            )}
                          >
                            {opt.label}
                          </span>
                          {opt.badge && (
                            <span
                              className={cn(
                                "shrink-0 rounded px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide",
                                opt.badge.toLowerCase() === "free"
                                  ? "border border-success/30 bg-success-soft text-success"
                                  : "border border-border-strong bg-canvas/80 text-muted-foreground"
                              )}
                            >
                              {opt.badge}
                            </span>
                          )}
                        </div>
                        {opt.description && (
                          <p className="mt-0.5 line-clamp-2 text-xs leading-snug text-subtle-foreground">
                            {opt.description}
                          </p>
                        )}
                      </div>
                      <span className="mt-0.5 flex size-4 shrink-0 items-center justify-center">
                        {isSelected && <Check className="size-4 text-primary" strokeWidth={2.25} />}
                      </span>
                    </button>
                  );
                })
              )}
            </div>
          </div>,
          document.body
        )}
    </div>
  );
}

function inferModelBadge(model: string): string | undefined {
  const lower = model.toLowerCase();
  if (lower.startsWith("opencode/")) return "free";
  if (lower.startsWith("opencode-go/")) return "go";
  if (lower.includes(":")) return "local";
  if (lower.includes("r1") || lower.includes("astra") || lower.includes("o4")) return "reasoning";
  if (lower.includes("flash") || lower.includes("mini") || lower.includes("nano") || lower.includes("luna")) {
    return "fast";
  }
  return undefined;
}

export interface ModelSelectProps {
  value: string;
  onValueChange: (value: string) => void;
  models: string[];
  placeholder?: string;
  ariaLabel?: string;
  className?: string;
  providerLabel?: string;
  loading?: boolean;
  error?: string | null;
  onRefresh?: () => void;
}

export function ModelSelect({
  value,
  onValueChange,
  models,
  placeholder = "Choose a model...",
  ariaLabel = "Select model",
  className,
  providerLabel,
  loading = false,
  error = null,
  onRefresh,
}: ModelSelectProps) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [activeIdx, setActiveIdx] = useState(0);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const searchRef = useRef<HTMLInputElement | null>(null);
  const pos = usePopoverPosition(triggerRef, open, 300);

  const trimmed = query.trim();
  const filtered = useMemo(() => {
    if (!trimmed) return models;
    const needle = trimmed.toLowerCase();
    return models.filter((m) => m.toLowerCase().includes(needle));
  }, [models, trimmed]);

  const exactMatch = useMemo(
    () => Boolean(trimmed && models.some((m) => m.toLowerCase() === trimmed.toLowerCase())),
    [models, trimmed]
  );
  const showCustomOption = Boolean(trimmed && !exactMatch);
  const totalCount = filtered.length + (showCustomOption ? 1 : 0);

  const isCustomCurrent = Boolean(value && models.length > 0 && !models.includes(value));
  const currentBadge = value ? (isCustomCurrent ? "custom" : inferModelBadge(value)) : undefined;

  useEffect(() => {
    if (!open) {
      setQuery("");
      return;
    }
    const idx = models.indexOf(value);
    setActiveIdx(idx >= 0 ? idx : 0);
    window.setTimeout(() => searchRef.current?.focus(), 0);
  }, [open, models, value]);

  useEffect(() => {
    setActiveIdx(0);
  }, [trimmed]);

  useEffect(() => {
    if (!open) return;
    function onPointerDown(e: MouseEvent) {
      const target = e.target as Node;
      if (triggerRef.current?.contains(target) || menuRef.current?.contains(target)) return;
      setOpen(false);
    }
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, [open]);

  function commit(nextModel: string) {
    onValueChange(nextModel);
    setOpen(false);
    triggerRef.current?.focus();
  }

  function handleSearchKeyDown(e: KeyboardEvent<HTMLInputElement>) {
    if (e.key === "Escape") {
      e.preventDefault();
      setOpen(false);
      triggerRef.current?.focus();
    } else if (e.key === "ArrowDown" && totalCount > 0) {
      e.preventDefault();
      setActiveIdx((i) => (i + 1) % totalCount);
    } else if (e.key === "ArrowUp" && totalCount > 0) {
      e.preventDefault();
      setActiveIdx((i) => (i - 1 + totalCount) % totalCount);
    } else if (e.key === "Enter" && totalCount > 0) {
      e.preventDefault();
      if (activeIdx < filtered.length) {
        commit(filtered[activeIdx]);
      } else if (showCustomOption) {
        commit(trimmed);
      }
    }
  }

  return (
    <div className={cn("relative inline-flex w-full min-w-0", className)}>
      <button
        ref={triggerRef}
        type="button"
        role="combobox"
        aria-expanded={open}
        aria-haspopup="listbox"
        aria-label={ariaLabel}
        onClick={() => setOpen((o) => !o)}
        className={cn(
          "group inline-flex h-9 w-full min-w-0 items-center justify-between gap-2 rounded-lg border border-input bg-surface px-3 text-left shadow-[inset_0_1px_0_rgba(255,255,255,0.03)] transition-all duration-150 hover:border-border-strong hover:bg-surface-hover/70 cursor-pointer",
          open && "border-primary/60 bg-surface-hover/80 ring-2 ring-primary/15"
        )}
      >
        <span className="flex min-w-0 flex-1 items-center gap-2 truncate">
          {loading ? (
            <Loader2 className="size-3.5 shrink-0 animate-spin text-primary" strokeWidth={2} />
          ) : (
            <Sparkles className="size-3.5 shrink-0 text-primary/80" strokeWidth={1.75} />
          )}
          {value ? (
            <span className="truncate font-mono text-[13px] text-foreground">{value}</span>
          ) : (
            <span className="truncate text-sm text-subtle-foreground">
              {loading ? "Loading live models..." : placeholder}
            </span>
          )}
          {currentBadge && (
            <span
              className={cn(
                "shrink-0 rounded px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide",
                currentBadge === "free"
                  ? "border border-success/30 bg-success-soft text-success"
                  : currentBadge === "custom"
                    ? "border border-primary/30 bg-primary-soft text-primary"
                    : "border border-border-strong bg-canvas/80 text-muted-foreground"
              )}
            >
              {currentBadge}
            </span>
          )}
        </span>
        <ChevronDown
          className={cn(
            "size-4 shrink-0 text-muted-foreground transition-transform duration-150 group-hover:text-foreground",
            open && "rotate-180 text-primary"
          )}
          strokeWidth={1.75}
        />
      </button>

      {open &&
        pos &&
        createPortal(
          <div
            ref={menuRef}
            role="listbox"
            style={{
              position: "fixed",
              top: pos.openUp ? undefined : pos.top,
              bottom: pos.openUp ? window.innerHeight - pos.top : undefined,
              left: pos.left,
              width: pos.width,
              zIndex: 100,
            }}
            className="dropdown-menu overflow-hidden rounded-xl border border-border-strong bg-[#141820] shadow-[0_18px_50px_rgba(0,0,0,0.65),inset_0_1px_0_rgba(255,255,255,0.05)]"
          >
            <div className="flex items-center gap-2 border-b border-border bg-canvas/40 px-3 py-2">
              <Search className="size-3.5 shrink-0 text-subtle-foreground" strokeWidth={1.75} />
              <input
                ref={searchRef}
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                onKeyDown={handleSearchKeyDown}
                placeholder="Search or type custom model ID..."
                className="w-full bg-transparent text-xs text-foreground placeholder:text-subtle-foreground focus:outline-none"
              />
              {onRefresh && (
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    onRefresh();
                  }}
                  title="Refresh live models"
                  aria-label="Refresh live models"
                  className="rounded p-1 text-subtle-foreground transition-colors hover:bg-surface-hover hover:text-foreground cursor-pointer"
                >
                  <RefreshCw className={cn("size-3.5", loading && "animate-spin text-primary")} />
                </button>
              )}
            </div>

            <div className="code-scroll max-h-[260px] overflow-y-auto p-1.5">
              {providerLabel && (
                <div className="flex items-center justify-between px-2.5 pb-1 pt-1 text-[10px] font-semibold uppercase tracking-wider text-subtle-foreground">
                  <span>{providerLabel}</span>
                  <span>
                    {loading ? "fetching..." : `${models.length} live`}
                  </span>
                </div>
              )}

              {error && models.length === 0 && (
                <div className="mx-1.5 mb-1.5 rounded-lg border border-border bg-canvas/50 px-2.5 py-2 text-xs text-muted-foreground">
                  {error}
                </div>
              )}

              {filtered.map((model, idx) => {
                const isSelected = model === value;
                const isActive = idx === activeIdx;
                const badge = inferModelBadge(model);
                return (
                  <button
                    key={model}
                    type="button"
                    role="option"
                    aria-selected={isSelected}
                    onMouseEnter={() => setActiveIdx(idx)}
                    onClick={() => commit(model)}
                    className={cn(
                      "flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-left transition-colors duration-100 cursor-pointer",
                      isSelected
                        ? "bg-primary/12 text-foreground"
                        : isActive
                          ? "bg-surface-hover text-foreground"
                          : "text-secondary-foreground"
                    )}
                  >
                    <span className="flex min-w-0 items-center gap-2 truncate">
                      <span
                        className={cn(
                          "truncate font-mono text-[13px]",
                          isSelected && "font-medium text-foreground"
                        )}
                      >
                        {model}
                      </span>
                      {badge && (
                        <span
                          className={cn(
                            "shrink-0 rounded px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide",
                            badge === "free"
                              ? "border border-success/30 bg-success-soft text-success"
                              : "border border-border-strong bg-canvas/80 text-muted-foreground"
                          )}
                        >
                          {badge}
                        </span>
                      )}
                    </span>
                    <span className="flex size-4 shrink-0 items-center justify-center">
                      {isSelected && <Check className="size-4 text-primary" strokeWidth={2.25} />}
                    </span>
                  </button>
                );
              })}

              {showCustomOption && (
                <button
                  type="button"
                  role="option"
                  aria-selected={false}
                  onMouseEnter={() => setActiveIdx(filtered.length)}
                  onClick={() => commit(trimmed)}
                  className={cn(
                    "mt-1 flex w-full items-center gap-2 rounded-lg border border-dashed border-border-strong px-2.5 py-2 text-left text-xs transition-colors duration-100 cursor-pointer",
                    activeIdx === filtered.length
                      ? "border-primary/50 bg-primary-soft text-foreground"
                      : "text-muted-foreground hover:text-foreground"
                  )}
                >
                  <Plus className="size-3.5 shrink-0 text-primary" strokeWidth={2} />
                  <span className="truncate">
                    Use custom model:{" "}
                    <code className="font-mono font-medium text-foreground">{trimmed}</code>
                  </span>
                </button>
              )}

              {filtered.length === 0 && !showCustomOption && (
                <div className="px-3 py-4 text-center text-xs text-subtle-foreground">
                  Type a custom model ID and press Enter
                </div>
              )}
            </div>
          </div>,
          document.body
        )}
    </div>
  );
}
