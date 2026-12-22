/** Flat single-color geometric mark representing a covered serving dish. */
export function BrandMark({
  className = "h-5 w-5",
  color = "var(--accent)",
}: {
  className?: string;
  color?: string;
}) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke={color}
      strokeWidth={1.6}
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      aria-hidden="true"
    >
      <path d="M12 5v2" />
      <path d="M4 16a8 8 0 0 1 16 0" />
      <path d="M2.5 16h19" />
      <path d="M5 19h14" />
    </svg>
  );
}
