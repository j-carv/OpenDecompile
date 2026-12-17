import { useState } from "react";
import { Check, Copy, Terminal } from "lucide-react";
import { Button } from "@/components/ui/button";

interface EmptyStateProps {
  title: string;
  description: string;
  command?: string;
}

export function EmptyState({ title, description, command }: EmptyStateProps) {
  const [copied, setCopied] = useState(false);

  async function handleCopy() {
    if (!command) return;
    try {
      await navigator.clipboard.writeText(command);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      // Ignore clipboard errors
    }
  }

  return (
    <div className="flex flex-1 items-center justify-center p-8">
      <div className="max-w-md text-center">
        <div className="mx-auto mb-3 flex size-10 items-center justify-center rounded-lg border border-border bg-surface text-muted-foreground">
          <Terminal className="size-4" strokeWidth={1.75} />
        </div>
        <h2 className="text-[15px] font-medium text-foreground">{title}</h2>
        <p className="mt-1.5 text-[13px] leading-relaxed text-muted-foreground">{description}</p>
        {command && (
          <div className="mt-4 flex items-center justify-between gap-2 rounded-lg border border-border bg-surface px-3 py-2 text-left">
            <code className="truncate font-mono text-xs text-foreground">{command}</code>
            <Button
              variant="ghost"
              size="icon"
              onClick={handleCopy}
              aria-label="Copy command"
              className="shrink-0"
            >
              {copied ? (
                <Check className="size-3.5 text-success" strokeWidth={1.75} />
              ) : (
                <Copy className="size-3.5" strokeWidth={1.75} />
              )}
            </Button>
          </div>
        )}
      </div>
    </div>
  );
}
