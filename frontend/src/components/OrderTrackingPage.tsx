import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  Bike,
  CheckCircle2,
  Clock,
  MapPin,
  RefreshCw,
  ShieldCheck,
  Wifi,
  WifiOff,
  XCircle,
} from "lucide-react";
import { api, ApiError, subscribeOrderTrackingStream } from "../services/api";
import type { OrderTrackingSnapshot, UserProfile } from "../types";
import { getCustomerErrorMessage } from "../utils/customerCopy";
import { formatINR, formatRestaurantDisplayName } from "../utils/format";
import { BrandMark } from "./BrandMark";
import { LiveTrackingMap } from "./LiveTrackingMap";
import { LocationPickerModal } from "./LocationPickerModal";

export function OrderTrackingPage({
  token,
  profile,
  orderId,
  onProfileUpdated,
  onBack,
  onReorder,
}: {
  token: string;
  profile: UserProfile;
  orderId: string;
  onProfileUpdated: (updated: UserProfile) => void;
  onBack: () => void;
  onReorder?: (orderId: string) => void;
}) {
  const [snapshot, setSnapshot] = useState<OrderTrackingSnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [showLocationPicker, setShowLocationPicker] = useState(false);
  const [animatedEta, setAnimatedEta] = useState<{
    progressPercent: number;
    remainingKm: number;
    etaMin: number;
    etaMax: number;
  } | null>(null);
  const [connState, setConnState] = useState<"connecting" | "live" | "reconnecting" | "closed">(
    "connecting"
  );

  const fetchSnapshot = useCallback(async () => {
    try {
      const data = await api.getOrderTracking(token, orderId);
      setSnapshot(data);
      setError(null);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? getCustomerErrorMessage(err.code, err.message)
          : "Could not load order tracking."
      );
    } finally {
      setLoading(false);
    }
  }, [orderId, token]);

  useEffect(() => {
    const controller = new AbortController();
    void fetchSnapshot();
    void subscribeOrderTrackingStream(
      token,
      orderId,
      {
        onSnapshot: (next) => {
          setSnapshot(next);
          setLoading(false);
          setError(null);
        },
        onConnectionChange: (nextState) => setConnState(nextState),
      },
      controller.signal
    );
    return () => controller.abort();
  }, [fetchSnapshot, orderId, token]);

  const handleVisualProgress = useCallback(
    (info: { progressPercent: number; remainingKm: number; etaMin: number; etaMax: number }) => {
      setAnimatedEta(info);
    },
    []
  );

  const isTerminal =
    snapshot?.order_status === "DELIVERED" ||
    snapshot?.order_status === "CANCELLED" ||
    snapshot?.order_status === "REJECTED";

  const isInTransit =
    !isTerminal &&
    (snapshot?.order_status === "OUT_FOR_DELIVERY" || snapshot?.delivery_status === "IN_TRANSIT");

  const displayEtaLabel =
    isInTransit && animatedEta
      ? `~${animatedEta.etaMin}–${animatedEta.etaMax} min (${snapshot?.is_live_gps ? "live GPS" : "simulated"})`
      : snapshot?.eta_label ?? "";

  const displayPct =
    isInTransit && animatedEta ? animatedEta.progressPercent : snapshot?.progress_percent ?? 0;

  const displayRemKm =
    isInTransit && animatedEta
      ? `${animatedEta.remainingKm.toFixed(2)}`
      : snapshot?.remaining_distance_km;

  return (
    <div className="min-h-screen" style={{ backgroundColor: "var(--bg)" }}>
      <header
        className="sticky top-0 z-10 border-b"
        style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
      >
        <div className="mx-auto flex h-14 max-w-5xl items-center justify-between gap-3 px-4 sm:px-6">
          <div className="flex items-center gap-3 min-w-0">
            <button
              type="button"
              onClick={onBack}
              className="btn-press inline-flex h-8 items-center gap-1.5 rounded-lg border px-2.5 text-xs font-medium hover:bg-[var(--surface-hover)]"
              style={{ borderColor: "var(--border-strong)", color: "var(--ink)" }}
            >
              <ArrowLeft className="h-3.5 w-3.5" strokeWidth={1.5} />
              Back
            </button>
            <div className="flex items-center gap-2 min-w-0">
              <BrandMark className="h-4 w-4 shrink-0" color="var(--accent)" />
              <h1 className="truncate text-sm font-medium" style={{ color: "var(--ink)" }}>
                Order #{orderId.slice(0, 8)}
              </h1>
            </div>
          </div>

          <div className="flex items-center gap-2">
            {snapshot && (
              <span
                className="hidden rounded-[4px] border px-2 py-0.5 text-[10px] font-semibold tracking-wide sm:inline-block"
                style={{
                  borderColor: "var(--border)",
                  backgroundColor: snapshot.is_live_gps
                    ? "var(--success-soft)"
                    : "var(--warning-soft)",
                  color: snapshot.is_live_gps ? "var(--success)" : "var(--warning)",
                }}
              >
                {snapshot.tracking_mode_label || "SIMULATED DEMO TRACKING"}
              </span>
            )}
            <span
              className="inline-flex items-center gap-1 rounded-[4px] border px-2 py-0.5 text-[11px] font-medium"
              style={{
                borderColor: "var(--border)",
                backgroundColor:
                  connState === "live"
                    ? "var(--success-soft)"
                    : connState === "reconnecting"
                      ? "var(--warning-soft)"
                      : "var(--bg)",
                color:
                  connState === "live"
                    ? "var(--success)"
                    : connState === "reconnecting"
                      ? "var(--warning)"
                      : "var(--ink-muted)",
              }}
            >
              {connState === "live" ? (
                <Wifi className="h-3 w-3" />
              ) : (
                <WifiOff className="h-3 w-3" />
              )}
              {isTerminal
                ? "Final"
                : connState === "live"
                  ? "Live"
                  : connState === "reconnecting"
                    ? "Reconnecting"
                    : "Connecting"}
            </span>
            <button
              type="button"
              onClick={() => void fetchSnapshot()}
              aria-label="Refresh tracking"
              className="btn-press inline-flex h-8 items-center justify-center rounded-lg border px-2.5 hover:bg-[var(--surface-hover)]"
              style={{ borderColor: "var(--border-strong)", color: "var(--ink-secondary)" }}
            >
              <RefreshCw className="h-3.5 w-3.5" strokeWidth={1.5} />
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-5xl space-y-5 px-4 py-6 sm:px-6">
        {loading && !snapshot ? (
          <p className="py-16 text-center text-sm" style={{ color: "var(--ink-muted)" }}>
            Loading tracking details...
          </p>
        ) : error && !snapshot ? (
          <div
            role="alert"
            className="flex items-center gap-2 rounded-xl border p-4 text-sm"
            style={{
              backgroundColor: "var(--danger-soft)",
              borderColor: "var(--border)",
              color: "var(--danger)",
            }}
          >
            <AlertTriangle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        ) : snapshot ? (
          <>
            {/* Status & ETA Hero */}
            <section
              className="flex flex-col justify-between gap-4 rounded-2xl border p-5 sm:flex-row sm:items-center"
              style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
            >
              <div>
                <p
                  className="text-xs font-medium uppercase tracking-wide"
                  style={{ color: "var(--ink-muted)" }}
                >
                  {formatRestaurantDisplayName(snapshot.restaurant_name, snapshot.restaurant_id)} ·{" "}
                  {snapshot.restaurant_id}
                </p>
                <h2
                  className="mt-1 text-2xl font-normal"
                  style={{ fontFamily: "var(--font-display)", color: "var(--ink)" }}
                >
                  {snapshot.order_status.replaceAll("_", " ")}
                </h2>
                <p className="mt-1 text-xs" style={{ color: "var(--ink-secondary)" }}>
                  Last updated {new Date(snapshot.updated_at).toLocaleTimeString()} ·{" "}
                  {snapshot.simulation_disclosure}
                  {snapshot.location_accuracy_meters !== null &&
                    snapshot.location_accuracy_meters !== undefined &&
                    ` (±${Math.round(snapshot.location_accuracy_meters)}m accuracy)`}
                </p>
              </div>
              <div className="sm:text-right">
                <p className="text-xs" style={{ color: "var(--ink-muted)" }}>
                  Estimated arrival
                </p>
                <p
                  className="tabular-nums font-mono text-lg font-medium"
                  style={{ color: "var(--accent)" }}
                >
                  {displayEtaLabel}
                </p>
                {isInTransit && (
                  <p className="tabular-nums text-xs" style={{ color: "var(--ink-muted)" }}>
                    {displayPct}% of route complete
                    {displayRemKm ? ` · ${displayRemKm} km left` : ""}
                  </p>
                )}
              </div>
            </section>

            {/* Unconfirmed / fallback destination warning */}
            {snapshot.destination_is_approximate && (
              <div
                role="status"
                className="flex flex-col justify-between gap-3 rounded-xl border px-4 py-3 text-xs sm:flex-row sm:items-center"
                style={{
                  backgroundColor: "var(--warning-soft)",
                  borderColor: "var(--warning-border)",
                  color: "var(--ink)",
                }}
              >
                <div className="flex items-start gap-2">
                  <MapPin
                    className="mt-0.5 h-4 w-4 shrink-0"
                    style={{ color: "var(--warning)" }}
                  />
                  <span>
                    <strong>Approximate destination pin:</strong> This order used a city-centre
                    fallback because no delivery pin was saved yet. Set your exact pin for future
                    orders.
                  </span>
                </div>
                <button
                  type="button"
                  onClick={() => setShowLocationPicker(true)}
                  className="btn-press shrink-0 rounded-lg px-3 py-1.5 text-xs font-medium"
                  style={{
                    backgroundColor: "var(--warning-btn-bg)",
                    color: "var(--warning-btn-ink)",
                  }}
                >
                  Set delivery location
                </button>
              </div>
            )}

            {/* Negative terminal reason */}
            {(snapshot.rejection_reason || snapshot.cancellation_reason) && (
              <div
                role="alert"
                className="flex items-start gap-2 rounded-xl border px-4 py-3 text-xs"
                style={{
                  backgroundColor: "var(--danger-soft)",
                  borderColor: "var(--border)",
                  color: "var(--danger)",
                }}
              >
                <XCircle className="mt-0.5 h-4 w-4 shrink-0" />
                <span>
                  {snapshot.rejection_reason
                    ? `Order rejected: ${snapshot.rejection_reason}`
                    : `Order cancelled: ${snapshot.cancellation_reason}`}
                </span>
              </div>
            )}

            <div className="grid gap-5 lg:grid-cols-3">
              {/* Map + Partner Card */}
              <div className="space-y-4 lg:col-span-2">
                <LiveTrackingMap
                  pickupLat={snapshot.pickup_latitude}
                  pickupLng={snapshot.pickup_longitude}
                  destLat={snapshot.destination_latitude}
                  destLng={snapshot.destination_longitude}
                  partnerLat={snapshot.simulated_latitude}
                  partnerLng={snapshot.simulated_longitude}
                  routeWaypoints={snapshot.route_waypoints}
                  restaurantName={formatRestaurantDisplayName(
                    snapshot.restaurant_name,
                    snapshot.restaurant_id
                  )}
                  partnerName={snapshot.partner_name}
                  orderStatus={snapshot.order_status}
                  deliveryStatus={snapshot.delivery_status}
                  destinationIsApproximate={Boolean(snapshot.destination_is_approximate)}
                  isLiveGps={Boolean(snapshot.is_live_gps)}
                  backendProgressPercent={snapshot.progress_percent}
                  onVisualProgress={handleVisualProgress}
                />

                {/* Partner & Destination Confirmation card */}
                <section
                  className="flex flex-col justify-between gap-3 rounded-xl border p-4 sm:flex-row sm:items-center"
                  style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
                >
                  <div className="flex items-center gap-3">
                    <div
                      className="flex h-10 w-10 items-center justify-center rounded-full border"
                      style={{ backgroundColor: "var(--accent-soft)", borderColor: "var(--border)" }}
                    >
                      <Bike className="h-5 w-5" style={{ color: "var(--accent)" }} />
                    </div>
                    <div>
                      <p className="text-sm font-medium" style={{ color: "var(--ink)" }}>
                        {snapshot.partner_name || "Awaiting delivery partner"}
                      </p>
                      <p className="text-xs capitalize" style={{ color: "var(--ink-muted)" }}>
                        {snapshot.partner_vehicle
                          ? `${snapshot.partner_vehicle.replace("_", " ")} · ${snapshot.is_live_gps ? "Live courier GPS" : "Simulated demo partner"}`
                          : snapshot.delivery_status === "PENDING_ASSIGNMENT"
                            ? "Will appear once an available partner is assigned"
                            : "Assigned when your order is ready for pickup"}
                      </p>
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => setShowLocationPicker(true)}
                      className="btn-press inline-flex h-8 items-center gap-1 rounded-lg border px-2.5 text-xs font-medium hover:bg-[var(--surface-hover)]"
                      style={{ borderColor: "var(--border-strong)", color: "var(--ink-secondary)" }}
                    >
                      <MapPin className="h-3.5 w-3.5" />
                      {snapshot.destination_is_approximate ? "Set pin" : "Update pin"}
                    </button>
                  </div>
                </section>
              </div>

              {/* 8-Stage Timeline + Order Summary */}
              <div className="space-y-4">
                <section
                  className="rounded-xl border p-4"
                  style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
                >
                  <h3 className="mb-3 text-sm font-medium" style={{ color: "var(--ink)" }}>
                    Delivery timeline
                  </h3>
                  {snapshot.timeline_is_legacy && (
                    <p
                      className="mb-3 rounded-lg px-2.5 py-1.5 text-[11px]"
                      style={{ backgroundColor: "var(--bg)", color: "var(--ink-muted)" }}
                    >
                      Legacy pre-Phase-7 order: completed before per-step delivery logging was
                      enabled.
                    </p>
                  )}
                  <ol className="space-y-3" aria-label="Order progress timeline">
                    {snapshot.timeline.map((step) => {
                      const done = step.state === "completed";
                      const cur = step.state === "current";
                      const term = step.state === "terminal";
                      return (
                        <li key={step.key} className="flex items-start gap-2.5 text-xs">
                          <span className="mt-0.5 shrink-0">
                            {term ? (
                              <XCircle className="h-4 w-4" style={{ color: "var(--danger)" }} />
                            ) : done ? (
                              <CheckCircle2 className="h-4 w-4" style={{ color: "var(--success)" }} />
                            ) : cur ? (
                              <Clock className="h-4 w-4" style={{ color: "var(--accent)" }} />
                            ) : (
                              <span
                                className="block h-3.5 w-3.5 rounded-full border"
                                style={{ borderColor: "var(--border-strong)" }}
                              />
                            )}
                          </span>
                          <div className="min-w-0 flex-1">
                            <p
                              className="font-medium"
                              style={{
                                color: term
                                  ? "var(--danger)"
                                  : done || cur
                                    ? "var(--ink)"
                                    : "var(--ink-muted)",
                              }}
                            >
                              {step.label}
                            </p>
                            {step.timestamp && (
                              <p className="text-[11px]" style={{ color: "var(--ink-muted)" }}>
                                {new Date(step.timestamp).toLocaleTimeString()}
                              </p>
                            )}
                          </div>
                        </li>
                      );
                    })}
                  </ol>
                </section>

                <section
                  className="rounded-xl border p-4 text-xs"
                  style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
                >
                  <h3 className="mb-2 text-sm font-medium" style={{ color: "var(--ink)" }}>
                    Order summary
                  </h3>
                  <ul className="space-y-1.5" style={{ color: "var(--ink-secondary)" }}>
                    {snapshot.items.map((item) => (
                      <li key={item.id} className="flex justify-between gap-2">
                        <span>
                          <span className="tabular-nums font-mono">{item.quantity}×</span>{" "}
                          {item.dish_name_snapshot}
                        </span>
                        <span className="tabular-nums font-mono">
                          {formatINR(item.line_total)}
                        </span>
                      </li>
                    ))}
                  </ul>
                  <div
                    className="mt-3 space-y-1 border-t pt-2"
                    style={{ borderColor: "var(--border)" }}
                  >
                    <div className="flex justify-between" style={{ color: "var(--ink-secondary)" }}>
                      <span>Subtotal</span>
                      <span className="tabular-nums font-mono">{formatINR(snapshot.subtotal)}</span>
                    </div>
                    <div className="flex justify-between" style={{ color: "var(--ink-secondary)" }}>
                      <span>Delivery fee</span>
                      <span className="tabular-nums font-mono">
                        {formatINR(snapshot.delivery_fee)}
                      </span>
                    </div>
                    <div
                      className="flex justify-between pt-1 text-sm font-medium"
                      style={{ color: "var(--ink)" }}
                    >
                      <span>Total</span>
                      <span className="tabular-nums font-mono">{formatINR(snapshot.total)}</span>
                    </div>
                  </div>
                  <div
                    className="mt-3 flex items-center gap-1.5 border-t pt-2 font-medium"
                    style={{
                      borderColor: "var(--border)",
                      color: snapshot.is_paid ? "var(--success)" : "var(--warning)",
                    }}
                  >
                    <ShieldCheck className="h-3.5 w-3.5" />
                    <span>
                      {snapshot.is_paid
                        ? "Payment verified"
                        : snapshot.payment_status
                          ? `Payment: ${snapshot.payment_status.replaceAll("_", " ")}`
                          : "Awaiting payment"}
                    </span>
                  </div>

                  {snapshot.order_status === "DELIVERED" && onReorder && (
                    <button
                      type="button"
                      onClick={() => onReorder(snapshot.order_id)}
                      className="btn-press mt-3 h-9 w-full rounded-lg text-xs font-medium"
                      style={{
                        backgroundColor: "var(--accent-btn-bg)",
                        color: "var(--accent-ink)",
                      }}
                    >
                      Reorder into fresh cart
                    </button>
                  )}
                </section>
              </div>
            </div>
          </>
        ) : null}
      </main>

      {showLocationPicker && (
        <LocationPickerModal
          token={token}
          profile={profile}
          onSaved={(updated) => {
            onProfileUpdated(updated);
          }}
          onClose={() => setShowLocationPicker(false)}
        />
      )}
    </div>
  );
}
