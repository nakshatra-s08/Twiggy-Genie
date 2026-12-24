import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  CreditCard,
  FastForward,
  Loader2,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import type { OrderPaymentUiState, OrderStatus, OrderView } from "../types";
import { formatINR, formatRestaurantDisplayName } from "../utils/format";

const STEPS: OrderStatus[] = [
  "PLACED",
  "ACCEPTED",
  "PREPARING",
  "READY_FOR_PICKUP",
  "OUT_FOR_DELIVERY",
  "DELIVERED",
];

const LABELS: Record<OrderStatus, string> = {
  PLACED: "Placed",
  ACCEPTED: "Accepted",
  PREPARING: "Preparing",
  READY_FOR_PICKUP: "Ready for pickup",
  OUT_FOR_DELIVERY: "On the way",
  DELIVERED: "Delivered",
  REJECTED: "Rejected",
  CANCELLED: "Cancelled",
};

function getPaymentBadge(
  order: OrderView,
  uiState?: OrderPaymentUiState
): { label: string; tone: "success" | "warning" | "danger" | "neutral" } | null {
  if (order.refund_status === "COMPLETED" || order.payment_status === "REFUNDED") {
    return { label: "Refunded", tone: "neutral" };
  }
  if (order.refund_status === "PROCESSING") {
    return { label: "Refund processing", tone: "warning" };
  }
  if (order.refund_status === "PENDING") {
    return { label: "Refund pending", tone: "warning" };
  }
  if (order.refund_status === "FAILED") {
    return { label: "Refund failed", tone: "danger" };
  }
  if (order.is_paid || order.payment_status === "CAPTURED" || uiState?.phase === "succeeded") {
    return { label: "Paid", tone: "success" };
  }
  if (uiState?.phase === "initializing") {
    return { label: "Initialising", tone: "neutral" };
  }
  if (uiState?.phase === "verifying") {
    return { label: "Verifying", tone: "warning" };
  }
  if (uiState?.phase === "verification_failed") {
    return { label: "Verification failed", tone: "danger" };
  }
  if (uiState?.phase === "failed" || order.payment_status === "FAILED") {
    return { label: "Payment failed", tone: "danger" };
  }
  if (
    uiState?.phase === "pending" ||
    order.payment_status === "PENDING" ||
    order.payment_status === "AUTHORIZED" ||
    order.payment_status === "CREATED"
  ) {
    return { label: "Payment pending", tone: "warning" };
  }
  if (order.status === "PLACED") {
    return { label: "Awaiting payment", tone: "warning" };
  }
  return null;
}

export function OrderTracker({
  orders,
  busyOrderId,
  paymentStates,
  onPayOrder,
  onTrackOrder,
  onReorder,
  onCancel,
  onAdvance,
}: {
  orders: OrderView[];
  busyOrderId: string | null;
  paymentStates: Record<string, OrderPaymentUiState>;
  onPayOrder: (order: OrderView) => void;
  onTrackOrder: (orderId: string) => void;
  onReorder: (orderId: string) => void;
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
          Confirmed orders appear here with payment and delivery progress
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-3" aria-label="Order tracking list">
      {orders.map((order) => {
        const isCancelled = order.status === "CANCELLED";
        const isRejected = order.status === "REJECTED";
        const isTerminalNeg = isCancelled || isRejected;
        const isDelivered = order.status === "DELIVERED";
        const isPaid = Boolean(order.is_paid || order.payment_status === "CAPTURED");
        const activeIdx = STEPS.indexOf(order.status);
        const busy = busyOrderId === order.order_id;
        const uiState = paymentStates[order.order_id];
        const paymentInFlight =
          uiState?.phase === "initializing" || uiState?.phase === "verifying";
        const canPay = !isTerminalNeg && order.status === "PLACED" && !isPaid;
        const canAdvance = !isTerminalNeg && !isDelivered && (order.status !== "PLACED" || isPaid);
        const isRetry =
          uiState?.phase === "failed" ||
          uiState?.phase === "verification_failed" ||
          uiState?.phase === "dismissed" ||
          order.payment_status === "FAILED";
        const badge = getPaymentBadge(order, uiState);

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
                  #{order.order_id.slice(0, 8)} · {new Date(order.created_at).toLocaleDateString()}
                </code>
              </div>
              <span
                className="inline-flex shrink-0 items-center gap-1 rounded-[4px] border px-2 py-0.5 text-xs font-medium"
                style={{
                  backgroundColor: isTerminalNeg
                    ? "var(--danger-soft)"
                    : isDelivered
                      ? "var(--success-soft)"
                      : "var(--accent-soft)",
                  borderColor: "var(--border)",
                  color: isTerminalNeg
                    ? "var(--danger)"
                    : isDelivered
                      ? "var(--success)"
                      : "var(--accent)",
                }}
              >
                {isTerminalNeg ? (
                  <XCircle className="h-3.5 w-3.5" strokeWidth={1.5} aria-hidden="true" />
                ) : isDelivered ? (
                  <CheckCircle2 className="h-3.5 w-3.5" strokeWidth={1.5} aria-hidden="true" />
                ) : (
                  <Clock className="h-3.5 w-3.5" strokeWidth={1.5} aria-hidden="true" />
                )}
                {LABELS[order.status]}
              </span>
            </div>

            {!isTerminalNeg && (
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

            {/* Actual backend bill breakdown (no invented charges) */}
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
              className="mt-3 space-y-1 border-t pt-2 text-xs"
              style={{ borderColor: "var(--border)", color: "var(--ink-secondary)" }}
            >
              <div className="flex justify-between">
                <span>Item total</span>
                <span className="tabular-nums font-mono">{formatINR(order.subtotal)}</span>
              </div>
              <div className="flex justify-between">
                <span>Delivery fee</span>
                <span className="tabular-nums font-mono">{formatINR(order.delivery_fee)}</span>
              </div>
              <div
                className="flex items-center justify-between pt-1 font-medium"
                style={{ color: "var(--ink)" }}
              >
                <span>Final payable</span>
                <span className="tabular-nums font-mono">{formatINR(order.total)}</span>
              </div>
            </div>

            {/* Payment status & method */}
            {badge && (
              <div
                className="mt-3 flex items-center justify-between rounded-lg border px-2.5 py-2 text-xs"
                style={{
                  backgroundColor:
                    badge.tone === "success"
                      ? "var(--success-soft)"
                      : badge.tone === "danger"
                        ? "var(--danger-soft)"
                        : badge.tone === "warning"
                          ? "var(--warning-soft)"
                          : "var(--bg)",
                  borderColor: "var(--border)",
                }}
              >
                <span
                  className="inline-flex items-center gap-1.5 font-medium"
                  style={{
                    color:
                      badge.tone === "success"
                        ? "var(--success)"
                        : badge.tone === "danger"
                          ? "var(--danger)"
                          : badge.tone === "warning"
                            ? "var(--warning)"
                            : "var(--ink-secondary)",
                  }}
                >
                  {badge.tone === "success" ? (
                    <ShieldCheck className="h-3.5 w-3.5 shrink-0" strokeWidth={1.5} />
                  ) : paymentInFlight ? (
                    <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" strokeWidth={1.5} />
                  ) : badge.tone === "danger" ? (
                    <AlertTriangle className="h-3.5 w-3.5 shrink-0" strokeWidth={1.5} />
                  ) : (
                    <CreditCard className="h-3.5 w-3.5 shrink-0" strokeWidth={1.5} />
                  )}
                  {badge.label}
                </span>
                <span style={{ color: "var(--ink-muted)" }}>Razorpay · Test</span>
              </div>
            )}

            {uiState?.message && !isPaid && (
              <p
                role={
                  uiState.phase === "failed" || uiState.phase === "verification_failed"
                    ? "alert"
                    : "status"
                }
                className="mt-2 rounded-[6px] px-2.5 py-1.5 text-xs"
                style={{
                  backgroundColor:
                    uiState.phase === "failed" || uiState.phase === "verification_failed"
                      ? "var(--danger-soft)"
                      : "var(--bg)",
                  color:
                    uiState.phase === "failed" || uiState.phase === "verification_failed"
                      ? "var(--danger)"
                      : "var(--ink-secondary)",
                }}
              >
                {uiState.message}
              </p>
            )}

            {(isCancelled && order.cancel_reason) && (
              <div
                className="mt-3 flex items-center gap-2 rounded-[6px] px-2 py-1 text-xs"
                style={{ backgroundColor: "var(--danger-soft)", color: "var(--danger)" }}
              >
                <AlertTriangle className="h-3.5 w-3.5 shrink-0" strokeWidth={1.5} aria-hidden="true" />
                <span>{order.cancel_reason}</span>
              </div>
            )}

            {(isRejected && order.rejection_reason) && (
              <div
                className="mt-3 flex items-center gap-2 rounded-[6px] px-2 py-1 text-xs"
                style={{ backgroundColor: "var(--danger-soft)", color: "var(--danger)" }}
              >
                <AlertTriangle className="h-3.5 w-3.5 shrink-0" strokeWidth={1.5} aria-hidden="true" />
                <span>Rejected: {order.rejection_reason}</span>
              </div>
            )}

            {!isTerminalNeg && order.delivery_status && (
              <div
                className="mt-2 flex items-center justify-between rounded-lg border px-2.5 py-1.5 text-xs"
                style={{ backgroundColor: "var(--bg)", borderColor: "var(--border)", color: "var(--ink-secondary)" }}
              >
                <span>
                  {order.delivery_partner_name
                    ? `${order.delivery_partner_name} · ${order.delivery_partner_vehicle?.replace("_", " ") ?? ""}`
                    : "Pending partner assignment"}
                </span>
                <span className="tabular-nums font-mono text-[11px]" style={{ color: "var(--ink-muted)" }}>
                  Demo
                </span>
              </div>
            )}

            {canPay && (
              <button
                type="button"
                disabled={busy || paymentInFlight}
                onClick={() => onPayOrder(order)}
                className="btn-press mt-3 inline-flex h-9 w-full items-center justify-center gap-1.5 rounded-lg px-3 text-xs font-medium disabled:opacity-50"
                style={{ backgroundColor: "var(--accent-btn-bg)", color: "var(--accent-ink)" }}
              >
                {paymentInFlight ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" strokeWidth={1.5} />
                ) : (
                  <CreditCard className="h-3.5 w-3.5" strokeWidth={1.5} />
                )}
                {uiState?.phase === "initializing"
                  ? "Initialising payment"
                  : uiState?.phase === "verifying"
                    ? "Verifying payment"
                    : isRetry
                      ? `Retry payment · ${formatINR(order.total)}`
                      : `Pay now · ${formatINR(order.total)}`}
              </button>
            )}

            <div className="mt-2 flex gap-2">
              <button
                type="button"
                onClick={() => onTrackOrder(order.order_id)}
                className="btn-press inline-flex h-8 flex-1 items-center justify-center rounded-lg border text-xs font-medium hover:bg-[var(--surface-hover)]"
                style={{
                  borderColor: "var(--border-strong)",
                  color: "var(--ink)",
                  backgroundColor: "var(--bg)",
                }}
              >
                Track order
              </button>
              {isDelivered && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => onReorder(order.order_id)}
                  className="btn-press inline-flex h-8 flex-1 items-center justify-center rounded-lg text-xs font-medium disabled:opacity-40"
                  style={{
                    backgroundColor: "var(--accent-btn-bg)",
                    color: "var(--accent-ink)",
                  }}
                >
                  Reorder
                </button>
              )}
            </div>

            <div className="mt-2 flex gap-2">
              {order.can_cancel && (
                <button
                  type="button"
                  disabled={busy || paymentInFlight}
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
              {!isTerminalNeg && !isDelivered && (
                <button
                  type="button"
                  disabled={busy || paymentInFlight || !canAdvance}
                  onClick={() => onAdvance(order.order_id)}
                  className="btn-press inline-flex h-8 flex-1 items-center justify-center gap-1 rounded-lg border text-xs font-medium hover:bg-[var(--surface-hover)] disabled:opacity-40"
                  style={{
                    borderColor: "var(--border-strong)",
                    color: "var(--ink-secondary)",
                    backgroundColor: "var(--bg)",
                  }}
                  title={
                    canAdvance
                      ? "Advance order lifecycle simulator one step"
                      : "Verify payment before starting restaurant processing"
                  }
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
