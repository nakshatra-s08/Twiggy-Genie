import { AlertTriangle, CheckCircle2, Clock, FastForward, XCircle } from "lucide-react";
import type { OrderStatus, OrderView } from "../types";
import { formatRestaurantDisplayName } from "../utils/format";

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
      <div className="flex flex-col items-center justify-center py-10 text-center">
        <Clock className="mb-2 h-6 w-6" style={{ color: "var(--ink-muted)" }} aria-hidden="true" />
        <p className="text-sm font-medium" style={{ color: "var(--ink)" }}>
          No orders yet
        </p>
        <p className="mt-1 text-xs" style={{ color: "var(--ink-muted)" }}>
          Orders you confirm with Genie appear here with live status tracking.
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
            className="animate-fade-up rounded-xl border p-3.5"
            style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
          >
            <div className="flex items-start justify-between gap-2">
              <div>
                <div className="flex items-center gap-1.5">
                  <h3 className="text-sm font-semibold" style={{ color: "var(--ink)" }}>
                    {formatRestaurantDisplayName(order.restaurant_name, order.restaurant_id)}
                  </h3>
                  <span className="text-[10px]" style={{ color: "var(--border-strong)" }} aria-hidden="true">
                    |
                  </span>
                  <code
                    className="text-[10px]"
                    style={{ fontFamily: "var(--font-mono)", color: "var(--ink-muted)" }}
                  >
                    {order.restaurant_id}
                  </code>
                </div>
                <code
                  className="text-[10px]"
                  style={{ fontFamily: "var(--font-mono)", color: "var(--ink-muted)" }}
                >
                  Order #{order.order_id.slice(0, 8)}
                </code>
              </div>
              <span
                className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium"
                style={{
                  backgroundColor: isCancelled
                    ? "var(--danger-soft)"
                    : isDelivered
                      ? "var(--success-soft)"
                      : "var(--accent-soft)",
                  color: isCancelled
                    ? "var(--danger)"
                    : isDelivered
                      ? "var(--success)"
                      : "var(--accent)",
                }}
              >
                {isCancelled ? (
                  <XCircle className="h-3 w-3" aria-hidden="true" />
                ) : isDelivered ? (
                  <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
                ) : (
                  <Clock className="h-3 w-3" aria-hidden="true" />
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
                      className="h-1.5 flex-1 rounded-full transition-colors"
                      style={{
                        backgroundColor:
                          idx <= activeIdx ? "var(--accent)" : "var(--bg-subtle)",
                      }}
                      title={LABELS[step]}
                    />
                  ))}
                </div>
                <div className="mt-1.5 flex justify-between text-[10px]" style={{ color: "var(--ink-muted)" }}>
                  <span>{LABELS[order.status]}</span>
                  <span className="tabular-nums">
                    ETA ~{order.eta_minutes}m{order.eta_is_approximate ? " (approx)" : ""}
                  </span>
                </div>
              </div>
            )}

            <ul className="mt-2.5 space-y-0.5 text-xs" style={{ color: "var(--ink-secondary)" }}>
              {order.items.map((item) => (
                <li key={item.id} className="flex justify-between">
                  <span>
                    {item.quantity}× {item.dish_name_snapshot}
                  </span>
                  <span className="tabular-nums font-mono">
                    ₹{Number(item.line_total).toFixed(0)}
                  </span>
                </li>
              ))}
            </ul>

            <div
              className="mt-2 flex items-center justify-between border-t pt-2 text-xs font-semibold"
              style={{ borderColor: "var(--border)", color: "var(--ink)" }}
            >
              <span>Total</span>
              <span className="tabular-nums font-mono">₹{Number(order.total).toFixed(2)}</span>
            </div>

            {isCancelled && order.cancel_reason && (
              <div
                className="mt-2 flex items-center gap-1.5 rounded px-2 py-1 text-[11px]"
                style={{ backgroundColor: "var(--danger-soft)", color: "var(--danger)" }}
              >
                <AlertTriangle className="h-3 w-3 shrink-0" aria-hidden="true" />
                <span>{order.cancel_reason}</span>
              </div>
            )}

            <div className="mt-2.5 flex gap-2">
              {order.can_cancel && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => onCancel(order.order_id)}
                  className="flex-1 rounded-lg border py-1.5 text-[11px] font-medium disabled:opacity-50"
                  style={{
                    borderColor: "var(--danger)",
                    color: "var(--danger)",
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
                  className="inline-flex flex-1 items-center justify-center gap-1 rounded-lg border py-1.5 text-[11px] font-medium disabled:opacity-50"
                  style={{
                    borderColor: "var(--border-strong)",
                    color: "var(--ink-secondary)",
                    backgroundColor: "var(--bg)",
                  }}
                  title="Advance order lifecycle simulator one step"
                >
                  <FastForward className="h-3 w-3" aria-hidden="true" />
                  Simulate next step
                </button>
              )}
            </div>
          </article>
        );
      })}
    </div>
  );
}
