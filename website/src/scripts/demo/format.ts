// The demo's units: the core computes on orders in hundreds of dollars.
const MINUS = '\u2212\u2060'; // the joiner keeps the sign on the number's line

export function money(v: number, digits = 2): string {
  return `$${Math.abs(v * 100).toFixed(digits)}`;
}

export function signedMoney(v: number, digits = 2): string {
  const text = money(v, digits);
  return Number(text.slice(1)) === 0 ? text : `${v < 0 ? MINUS : '+'}${text}`;
}
