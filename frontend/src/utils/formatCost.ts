// 1 dollar = 100,000 millicents (accounts/services.py); 4 decimal places
// since a single turn is often a fraction of a cent
export function formatCost(millicents: number): string {
  return `$${(millicents / 100000).toFixed(4)}`;
}
