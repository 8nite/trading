import type { Config } from "tailwindcss";

const config: Config = {
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}"],
  theme: {
    extend: {
      fontFamily: {
        mono: ["ui-monospace", "SFMono-Regular", "Menlo", "Monaco", "Consolas", "monospace"],
      },
      colors: {
        // data-dense dark theme; matching IBKR/TradingView pro aesthetic
        bg: { 0: "#0b0e14", 1: "#11151c", 2: "#161b25", 3: "#1d2330" },
        line: { 1: "#1f2734", 2: "#2a3344" },
        fg: { 0: "#e5e9f0", 1: "#a8b0bd", 2: "#6b7385", 3: "#454c5c" },
        up: "#26a69a",
        down: "#ef5350",
        warn: "#f5a623",
      },
    },
  },
  plugins: [],
};

export default config;
