"use client";

import React from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { AlertTriangle, Loader2, X } from "lucide-react";

interface ConfirmDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description: string;
  confirmLabel?: string;
  cancelLabel?: string;
  destructive?: boolean;
  loading?: boolean;
  onConfirm: () => Promise<void> | void;
}

export function ConfirmDialog({
  open,
  onOpenChange,
  title,
  description,
  confirmLabel = "Confirm",
  cancelLabel = "Cancel",
  destructive = true,
  loading = false,
  onConfirm,
}: ConfirmDialogProps) {
  return (
    <Dialog.Root open={open} onOpenChange={(next) => !loading && onOpenChange(next)}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-black/55 backdrop-blur-sm data-[state=open]:animate-in data-[state=open]:fade-in-0" />
        <Dialog.Content className="fixed left-1/2 top-1/2 z-50 w-[92vw] max-w-md -translate-x-1/2 -translate-y-1/2 rounded-2xl border border-hairline bg-panel p-6 shadow-popover focus:outline-none">
          <div className="flex items-start justify-between gap-3">
            <div className="flex items-start gap-3">
              <div
                className={`h-9 w-9 rounded-xl flex items-center justify-center flex-shrink-0 border ${
                  destructive
                    ? "bg-rose-500/10 border-rose-500/25 text-rose-500 dark:text-rose-400"
                    : "bg-accent-soft border-accent/25 text-accent"
                }`}
              >
                <AlertTriangle className="w-4 h-4" />
              </div>
              <div className="space-y-1">
                <Dialog.Title className="text-sm font-semibold text-ink-primary">
                  {title}
                </Dialog.Title>
                <Dialog.Description className="text-xs leading-relaxed text-ink-secondary">
                  {description}
                </Dialog.Description>
              </div>
            </div>
            <Dialog.Close
              disabled={loading}
              className="p-1 rounded-lg text-ink-muted hover:text-ink-primary hover:bg-elevated transition-colors"
              aria-label="Close"
            >
              <X className="w-4 h-4" />
            </Dialog.Close>
          </div>

          <div className="mt-6 flex items-center justify-end gap-2">
            <Dialog.Close asChild>
              <button
                type="button"
                disabled={loading}
                className="px-3.5 py-1.5 rounded-lg border border-hairline bg-elevated/60 hover:bg-elevated text-xs font-medium text-ink-secondary hover:text-ink-primary transition-colors"
              >
                {cancelLabel}
              </button>
            </Dialog.Close>
            <button
              type="button"
              disabled={loading}
              onClick={async () => {
                await onConfirm();
              }}
              className={`px-3.5 py-1.5 rounded-lg text-xs font-semibold text-white inline-flex items-center gap-1.5 transition-colors disabled:opacity-50 ${
                destructive
                  ? "bg-rose-600 hover:bg-rose-500"
                  : "bg-accent hover:opacity-90"
              }`}
            >
              {loading && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
              <span>{confirmLabel}</span>
            </button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
