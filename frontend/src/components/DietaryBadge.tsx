import type { VegType } from "../types";

export function DietaryBadge({
  vegType,
  jainFriendly = false,
}: {
  vegType: VegType;
  jainFriendly?: boolean;
}) {
  const color =
    vegType === "veg"
      ? "var(--success)"
      : vegType === "egg"
        ? "var(--egg)"
        : "var(--danger)";
  const label = vegType === "veg" ? "Veg" : vegType === "egg" ? "Egg" : "Non-veg";

  return (
    <span className="inline-flex items-center gap-1.5">
      <span
        className="inline-flex h-3.5 w-3.5 items-center justify-center rounded-[3px] border"
        style={{ borderColor: color }}
        title={label}
        aria-label={label}
      >
        <span className="h-1.5 w-1.5 rounded-full" style={{ backgroundColor: color }} />
      </span>
      {jainFriendly && (
        <span
          className="rounded px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide"
          style={{ backgroundColor: "var(--jain-soft)", color: "var(--jain)" }}
        >
          Jain
        </span>
      )}
    </span>
  );
}
