// Keep long numeric identifiers exact even on engines without JSON.parse source context.
export function parseSource(text: string): unknown {
  const safe = text.replace(/"(?:[^"\\]|\\.)*"|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g, token =>
    /^-?\d{16,}$/.test(token) && !Number.isSafeInteger(Number(token)) ? '{"#tfInteger":"' + token + '"}' : token);
  return JSON.parse(safe, (_, value) =>
    value && typeof value === "object" && Object.keys(value).length === 1 &&
      typeof value["#tfInteger"] === "string" && /^-?\d+$/.test(value["#tfInteger"])
      ? BigInt(value["#tfInteger"]) : value);
}

export function exact(value: unknown, pad = ""): string {
  if (typeof value === "bigint") return String(value);
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  const array = Array.isArray(value);
  const child = pad + "  ";
  const lines = Object.entries(value).map(([key, v]) =>
    child + (array ? "" : JSON.stringify(key) + ": ") + exact(v, child));
  return (array ? "[" : "{") + (lines.length ? "\n" + lines.join(",\n") + "\n" + pad : "") + (array ? "]" : "}");
}
