// Term lists for the details form. Same calendar as backend/core/terms.py.

import { termKey } from "../state/planStore";

const SEASONS = ["Spring", "Summer", "Fall"];

export function currentTerm(today = new Date()): string {
  const month = today.getUTCMonth() + 1;
  return `${month <= 5 ? "Spring" : month <= 7 ? "Summer" : "Fall"} ${today.getUTCFullYear()}`;
}

/** The Spring or Fall after `term`. */
export function nextTerm(term: string): string {
  const [season, year] = term.split(" ");
  return season === "Fall" ? `Spring ${Number(year) + 1}` : `Fall ${year}`;
}

/** Spring and Fall terms from now on, plus `keep` (a saved choice that isn't one of them). */
export function futureTerms(now: string, keep = "", years = 6): string[] {
  const year = Number(now.split(" ")[1]);
  const all = Array.from({ length: years + 1 }, (_, i) => [`Spring ${year + i}`, `Fall ${year + i}`]).flat();
  return withKept(all.filter((t) => termKey(t) >= termKey(now)), keep);
}

/** Terms up to now, newest first, plus `keep`. */
export function pastTerms(now: string, keep = "", years = 8): string[] {
  const year = Number(now.split(" ")[1]);
  const all = Array.from({ length: years + 1 }, (_, i) => SEASONS.map((s) => `${s} ${year - i}`)).flat();
  return withKept(all.filter((t) => termKey(t) <= termKey(now)), keep).reverse();
}

function withKept(terms: string[], keep: string): string[] {
  const all = keep && !terms.includes(keep) ? [...terms, keep] : terms;
  return [...all].sort((a, b) => termKey(a) - termKey(b));
}
