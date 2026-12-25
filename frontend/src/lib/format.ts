export const number = (value: number | string) => Number(value).toLocaleString();

export const compact = (value: number | string) =>
  Number(value).toLocaleString(undefined, { notation: "compact", maximumFractionDigits: 1 });

export function money(value: number | string): string {
  const amount = Number(value);
  return amount > 0 && amount < 0.01 ? `$${amount.toFixed(4)}` : `$${amount.toFixed(2)}`;
}

export function duration(seconds: number | string | null): string {
  if (seconds === null) return "–";
  const s = Number(seconds);
  if (s < 10) return `${s.toFixed(1)} s`;
  if (s < 60) return `${Math.round(s)} s`;
  return `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`;
}

export const dateTime = (value: string) =>
  new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });

export const clock = (value: string) => new Date(value).toLocaleTimeString();

export function ago(value: string): string {
  const seconds = (Date.now() - Date.parse(value)) / 1000;
  const relative = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" });
  if (seconds < 60) return "just now";
  if (seconds < 3600) return relative.format(-Math.round(seconds / 60), "minute");
  if (seconds < 86_400) return relative.format(-Math.round(seconds / 3600), "hour");
  if (seconds < 7 * 86_400) return relative.format(-Math.round(seconds / 86_400), "day");
  return dateTime(value);
}

export const plural = (count: number, word: string) => `${number(count)} ${word}${count === 1 ? "" : "s"}`;
