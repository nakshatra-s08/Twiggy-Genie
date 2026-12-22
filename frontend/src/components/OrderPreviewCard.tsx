import { useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Clock, MapPin, ShieldAlert } from "lucide-react";
import type { ConfirmHighValueResponse, OrderPreviewView } from "../types";
import { formatINR, formatRestaurantDisplayName } from "../utils/format";

export function OrderPreviewCard({
  preview,
  highValueApproval,
  submitting,
  onApproveHighValue,
  onConfirmPlaceOrder,
  onCancelPreview,
}: {
  preview: OrderPreviewView;
  highValueApproval: ConfirmHighValueResponse | null;
  submitting: boolean;
  onApproveHighValue: () => void;
  onConfirmPlaceOrder: () => void;
  onCancelPreview: () => void;
}) {
  const [secondsLeft, setSecondsLeft] = useState<number>(() =>
    Math.max(0, Math.floor((new Date(preview.expires_at).getTime() - Date.now()) / 1000))
  );

  useEffect(() => {
    const tick = () => {
      const diff = Math.floor((new Date(preview.expires_at).getTime() - Date.now()) / 1000);
      setSecondsLeft(Math.max(0, diff));
    };
    tick();
    const id = window.setInterval(tick, 1000);
    return () => window.clearInterval(id);
  }, [preview.expires_at]);

  const expired = secondsLeft <= 0;
  const mins = Math.floor(secondsLeft / 60);
  const secs = secondsLeft % 60;
  const needsHvStep1 = preview.requires_high_value_confirmation && !highValueApproval;
  const exactTotal = formatINR(preview.total);

  return (
    <section
      aria-label="Order checkout preview"
      className="animate-fade-up rounded-xl border p-4"
      style={{
        backgroundColor: "var(--surface)",
        borderColor: needsHvStep1 ? "var(--warning-border)" : "var(--border-strong)",
        boxShadow: "var(--shadow-sm)",
      }}
    >
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-sm font-medium" style={{ color: "var(--ink)" }}>
          Checkout preview
        </h3>
        <span
          className="tabular-nums inline-flex items-center gap-1 rounded-[4px] border px-2 py-0.5 font-mono text-xs"
          style={{
            backgroundColor: expired ? "var(--danger-soft)" : "var(--bg)",
            borderColor: "var(--border)",
            color: expired ? "var(--danger)" : "var(--ink-secondary)",
          }}
        >
          <Clock className="h-3.5 w-3.5" strokeWidth={1.5} aria-hidden="true" />
          {expired ? "Expired" : `${mins}:${String(secs).padStart(2, "0")}`}
        </span>
      </div>

      <div className="mt-3 text-xs" style={{ color: "var(--ink-secondary)" }}>
        <div className="flex items-center gap-2 font-medium" style={{ color: "var(--ink)" }}>
          <span>
            {formatRestaurantDisplayName(
              preview.restaurant.name,
              preview.restaurant.id,
              preview.restaurant.display_name
            )}
          </span>
          <span className="text-xs" style={{ color: "var(--border-strong)" }} aria-hidden="true">
            |
          </span>
          <code
            className="tabular-nums text-xs"
            style={{ fontFamily: "var(--font-mono)", color: "var(--ink-muted)" }}
          >
            {preview.restaurant.id}
          </code>
        </div>
        <div className="mt-1 flex items-start gap-2">
          <MapPin className="mt-0.5 h-3.5 w-3.5 shrink-0" strokeWidth={1.5} aria-hidden="true" />
          <span className="tabular-nums">
            {preview.delivery_address} · ~{preview.eta_minutes} min
            {preview.eta_is_approximate ? " (approx)" : ""}
          </span>
        </div>
      </div>

      <ul
        className="mt-3 divide-y border-y text-xs"
        style={{ borderColor: "var(--border)" }}
      >
        {preview.items.map((item) => (
          <li key={item.item_id} className="flex items-center justify-between gap-2 py-2">
            <span style={{ color: "var(--ink)" }}>
              <span className="tabular-nums font-mono font-medium">{item.quantity}×</span>{" "}
              {item.dish_name}
            </span>
            <span
              className="tabular-nums shrink-0 font-mono"
              style={{ color: "var(--ink-secondary)" }}
            >
              {formatINR(item.line_total)}
            </span>
          </li>
        ))}
      </ul>

      <div className="mt-3 space-y-2 text-xs">
        <div className="flex justify-between" style={{ color: "var(--ink-secondary)" }}>
          <span>Subtotal</span>
          <span className="tabular-nums font-mono">{formatINR(preview.subtotal)}</span>
        </div>
        <div className="flex justify-between" style={{ color: "var(--ink-secondary)" }}>
          <span>Delivery fee</span>
          <span className="tabular-nums font-mono">{formatINR(preview.delivery_fee)}</span>
        </div>
        <div
          className="flex justify-between border-t pt-2 text-sm font-medium"
          style={{ borderColor: "var(--border)", color: "var(--ink)" }}
        >
          <span>Total</span>
          <span className="tabular-nums font-mono">{exactTotal}</span>
        </div>
      </div>

      {preview.warnings.length > 0 && (
        <div className="mt-3 space-y-2">
          {preview.warnings.map((w, idx) => (
            <div
              key={idx}
              className="flex items-start gap-2 rounded-lg px-3 py-2 text-xs"
              style={{ backgroundColor: "var(--warning-soft)", color: "var(--warning)" }}
            >
              <AlertTriangle
                className="mt-0.5 h-3.5 w-3.5 shrink-0"
                strokeWidth={1.5}
                aria-hidden="true"
              />
              <span>{w}</span>
            </div>
          ))}
        </div>
      )}

      {/* High-Value Separate Step 1 (> ₹2,000) */}
      {needsHvStep1 && (
        <div
          className="mt-4 rounded-lg border p-3"
          style={{
            backgroundColor: "var(--warning-soft)",
            borderColor: "var(--warning-border)",
          }}
        >
          <div className="flex items-start gap-2">
            <ShieldAlert
              className="mt-0.5 h-4 w-4 shrink-0"
              strokeWidth={1.5}
              style={{ color: "var(--warning)" }}
              aria-hidden="true"
            />
            <div className="text-xs">
              <p className="font-medium" style={{ color: "var(--ink)" }}>
                Additional approval required
              </p>
              <p className="mt-1" style={{ color: "var(--ink-secondary)" }}>
                Order total <span className="tabular-nums font-mono font-medium">{exactTotal}</span>{" "}
                exceeds the {formatINR(preview.high_value_threshold)} threshold.
              </p>
            </div>
          </div>
          <div className="mt-3 grid grid-cols-2 gap-2">
            <button
              type="button"
              disabled={submitting || expired}
              onClick={onApproveHighValue}
              className="btn-press h-9 rounded-lg px-3 text-xs font-medium disabled:opacity-50"
              style={{
                backgroundColor: "var(--warning-btn-bg)",
                color: "var(--warning-btn-ink)",
              }}
            >
              {submitting ? "Approving" : `Approve ${exactTotal}`}
            </button>
            <button
              type="button"
              disabled={submitting}
              onClick={onCancelPreview}
              className="btn-press h-9 rounded-lg border px-3 text-xs font-medium hover:bg-[var(--surface-hover)]"
              style={{
                borderColor: "var(--border-strong)",
                backgroundColor: "var(--surface)",
                color: "var(--ink)",
              }}
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      {/* High-Value Step 1 Completed Banner */}
      {preview.requires_high_value_confirmation && highValueApproval && (
        <div
          className="mt-4 flex items-start gap-2 rounded-lg border px-3 py-2 text-xs"
          style={{
            backgroundColor: "var(--success-soft)",
            borderColor: "var(--border)",
            color: "var(--success)",
          }}
        >
          <CheckCircle2
            className="mt-0.5 h-4 w-4 shrink-0"
            strokeWidth={1.5}
            aria-hidden="true"
          />
          <span>
            <span className="tabular-nums font-mono font-medium">
              {formatINR(highValueApproval.approved_total)}
            </span>{" "}
            approved. Confirm final placement below
          </span>
        </div>
      )}

      {/* Final Order Placement Step (Separate from high-value approval) */}
      {!needsHvStep1 && (
        <div className="mt-4 grid grid-cols-1 gap-2">
          <button
            type="button"
            disabled={submitting || expired}
            onClick={onConfirmPlaceOrder}
            className="btn-press inline-flex h-10 w-full items-center justify-center rounded-lg px-4 text-xs font-medium disabled:opacity-50"
            style={{ backgroundColor: "var(--accent-btn-bg)", color: "var(--accent-ink)" }}
          >
            {submitting
              ? "Placing order"
              : expired
                ? "Preview expired — preview again"
                : `Confirm & place order · ${exactTotal}`}
          </button>
          <button
            type="button"
            disabled={submitting}
            onClick={onCancelPreview}
            className="btn-press h-8 rounded-lg border px-3 text-xs font-medium hover:bg-[var(--surface-hover)]"
            style={{
              borderColor: "var(--border)",
              color: "var(--ink-secondary)",
            }}
          >
            Dismiss preview
          </button>
        </div>
      )}
    </section>
  );
}
