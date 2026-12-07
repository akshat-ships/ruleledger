import type { Config } from "tailwindcss";
import plugin from "tailwindcss/plugin";

// Ruleledger "Ledger" identity (DESIGN.md): an accountant's ruled book. Green ledger ink is the one accent; correction
// red marks what was struck out (retired or superseded rules) and errors. These are the only colours the UI may use;
// a check script fails the build if a hex colour appears anywhere else under web/.
const light = {
  canvas: "#f4f7f5", surface: "#ffffff", ink: "#17201c", muted: "#4e5e57", hairline: "#d7e0db", fill: "#eaf0ec", rule: "#e3ebe6",
  accent: "#1e5b4f", "accent-hover": "#164539", "accent-tint": "#e6f1ec", "accent-line": "#b6d2c6", "on-accent": "#ffffff",
  correction: "#b3261e", "correction-tint": "#fbeae8", "correction-line": "#f0c3be",
  pending: "#8a5a00", "pending-tint": "#fbf2dd",
};
const dark = {
  canvas: "#0f1513", surface: "#161e1b", ink: "#e4ece8", muted: "#9cafa6", hairline: "#2a3631", fill: "#1d2724", rule: "#24302b",
  accent: "#74c3aa", "accent-hover": "#93d3be", "accent-tint": "#16302a", "accent-line": "#2f5348", "on-accent": "#0c1714",
  correction: "#f2897e", "correction-tint": "#3a1c19", "correction-line": "#6b2d27",
  pending: "#e8b75a", "pending-tint": "#33270f",
};

const channels = (hex: string) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)).join(" ");
const vars = (palette: Record<string, string>) => Object.fromEntries(Object.entries(palette).map(([k, v]) => [`--c-${k}`, channels(v)]));
const color = (name: string) => `rgb(var(--c-${name}) / <alpha-value>)`;

const config: Config = {
  darkMode: "class",
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}", "./lib/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        canvas: color("canvas"),
        surface: color("surface"),
        ink: color("ink"),
        muted: color("muted"),
        hairline: color("hairline"),
        fill: color("fill"),
        rule: color("rule"),
        accent: { DEFAULT: color("accent"), hover: color("accent-hover"), tint: color("accent-tint"), line: color("accent-line"), on: color("on-accent") },
        correction: { DEFAULT: color("correction"), tint: color("correction-tint"), line: color("correction-line") },
        pending: { DEFAULT: color("pending"), tint: color("pending-tint") },
      },
      fontFamily: {
        serif: ['"Source Serif 4"', "Georgia", "serif"],
        sans: ['"Public Sans"', "system-ui", "sans-serif"],
        display: ['"Source Serif 4"', "Georgia", "serif"],
        mono: ['"Public Sans"', "system-ui", "sans-serif"], // dates and figures: tabular sans, not a code face
      },
      boxShadow: {
        card: "0 1px 0 rgb(var(--c-hairline) / 1)",
      },
    },
  },
  plugins: [
    plugin(({ addBase }) => {
      addBase({
        ":root": { ...vars(light), colorScheme: "light" },
        ".dark": { ...vars(dark), colorScheme: "dark" },
      });
    }),
  ],
};

export default config;
