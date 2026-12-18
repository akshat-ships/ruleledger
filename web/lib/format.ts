const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "2026-03-31" -> "31 Mar 2026" (no locale or timezone surprises). */
export function fmtDate(iso: string): string {
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  if (!y || !m || !d) return iso;
  return `${d} ${MONTHS[m - 1]} ${y}`;
}

/** Indian digit grouping: 162736 -> "₹1,62,736". */
export function fmtInr(value: number): string {
  return `₹${value.toLocaleString("en-IN", { maximumFractionDigits: 2 })}`;
}

export function safeStorageGet(key: string): string | null {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

export function safeStorageSet(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    /* storage blocked: the UI still works, it just forgets */
  }
}

/** Per-tab storage: survives moving between pages and reloads, not a new tab. */
export function sessionGet<T>(key: string): T | null {
  try {
    const raw = window.sessionStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : null;
  } catch {
    return null;
  }
}

export function sessionSet(key: string, value: unknown): void {
  try {
    if (value === null || value === "") window.sessionStorage.removeItem(key);
    else window.sessionStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* storage blocked or full: the page still works, it just forgets */
  }
}

export function cx(...parts: (string | false | null | undefined)[]): string {
  return parts.filter(Boolean).join(" ");
}

/** "2026-11-08T14:02:11Z" -> "8 Nov 2026, 14:02" in the viewer's time zone. */
export function fmtDateTime(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const hh = String(d.getHours()).padStart(2, "0");
  const mm = String(d.getMinutes()).padStart(2, "0");
  return `${d.getDate()} ${MONTHS[d.getMonth()]} ${d.getFullYear()}, ${hh}:${mm}`;
}

/** "3 min ago", "5 h ago", "2 d ago". */
export function fmtAgo(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return "";
  const s = Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000));
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
}

/** "price_tolerance.general_cap_amount" -> "General cap amount". */
export function humanKey(key: string): string {
  const tail = key.includes(".") ? key.slice(key.indexOf(".") + 1) : key;
  const words = tail.replace(/^other:/, "").replace(/[_:]+/g, " ").trim();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : key;
}

/** A fact value as people read it: "₹500", "1 %", "Tuesday, Friday", "yes". */
export function valueText(v: {
  number?: number | null;
  unit?: string | null;
  text?: string | null;
  items?: string[] | null;
  type?: string;
}): string {
  if (v.items?.length) return v.items.join(", ");
  if (v.text) return v.text;
  if (v.number !== null && v.number !== undefined) {
    if (v.unit === "INR") return fmtInr(v.number);
    if (v.unit === "%") return `${v.number}%`;
    return `${v.number}${v.unit ? ` ${v.unit.replace(/_/g, " ")}` : ""}`;
  }
  return "";
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n.toLocaleString("en-IN")} ${n === 1 ? one : many}`;
}

/** A workspace role as people say it. */
export function roleName(role: string): string {
  return ({ employee: "Team member", reviewer: "Reviewer", owner: "Process owner" } as Record<string, string>)[role] ?? role;
}

const LOCATOR_PART: Record<string, string> = {
  line: "line", page: "page", table: "table", row: "row", slide: "slide", shape: "shape", sheet: "sheet",
  paragraph: "paragraph", message: "message", cue: "cue", attachment: "attachment", header: "header",
};

/** Where a passage sits, in words: "page:3:line:12" → "page 3, line 12". Unknown shapes are shown as they are. */
export function locatorLabel(locator: string | null | undefined): string {
  if (!locator) return "";
  const parts = locator.split(":");
  const out: string[] = [];
  for (let i = 0; i < parts.length; i += 1) {
    const key = parts[i];
    if (key === "body") continue;  // "body:paragraph:2" is just paragraph 2 of an email
    const word = LOCATOR_PART[key];
    if (!word) return locator;
    let value = parts.slice(i + 1, key === "message" || key === "cue" || key === "header" ? undefined : i + 2).join(":");
    i = key === "message" || key === "cue" || key === "header" ? parts.length : i + 1;
    value = value.replace(/@\d{4}-\d{2}-\d{2}T[\d:.]+Z?$/, "");  // the time is shown separately
    if (key === "message" && value.length > 12) out.push("a message");
    else if (key === "cue") out.push(value.replace(/^(\d+)@([\d:]+)(\.\d+)?$/, "transcript at $2"));
    else if (key === "header") out.push(`${value} header`);
    else out.push(value ? `${word} ${value}` : word);
  }
  return out.join(", ") || locator;
}

/** A person as people recognise them: their directory name, or the internal ID when the directory doesn't know them. */
export function personLabel(name: string | null | undefined, id: string | null | undefined): string {
  return (name && name.trim()) || id || "someone";
}
