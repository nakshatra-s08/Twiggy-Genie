import { AlertTriangle, Minus, Plus, Receipt, ShoppingBag, Trash2, X } from "lucide-react";
import type {
  CartView,
  ConfirmHighValueResponse,
  OrderPaymentUiState,
  OrderPreviewView,
  OrderView,
} from "../types";
import { formatINR, formatRestaurantDisplayName } from "../utils/format";
import { DietaryBadge } from "./DietaryBadge";
import { OrderPreviewCard } from "./OrderPreviewCard";
import { OrderTracker } from "./OrderTracker";

export function CartPanel({
  activeTab,
  onTabChange,
  cart,
  preview,
  highValueApproval,
  orders,
  busy,
  busyOrderId,
  paymentStates,
  cartError,
  onUpdateQty,
  onRemoveItem,
  onRequestPreview,
  onApproveHighValue,
  onConfirmPlaceOrder,
  onCancelPreview,
  onPayOrder,
  onTrackOrder,
  onReorder,
  onCancelOrder,
  onAdvanceOrder,
  onCloseMobile,
}: {
  activeTab: "cart" | "orders";
  onTabChange: (tab: "cart" | "orders") => void;
  cart: CartView | null;
  preview: OrderPreviewView | null;
  highValueApproval: ConfirmHighValueResponse | null;
  orders: OrderView[];
  busy: boolean;
  busyOrderId: string | null;
  paymentStates: Record<string, OrderPaymentUiState>;
  cartError: string | null;
  onUpdateQty: (itemId: string, qty: number) => void;
  onRemoveItem: (itemId: string) => void;
  onRequestPreview: () => void;
  onApproveHighValue: () => void;
  onConfirmPlaceOrder: () => void;
  onCancelPreview: () => void;
  onPayOrder: (order: OrderView) => void;
  onTrackOrder: (orderId: string) => void;
  onReorder: (orderId: string) => void;
  onCancelOrder: (orderId: string) => void;
  onAdvanceOrder: (orderId: string) => void;
  onCloseMobile?: () => void;
}) {
  const itemCount = cart?.items.reduce((sum, i) => sum + i.quantity, 0) ?? 0;

  return (
    <aside
      aria-label="Live cart and orders"
      className="flex h-full flex-col border-l"
      style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)" }}
    >
      <div
        className="flex h-14 shrink-0 items-center justify-between border-b px-4"
        style={{ borderColor: "var(--border)" }}
      >
        <div
          className="grid flex-1 grid-cols-2 rounded-lg border p-1"
          style={{ backgroundColor: "var(--bg)", borderColor: "var(--border)" }}
          role="tablist"
        >
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "cart"}
            onClick={() => onTabChange("cart")}
            className="inline-flex h-7 items-center justify-center gap-2 rounded-[4px] text-xs font-medium"
            style={{
              backgroundColor: activeTab === "cart" ? "var(--surface)" : "transparent",
              color: activeTab === "cart" ? "var(--ink)" : "var(--ink-muted)",
              boxShadow: activeTab === "cart" ? "var(--shadow-sm)" : "none",
            }}
          >
            <ShoppingBag className="h-3.5 w-3.5" strokeWidth={1.5} aria-hidden="true" />
            <span>Cart</span>
            <span
              className="tabular-nums font-mono text-xs"
              style={{ color: activeTab === "cart" ? "var(--ink-secondary)" : "var(--ink-muted)" }}
            >
              ({itemCount})
            </span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "orders"}
            onClick={() => onTabChange("orders")}
            className="inline-flex h-7 items-center justify-center gap-2 rounded-[4px] text-xs font-medium"
            style={{
              backgroundColor: activeTab === "orders" ? "var(--surface)" : "transparent",
              color: activeTab === "orders" ? "var(--ink)" : "var(--ink-muted)",
              boxShadow: activeTab === "orders" ? "var(--shadow-sm)" : "none",
            }}
          >
            <Receipt className="h-3.5 w-3.5" strokeWidth={1.5} aria-hidden="true" />
            <span>Orders</span>
            <span
              className="tabular-nums font-mono text-xs"
              style={{ color: activeTab === "orders" ? "var(--ink-secondary)" : "var(--ink-muted)" }}
            >
              ({orders.length})
            </span>
          </button>
        </div>
        {onCloseMobile && (
          <button
            type="button"
            onClick={onCloseMobile}
            aria-label="Close cart drawer"
            className="ml-2 rounded-lg p-2 lg:hidden"
            style={{ color: "var(--ink-secondary)" }}
          >
            <X className="h-4 w-4" strokeWidth={1.5} />
          </button>
        )}
      </div>

      <div className="flex-1 space-y-4 overflow-y-auto p-4" aria-live="polite">
        {cartError && (
          <div
            role="alert"
            className="flex items-start gap-2 rounded-lg border px-3 py-2 text-xs"
            style={{
              backgroundColor: "var(--danger-soft)",
              borderColor: "var(--border)",
              color: "var(--danger)",
            }}
          >
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" strokeWidth={1.5} aria-hidden="true" />
            <span>{cartError}</span>
          </div>
        )}

        {activeTab === "orders" ? (
          <OrderTracker
            orders={orders}
            busyOrderId={busyOrderId}
            paymentStates={paymentStates}
            onPayOrder={onPayOrder}
            onTrackOrder={onTrackOrder}
            onReorder={onReorder}
            onCancel={onCancelOrder}
            onAdvance={onAdvanceOrder}
          />
        ) : (
          <>
            {!cart || cart.items.length === 0 ? (
              <div className="flex flex-col items-center justify-center py-12 text-center">
                <div
                  className="mb-3 flex h-10 w-10 items-center justify-center rounded-lg border"
                  style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
                >
                  <ShoppingBag
                    className="h-4 w-4"
                    strokeWidth={1.5}
                    style={{ color: "var(--ink-muted)" }}
                    aria-hidden="true"
                  />
                </div>
                <p className="text-sm font-medium" style={{ color: "var(--ink)" }}>
                  Your cart is empty
                </p>
                <p className="mt-1 max-w-[224px] text-xs" style={{ color: "var(--ink-muted)" }}>
                  Ask for dishes matching your diet, spice level, and budget
                </p>
              </div>
            ) : (
              <div
                className="rounded-xl border p-4"
                style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
              >
                {cart.restaurant && (
                  <div
                    className="mb-3 border-b pb-3"
                    style={{ borderColor: "var(--border)" }}
                  >
                    <div className="flex items-center gap-2">
                      <h3 className="text-sm font-medium" style={{ color: "var(--ink)" }}>
                        {formatRestaurantDisplayName(
                          cart.restaurant.name,
                          cart.restaurant.id,
                          cart.restaurant.display_name
                        )}
                      </h3>
                      <span
                        className="text-xs"
                        style={{ color: "var(--border-strong)" }}
                        aria-hidden="true"
                      >
                        |
                      </span>
                      <code
                        className="text-xs tabular-nums"
                        style={{ fontFamily: "var(--font-mono)", color: "var(--ink-muted)" }}
                      >
                        {cart.restaurant.id}
                      </code>
                    </div>
                    <p className="mt-1 text-xs tabular-nums" style={{ color: "var(--ink-muted)" }}>
                      {cart.restaurant.cuisine} · {cart.restaurant.city}
                      {cart.eta_minutes ? ` · ETA ~${cart.eta_minutes}m` : ""}
                    </p>
                  </div>
                )}

                <ul className="space-y-4">
                  {cart.items.map((item) => (
                    <li key={item.item_id} className="space-y-2">
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="flex items-center gap-2">
                            <DietaryBadge
                              vegType={item.veg_type}
                              jainFriendly={item.jain_friendly}
                            />
                            <span className="truncate text-xs font-medium" style={{ color: "var(--ink)" }}>
                              {item.dish_name}
                            </span>
                          </div>
                          <span
                            className="tabular-nums mt-1 block text-xs"
                            style={{ fontFamily: "var(--font-mono)", color: "var(--ink-muted)" }}
                          >
                            {formatINR(item.unit_price)} each
                          </span>
                        </div>
                        <span
                          className="tabular-nums shrink-0 text-xs font-medium"
                          style={{ fontFamily: "var(--font-mono)", color: "var(--ink)" }}
                        >
                          {formatINR(item.line_total)}
                        </span>
                      </div>

                      {!item.eligible && (
                        <p
                          className="rounded-[6px] px-2 py-1 text-xs"
                          style={{ backgroundColor: "var(--danger-soft)", color: "var(--danger)" }}
                        >
                          {item.ineligibility_reasons.join("; ")}
                        </p>
                      )}

                      <div className="flex items-center justify-between">
                        <div
                          className="inline-flex h-8 items-center rounded-[6px] border"
                          style={{ borderColor: "var(--border-strong)", backgroundColor: "var(--bg)" }}
                        >
                          <button
                            type="button"
                            disabled={busy}
                            aria-label={`Decrease quantity of ${item.dish_name}`}
                            onClick={() =>
                              item.quantity <= 1
                                ? onRemoveItem(item.item_id)
                                : onUpdateQty(item.item_id, item.quantity - 1)
                            }
                            className="flex h-full w-8 items-center justify-center disabled:opacity-40"
                            style={{ color: "var(--ink-secondary)" }}
                          >
                            <Minus className="h-3.5 w-3.5" strokeWidth={1.5} />
                          </button>
                          <span
                            className="tabular-nums w-7 text-center font-mono text-xs font-medium"
                            style={{ color: "var(--ink)" }}
                          >
                            {item.quantity}
                          </span>
                          <button
                            type="button"
                            disabled={busy || item.quantity >= 50}
                            aria-label={`Increase quantity of ${item.dish_name}`}
                            onClick={() => onUpdateQty(item.item_id, item.quantity + 1)}
                            className="flex h-full w-8 items-center justify-center disabled:opacity-40"
                            style={{ color: "var(--ink-secondary)" }}
                          >
                            <Plus className="h-3.5 w-3.5" strokeWidth={1.5} />
                          </button>
                        </div>

                        <button
                          type="button"
                          disabled={busy}
                          aria-label={`Remove ${item.dish_name}`}
                          onClick={() => onRemoveItem(item.item_id)}
                          className="flex h-8 w-8 items-center justify-center rounded-[6px] hover:bg-[var(--surface-hover)] disabled:opacity-40"
                          style={{ color: "var(--ink-muted)" }}
                        >
                          <Trash2 className="h-4 w-4" strokeWidth={1.5} />
                        </button>
                      </div>
                    </li>
                  ))}
                </ul>

                {cart.warnings.length > 0 && (
                  <div className="mt-4 space-y-2">
                    {cart.warnings.map((w, idx) => (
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

                <div
                  className="mt-4 space-y-2 border-t pt-3 text-xs"
                  style={{ borderColor: "var(--border)" }}
                >
                  <div className="flex justify-between" style={{ color: "var(--ink-secondary)" }}>
                    <span>Subtotal</span>
                    <span className="tabular-nums font-mono">{formatINR(cart.subtotal)}</span>
                  </div>
                  <div className="flex justify-between" style={{ color: "var(--ink-secondary)" }}>
                    <span>Delivery fee</span>
                    <span className="tabular-nums font-mono">{formatINR(cart.delivery_fee)}</span>
                  </div>
                  <div
                    className="flex justify-between pt-1 text-sm font-medium"
                    style={{ color: "var(--ink)" }}
                  >
                    <span>Estimated total</span>
                    <span className="tabular-nums font-mono">{formatINR(cart.total)}</span>
                  </div>
                </div>

                {!preview && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={onRequestPreview}
                    className="btn-press mt-4 h-10 w-full rounded-lg px-4 text-xs font-medium disabled:opacity-50"
                    style={{ backgroundColor: "var(--accent-btn-bg)", color: "var(--accent-ink)" }}
                  >
                    {busy ? "Validating cart" : "Preview order & checkout"}
                  </button>
                )}
              </div>
            )}

            {preview && (
              <OrderPreviewCard
                preview={preview}
                highValueApproval={highValueApproval}
                submitting={busy}
                onApproveHighValue={onApproveHighValue}
                onConfirmPlaceOrder={onConfirmPlaceOrder}
                onCancelPreview={onCancelPreview}
              />
            )}
          </>
        )}
      </div>
    </aside>
  );
}
