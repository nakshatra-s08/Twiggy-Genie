import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  ChefHat,
  Clock,
  LogOut,
  MapPin,
  PackageCheck,
  RefreshCw,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import { api, ApiError } from "../services/api";
import type { OrderView, RestaurantOrderCategory, User } from "../types";
import { getCustomerErrorMessage } from "../utils/customerCopy";
import { formatINR } from "../utils/format";
import { BrandMark } from "./BrandMark";

const CATEGORIES: { id: RestaurantOrderCategory; label: string }[] = [
  { id: "new", label: "New orders" },
  { id: "preparing", label: "Preparing" },
  { id: "ready", label: "Ready for pickup" },
  { id: "completed", label: "Completed" },
  { id: "rejected", label: "Rejected" },
];

export function RestaurantDashboard({
  token,
  user,
  onNavigate,
  onLogout,
}: {
  token: string;
  user: User;
  onNavigate: (path: string) => void;
  onLogout: () => void;
}) {
  const [category, setCategory] = useState<RestaurantOrderCategory>("new");
  const [orders, setOrders] = useState<OrderView[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [rejectingId, setRejectingId] = useState<string | null>(null);
  const [rejectReason, setRejectReason] = useState("");

  const loadOrders = useCallback(
    async (cat: RestaurantOrderCategory) => {
      setLoading(true);
      setError(null);
      try {
        const res = await api.listRestaurantOrders(token, cat);
        setOrders(res.orders);
      } catch (err) {
        setError(
          err instanceof ApiError
            ? getCustomerErrorMessage(err.code, err.message)
            : "Could not load restaurant orders."
        );
      } finally {
        setLoading(false);
      }
    },
    [token]
  );

  useEffect(() => {
    if (user.role === "restaurant_operator") {
      void loadOrders(category);
    } else {
      setLoading(false);
    }
  }, [category, loadOrders, user.role]);

  if (user.role !== "restaurant_operator" || !user.restaurant_id) {
    return (
      <div
        className="flex min-h-screen items-center justify-center p-6"
        style={{ backgroundColor: "var(--bg)" }}
      >
        <div
          className="w-full max-w-md rounded-2xl border p-6 text-center"
          style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
        >
          <ChefHat className="mx-auto mb-3 h-7 w-7" style={{ color: "var(--accent)" }} />
          <h1 className="text-lg font-medium" style={{ color: "var(--ink)" }}>
            Restaurant operator access required
          </h1>
          <p className="mt-2 text-sm" style={{ color: "var(--ink-secondary)" }}>
            Sign in with a seeded demo restaurant operator account to manage incoming orders.
          </p>
          <div className="mt-5 flex gap-2">
            <button
              type="button"
              onClick={() => onNavigate("/")}
              className="btn-press h-9 flex-1 rounded-lg border text-xs font-medium"
              style={{ borderColor: "var(--border-strong)", color: "var(--ink)" }}
            >
              Back to ordering
            </button>
            <button
              type="button"
              onClick={onLogout}
              className="btn-press h-9 flex-1 rounded-lg text-xs font-medium"
              style={{ backgroundColor: "var(--btn-primary-bg)", color: "var(--btn-primary-ink)" }}
            >
              Switch account
            </button>
          </div>
        </div>
      </div>
    );
  }

  const runAction = async (
    orderId: string,
    fn: () => Promise<string | void>
  ) => {
    setBusyId(orderId);
    setError(null);
    setNotice(null);
    try {
      const msg = await fn();
      if (msg) setNotice(msg);
      await loadOrders(category);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? getCustomerErrorMessage(err.code, err.message)
          : "Action could not be completed."
      );
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="min-h-screen" style={{ backgroundColor: "var(--bg)" }}>
      <header
        className="sticky top-0 z-10 border-b"
        style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
      >
        <div className="mx-auto flex h-14 max-w-5xl items-center justify-between gap-3 px-4 sm:px-6">
          <div className="flex items-center gap-3 min-w-0">
            <BrandMark className="h-5 w-5 shrink-0" color="var(--accent)" />
            <div className="min-w-0">
              <h1
                className="truncate text-base font-medium leading-tight"
                style={{ fontFamily: "var(--font-display)", color: "var(--ink)" }}
              >
                Kitchen Desk · {user.restaurant_id}
              </h1>
              <p className="truncate text-xs" style={{ color: "var(--ink-muted)" }}>
                {user.full_name}
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => void loadOrders(category)}
              className="btn-press inline-flex h-8 items-center gap-1.5 rounded-lg border px-3 text-xs font-medium hover:bg-[var(--surface-hover)]"
              style={{ borderColor: "var(--border-strong)", color: "var(--ink-secondary)" }}
            >
              <RefreshCw className="h-3.5 w-3.5" strokeWidth={1.5} />
              Refresh
            </button>
            <button
              type="button"
              onClick={() => onNavigate("/")}
              className="btn-press hidden h-8 items-center gap-1.5 rounded-lg border px-3 text-xs font-medium hover:bg-[var(--surface-hover)] sm:inline-flex"
              style={{ borderColor: "var(--border-strong)", color: "var(--ink-secondary)" }}
            >
              <ArrowLeft className="h-3.5 w-3.5" strokeWidth={1.5} />
              App
            </button>
            <button
              type="button"
              onClick={onLogout}
              className="btn-press inline-flex h-8 items-center gap-1.5 rounded-lg border px-3 text-xs font-medium hover:bg-[var(--surface-hover)]"
              style={{ borderColor: "var(--border-strong)", color: "var(--ink-secondary)" }}
            >
              <LogOut className="h-3.5 w-3.5" strokeWidth={1.5} />
              Sign out
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-5xl px-4 py-6 sm:px-6">
        <div
          className="mb-5 flex flex-wrap gap-1.5 rounded-xl border p-1"
          style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
          role="tablist"
          aria-label="Order categories"
        >
          {CATEGORIES.map((tab) => {
            const active = category === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => {
                  setCategory(tab.id);
                  setRejectingId(null);
                  setRejectReason("");
                }}
                className="btn-press rounded-lg px-3 py-1.5 text-xs font-medium"
                style={{
                  backgroundColor: active ? "var(--accent-soft)" : "transparent",
                  color: active ? "var(--accent)" : "var(--ink-secondary)",
                }}
              >
                {tab.label}
              </button>
            );
          })}
        </div>

        {error && (
          <div
            role="alert"
            className="mb-4 flex items-center gap-2 rounded-xl border px-4 py-3 text-xs"
            style={{
              backgroundColor: "var(--danger-soft)",
              borderColor: "var(--border)",
              color: "var(--danger)",
            }}
          >
            <AlertTriangle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {notice && (
          <div
            role="status"
            className="mb-4 flex items-center gap-2 rounded-xl border px-4 py-3 text-xs"
            style={{
              backgroundColor: "var(--success-soft)",
              borderColor: "var(--border)",
              color: "var(--success)",
            }}
          >
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            <span>{notice}</span>
          </div>
        )}

        {loading ? (
          <p className="py-12 text-center text-sm" style={{ color: "var(--ink-muted)" }}>
            Loading orders...
          </p>
        ) : orders.length === 0 ? (
          <div
            className="rounded-2xl border py-14 text-center"
            style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
          >
            <Clock className="mx-auto mb-2 h-5 w-5" style={{ color: "var(--ink-muted)" }} />
            <p className="text-sm font-medium" style={{ color: "var(--ink)" }}>
              No orders in this category
            </p>
          </div>
        ) : (
          <div className="grid gap-4 md:grid-cols-2">
            {orders.map((order) => {
              const isPaid = Boolean(order.is_paid || order.payment_status === "CAPTURED");
              const busy = busyId === order.order_id;
              const isRejectOpen = rejectingId === order.order_id;

              return (
                <article
                  key={order.order_id}
                  className="flex flex-col rounded-xl border p-4"
                  style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
                >
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <code
                        className="tabular-nums text-xs font-medium"
                        style={{ fontFamily: "var(--font-mono)", color: "var(--ink)" }}
                      >
                        Order #{order.order_id.slice(0, 8)}
                      </code>
                      <p className="mt-0.5 text-xs" style={{ color: "var(--ink-muted)" }}>
                        {new Date(order.created_at).toLocaleString()}
                      </p>
                    </div>
                    <span
                      className="rounded-[4px] border px-2 py-0.5 text-xs font-medium"
                      style={{
                        backgroundColor:
                          order.status === "REJECTED" || order.status === "CANCELLED"
                            ? "var(--danger-soft)"
                            : order.status === "DELIVERED"
                              ? "var(--success-soft)"
                              : "var(--accent-soft)",
                        borderColor: "var(--border)",
                        color:
                          order.status === "REJECTED" || order.status === "CANCELLED"
                            ? "var(--danger)"
                            : order.status === "DELIVERED"
                              ? "var(--success)"
                              : "var(--accent)",
                      }}
                    >
                      {order.status.replaceAll("_", " ")}
                    </span>
                  </div>

                  <ul className="mt-3 space-y-1 text-xs" style={{ color: "var(--ink-secondary)" }}>
                    {order.items.map((item) => (
                      <li key={item.id} className="flex justify-between gap-2">
                        <span>
                          <span className="tabular-nums font-mono font-medium">
                            {item.quantity}×
                          </span>{" "}
                          {item.dish_name_snapshot}
                        </span>
                        <span className="tabular-nums font-mono">
                          {formatINR(item.line_total)}
                        </span>
                      </li>
                    ))}
                  </ul>

                  <div
                    className="mt-3 flex items-center justify-between border-t pt-2 text-xs"
                    style={{ borderColor: "var(--border)" }}
                  >
                    <span
                      className="inline-flex items-center gap-1.5 font-medium"
                      style={{
                        color:
                          order.refund_status === "COMPLETED" || order.payment_status === "REFUNDED"
                            ? "var(--ink-secondary)"
                            : order.refund_status === "FAILED"
                              ? "var(--danger)"
                              : order.refund_status === "PENDING" || order.refund_status === "PROCESSING"
                                ? "var(--warning)"
                                : isPaid
                                  ? "var(--success)"
                                  : "var(--warning)",
                      }}
                    >
                      <ShieldCheck className="h-3.5 w-3.5" strokeWidth={1.5} />
                      {order.refund_status === "COMPLETED" || order.payment_status === "REFUNDED"
                        ? "Refunded"
                        : order.refund_status === "PROCESSING"
                          ? "Refund processing"
                          : order.refund_status === "PENDING"
                            ? "Refund pending"
                            : order.refund_status === "FAILED"
                              ? "Refund failed"
                              : isPaid
                                ? "Payment verified"
                                : "Awaiting payment"}
                    </span>
                    <span className="tabular-nums font-mono font-medium" style={{ color: "var(--ink)" }}>
                      {formatINR(order.total)}
                    </span>
                  </div>

                  <div
                    className="mt-2 flex items-start gap-1.5 text-xs"
                    style={{ color: "var(--ink-muted)" }}
                  >
                    <MapPin className="mt-0.5 h-3.5 w-3.5 shrink-0" strokeWidth={1.5} />
                    <span>
                      {order.delivery_city} · {order.delivery_address}
                    </span>
                  </div>

                  {order.rejection_reason && (
                    <p
                      className="mt-2 rounded-lg px-2.5 py-1.5 text-xs"
                      style={{ backgroundColor: "var(--danger-soft)", color: "var(--danger)" }}
                    >
                      Reason: {order.rejection_reason}
                    </p>
                  )}

                  {order.delivery_status && (
                    <div
                      className="mt-2 flex items-center justify-between rounded-lg border px-2.5 py-1.5 text-xs"
                      style={{ backgroundColor: "var(--bg)", borderColor: "var(--border)", color: "var(--ink-secondary)" }}
                    >
                      <span>
                        {order.delivery_partner_name
                          ? `Partner: ${order.delivery_partner_name}`
                          : "Pending partner assignment"}
                      </span>
                      <span className="text-[11px]" style={{ color: "var(--ink-muted)" }}>
                        {order.delivery_status.replaceAll("_", " ")}
                      </span>
                    </div>
                  )}

                  {/* Actions */}
                  {order.status === "PLACED" && !isRejectOpen && (
                    <div className="mt-4 flex gap-2">
                      <button
                        type="button"
                        disabled={busy || !isPaid}
                        onClick={() =>
                          void runAction(order.order_id, async () => {
                            await api.acceptRestaurantOrder(token, order.order_id);
                            return "Order accepted.";
                          })
                        }
                        className="btn-press h-9 flex-1 rounded-lg text-xs font-medium disabled:opacity-40"
                        style={{
                          backgroundColor: "var(--accent-btn-bg)",
                          color: "var(--accent-ink)",
                        }}
                        title={
                          isPaid
                            ? "Accept order"
                            : "Cannot accept until verified payment is captured"
                        }
                      >
                        Accept
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => {
                          setRejectingId(order.order_id);
                          setRejectReason("");
                        }}
                        className="btn-press inline-flex h-9 flex-1 items-center justify-center gap-1 rounded-lg border text-xs font-medium disabled:opacity-40"
                        style={{
                          borderColor: "var(--border-strong)",
                          backgroundColor: "var(--danger-soft)",
                          color: "var(--danger)",
                        }}
                      >
                        <XCircle className="h-3.5 w-3.5" strokeWidth={1.5} />
                        Reject
                      </button>
                    </div>
                  )}

                  {isRejectOpen && (
                    <div
                      className="mt-4 space-y-2 rounded-lg border p-3"
                      style={{ backgroundColor: "var(--bg)", borderColor: "var(--border-strong)" }}
                    >
                      <label
                        htmlFor={`reject-${order.order_id}`}
                        className="block text-xs font-medium"
                        style={{ color: "var(--ink)" }}
                      >
                        Confirm rejection reason
                      </label>
                      <input
                        id={`reject-${order.order_id}`}
                        type="text"
                        value={rejectReason}
                        onChange={(e) => setRejectReason(e.target.value)}
                        placeholder="e.g., Item temporarily out of stock"
                        className="h-8 w-full rounded-md border px-2.5 text-xs"
                        style={{
                          backgroundColor: "var(--surface)",
                          borderColor: "var(--border-strong)",
                          color: "var(--ink)",
                        }}
                      />
                      <div className="flex gap-2">
                        <button
                          type="button"
                          disabled={busy || rejectReason.trim().length < 2}
                          onClick={() =>
                            void runAction(order.order_id, async () => {
                              await api.rejectRestaurantOrder(
                                token,
                                order.order_id,
                                rejectReason.trim()
                              );
                              setRejectingId(null);
                              setRejectReason("");
                              return "Order rejected.";
                            })
                          }
                          className="btn-press h-8 flex-1 rounded-lg text-xs font-medium disabled:opacity-40"
                          style={{
                            backgroundColor: "var(--danger)",
                            color: "#fff",
                          }}
                        >
                          Confirm reject
                        </button>
                        <button
                          type="button"
                          onClick={() => setRejectingId(null)}
                          className="btn-press h-8 rounded-lg border px-3 text-xs"
                          style={{ borderColor: "var(--border-strong)", color: "var(--ink)" }}
                        >
                          Cancel
                        </button>
                      </div>
                    </div>
                  )}

                  {order.status === "ACCEPTED" && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() =>
                        void runAction(order.order_id, async () => {
                          await api.prepareRestaurantOrder(token, order.order_id);
                          return "Preparation started.";
                        })
                      }
                      className="btn-press mt-4 inline-flex h-9 w-full items-center justify-center gap-1.5 rounded-lg text-xs font-medium disabled:opacity-40"
                      style={{
                        backgroundColor: "var(--accent-btn-bg)",
                        color: "var(--accent-ink)",
                      }}
                    >
                      <ChefHat className="h-3.5 w-3.5" strokeWidth={1.5} />
                      Start preparation
                    </button>
                  )}

                  {order.status === "PREPARING" && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() =>
                        void runAction(order.order_id, async () => {
                          const res = await api.markRestaurantOrderReady(token, order.order_id);
                          return res.message;
                        })
                      }
                      className="btn-press mt-4 inline-flex h-9 w-full items-center justify-center gap-1.5 rounded-lg text-xs font-medium disabled:opacity-40"
                      style={{
                        backgroundColor: "var(--accent-btn-bg)",
                        color: "var(--accent-ink)",
                      }}
                    >
                      <PackageCheck className="h-3.5 w-3.5" strokeWidth={1.5} />
                      Mark ready for pickup
                    </button>
                  )}
                </article>
              );
            })}
          </div>
        )}
      </main>
    </div>
  );
}
