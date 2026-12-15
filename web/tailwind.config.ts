import type { Config } from "tailwindcss";
import plugin from "tailwindcss/plugin";

// Ruleledger "Switch" identity (DESIGN.md): Microsoft 365 habits in our own colours. Harbour navy is the brand and the
// primary action; signal orange marks only what changed and the rule in force (the logo's point); correction red is for
// retired rules and errors. These are the only colours the UI may use; a check script fails the build if a hex colour
// appears anywhere else under web/.
const light = {
  canvas: "#f4f6f9", surface: "#ffffff", ink: "#172033", muted: "#5a667a", hairline: "#e1e6ed", fill: "#eef1f5", rule: "#e8ecf2",
  accent: "#0e2a47", "accent-hover": "#163a60", "accent-tint": "#e7edf5", "accent-line": "#c3d0e2", "on-accent": "#ffffff",
  brand: "#0e2a47", "brand-raised": "#1d3a5e", "on-brand": "#ffffff", "on-brand-muted": "#b7c4d6",
  signal: "#e8573a", "signal-ink": "#b23a1c", "signal-tint": "#fdece7",
  correction: "#b42318", "correction-tint": "#fbeae8", "correction-line": "#f0c3be",
  pending: "#5b3fa8", "pending-tint": "#f0ecfa",
  ok: "#1e6b45", "ok-tint": "#e6f4ec",
};
const dark = {
  canvas: "#0f1724", surface: "#172234", ink: "#e6ebf2", muted: "#9aa7b8", hairline: "#2a374b", fill: "#1f2b3f", rule: "#243246",
  accent: "#9dbce6", "accent-hover": "#b7cfee", "accent-tint": "#1c2e48", "accent-line": "#30496b", "on-accent": "#0b1626",
  brand: "#0b1626", "brand-raised": "#1c2e48", "on-brand": "#ffffff", "on-brand-muted": "#9aa7b8",
  signal: "#f0714f", "signal-ink": "#f59a80", "signal-tint": "#3a2019",
  correction: "#f2897e", "correction-tint": "#3a1c19", "correction-line": "#6b2d27",
  pending: "#b9a5ef", "pending-tint": "#2a2342",
  ok: "#7fd0a5", "ok-tint": "#163326",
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
        brand: { DEFAULT: color("brand"), raised: color("brand-raised"), on: color("on-brand"), "on-muted": color("on-brand-muted") },
        signal: { DEFAULT: color("signal"), ink: color("signal-ink"), tint: color("signal-tint") },
        ok: { DEFAULT: color("ok"), tint: color("ok-tint") },
      },
      fontFamily: {
        // One family everywhere (Figtree, close in spirit to Segoe UI). serif/display/mono are kept as aliases so existing
        // class names keep working; figures use tabular numbers through .font-mono in globals.css.
        sans: ['"Figtree"', '"Segoe UI"', "system-ui", "sans-serif"],
        serif: ['"Figtree"', '"Segoe UI"', "system-ui", "sans-serif"],
        display: ['"Figtree"', '"Segoe UI"', "system-ui", "sans-serif"],
        mono: ['"Figtree"', '"Segoe UI"', "system-ui", "sans-serif"],
      },
      boxShadow: {
        // Fluent-style elevation: cards float slightly; menus and toasts float more.
        card: "0 1px 2px rgb(var(--c-ink) / 0.08), 0 0 1px rgb(var(--c-ink) / 0.16)",
        float: "0 8px 24px rgb(var(--c-ink) / 0.14), 0 0 1px rgb(var(--c-ink) / 0.16)",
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
