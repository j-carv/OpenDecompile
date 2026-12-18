import { useMemo, useState, type RefObject, type UIEventHandler } from "react";
import hljs from "highlight.js/lib/core";
import c from "highlight.js/lib/languages/c";
import cpp from "highlight.js/lib/languages/cpp";
import rust from "highlight.js/lib/languages/rust";
import x86asm from "highlight.js/lib/languages/x86asm";
import armasm from "highlight.js/lib/languages/armasm";
import { Check, Copy, WrapText } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

hljs.registerLanguage("c", c);
hljs.registerLanguage("cpp", cpp);
hljs.registerLanguage("rust", rust);
hljs.registerLanguage("zig", rust);
hljs.registerLanguage("x86asm", x86asm);
hljs.registerLanguage("armasm", armasm);

interface CodeBlockProps {
  code: string;
  language?: string;
  label?: string;
  className?: string;
  showLineNumbers?: boolean;
  wrap?: boolean;
  onToggleWrap?: () => void;
  scrollRef?: RefObject<HTMLDivElement | null>;
  onScroll?: UIEventHandler<HTMLDivElement>;
}

export function CodeBlock({
  code,
  language,
  label,
  className,
  showLineNumbers = true,
  wrap: controlledWrap,
  onToggleWrap,
  scrollRef,
  onScroll,
}: CodeBlockProps) {
  const [copied, setCopied] = useState(false);
  const [internalWrap, setInternalWrap] = useState(false);

  const wrap = controlledWrap !== undefined ? controlledWrap : internalWrap;
  const toggleWrap = onToggleWrap ?? (() => setInternalWrap((w) => !w));

  const lines = useMemo(() => (code || "").split("\n"), [code]);

  const highlighted = useMemo(() => {
    const text = code || "";
    if (!language || !hljs.getLanguage(language)) {
      return null;
    }
    try {
      return hljs.highlight(text, { language, ignoreIllegals: true }).value;
    } catch {
      return null;
    }
  }, [code, language]);

  async function handleCopy() {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      // Clipboard may be unavailable in non-secure contexts
    }
  }

  return (
    <div className={cn("flex min-h-0 flex-1 flex-col overflow-hidden", className)}>
      {label && (
        <div className="flex h-9 shrink-0 items-center justify-between border-b border-border bg-surface/60 px-3.5">
          <span className="text-xs font-medium text-muted-foreground">{label}</span>
          <div className="flex items-center gap-1">
            <Button
              variant="ghost"
              size="sm"
              onClick={toggleWrap}
              className={cn(
                "h-6 px-2 text-xs",
                wrap
                  ? "bg-surface-hover text-foreground"
                  : "text-muted-foreground hover:text-foreground"
              )}
              aria-pressed={wrap}
              aria-label={`Toggle line wrap for ${label}`}
              title="Toggle line wrap (w)"
            >
              <WrapText className="size-3.5" strokeWidth={1.75} />
              Wrap
            </Button>
            <Button
              variant="ghost"
              size="sm"
              onClick={handleCopy}
              className="h-6 px-2 text-xs text-muted-foreground hover:text-foreground"
              aria-label={`Copy ${label}`}
            >
              {copied ? (
                <>
                  <Check className="size-3.5 text-success" strokeWidth={1.75} />
                  Copied
                </>
              ) : (
                <>
                  <Copy className="size-3.5" strokeWidth={1.75} />
                  Copy
                </>
              )}
            </Button>
          </div>
        </div>
      )}
      <div
        ref={scrollRef}
        onScroll={onScroll}
        className="code-scroll flex min-h-0 flex-1 overflow-auto bg-canvas/55 font-mono text-[13px] leading-[1.65] text-foreground"
      >
        {showLineNumbers && !wrap && (
          <div
            aria-hidden="true"
            className="select-none border-r border-border/60 bg-canvas/35 px-2.5 py-3.5 text-right text-[11px] tabular-nums text-subtle-foreground"
          >
            {lines.map((_, i) => (
              <div key={i}>{i + 1}</div>
            ))}
          </div>
        )}
        <pre
          className={cn(
            "min-w-0 flex-1 p-3.5",
            wrap ? "whitespace-pre-wrap break-words" : "whitespace-pre"
          )}
        >
          {highlighted !== null ? (
            <code className="hljs" dangerouslySetInnerHTML={{ __html: highlighted }} />
          ) : (
            <code>{code}</code>
          )}
        </pre>
      </div>
    </div>
  );
}
