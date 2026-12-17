/* eslint-disable @typescript-eslint/no-explicit-any */
export type Any = any;

export async function api<T = Any>(path: string, body?: unknown): Promise<T> {
  const r = await fetch(`/api${path}`, body === undefined ? undefined : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error ?? `HTTP ${r.status}`);
  return data as T;
}

export const money = (n: number) => (n < 0 ? "−$" : "$") + Math.abs(Math.round(n)).toLocaleString("en-US");
export const pct = (n: number) => `${Math.round(n * 100)}%`;

export const CAUSES: Record<string, string> = {
  calibration_drift: "Temperature calibration drift",
  rf_degradation: "RF generator degradation",
  chamber_contamination: "Chamber contamination",
  mfc_fault: "Gas flow (MFC) fault",
  incoming_material: "Incoming material defect",
};
