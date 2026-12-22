import { AlertTriangle, CheckCircle2, Clock, FastForward, XCircle } from "lucide-react";
import type { OrderStatus, OrderView } from "../types";
import { formatINR, formatRestaurantDisplayName } from "../utils/format";

const STEPS: OrderStatus[] = [
  "PLACED",
  "ACCEPTED",
  "PREPARING",
  "OUT_FOR_DELIVERY",
  "DELIVERED",
];

const LABELS: Record<OrderStatus, string> = {
  PLACED: "Placed",
  ACCEPTED: "Accepted",
  PREPARING: "Preparing",
  OUT_FOR_DELIVERY: "On the way",
  DELIVERED: "Delivered",
  CANCELLED: "Cancelled",
};

export function OrderTracker({
  orders,
  busyOrderId,
  onCancel,
  onAdvance,
}: {
  orders: OrderView[];
  busyOrderId: string | null;
  onCancel: (orderId: string) => void;
  onAdvance: (orderId: string) => void;
}) {
  if (!orders.length) {
    return (
      <div className="flex flex-col items-center justify-center py-12 text-center">
        <Clock
          className="mb-3 h-5 w-5"
          strokeWidth={1.5}
          style={{ color: "var(--ink-muted)" }}
          aria-hidden="true"
        />
        <p className="text-sm font-medium" style={{ color: "var(--ink)" }}>
          No orders yet
        </p>
        <p className="mt-1 text-xs" style={{ color: "var(--ink-muted)" }}>
          Confirmed orders appear here with delivery progress
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-3" aria-label="Order tracking list">
      {orders.map((order) => {
        const isCancelled = order.status === "CANCELLED";
        const isDelivered = order.status === "DELIVERED";
        const activeIdx = STEPS.indexOf(order.status);
        const busy = busyOrderId === order.order_id;

        return (
          <article
            key={order.order_id}
            className="animate-fade-up rounded-xl border p-4"
            style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
          >
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <h3 className="text-sm font-medium" style={{ color: "var(--ink)" }}>
                    {formatRestaurantDisplayName(order.restaurant_name, order.restaurant_id)}
                  </h3>
                  <span
                    className="text-xs"
                    style={{ color: "var(--border-strong)" }}
                    aria-hidden="true"
                  >
                    |
                  </span>
                  <code
                    className="tabular-nums text-xs"
                    style={{ fontFamily: "var(--font-mono)", color: "var(--ink-muted)" }}
                  >
                    {order.restaurant_id}
                  </code>
                </div>
                <code
                  className="tabular-nums mt-1 block text-xs"
                  style={{ fontFamily: "var(--font-mono)", color: "var(--ink-muted)" }}
                >
                  #{order.order_id.slice(0, 8)}
                </code>
              </div>
              <span
                className="inline-flex shrink-0 items-center gap-1 rounded-[4px] border px-2 py-0.5 text-xs font-medium"
                style={{
                  backgroundColor: isCancelled
                    ? "var(--danger-soft)"
                    : isDelivered
                      ? "var(--success-soft)"
                      : "var(--accent-soft)",
                  borderColor: "var(--border)",
                  color: isCancelled
                    ? "var(--danger)"
                    : isDelivered
                      ? "var(--success)"
                      : "var(--accent)",
                }}
              >
                {isCancelled ? (
                  <XCircle className="h-3.5 w-3.5" strokeWidth={1.5} aria-hidden="true" />
                ) : isDelivered ? (
                  <CheckCircle2 className="h-3.5 w-3.5" strokeWidth={1.5} aria-hidden="true" />
                ) : (
                  <Clock className="h-3.5 w-3.5" strokeWidth={1.5} aria-hidden="true" />
                )}
                {LABELS[order.status]}
              </span>
            </div>

            {!isCancelled && (
              <div className="mt-3" aria-label="Order progress">
                <div className="flex gap-1">
                  {STEPS.map((step, idx) => (
                    <div
                      key={step}
                      className="h-1 flex-1 rounded-[2px]"
                      style={{
                        backgroundColor:
                          idx <= activeIdx ? "var(--accent)" : "var(--surface-hover)",
                      }}
                      title={LABELS[step]}
                    />
                  ))}
                </div>
                <div
                  className="mt-2 flex justify-between text-xs"
                  style={{ color: "var(--ink-muted)" }}
                >
                  <span>{LABELS[order.status]}</span>
                  <span className="tabular-nums font-mono">
                    ETA ~{order.eta_minutes}m{order.eta_is_approximate ? " (approx)" : ""}
                  </span>
                </div>
              </div>
            )}

            <ul className="mt-3 space-y-1 text-xs" style={{ color: "var(--ink-secondary)" }}>
              {order.items.map((item) => (
                <li key={item.id} className="flex justify-between gap-2">
                  <span>
                    <span className="tabular-nums font-mono">{item.quantity}×</span>{" "}
                    {item.dish_name_snapshot}
                  </span>
                  <span className="tabular-nums shrink-0 font-mono">
                    {formatINR(item.line_total)}
                  </span>
                </li>
              ))}
            </ul>

            <div
              className="mt-3 flex items-center justify-between border-t pt-2 text-xs font-medium"
              style={{ borderColor: "var(--border)", color: "var(--ink)" }}
            >
              <span>Total</span>
              <span className="tabular-nums font-mono">{formatINR(order.total)}</span>
            </div>

            {isCancelled && order.cancel_reason && (
              <div
                className="mt-3 flex items-center gap-2 rounded-[6px] px-2 py-1 text-xs"
                style={{ backgroundColor: "var(--danger-soft)", color: "var(--danger)" }}
              >
                <AlertTriangle className="h-3.5 w-3.5 shrink-0" strokeWidth={1.5} aria-hidden="true" />
                <span>{order.cancel_reason}</span>
              </div>
            )}

            <div className="mt-3 flex gap-2">
              {order.can_cancel && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => onCancel(order.order_id)}
                  className="btn-press h-8 flex-1 rounded-lg border text-xs font-medium disabled:opacity-40"
                  style={{
                    borderColor: "var(--border-strong)",
                    color: "var(--danger)",
                    backgroundColor: "var(--danger-soft)",
                  }}
                >
                  Cancel order
                </button>
              )}
              {!isCancelled && !isDelivered && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => onAdvance(order.order_id)}
                  className="btn-press inline-flex h-8 flex-1 items-center justify-center gap-1 rounded-lg border text-xs font-medium hover:bg-[var(--surface-hover)] disabled:opacity-40"
                  style={{
                    borderColor: "var(--border-strong)",
                    color: "var(--ink-secondary)",
                    backgroundColor: "var(--bg)",
                  }}
                  title="Advance order lifecycle simulator one step"
                >
                  <FastForward className="h-3.5 w-3.5" strokeWidth={1.5} aria-hidden="true" />
                  Next step
                </button>
              )}
            </div>
          </article>
        );
      })}
    </div>
  );
}
