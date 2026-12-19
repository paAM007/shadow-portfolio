// Colour theme: the person's own choice, else their system setting, else light. Colours live in CSS variables;
// charts read them at render time, and the app remounts its pages when the theme changes.
export type Theme = "dark" | "light";
const KEY = "shadowpf.theme";

export function storedTheme(): Theme {
  try {
    const t = localStorage.getItem(KEY);
    if (t === "dark" || t === "light") return t;
  } catch {
    /* storage blocked: fall through to the system setting */
  }
  return typeof window !== "undefined" && window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function applyTheme(t: Theme) {
  document.documentElement.dataset.theme = t;
}

/** Remember a theme the person picked, so it wins over the system setting from then on. */
export function saveTheme(t: Theme) {
  try {
    localStorage.setItem(KEY, t);
  } catch {
    /* private mode: the choice lasts for this page only */
  }
}

function v(name: string, fallback: string): string {
  if (typeof document === "undefined") return fallback;
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;
}

/** Chart colours for the current theme. Read inside render or useMemo, never at module load. */
export const C = {
  get you() { return v("--you", "#0e7c7b"); },
  get fund() { return v("--fund", "#c98204"); },
  get bench() { return v("--bench", "#8792a6"); },
  get other() { return v("--other", "#c6cdd8"); },
  get otherHi() { return v("--other-hi", "#6f8fb0"); },
  get ink() { return v("--ink", "#14213d"); },
  get muted() { return v("--muted", "#5f6b82"); },
  get line() { return v("--line", "#e1e5ec"); },
  get grid() { return v("--grid", "#eef1f5"); },
  get panel() { return v("--panel", "#ffffff"); },
  get good() { return v("--good", "#1e7f4f"); },
  get bad() { return v("--bad", "#b8372b"); },
  get warn() { return v("--warn", "#a86a00"); },
  get band() { return v("--band", "rgba(14,124,123,.12)"); },
  get badSoft() { return v("--bad-soft", "#e0a39b"); },
  get youSoft() { return v("--you-soft", "#8cc5c4"); },
};
