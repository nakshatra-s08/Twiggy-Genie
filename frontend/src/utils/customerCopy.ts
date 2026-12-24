import type { ToolEvent } from "../types";

/**
 * Customer-facing activity labels for internal commerce actions.
 * Raw identifiers (search_restaurants, place_order, etc.) are never shown to customers.
 */
const ACTIVITY_LABELS: Record<string, string> = {
  search_restaurants: "Finding restaurants",
  get_menu: "Checking the menu",
  add_to_cart: "Adding to your cart",
  view_cart: "Checking your cart",
  preview_order: "Preparing checkout",
  place_order: "Confirming your order",
  track_order: "Tracking your order",
  cancel_order: "Cancelling your order",
};

const SENSITIVE_DIAG_KEYS = new Set([
  "confirmation_id",
  "high_value_confirmation_id",
  "user_id",
  "token",
  "authorization",
  "password",
  "api_key",
  "secret",
  "jwt",
  "bearer",
]);

/** Explicitly opted-in development-only diagnostics flag (always false in production). */
export const SHOW_DEV_DIAGNOSTICS =
  Boolean(import.meta.env.DEV) && import.meta.env.VITE_SHOW_DEV_DIAGNOSTICS === "true";

/** True when the backend safety guard held back an autonomous same-turn order placement. */
export function isAwaitingConfirmationEvent(ev: ToolEvent): boolean {
  return ev.error?.code === "EXPLICIT_CONFIRMATION_REQUIRED";
}

export function getCustomerActivityLabel(ev: ToolEvent): string {
  if (isAwaitingConfirmationEvent(ev)) {
    return "Waiting for your confirmation";
  }
  return ACTIVITY_LABELS[ev.name] || "Working on your request";
}

const ERROR_MESSAGES_BY_CODE: Record<string, string> = {
  EXPLICIT_CONFIRMATION_REQUIRED:
    "Review your checkout summary and confirm when you are ready to place the order.",
  HIGH_VALUE_CONFIRMATION_REQUIRED:
    "This order exceeds ₹2,000. Approve the total in the Cart panel before placing it.",
  HIGH_VALUE_CONFIRMATION_INVALID:
    "Your additional approval is no longer valid. Review the updated summary and approve again.",
  CONFIRMATION_REQUIRED:
    "Prepare a checkout preview before placing your order.",
  CONFIRMATION_INVALID:
    "This checkout preview is no longer valid. Please preview your cart again.",
  CONFIRMATION_EXPIRED:
    "Your checkout preview expired. Preview your cart again to refresh the total.",
  CART_CHANGED:
    "Your cart changed after the preview was created. Please preview your order again.",
  CART_EMPTY:
    "Your cart is empty. Add a dish before checking out.",
  DIFFERENT_RESTAURANT:
    "Your cart already has items from another restaurant. Clear or replace it to switch.",
  DIET_VIOLATION:
    "That dish does not match your saved dietary preference.",
  ALLERGEN_VIOLATION:
    "That dish contains an allergen excluded in your profile.",
  RESTAURANT_CLOSED:
    "This restaurant is currently closed and cannot accept orders.",
  BUDGET_EXCEEDED:
    "That option exceeds your budget. Choose a lower-priced item or adjust your budget.",
  ORDER_NOT_CANCELLABLE:
    "This order can no longer be cancelled at its current stage.",
  ORDER_NOT_FOUND:
    "We could not find that order in your account.",
  PAYMENT_REQUIRED:
    "Complete and verify payment before the restaurant starts preparing this order.",
  PAYMENT_GATEWAY_NOT_CONFIGURED:
    "Online payments are not configured right now. Please try again later.",
  PAYMENT_GATEWAY_TIMEOUT:
    "The payment gateway took too long to respond. Please try again.",
  PAYMENT_GATEWAY_ERROR:
    "Could not connect to the payment gateway. Please try again.",
  PAYMENT_AMOUNT_MISMATCH:
    "The payment amount did not match your order total. No charge was confirmed.",
  PAYMENT_ORDER_MISMATCH:
    "Payment details did not match this order. Please retry checkout.",
  INVALID_PAYMENT_SIGNATURE:
    "We could not verify this payment. If money was debited, it will reconcile shortly.",
  ORDER_ALREADY_PAID:
    "This order has already been paid.",
  INVALID_ORDER_STATE:
    "This action is not available for the order's current status.",
  INVALID_DELIVERY_STATE:
    "This delivery step cannot be completed yet.",
  INVALID_STATUS_TRANSITION:
    "That status change is not allowed right now.",
  NO_PARTNER_AVAILABLE:
    "No delivery partner is currently available in this city.",
  PARTNER_UNAVAILABLE:
    "That delivery partner is currently unavailable.",
  DELIVERY_ALREADY_ASSIGNED:
    "This delivery already has a partner assigned.",
  ASSIGNMENT_CONFLICT:
    "A concurrent assignment occurred. Please refresh and retry.",
  PAYMENT_CONFLICT:
    "This payment is already being processed. Please refresh your order status.",
  RESTAURANT_NOT_FOUND:
    "We could not find that restaurant.",
  DISH_NOT_FOUND:
    "We could not find that dish.",
  DUPLICATE_MESSAGE:
    "That message is already being processed. Please wait a moment.",
  LLM_NOT_CONFIGURED:
    "Assistant responses are temporarily unavailable. You can still browse your cart and place orders.",
  LLM_AUTH_ERROR:
    "Assistant responses are temporarily unavailable. Please try again shortly.",
  LLM_MODEL_UNAVAILABLE:
    "Assistant responses are temporarily unavailable. Please try again shortly.",
  LLM_RATE_LIMIT:
    "Too many requests right now. Please wait a moment and try again.",
  LLM_UNAVAILABLE:
    "The assistant is temporarily busy. Please try again in a few seconds.",
  LLM_INVALID_REQUEST:
    "Could not process that request. Try rephrasing your message.",
  LLM_ERROR:
    "Something went wrong while replying. Please try again.",
  AGENT_ERROR:
    "Something went wrong while replying. Please try again.",
  VALIDATION_ERROR:
    "Some details were missing or invalid. Please try again.",
};

/**
 * Strip raw backend function identifiers and error codes from customer-facing text.
 */
function sanitizeCustomerSummaryText(text?: string | null): string {
  if (!text) return "";
  return text
    .replace(/\b(search_restaurants|get_menu|add_to_cart|view_cart|preview_order|place_order|track_order|cancel_order)\b/g, "this step")
    .replace(/\bconfirmation_id\b/gi, "confirmation")
    .replace(/\bhigh_value_confirmation_id\b/gi, "additional approval")
    .replace(/\bEXPLICIT_CONFIRMATION_REQUIRED\b/g, "waiting for confirmation")
    // Strip ALL_CAPS backend error codes (2+ leading letters), preserving catalogue IDs like R001/D0001.
    .replace(/\b[A-Z]{2,}[A-Z0-9_]{2,}\b/g, (token) =>
      ["INR", "ETA", "JAIN", "VEG", "EGG", "CART"].includes(token) ? token : ""
    )
    .replace(/\s{2,}/g, " ")
    .trim();
}

export function getCustomerEventSummary(ev: ToolEvent): string {
  if (ev.status === "running" || ev.status === "pending") {
    return "";
  }
  if (isAwaitingConfirmationEvent(ev)) {
    return "Approval required in checkout";
  }
  if (ev.status === "failed") {
    const code = ev.error?.code;
    if (code && ERROR_MESSAGES_BY_CODE[code]) {
      return ERROR_MESSAGES_BY_CODE[code];
    }
    return sanitizeCustomerSummaryText(ev.error?.message || ev.summary) || "Could not complete this step";
  }
  return sanitizeCustomerSummaryText(ev.summary);
}

export function getCustomerErrorMessage(code?: string | null, fallbackMessage?: string | null): string {
  if (code && ERROR_MESSAGES_BY_CODE[code]) {
    return ERROR_MESSAGES_BY_CODE[code];
  }
  return sanitizeCustomerSummaryText(fallbackMessage) || "Something went wrong. Please try again.";
}

/**
 * Redact sensitive keys and tokens even when dev-only diagnostics are explicitly enabled.
 */
export function redactDiagnosticArgs(args: Record<string, unknown> | undefined): Record<string, unknown> {
  if (!args) return {};
  const cleaned: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(args)) {
    if (SENSITIVE_DIAG_KEYS.has(k.toLowerCase())) continue;
    cleaned[k] = v;
  }
  return cleaned;
}
