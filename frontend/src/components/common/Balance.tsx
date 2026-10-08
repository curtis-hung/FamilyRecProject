// A building's balance in words, not signs (decision 2026-10-08).
//
// The data keeps the house-rules sign convention, but Dashboards (tally:
// negative = owed) and reconciliation runs (balance: positive = owed) used
// opposite signs for the same idea, so a bare "-$1,334.84" meant different
// things on two screens. Every place that shows a building balance goes through
// here, with `owedCents` normalized to: positive = still owed TO the family,
// negative = overpaid, 0 = settled.

import { formatCents } from "../../api";

export type BalanceTone = "owed" | "over" | "settled";

export function balanceTone(owedCents: number): BalanceTone {
  return owedCents > 0 ? "owed" : owedCents < 0 ? "over" : "settled";
}

/** "Owed to family $1,334.84" / "Overpaid $12.00" / "Settled". */
export function balanceWords(owedCents: number, { short = false } = {}): string {
  const amount = formatCents(Math.abs(owedCents));
  if (owedCents > 0) return short ? `${amount} owed` : `Owed to family ${amount}`;
  if (owedCents < 0) return short ? `${amount} over` : `Overpaid ${amount}`;
  return "Settled";
}

export function BalanceText({
  owedCents,
  short = false,
  className = "",
}: {
  owedCents: number;
  short?: boolean;
  className?: string;
}) {
  return (
    <span className={`bal bal-${balanceTone(owedCents)} ${className}`.trim()}>
      {balanceWords(owedCents, { short })}
    </span>
  );
}
