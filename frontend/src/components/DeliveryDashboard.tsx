import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  Bike,
  CheckCircle2,
  LocateFixed,
  LogOut,
  Navigation,
  Package,
  RefreshCw,
  Truck,
} from "lucide-react";
import { api, ApiError } from "../services/api";
import type { DeliveryDashboardResponse, DeliveryView, User } from "../types";
import { getCustomerErrorMessage } from "../utils/customerCopy";
import { BrandMark } from "./BrandMark";

export function DeliveryDashboard({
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
  const [data, setData] = useState<DeliveryDashboardResponse | null>(null);
  const [pageOffset, setPageOffset] = useState(0);
  const pageLimit = 25;
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [selectedPartners, setSelectedPartners] = useState<Record<string, string>>({});
  const [gpsDeliveryId, setGpsDeliveryId] = useState<string | null>(null);
  const watchIdRef = useRef<number | null>(null);

  const stopGpsWatch = useCallback((notifyServer = false) => {
    if (watchIdRef.current !== null && navigator.geolocation) {
      navigator.geolocation.clearWatch(watchIdRef.current);
    }
    const activeId = gpsDeliveryId;
    watchIdRef.current = null;
    setGpsDeliveryId(null);
    if (notifyServer && activeId) {
      void api.stopDeliveryLocation(token, activeId).catch(() => {
        /* ignore cleanup errors on unmount/terminal state */
      });
    }
  }, [gpsDeliveryId, token]);

  useEffect(() => () => stopGpsWatch(false), [stopGpsWatch]);

  const toggleLiveGps = (deliveryId: string) => {
    if (gpsDeliveryId === deliveryId) {
      stopGpsWatch(true);
      setNotice("Stopped sharing live location.");
      return;
    }
    stopGpsWatch(true);
    if (!navigator.geolocation) {
      setError("Device geolocation is not available in this browser.");
      return;
    }
    setError(null);
    setNotice("Waiting for courier device location...");
    setGpsDeliveryId(deliveryId);
    watchIdRef.current = navigator.geolocation.watchPosition(
      (pos) => {
        void api
          .updateDeliveryLocation(token, deliveryId, {
            latitude: pos.coords.latitude,
            longitude: pos.coords.longitude,
            accuracy_meters: pos.coords.accuracy,
            source: "operator_reported",
          })
          .then(() => {
            setNotice(`Operator location updated (±${Math.round(pos.coords.accuracy)} m, unattested).`);
          })
          .catch((err) => {
            setError(err instanceof ApiError ? err.message : "Failed to send GPS update.");
            stopGpsWatch();
          });
      },
      (geoErr) => {
        setError(
          geoErr.code === geoErr.PERMISSION_DENIED
            ? "Location permission denied. Continue using simulated movement (+25%)."
            : "Could not acquire courier GPS signal."
        );
        stopGpsWatch();
      },
      { enableHighAccuracy: true, maximumAge: 5000, timeout: 15000 }
    );
  };

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.getDeliveryDashboard(token, { limit: pageLimit, offset: pageOffset });
      setData(res);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? getCustomerErrorMessage(err.code, err.message)
          : "Could not load delivery dashboard."
      );
    } finally {
      setLoading(false);
    }
  }, [token, pageLimit, pageOffset]);

  useEffect(() => {
    if (user.role === "delivery_operator") {
      void load();
    } else {
      setLoading(false);
    }
  }, [load, user.role]);

  if (user.role !== "delivery_operator") {
    return (
      <div
        className="flex min-h-screen items-center justify-center p-6"
        style={{ backgroundColor: "var(--bg)" }}
      >
        <div
          className="w-full max-w-md rounded-2xl border p-6 text-center"
          style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
        >
          <Bike className="mx-auto mb-3 h-7 w-7" style={{ color: "var(--accent)" }} />
          <h1 className="text-lg font-medium" style={{ color: "var(--ink)" }}>
            Delivery operator access required
          </h1>
          <p className="mt-2 text-sm" style={{ color: "var(--ink-secondary)" }}>
            Sign in with the demo delivery operations account to manage simulated deliveries.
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

  const run = async (deliveryId: string, fn: () => Promise<string>) => {
    setBusyId(deliveryId);
    setError(null);
    setNotice(null);
    try {
      const msg = await fn();
      setNotice(msg);
      await load();
    } catch (err) {
      setError(
        err instanceof ApiError
          ? getCustomerErrorMessage(err.code, err.message)
          : "Delivery action failed."
      );
    } finally {
      setBusyId(null);
    }
  };

  const availablePartners = data?.partners.filter((p) => p.status === "AVAILABLE") ?? [];
  const assignedCount =
    data?.partners.filter((p) => p.status === "ASSIGNED" || p.status === "ON_DELIVERY").length ??
    0;

  const renderDeliveryCard = (d: DeliveryView) => {
    const busy = busyId === d.id;
    const cityPartners = availablePartners.filter(
      (p) => !d.delivery_city || p.city.toLowerCase() === d.delivery_city.toLowerCase()
    );
    const chosen = selectedPartners[d.id] ?? cityPartners[0]?.id ?? "";

    return (
      <article
        key={d.id}
        className="rounded-xl border p-4"
        style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
      >
        <div className="flex items-start justify-between gap-2">
          <div>
            <code
              className="tabular-nums text-xs font-medium"
              style={{ fontFamily: "var(--font-mono)", color: "var(--ink)" }}
            >
              Order #{d.order_id.slice(0, 8)}
            </code>
            <p className="mt-0.5 text-xs" style={{ color: "var(--ink-muted)" }}>
              {d.restaurant_name || d.restaurant_id} · {d.delivery_city}
            </p>
          </div>
          <span
            className="rounded-[4px] border px-2 py-0.5 text-xs font-medium"
            style={{
              backgroundColor:
                d.status === "DELIVERED"
                  ? "var(--success-soft)"
                  : d.status === "CANCELLED"
                    ? "var(--danger-soft)"
                    : d.status === "PENDING_ASSIGNMENT"
                      ? "var(--warning-soft)"
                      : "var(--accent-soft)",
              borderColor: "var(--border)",
              color:
                d.status === "DELIVERED"
                  ? "var(--success)"
                  : d.status === "CANCELLED"
                    ? "var(--danger)"
                    : d.status === "PENDING_ASSIGNMENT"
                      ? "var(--warning)"
                      : "var(--accent)",
            }}
          >
            {d.status.replaceAll("_", " ")}
          </span>
        </div>

        <p className="mt-2 text-xs" style={{ color: "var(--ink-secondary)" }}>
          {d.partner
            ? `${d.partner.name} · ${d.partner.vehicle_type.replace("_", " ")}`
            : "No partner assigned yet"}
        </p>

        {d.status === "PENDING_ASSIGNMENT" && (
          <div className="mt-3 flex gap-2">
            <select
              aria-label="Select available delivery partner"
              value={chosen}
              onChange={(e) =>
                setSelectedPartners((prev) => ({ ...prev, [d.id]: e.target.value }))
              }
              className="h-8 flex-1 rounded-lg border px-2 text-xs"
              style={{
                backgroundColor: "var(--bg)",
                borderColor: "var(--border-strong)",
                color: "var(--ink)",
              }}
            >
              {cityPartners.length === 0 ? (
                <option value="">No partners available</option>
              ) : (
                cityPartners.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name} ({p.vehicle_type})
                  </option>
                ))
              )}
            </select>
            <button
              type="button"
              disabled={busy || !chosen}
              onClick={() =>
                void run(d.id, async () => {
                  await api.assignDelivery(token, d.id, chosen);
                  return "Partner assigned.";
                })
              }
              className="btn-press h-8 rounded-lg px-3 text-xs font-medium disabled:opacity-40"
              style={{ backgroundColor: "var(--accent-btn-bg)", color: "var(--accent-ink)" }}
            >
              Assign
            </button>
          </div>
        )}

        {d.status === "ASSIGNED" && (
          <button
            type="button"
            disabled={busy}
            onClick={() =>
              void run(d.id, async () => {
                await api.pickupDelivery(token, d.id);
                return "Delivery picked up.";
              })
            }
            className="btn-press mt-3 inline-flex h-8 w-full items-center justify-center gap-1.5 rounded-lg text-xs font-medium disabled:opacity-40"
            style={{ backgroundColor: "var(--accent-btn-bg)", color: "var(--accent-ink)" }}
          >
            <Package className="h-3.5 w-3.5" strokeWidth={1.5} />
            Mark picked up
          </button>
        )}

        {d.status === "PICKED_UP" && (
          <button
            type="button"
            disabled={busy}
            onClick={() =>
              void run(d.id, async () => {
                await api.startDelivery(token, d.id);
                return "Delivery is now in transit.";
              })
            }
            className="btn-press mt-3 inline-flex h-8 w-full items-center justify-center gap-1.5 rounded-lg text-xs font-medium disabled:opacity-40"
            style={{ backgroundColor: "var(--accent-btn-bg)", color: "var(--accent-ink)" }}
          >
            <Navigation className="h-3.5 w-3.5" strokeWidth={1.5} />
            Start transit
          </button>
        )}

        {d.status === "IN_TRANSIT" && (
          <div className="mt-3 space-y-2">
            <div className="flex items-center justify-between text-[11px]" style={{ color: "var(--ink-muted)" }}>
              <span>Simulated route progress</span>
              <span className="tabular-nums font-mono">{d.progress_percent ?? 0}%</span>
            </div>
            <div className="flex gap-2">
              <button
                type="button"
                disabled={busy || (d.progress_percent ?? 0) >= 90}
                onClick={() =>
                  void run(d.id, async () => {
                    const updated = await api.advanceDeliveryLocation(token, d.id);
                    return `Partner moved forward (${updated.progress_percent ?? 0}% of route).`;
                  })
                }
                className="btn-press inline-flex h-8 flex-1 items-center justify-center gap-1 rounded-lg border text-xs font-medium hover:bg-[var(--surface-hover)] disabled:opacity-40"
                style={{
                  borderColor: "var(--border-strong)",
                  color: "var(--ink)",
                  backgroundColor: "var(--bg)",
                }}
              >
                <Navigation className="h-3.5 w-3.5" strokeWidth={1.5} />
                Move +25%
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => toggleLiveGps(d.id)}
                className="btn-press inline-flex h-8 flex-1 items-center justify-center gap-1 rounded-lg border text-xs font-medium hover:bg-[var(--surface-hover)] disabled:opacity-40"
                style={{
                  borderColor: gpsDeliveryId === d.id ? "var(--success)" : "var(--border-strong)",
                  color: gpsDeliveryId === d.id ? "var(--success)" : "var(--ink-secondary)",
                  backgroundColor: gpsDeliveryId === d.id ? "var(--success-soft)" : "var(--bg)",
                }}
              >
                <LocateFixed className="h-3.5 w-3.5" strokeWidth={1.5} />
                {gpsDeliveryId === d.id ? "Stop GPS" : "Live GPS"}
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() =>
                  void run(d.id, async () => {
                    if (gpsDeliveryId === d.id) stopGpsWatch();
                    await api.completeDelivery(token, d.id);
                    return "Order marked delivered and partner restored to available.";
                  })
                }
                className="btn-press inline-flex h-8 flex-1 items-center justify-center gap-1.5 rounded-lg text-xs font-medium disabled:opacity-40"
                style={{ backgroundColor: "var(--accent-btn-bg)", color: "var(--accent-ink)" }}
              >
                <Truck className="h-3.5 w-3.5" strokeWidth={1.5} />
                Complete
              </button>
            </div>
          </div>
        )}
      </article>
    );
  };

  return (
    <div className="min-h-screen" style={{ backgroundColor: "var(--bg)" }}>
      <header
        className="sticky top-0 z-10 border-b"
        style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
      >
        <div className="mx-auto flex h-14 max-w-6xl items-center justify-between gap-3 px-4 sm:px-6">
          <div className="flex items-center gap-3 min-w-0">
            <BrandMark className="h-5 w-5 shrink-0" color="var(--accent)" />
            <div className="min-w-0">
              <h1
                className="truncate text-base font-medium leading-tight"
                style={{ fontFamily: "var(--font-display)", color: "var(--ink)" }}
              >
                Delivery Simulator
              </h1>
              <p className="truncate text-xs" style={{ color: "var(--ink-muted)" }}>
                Simulated demo partners & coordinates (not live GPS)
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => void load()}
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

      <main className="mx-auto max-w-6xl space-y-6 px-4 py-6 sm:px-6">
        {error && (
          <div
            role="alert"
            className="flex items-center gap-2 rounded-xl border px-4 py-3 text-xs"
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
            className="flex items-center gap-2 rounded-xl border px-4 py-3 text-xs"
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

        {/* Summary strip */}
        <section className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          {[
            { label: "Available partners", value: availablePartners.length },
            { label: "Assigned / on delivery", value: assignedCount },
            { label: "Pending assignment", value: data?.pending_assignments.length ?? 0 },
            { label: "Active deliveries", value: data?.active_deliveries.length ?? 0 },
          ].map((stat) => (
            <div
              key={stat.label}
              className="rounded-xl border p-4"
              style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
            >
              <p className="text-xs" style={{ color: "var(--ink-muted)" }}>
                {stat.label}
              </p>
              <p
                className="tabular-nums mt-1 font-mono text-2xl font-medium"
                style={{ color: "var(--ink)" }}
              >
                {stat.value}
              </p>
            </div>
          ))}
        </section>

        {loading ? (
          <p className="py-10 text-center text-sm" style={{ color: "var(--ink-muted)" }}>
            Loading delivery operations...
          </p>
        ) : (
          <>
            <section className="space-y-3">
              <h2 className="text-sm font-medium" style={{ color: "var(--ink)" }}>
                Pending assignment ({data?.pending_assignments.length ?? 0})
              </h2>
              {data && data.pending_assignments.length > 0 ? (
                <div className="grid gap-3 md:grid-cols-2">
                  {data.pending_assignments.map(renderDeliveryCard)}
                </div>
              ) : (
                <p className="text-xs" style={{ color: "var(--ink-muted)" }}>
                  No orders awaiting manual assignment.
                </p>
              )}
            </section>

            <section className="space-y-3">
              <h2 className="text-sm font-medium" style={{ color: "var(--ink)" }}>
                Active deliveries ({data?.active_deliveries.length ?? 0})
              </h2>
              {data && data.active_deliveries.length > 0 ? (
                <div className="grid gap-3 md:grid-cols-2">
                  {data.active_deliveries.map(renderDeliveryCard)}
                </div>
              ) : (
                <p className="text-xs" style={{ color: "var(--ink-muted)" }}>
                  No active deliveries right now.
                </p>
              )}
            </section>

            <section className="space-y-3">
              <h2 className="text-sm font-medium" style={{ color: "var(--ink)" }}>
                Partner pool (Demo)
              </h2>
              <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
                {data?.partners.map((p) => (
                  <div
                    key={p.id}
                    className="rounded-xl border p-3 text-xs"
                    style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-medium" style={{ color: "var(--ink)" }}>
                        {p.name}
                      </span>
                      <span
                        className="rounded-[4px] border px-1.5 py-0.5 text-[11px] font-medium"
                        style={{
                          backgroundColor:
                            p.status === "AVAILABLE" ? "var(--success-soft)" : "var(--accent-soft)",
                          borderColor: "var(--border)",
                          color: p.status === "AVAILABLE" ? "var(--success)" : "var(--accent)",
                        }}
                      >
                        {p.status}
                      </span>
                    </div>
                    <p className="mt-1 capitalize" style={{ color: "var(--ink-secondary)" }}>
                      {p.city} · {p.vehicle_type.replace("_", " ")}
                    </p>
                    <p
                      className="tabular-nums mt-0.5 font-mono text-[11px]"
                      style={{ color: "var(--ink-muted)" }}
                    >
                      {p.current_latitude.toFixed(4)}, {p.current_longitude.toFixed(4)}
                    </p>
                  </div>
                ))}
              </div>
            </section>

            {data && data.completed_deliveries.length > 0 && (
              <section className="space-y-3">
                <h2 className="text-sm font-medium" style={{ color: "var(--ink)" }}>
                  Completed & cancelled ({data.completed_deliveries.length})
                </h2>
                <div className="grid gap-3 md:grid-cols-2">
                  {data.completed_deliveries.map(renderDeliveryCard)}
                </div>
              </section>
            )}

            {data && ((data.total_deliveries ?? 0) > pageLimit || (data.total_partners ?? 0) > pageLimit || pageOffset > 0) && (
              <div
                className="flex flex-wrap items-center justify-between gap-3 rounded-xl border px-4 py-3 text-xs"
                style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)", color: "var(--ink-secondary)" }}
              >
                <span className="tabular-nums font-mono">
                  Offset {pageOffset} · Showing {data.deliveries.length}/{data.total_deliveries ?? data.deliveries.length} deliveries, {data.partners.length}/{data.total_partners ?? data.partners.length} partners
                </span>
                <div className="flex gap-2">
                  <button
                    type="button"
                    disabled={pageOffset === 0}
                    onClick={() => setPageOffset((prev) => Math.max(0, prev - pageLimit))}
                    className="btn-press h-8 rounded-lg border px-3 text-xs font-medium disabled:opacity-40"
                    style={{ borderColor: "var(--border-strong)", color: "var(--ink)" }}
                  >
                    Previous
                  </button>
                  <button
                    type="button"
                    disabled={!data.has_more}
                    onClick={() => setPageOffset((prev) => prev + pageLimit)}
                    className="btn-press h-8 rounded-lg border px-3 text-xs font-medium disabled:opacity-40"
                    style={{ borderColor: "var(--border-strong)", color: "var(--ink)" }}
                  >
                    Next
                  </button>
                </div>
              </div>
            )}
          </>
        )}
      </main>
    </div>
  );
}
