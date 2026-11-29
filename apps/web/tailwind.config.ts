import type { Config } from "tailwindcss";

const config: Config = {
  darkMode: "class",
  content: [
    "./app/**/*.{js,ts,jsx,tsx,mdx}",
    "./components/**/*.{js,ts,jsx,tsx,mdx}",
    "./contexts/**/*.{js,ts,jsx,tsx,mdx}",
    "./node_modules/streamdown/dist/*.js",
    "./node_modules/@streamdown/code/dist/*.js",
    "./node_modules/@streamdown/math/dist/*.js",
    "./node_modules/@streamdown/cjk/dist/*.js",
  ],
  theme: {
    extend: {
      colors: {
        border: "hsl(var(--border-hairline))",
        hairline: "hsl(var(--border-hairline))",
        input: "hsl(var(--border-hairline))",
        ring: "hsl(var(--accent))",
        background: "hsl(var(--bg-base))",
        foreground: "hsl(var(--ink-primary))",
        canvas: "hsl(var(--bg-base))",
        panel: "hsl(var(--bg-surface))",
        elevated: "hsl(var(--bg-elevated))",
        subtle: "hsl(var(--bg-subtle))",
        ink: {
          primary: "hsl(var(--ink-primary))",
          secondary: "hsl(var(--ink-secondary))",
          muted: "hsl(var(--ink-muted))",
        },
        accent: {
          DEFAULT: "hsl(var(--accent))",
          soft: "hsl(var(--accent-soft))",
          foreground: "hsl(var(--accent-foreground))",
        },
        surface: {
          50: "#18181b",
          100: "#121215",
          200: "#0c0d0e",
          300: "#090a0b",
        },
        brand: {
          50: "#eff6ff",
          100: "#dbeafe",
          500: "#3b82f6",
          600: "#2563eb",
          700: "#1d4ed8",
        },
      },
      fontFamily: {
        sans: [
          "var(--font-sans)",
          "-apple-system",
          "BlinkMacSystemFont",
          "Segoe UI",
          "Roboto",
          "sans-serif",
        ],
        serif: [
          "var(--font-serif)",
          "Georgia",
          "Cambria",
          "Times New Roman",
          "serif",
        ],
        mono: [
          "var(--font-mono)",
          "ui-monospace",
          "SFMono-Regular",
          "Menlo",
          "monospace",
        ],
      },
      boxShadow: {
        subtle: "0 1px 2px 0 rgba(0, 0, 0, 0.08)",
        panel: "0 10px 30px -10px rgba(0, 0, 0, 0.25)",
        popover: "0 18px 40px -12px rgba(0, 0, 0, 0.35)",
      },
      keyframes: {
        "eq-bar": {
          "0%, 100%": { transform: "scaleY(0.35)" },
          "50%": { transform: "scaleY(1)" },
        },
      },
      animation: {
        "eq-bar": "eq-bar 0.9s ease-in-out infinite",
      },
    },
  },
  plugins: [],
};

export default config;
