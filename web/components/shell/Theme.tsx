"use client";

import { Monitor, Moon, Sun } from "lucide-react";
import { useEffect, useState } from "react";

import { cx } from "@/lib/format";

type Choice = "system" | "light" | "dark";
const KEY = "rl-theme";

/** Runs before the page paints (in <head>), so there is no flash of the wrong theme. */
export const THEME_SCRIPT = `(function(){try{var c=localStorage.getItem("${KEY}")||"system";var d=c==="dark"||(c==="system"&&matchMedia("(prefers-color-scheme: dark)").matches);document.documentElement.classList.toggle("dark",d)}catch(e){}})();`;

function apply(choice: Choice) {
  const dark = choice === "dark" || (choice === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.classList.toggle("dark", dark);
}

function stored(): Choice {
  try {
    const value = window.localStorage.getItem(KEY);
    return value === "light" || value === "dark" ? value : "system";
  } catch {
    return "system";
  }
}

/** Appearance: follow the system, or always light or dark. Remembered in this browser only. */
export function ThemeChoice() {
  const [choice, setChoice] = useState<Choice>("system");
  useEffect(() => {
    const current = stored();
    // eslint-disable-next-line react-hooks/set-state-in-effect -- read once from the browser after hydration
    setChoice(current);
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const follow = () => { if (stored() === "system") apply("system"); };
    media.addEventListener("change", follow);
    return () => media.removeEventListener("change", follow);
  }, []);
  const pick = (next: Choice) => {
    setChoice(next);
    try {
      window.localStorage.setItem(KEY, next);
    } catch {
      /* storage blocked: the choice lasts for this page only */
    }
    apply(next);
  };
  const options: { value: Choice; label: string; icon: typeof Sun }[] = [
    { value: "system", label: "System", icon: Monitor }, { value: "light", label: "Light", icon: Sun }, { value: "dark", label: "Dark", icon: Moon },
  ];
  return (
    <div role="radiogroup" aria-label="Appearance" className="flex rounded-md border border-hairline p-0.5">
      {options.map(({ value, label, icon: Icon }) => (
        <button key={value} type="button" role="radio" aria-checked={choice === value} aria-label={label} title={label} onClick={() => pick(value)}
          className={cx("flex h-7 flex-1 items-center justify-center rounded text-muted hover:text-ink", choice === value && "bg-fill text-ink")}>
          <Icon className="h-4 w-4" aria-hidden />
        </button>
      ))}
    </div>
  );
}
