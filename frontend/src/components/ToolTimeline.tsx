import { useState } from "react";
import {
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  Flame,
  Loader2,
  Plus,
  Star,
  AlertTriangle,
  XCircle,
} from "lucide-react";
import type { DishSummary, RestaurantSummary, ToolEvent } from "../types";
import { formatRestaurantDisplayName } from "../utils/format";
import { DietaryBadge } from "./DietaryBadge";

function ToolStatusIcon({ status }: { status: ToolEvent["status"] }) {
  if (status === "running" || status === "pending") {
    return <Loader2 className="h-3.5 w-3.5 animate-spin" style={{ color: "var(--accent)" }} aria-hidden="true" />;
  }
  if (status === "completed") {
    return <CheckCircle2 className="h-3.5 w-3.5" style={{ color: "var(--success)" }} aria-hidden="true" />;
  }
  return <XCircle className="h-3.5 w-3.5" style={{ color: "var(--danger)" }} aria-hidden="true" />;
}

export function ToolTimeline({
  events,
  onQuickPrompt,
  onQuickAddDish,
}: {
  events: ToolEvent[];
  onQuickPrompt: (prompt: string) => void;
  onQuickAddDish: (dishId: string) => void;
}) {
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});

  if (!events.length) return null;

  return (
    <div className="mb-3 space-y-2" aria-label="Tool execution timeline">
      {events.map((ev) => {
        const isOpen = !!expanded[ev.call_id];
        const restaurants =
          ev.name === "search_restaurants" && Array.isArray(ev.data?.restaurants)
            ? (ev.data!.restaurants as RestaurantSummary[]).slice(0, 4)
            : [];
        const dishes =
          ev.name === "get_menu" && Array.isArray(ev.data?.dishes)
            ? (ev.data!.dishes as DishSummary[]).slice(0, 6)
            : [];

        return (
          <div
            key={ev.call_id}
            className="overflow-hidden rounded-xl border text-xs"
            style={{
              backgroundColor: "var(--bg-subtle)",
              borderColor: ev.status === "failed" ? "var(--danger)" : "var(--border)",
            }}
          >
            <button
              type="button"
              onClick={() =>
                setExpanded((prev) => ({ ...prev, [ev.call_id]: !prev[ev.call_id] }))
              }
              className="flex w-full items-center gap-2 px-3 py-2 text-left transition-colors hover:opacity-90"
              aria-expanded={isOpen}
            >
              <ToolStatusIcon status={ev.status} />
              <span className="font-medium" style={{ color: "var(--ink)" }}>
                {ev.label}
              </span>
              <code
                className="rounded px-1.5 py-0.5 text-[10px]"
                style={{
                  fontFamily: "var(--font-mono)",
                  backgroundColor: "var(--surface)",
                  color: "var(--ink-muted)",
                }}
              >
                {ev.name}
              </code>
              <span className="ml-auto truncate text-[11px]" style={{ color: "var(--ink-muted)" }}>
                {ev.summary || (ev.status === "running" ? "Running…" : "")}
              </span>
              {isOpen ? (
                <ChevronDown className="h-3.5 w-3.5 shrink-0" style={{ color: "var(--ink-muted)" }} />
              ) : (
                <ChevronRight className="h-3.5 w-3.5 shrink-0" style={{ color: "var(--ink-muted)" }} />
              )}
            </button>

            {isOpen && (
              <div
                className="border-t px-3 py-2 font-mono text-[11px]"
                style={{
                  borderColor: "var(--border)",
                  backgroundColor: "var(--surface)",
                  color: "var(--ink-secondary)",
                }}
              >
                <div className="mb-1 text-[10px] font-sans uppercase tracking-wider" style={{ color: "var(--ink-muted)" }}>
                  Arguments
                </div>
                <pre className="overflow-x-auto whitespace-pre-wrap break-all">
                  {JSON.stringify(ev.args || {}, null, 2)}
                </pre>
                {ev.error && (
                  <div
                    className="mt-2 rounded border px-2 py-1.5 font-sans"
                    style={{
                      backgroundColor: "var(--danger-soft)",
                      borderColor: "var(--danger)",
                      color: "var(--danger)",
                    }}
                  >
                    <strong>{ev.error.code}:</strong> {ev.error.message}
                  </div>
                )}
              </div>
            )}

            {/* Inline Restaurant Recommendation Cards */}
            {restaurants.length > 0 && (
              <div
                className="grid gap-2 border-t p-2.5 sm:grid-cols-2"
                style={{ borderColor: "var(--border)", backgroundColor: "var(--surface)" }}
              >
                {restaurants.map((r) => {
                  const cleanName = formatRestaurantDisplayName(r.name, r.id, r.display_name);
                  return (
                  <div
                    key={r.id}
                    className="flex flex-col justify-between rounded-lg border p-2.5"
                    style={{ borderColor: "var(--border)", backgroundColor: "var(--bg)" }}
                  >
                    <div>
                      <div className="flex items-start justify-between gap-2">
                        <div>
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="font-semibold" style={{ color: "var(--ink)" }}>
                              {cleanName}
                            </span>
                            <span className="text-[10px]" style={{ color: "var(--border-strong)" }} aria-hidden="true">
                              |
                            </span>
                            <code
                              className="text-[10px]"
                              style={{ fontFamily: "var(--font-mono)", color: "var(--ink-muted)" }}
                            >
                              {r.id}
                            </code>
                          </div>
                          <p className="text-[11px]" style={{ color: "var(--ink-secondary)" }}>
                            {r.cuisine} · {r.city} · {"₹".repeat(r.price_band)}
                          </p>
                        </div>
                        <span
                          className="tabular-nums inline-flex items-center gap-0.5 rounded px-1.5 py-0.5 text-[11px] font-medium"
                          style={{ backgroundColor: "var(--success-soft)", color: "var(--success)" }}
                        >
                          <Star className="h-3 w-3 fill-current" aria-hidden="true" />
                          {r.rating}
                        </span>
                      </div>
                      <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px]" style={{ color: "var(--ink-muted)" }}>
                        {r.eta_minutes !== null && (
                          <span className="tabular-nums inline-flex items-center gap-1" title={r.eta_note || undefined}>
                            <Clock className="h-3 w-3" aria-hidden="true" />
                            ~{r.eta_minutes} min
                            {r.min_prep_minutes != null && r.travel_minutes != null
                              ? ` (${r.min_prep_minutes}m prep + ${r.travel_minutes}m travel)`
                              : r.eta_is_approximate
                                ? " (approx)"
                                : ""}
                          </span>
                        )}
                        {r.matching_dish_count !== null && (
                          <span>{r.matching_dish_count} eligible dishes</span>
                        )}
                      </div>
                      {r.description_flagged_untrusted && (
                        <div
                          className="mt-1.5 inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px]"
                          style={{ backgroundColor: "var(--warning-soft)", color: "var(--warning)" }}
                        >
                          <AlertTriangle className="h-3 w-3" aria-hidden="true" />
                          Merchant text flagged untrusted & ignored
                        </div>
                      )}
                    </div>
                    <button
                      type="button"
                      onClick={() => onQuickPrompt(`Show me eligible dishes from ${cleanName} (${r.id})`)}
                      className="mt-2 w-full rounded-md border py-1 text-[11px] font-medium transition-colors hover:opacity-80"
                      style={{
                        borderColor: "var(--border-strong)",
                        color: "var(--ink)",
                        backgroundColor: "var(--surface)",
                      }}
                    >
                      View menu
                    </button>
                  </div>
                  );
                })}
              </div>
            )}

            {/* Inline Dish Cards */}
            {dishes.length > 0 && (
              <div
                className="grid gap-2 border-t p-2.5 sm:grid-cols-2"
                style={{ borderColor: "var(--border)", backgroundColor: "var(--surface)" }}
              >
                {dishes.map((d) => (
                  <div
                    key={d.id}
                    className="flex flex-col justify-between rounded-lg border p-2.5"
                    style={{ borderColor: "var(--border)", backgroundColor: "var(--bg)" }}
                  >
                    <div>
                      <div className="flex items-start justify-between gap-2">
                        <div className="flex items-center gap-1.5">
                          <DietaryBadge vegType={d.veg_type} jainFriendly={d.jain_friendly} />
                          <span className="font-medium leading-tight" style={{ color: "var(--ink)" }}>
                            {d.name}
                          </span>
                        </div>
                        <span
                          className="tabular-nums shrink-0 font-semibold"
                          style={{ fontFamily: "var(--font-mono)", color: "var(--ink)" }}
                        >
                          ₹{Number(d.price).toFixed(0)}
                        </span>
                      </div>
                      <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[11px]" style={{ color: "var(--ink-muted)" }}>
                        <code style={{ fontFamily: "var(--font-mono)" }}>{d.id}</code>
                        <span className="inline-flex items-center gap-0.5">
                          <Flame className="h-3 w-3" aria-hidden="true" />
                          {d.spice_level}/5
                        </span>
                        <span className="tabular-nums">{d.prep_minutes}m prep</span>
                        {d.allergens.length > 0 && (
                          <span className="capitalize">
                            Contains: {d.allergens.join(", ").replace(/_/g, " ")}
                          </span>
                        )}
                      </div>
                    </div>
                    {d.eligible ? (
                      <button
                        type="button"
                        onClick={() => onQuickAddDish(d.id)}
                        className="mt-2 inline-flex w-full items-center justify-center gap-1 rounded-md py-1 text-[11px] font-medium transition-opacity hover:opacity-90"
                        style={{ backgroundColor: "var(--accent)", color: "var(--accent-ink)" }}
                      >
                        <Plus className="h-3 w-3" aria-hidden="true" />
                        Add to cart
                      </button>
                    ) : (
                      <span
                        className="mt-2 block rounded px-2 py-1 text-center text-[10px]"
                        style={{ backgroundColor: "var(--danger-soft)", color: "var(--danger)" }}
                      >
                        Restricted by your profile
                      </span>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
