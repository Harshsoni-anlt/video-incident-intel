import type { ReactNode } from "react";

/** Shared tooltip shell. Every chart ships hover — an SVG chart is interactive. */
export function TooltipBox({ title, rows }: { title: string; rows: { label: string; value: ReactNode; color?: string }[] }) {
  return (
    <div
      className="rounded-lg border px-3 py-2 text-xs shadow-lg pointer-events-none"
      style={{ background: "var(--surface)", borderColor: "var(--border-strong)", color: "var(--ink)" }}
    >
      <div className="font-medium mb-1 max-w-64 break-words">{title}</div>
      {rows.map((r) => (
        <div key={r.label} className="flex items-center gap-2 justify-between">
          <span className="flex items-center gap-1.5" style={{ color: "var(--ink-2)" }}>
            {r.color && (
              <span aria-hidden className="w-2 h-2 rounded-[2px]" style={{ background: r.color }} />
            )}
            {r.label}
          </span>
          <span className="tnum font-medium">{r.value}</span>
        </div>
      ))}
    </div>
  );
}

export const axisProps = {
  stroke: "var(--axis)",
  tick: { fill: "var(--ink-muted)", fontSize: 11 },
  tickLine: false,
} as const;

/**
 * The cost story as one bar: how many sampled frames each run did not send,
 * summed over runs. Two segments, both directly labelled, 2px surface gap between them —
 * so it needs no legend and no colour-only reading.
 */
export function SavingsBar({
  sent,
  sampled,
  calls,
  baselineCalls,
}: {
  sent: number;
  sampled: number;
  calls?: number;
  baselineCalls?: number;
}) {
  if (!sampled) return null;
  const sentPct = (sent / sampled) * 100;
  const skipped = sampled - sent;

  return (
    <div>
      <div className="flex h-9 rounded-lg overflow-hidden" style={{ background: "var(--surface-2)" }}>
        <div
          className="flex items-center px-3 text-xs font-medium transition-[width] duration-700"
          style={{
            width: `${Math.max(sentPct, 6)}%`,
            background: "var(--series-1)",
            color: "#fff",
            marginRight: 2,
          }}
          title={`${sent.toLocaleString()} frames sent to the model by completed runs`}
        >
          <span className="tnum truncate">{sent.toLocaleString()}</span>
        </div>
        <div
          className="flex items-center px-3 text-xs font-medium flex-1"
          style={{ background: "var(--surface-2)", color: "var(--ink-2)" }}
          title={`${skipped.toLocaleString()} frames not sent, summed per run (motion filter or frame cap)`}
        >
          <span className="tnum truncate">{skipped.toLocaleString()}</span>
        </div>
      </div>
      <div className="flex justify-between mt-2 text-[11px]" style={{ color: "var(--ink-muted)" }}>
        <span>Sent by completed runs</span>
        <span>Skipped in each run, by the motion filter or the frame cap (400 by default)</span>
      </div>

      {baselineCalls !== undefined && calls !== undefined && (
        // Exact arithmetic on frames already counted, not a second run: every
        // sampled frame, no filter and no cap, at the same frames-per-request.
        <div
          className="mt-4 pt-3.5 border-t flex flex-wrap items-baseline gap-x-2 gap-y-1 text-xs"
          style={{ borderColor: "var(--border)" }}
        >
          <span className="tnum font-semibold text-sm" style={{ color: "var(--good)" }}>
            {calls.toLocaleString()}
          </span>
          <span style={{ color: "var(--ink-2)" }}>
            vision request{calls === 1 ? "" : "s"}, retries not counted
          </span>
          <span style={{ color: "var(--ink-muted)" }}>· sending every sampled frame, with no frame cap, would take</span>
          <span className="tnum font-semibold" style={{ color: "var(--ink)" }}>
            {baselineCalls.toLocaleString()}
          </span>
        </div>
      )}
    </div>
  );
}
