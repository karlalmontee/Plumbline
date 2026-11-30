import type { Config } from "tailwindcss";

const config: Config = {
  content: ["./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      fontFamily: {
        display: ["var(--font-display)", "Georgia", "Times New Roman", "serif"],
        sans: [
          "var(--font-sans)",
          "ui-sans-serif",
          "system-ui",
          "-apple-system",
          "BlinkMacSystemFont",
          "Segoe UI",
          "sans-serif",
        ],
        mono: [
          "var(--font-mono)",
          "ui-monospace",
          "SFMono-Regular",
          "Menlo",
          "Monaco",
          "Consolas",
          "monospace",
        ],
      },
      colors: {
        paper: "#f7f5f0",
        surface: "#fcfbf8",
        recessed: "#eeebe4",
        ink: "#1c1917",
        muted: "#635d55",
        rule: "#d9d4c7",
        accent: {
          DEFAULT: "#b84a27",
          hover: "#9a3b1d",
          soft: "#f3e5dc",
        },
        verified: {
          DEFAULT: "#1f6f54",
          soft: "#e8f3ee",
        },
        unsupported: {
          DEFAULT: "#b42318",
          soft: "#fbeceb",
        },
      },
    },
  },
  plugins: [],
};

export default config;
