import type { Step } from "./types";

export const STEP_WIDTH = 230;
export const STEP_HEIGHT = 86;

/** Left to right by dependency depth; steps in one column can run at the same time. */
export function autoLayout(steps: Step[]): Record<string, { x: number; y: number }> {
  const byId = new Map(steps.map((s) => [s.id, s]));
  const depth = new Map<string, number>();
  const measure = (id: string, path: Set<string>): number => {
    const known = depth.get(id);
    if (known !== undefined) return known;
    const step = byId.get(id);
    if (!step || path.has(id)) return -1; // missing, or part of a loop
    const next = new Set(path).add(id);
    const value = Math.max(-1, ...step.depends_on.map((d) => measure(d, next))) + 1;
    depth.set(id, value);
    return value;
  };
  const columns: string[][] = [];
  for (const s of steps) (columns[measure(s.id, new Set())] ??= []).push(s.id);
  const tallest = Math.max(...columns.map((c) => c?.length ?? 0));
  const positions: Record<string, { x: number; y: number }> = {};
  columns.forEach((ids, column) =>
    ids?.forEach((id, row) => {
      positions[id] = { x: column * (STEP_WIDTH + 80), y: (row + (tallest - ids.length) / 2) * (STEP_HEIGHT + 36) };
    }),
  );
  return positions;
}
