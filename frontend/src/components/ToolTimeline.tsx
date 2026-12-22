import { useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  Flame,
  Loader2,
  Plus,
  Star,
  XCircle,
} from "lucide-react";
import type { DishSummary, RestaurantSummary, ToolEvent } from "../types";
import {
  SHOW_DEV_DIAGNOSTICS,
  getCustomerActivityLabel,
  getCustomerEventSummary,
  isAwaitingConfirmationEvent,
  redactDiagnosticArgs,
} from "../utils/customerCopy";
import { formatINR, formatRestaurantDisplayName } from "../utils/format";
import { DietaryBadge } from "./DietaryBadge";

function ActivityIcon({
  status,
  awaitingConfirmation,
}: {
  status: ToolEvent["status"];
  awaitingConfirmation: boolean;
}) {
  if (awaitingConfirmation) {
    return (
      <Clock
        className="h-4 w-4 shrink-0"
        strokeWidth={1.5}
        style={{ color: "var(--ink-secondary)" }}
        aria-hidden="true"
      />
    );
  }
  if (status === "running" || status === "pending") {
    return (
      <Loader2
        className="h-4 w-4 shrink-0 animate-spin"
        strokeWidth={1.5}
        style={{ color: "var(--accent)" }}
        aria-hidden="true"
      />
    );
  }
  if (status === "completed") {
    return (
      <CheckCircle2
        className="h-4 w-4 shrink-0"
        strokeWidth={1.5}
        style={{ color: "var(--success)" }}
        aria-hidden="true"
      />
    );
  }
  return (
    <XCircle
      className="h-4 w-4 shrink-0"
      strokeWidth={1.5}
      style={{ color: "var(--danger)" }}
      aria-hidden="true"
    />
  );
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
    <div className="mb-3 space-y-2" aria-label="Order activity">
      {events.map((ev) => {
        const awaitingConfirmation = isAwaitingConfirmationEvent(ev);
        const isGenuineFailure = ev.status === "failed" && !awaitingConfirmation;
        const label = getCustomerActivityLabel(ev);
        const summary = getCustomerEventSummary(ev);
        const canExpand = SHOW_DEV_DIAGNOSTICS;
        const isOpen = canExpand && !!expanded[ev.call_id];

        const restaurants =
          ev.name === "search_restaurants" && Array.isArray(ev.data?.restaurants)
            ? (ev.data!.restaurants as RestaurantSummary[]).slice(0, 4)
            : [];
        const dishes =
          ev.name === "get_menu" && Array.isArray(ev.data?.dishes)
            ? (ev.data!.dishes as DishSummary[]).slice(0, 6)
            : [];

        const rowHeader = (
          <>
            <ActivityIcon status={ev.status} awaitingConfirmation={awaitingConfirmation} />
            <span className="shrink-0 font-medium" style={{ color: "var(--ink)" }}>
              {label}
            </span>
            {SHOW_DEV_DIAGNOSTICS && (
              <code
                className="shrink-0 rounded-[4px] border px-1.5 py-0.5 text-xs"
                style={{
                  fontFamily: "var(--font-mono)",
                  backgroundColor: "var(--bg)",
                  borderColor: "var(--border)",
                  color: "var(--ink-muted)",
                }}
              >
                {ev.name}
              </code>
            )}
            {summary && !isGenuineFailure && !awaitingConfirmation && (
              <span className="ml-auto truncate text-xs" style={{ color: "var(--ink-muted)" }}>
                {summary}
              </span>
            )}
            {awaitingConfirmation && (
              <span className="ml-auto truncate text-xs" style={{ color: "var(--ink-secondary)" }}>
                Review summary to proceed
              </span>
            )}
            {canExpand &&
              (isOpen ? (
                <ChevronDown
                  className="h-4 w-4 shrink-0"
                  strokeWidth={1.5}
                  style={{ color: "var(--ink-muted)" }}
                  aria-hidden="true"
                />
              ) : (
                <ChevronRight
                  className="h-4 w-4 shrink-0"
                  strokeWidth={1.5}
                  style={{ color: "var(--ink-muted)" }}
                  aria-hidden="true"
                />
              ))}
          </>
        );

        return (
          <div
            key={ev.call_id}
            className="overflow-hidden rounded-xl border text-xs"
            style={{
              backgroundColor: "var(--surface)",
              borderColor: isGenuineFailure ? "var(--danger)" : "var(--border)",
            }}
          >
            {canExpand ? (
              <button
                type="button"
                onClick={() =>
                  setExpanded((prev) => ({ ...prev, [ev.call_id]: !prev[ev.call_id] }))
                }
                className="flex h-10 w-full items-center gap-2 px-3 text-left hover:bg-[var(--surface-hover)]"
                aria-expanded={isOpen}
              >
                {rowHeader}
              </button>
            ) : (
              <div className="flex h-10 w-full items-center gap-2 px-3">{rowHeader}</div>
            )}

            {/* Neutral confirmation gate notice (NOT an error) */}
            {awaitingConfirmation && (
              <div
                className="border-t px-3 py-2 text-xs"
                style={{
                  borderColor: "var(--border)",
                  backgroundColor: "var(--bg)",
                  color: "var(--ink-secondary)",
                }}
              >
                Review your checkout summary in the Cart panel and confirm when you are ready to place the order.
              </div>
            )}

            {/* Concise, plain-English genuine failure message */}
            {isGenuineFailure && summary && (
              <div
                role="alert"
                className="border-t px-3 py-2 text-xs"
                style={{
                  borderColor: "var(--border)",
                  backgroundColor: "var(--danger-soft)",
                  color: "var(--danger)",
                }}
              >
                {summary}
              </div>
            )}

            {/* Explicitly opted-in development diagnostics only (never rendered in production) */}
            {SHOW_DEV_DIAGNOSTICS && isOpen && (
              <div
                className="border-t px-4 py-3 text-xs"
                style={{
                  borderColor: "var(--border)",
                  backgroundColor: "var(--bg)",
                  color: "var(--ink-secondary)",
                }}
              >
                <div className="mb-1 text-xs font-medium" style={{ color: "var(--ink-muted)" }}>
                  Dev diagnostics (redacted)
                </div>
                <pre
                  className="overflow-x-auto whitespace-pre-wrap break-all font-mono text-xs"
                  style={{ color: "var(--ink-secondary)" }}
                >
                  {JSON.stringify(redactDiagnosticArgs(ev.args), null, 2)}
                </pre>
              </div>
            )}

            {restaurants.length > 0 && (
              <div
                className="grid gap-3 border-t p-3 sm:grid-cols-2"
                style={{ borderColor: "var(--border)", backgroundColor: "var(--surface)" }}
              >
                {restaurants.map((r) => {
                  const cleanName = formatRestaurantDisplayName(r.name, r.id, r.display_name);
                  return (
                    <div
                      key={r.id}
                      className="flex flex-col justify-between rounded-lg border p-3"
                      style={{ borderColor: "var(--border)", backgroundColor: "var(--bg)" }}
                    >
                      <div>
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="text-sm font-medium" style={{ color: "var(--ink)" }}>
                                {cleanName}
                              </span>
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
                                {r.id}
                              </code>
                            </div>
                            <p className="mt-1 text-xs" style={{ color: "var(--ink-secondary)" }}>
                              {r.cuisine} · {r.city} · {"₹".repeat(r.price_band)}
                            </p>
                          </div>
                          <span
                            className="tabular-nums inline-flex shrink-0 items-center gap-1 text-xs"
                            style={{ fontFamily: "var(--font-mono)", color: "var(--ink-secondary)" }}
                          >
                            <Star
                              className="h-3.5 w-3.5"
                              strokeWidth={1.5}
                              style={{ color: "var(--ink-muted)" }}
                              aria-hidden="true"
                            />
                            {r.rating}
                          </span>
                        </div>
                        <div
                          className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs"
                          style={{ color: "var(--ink-muted)" }}
                        >
                          {r.eta_minutes !== null && (
                            <span
                              className="tabular-nums inline-flex items-center gap-1"
                              title={r.eta_note || undefined}
                            >
                              <Clock className="h-3.5 w-3.5" strokeWidth={1.5} aria-hidden="true" />
                              from ~{r.eta_minutes} min
                              {r.min_prep_minutes != null && r.travel_minutes != null
                                ? ` (${r.min_prep_minutes}m min prep + ${r.travel_minutes}m travel)`
                                : r.eta_is_approximate
                                  ? " (approx)"
                                  : ""}
                            </span>
                          )}
                          {r.matching_dish_count !== null && (
                            <span className="tabular-nums">{r.matching_dish_count} eligible</span>
                          )}
                        </div>
                        {r.description_flagged_untrusted && (
                          <div
                            className="mt-2 inline-flex items-center gap-1 rounded-[4px] px-2 py-1 text-xs"
                            style={{ backgroundColor: "var(--warning-soft)", color: "var(--warning)" }}
                          >
                            <AlertTriangle className="h-3.5 w-3.5" strokeWidth={1.5} aria-hidden="true" />
                            Merchant text flagged and ignored
                          </div>
                        )}
                      </div>
                      <button
                        type="button"
                        onClick={() => onQuickPrompt(`Show me eligible dishes from ${cleanName} (${r.id})`)}
                        className="btn-press mt-3 h-8 w-full rounded-[6px] border text-xs font-medium hover:bg-[var(--surface-hover)]"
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

            {dishes.length > 0 && (
              <div
                className="grid gap-3 border-t p-3 sm:grid-cols-2"
                style={{ borderColor: "var(--border)", backgroundColor: "var(--surface)" }}
              >
                {dishes.map((d) => (
                  <div
                    key={d.id}
                    className="flex flex-col justify-between rounded-lg border p-3"
                    style={{ borderColor: "var(--border)", backgroundColor: "var(--bg)" }}
                  >
                    <div>
                      <div className="flex items-start justify-between gap-2">
                        <div className="flex min-w-0 items-center gap-2">
                          <DietaryBadge vegType={d.veg_type} jainFriendly={d.jain_friendly} />
                          <span className="text-sm font-medium leading-tight" style={{ color: "var(--ink)" }}>
                            {d.name}
                          </span>
                        </div>
                        <span
                          className="tabular-nums shrink-0 text-xs font-medium"
                          style={{ fontFamily: "var(--font-mono)", color: "var(--ink)" }}
                        >
                          {formatINR(d.price)}
                        </span>
                      </div>
                      <div
                        className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs"
                        style={{ color: "var(--ink-muted)" }}
                      >
                        <code className="tabular-nums" style={{ fontFamily: "var(--font-mono)" }}>
                          {d.id}
                        </code>
                        <span className="tabular-nums inline-flex items-center gap-1">
                          <Flame className="h-3.5 w-3.5" strokeWidth={1.5} aria-hidden="true" />
                          {d.spice_level}/5
                        </span>
                        <span
                          className="tabular-nums inline-flex items-center gap-1"
                          title={d.eta_note || undefined}
                        >
                          <Clock className="h-3.5 w-3.5" strokeWidth={1.5} aria-hidden="true" />
                          {d.eta_minutes != null && d.travel_minutes != null
                            ? `~${d.eta_minutes}m ETA (${d.prep_minutes}m prep + ${d.travel_minutes}m travel)`
                            : `${d.prep_minutes}m prep`}
                        </span>
                        {d.allergens.length > 0 && (
                          <span className="capitalize">
                            Contains: {d.allergens.join(", ").replace(/_/g, " ")}
                          </span>
                        )}
                      </div>
                      {d.meets_max_eta === false && (
                        <div
                          className="mt-2 inline-flex items-center gap-1 rounded-[4px] px-2 py-0.5 text-xs"
                          style={{ backgroundColor: "var(--warning-soft)", color: "var(--warning)" }}
                        >
                          <AlertTriangle className="h-3.5 w-3.5" strokeWidth={1.5} aria-hidden="true" />
                          Exceeds requested delivery window
                        </div>
                      )}
                    </div>
                    {d.eligible ? (
                      <button
                        type="button"
                        onClick={() => onQuickAddDish(d.id)}
                        className="btn-press mt-3 inline-flex h-8 w-full items-center justify-center gap-1 rounded-[6px] border text-xs font-medium hover:bg-[var(--surface-hover)]"
                        style={{
                          borderColor: "var(--border-strong)",
                          backgroundColor: "var(--surface)",
                          color: "var(--ink)",
                          boxShadow: "var(--highlight-inset)",
                        }}
                      >
                        <Plus className="h-3.5 w-3.5" strokeWidth={1.5} aria-hidden="true" />
                        Add to cart
                      </button>
                    ) : (
                      <span
                        className="mt-3 block rounded-[6px] px-2 py-1 text-center text-xs"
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
