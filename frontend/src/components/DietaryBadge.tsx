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
    <span className="inline-flex shrink-0 items-center gap-1">
      <span
        className="inline-flex h-4 w-4 items-center justify-center rounded-[4px] border"
        style={{ borderColor: color }}
        title={label}
        aria-label={label}
      >
        <span className="h-1.5 w-1.5 rounded-full" style={{ backgroundColor: color }} />
      </span>
      {jainFriendly && (
        <span
          className="rounded-[4px] px-1.5 py-0.5 text-xs font-medium"
          style={{ backgroundColor: "var(--jain-soft)", color: "var(--jain)" }}
        >
          Jain
        </span>
      )}
    </span>
  );
}
