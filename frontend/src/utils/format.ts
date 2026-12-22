const RESTAURANT_ID_RE = /^R0*(\d+)$/i;

/**
 * Strip a synthetic trailing numeric suffix ONLY when it matches the restaurant's
 * dataset ID number (e.g., "Masala Kitchen 17" + "R017" -> "Masala Kitchen").
 * Original database names are preserved untouched.
 */
export function formatRestaurantDisplayName(
  name: string,
  restaurantId?: string | null,
  backendDisplayName?: string | null
): string {
  if (backendDisplayName && backendDisplayName.trim()) {
    return backendDisplayName.trim();
  }
  if (!restaurantId) return name;
  const match = RESTAURANT_ID_RE.exec(restaurantId.trim());
  if (!match) return name;
  const num = match[1];
  const suffixRe = new RegExp(`\\s+0*${num}$`);
  const cleaned = name.replace(suffixRe, "").trim();
  return cleaned || name;
}

/** Format an INR amount consistently across cards, cart, preview, and orders. */
export function formatINR(value: number | string | null | undefined): string {
  const num = Number(value ?? 0);
  if (!Number.isFinite(num)) return "₹0.00";
  return `₹${num.toLocaleString("en-IN", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}
