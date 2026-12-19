// Layout audit: signs in as each demo role and reports anything that overflows its panel or the page,
// at laptop widths 1093-1920 px (100%, 125% and 150% Windows scaling) in both themes.
// Run against a demo stack: docker run --rm --network shadowpf_default -v "$PWD/frontend/tests:/t" mcr.microsoft.com/playwright:v1.57.0-noble sh -c "cd /t && npm i -s playwright@1.57.0 && node layout-audit.mjs"
import { chromium } from "playwright";
const BASE = "http://web:8080";
const b = await chromium.launch();
const widths = [1093, 1280, 1366, 1536, 1920];
const out = [];
const check = () => {
  const issues = [];
  const de = document.documentElement;
  if (de.scrollWidth > window.innerWidth + 1) issues.push(`page scrolls sideways (${de.scrollWidth} > ${window.innerWidth})`);
  const desc = (el) => (el.className && typeof el.className === "string" ? "." + el.className.split(" ")[0] : el.tagName.toLowerCase()) + " '" + (el.textContent || "").trim().slice(0, 40) + "'";
  for (const p of document.querySelectorAll(".panel, .kpis, .welcome, .asks, .note, .head-in")) {
    const pr = p.getBoundingClientRect();
    for (const el of p.querySelectorAll("*")) {
      if (el.closest(".scroll-x") || el.closest(".panel.flush") && p.classList.contains("flush")) continue;
      const r = el.getBoundingClientRect();
      if (r.width && r.right > pr.right + 2) { issues.push(`spills out of ${desc(p)}: ${desc(el)} by ${Math.round(r.right - pr.right)}px`); break; }
    }
  }
  for (const s of document.querySelectorAll(".scroll-x, .panel.flush")) {
    if (s.scrollWidth > s.clientWidth + 2) issues.push(`table needs sideways scroll in ${desc(s.closest(".panel") || s)} (${s.scrollWidth}/${s.clientWidth})`);
  }
  for (const el of document.querySelectorAll("*")) {
    const cs = getComputedStyle(el);
    if (cs.textOverflow === "ellipsis" && el.scrollWidth > el.clientWidth + 1 && !el.closest(".side")) issues.push(`text cut with … : ${desc(el)}`);
  }
  return [...new Set(issues)].slice(0, 12);
};
async function as(who, paths) {
  for (const theme of ["light", "dark"]) for (const w of widths) {
    const ctx = await b.newContext({ viewport: { width: w, height: 800 } });
    const page = await ctx.newPage();
    await page.addInitScript((t) => localStorage.setItem("shadowpf.theme", t), theme);
    await page.goto(BASE + "/signin");
    await page.getByRole("button", { name: new RegExp(who) }).click();
    await page.waitForLoadState("networkidle"); await page.waitForTimeout(800);
    const home = new URL(page.url()).pathname;
    for (const p of [home, ...paths(home)]) {
      if (p !== home) { await page.goto(BASE + p); await page.waitForLoadState("networkidle"); await page.waitForTimeout(700); }
      const issues = await page.evaluate(check);
      for (const i of issues) out.push(`${who} ${theme} ${w} ${p.replace(/[0-9a-f-]{36}/g, ":id")}: ${i}`);
    }
    await ctx.close();
  }
}
const lead = (h) => [h + "/leaderboard", h + "/breaches", "/guide", h.replace("/review/", "/report/")];
const fm = (h) => { const x = h.replace(/\/overview$/, ""); return [x + "/holdings", x + "/order", x + "/liquidity", x + "/journal"]; };
await as("Rajiv Khanna", lead);
await as("Ananya Rao", fm);
await as("Sunita Pillai", () => ["/audit"]);
await as("Platform Operations", () => ["/ops"]);
await as("Programme Office", () => ["/admin/programmes"]);
await b.close();
const dedup = [...new Set(out.map((l) => l.replace(/ (light|dark) /, " ")))];
console.log(dedup.length ? dedup.join("\n") : "no overflow found");
