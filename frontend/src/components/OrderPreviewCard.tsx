import { useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Clock, MapPin, ShieldAlert, ShieldCheck } from "lucide-react";
import type { ConfirmHighValueResponse, OrderPreviewView } from "../types";
import { formatRestaurantDisplayName } from "../utils/format";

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
  const exactTotal = Number(preview.total).toFixed(2);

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
        <h3 className="text-sm font-semibold" style={{ color: "var(--ink)" }}>
          Checkout preview
        </h3>
        <span
          className="tabular-nums inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium"
          style={{
            backgroundColor: expired ? "var(--danger-soft)" : "var(--bg-subtle)",
            color: expired ? "var(--danger)" : "var(--ink-secondary)",
          }}
        >
          <Clock className="h-3 w-3" aria-hidden="true" />
          {expired ? "Expired" : `${mins}:${String(secs).padStart(2, "0")}`}
        </span>
      </div>

      <div className="mt-2.5 text-xs" style={{ color: "var(--ink-secondary)" }}>
        <div className="flex items-center gap-1.5 font-medium" style={{ color: "var(--ink)" }}>
          <span>
            {formatRestaurantDisplayName(
              preview.restaurant.name,
              preview.restaurant.id,
              preview.restaurant.display_name
            )}
          </span>
          <span className="text-[10px]" style={{ color: "var(--border-strong)" }} aria-hidden="true">
            |
          </span>
          <code className="text-[10px]" style={{ fontFamily: "var(--font-mono)", color: "var(--ink-muted)" }}>
            {preview.restaurant.id}
          </code>
        </div>
        <div className="mt-1 flex items-start gap-1">
          <MapPin className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span>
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
          <li key={item.item_id} className="flex items-center justify-between gap-2 py-1.5">
            <span style={{ color: "var(--ink)" }}>
              <span className="tabular-nums font-medium">{item.quantity}×</span> {item.dish_name}
            </span>
            <span
              className="tabular-nums shrink-0"
              style={{ fontFamily: "var(--font-mono)", color: "var(--ink-secondary)" }}
            >
              ₹{Number(item.line_total).toFixed(2)}
            </span>
          </li>
        ))}
      </ul>

      <div className="mt-2.5 space-y-1 text-xs">
        <div className="flex justify-between" style={{ color: "var(--ink-secondary)" }}>
          <span>Subtotal</span>
          <span className="tabular-nums font-mono">₹{Number(preview.subtotal).toFixed(2)}</span>
        </div>
        <div className="flex justify-between" style={{ color: "var(--ink-secondary)" }}>
          <span>Delivery fee</span>
          <span className="tabular-nums font-mono">
            ₹{Number(preview.delivery_fee).toFixed(2)}
          </span>
        </div>
        <div
          className="flex justify-between border-t pt-1.5 text-sm font-semibold"
          style={{ borderColor: "var(--border)", color: "var(--ink)" }}
        >
          <span>Total</span>
          <span className="tabular-nums font-mono">₹{exactTotal}</span>
        </div>
      </div>

      {preview.warnings.length > 0 && (
        <div className="mt-3 space-y-1">
          {preview.warnings.map((w, idx) => (
            <div
              key={idx}
              className="flex items-start gap-1.5 rounded-lg px-2.5 py-1.5 text-[11px]"
              style={{ backgroundColor: "var(--warning-soft)", color: "var(--warning)" }}
            >
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>{w}</span>
            </div>
          ))}
        </div>
      )}

      {/* High-Value Separate Step 1 (> ₹2,000) */}
      {needsHvStep1 && (
        <div
          className="mt-3 rounded-lg border p-3"
          style={{
            backgroundColor: "var(--warning-soft)",
            borderColor: "var(--warning-border)",
          }}
        >
          <div className="flex items-start gap-2">
            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" style={{ color: "var(--warning)" }} aria-hidden="true" />
            <div className="text-xs">
              <p className="font-semibold" style={{ color: "var(--ink)" }}>
                Additional approval required
              </p>
              <p className="mt-0.5" style={{ color: "var(--ink-secondary)" }}>
                Your order total is <strong className="tabular-nums font-mono">₹{exactTotal}</strong>.
                This exceeds the ₹{Number(preview.high_value_threshold).toFixed(0)} additional approval threshold.
              </p>
            </div>
          </div>
          <div className="mt-3 grid grid-cols-2 gap-2">
            <button
              type="button"
              disabled={submitting || expired}
              onClick={onApproveHighValue}
              className="rounded-lg px-3 py-2 text-xs font-semibold transition-opacity disabled:opacity-50"
              style={{ backgroundColor: "var(--warning)", color: "#ffffff" }}
            >
              {submitting ? "Approving…" : `Approve ₹${Number(preview.total).toFixed(0)}`}
            </button>
            <button
              type="button"
              disabled={submitting}
              onClick={onCancelPreview}
              className="rounded-lg border px-3 py-2 text-xs font-medium"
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

      {/* High-Value Step 1 Completed Badge */}
      {preview.requires_high_value_confirmation && highValueApproval && (
        <div
          className="mt-3 flex items-center gap-2 rounded-lg border px-3 py-2 text-xs"
          style={{
            backgroundColor: "var(--success-soft)",
            borderColor: "var(--success)",
            color: "var(--success)",
          }}
        >
          <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>
            Amount <strong className="tabular-nums font-mono">₹{Number(highValueApproval.approved_total).toFixed(2)}</strong> explicitly approved. Confirm final placement below.
          </span>
        </div>
      )}

      {/* Final Order Placement Step (Separate from high-value approval!) */}
      {!needsHvStep1 && (
        <div className="mt-3 grid grid-cols-1 gap-2">
          <button
            type="button"
            disabled={submitting || expired}
            onClick={onConfirmPlaceOrder}
            className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg px-3 py-2.5 text-xs font-semibold transition-opacity disabled:opacity-50"
            style={{ backgroundColor: "var(--accent)", color: "var(--accent-ink)" }}
          >
            <ShieldCheck className="h-4 w-4" aria-hidden="true" />
            {submitting
              ? "Placing order…"
              : expired
                ? "Preview expired — preview again"
                : `Confirm & place order · ₹${exactTotal}`}
          </button>
          <button
            type="button"
            disabled={submitting}
            onClick={onCancelPreview}
            className="rounded-lg border px-3 py-1.5 text-xs font-medium"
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
