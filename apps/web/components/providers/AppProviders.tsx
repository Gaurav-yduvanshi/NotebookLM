"use client";

import React from "react";
import { ThemeProvider } from "next-themes";
import { Toaster } from "sonner";
import { AudioPlayerProvider } from "../../contexts/AudioPlayerContext";

export function AppProviders({ children }: { children: React.ReactNode }) {
  return (
    <ThemeProvider attribute="class" defaultTheme="dark" enableSystem>
      <AudioPlayerProvider>
        {children}
        <Toaster
          richColors
          closeButton
          position="bottom-right"
          toastOptions={{
            className: "text-xs font-sans border border-hairline shadow-panel",
          }}
        />
      </AudioPlayerProvider>
    </ThemeProvider>
  );
}
