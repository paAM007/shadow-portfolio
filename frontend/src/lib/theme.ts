// Colour theme: dark by default (a trading-desk look), light on request. Colours live in CSS variables;
// charts read them at render time, and the app remounts its pages when the theme changes.
export type Theme = "dark" | "light";
const KEY = "shadowpf.theme";

export function storedTheme(): Theme {
  try {
    return localStorage.getItem(KEY) === "light" ? "light" : "dark";
  } catch {
    return "dark";
  }
}

export function applyTheme(t: Theme) {
  document.documentElement.dataset.theme = t;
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
  get you() { return v("--you", "#4c8dff"); },
  get fund() { return v("--fund", "#f5a524"); },
  get bench() { return v("--bench", "#8090a6"); },
  get other() { return v("--other", "#33435a"); },
  get otherHi() { return v("--other-hi", "#6c88b5"); },
  get ink() { return v("--ink", "#e8edf5"); },
  get muted() { return v("--muted", "#8090a6"); },
  get line() { return v("--line", "#1b2535"); },
  get grid() { return v("--grid", "#151d2b"); },
  get panel() { return v("--panel", "#0d131d"); },
  get good() { return v("--good", "#2bd17e"); },
  get bad() { return v("--bad", "#ff5a6a"); },
  get warn() { return v("--warn", "#f5a524"); },
  get band() { return v("--band", "rgba(76,141,255,.16)"); },
  get badSoft() { return v("--bad-soft", "#c76470"); },
  get youSoft() { return v("--you-soft", "#36507a"); },
};
