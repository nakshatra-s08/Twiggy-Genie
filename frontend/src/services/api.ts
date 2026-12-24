import type {
  AuthResponse,
  CartView,
  ConfirmHighValueResponse,
  ConversationDetail,
  ConversationSummary,
  CreatePaymentResponse,
  DeliveryDashboardResponse,
  DeliveryView,
  DietType,
  OrderPreviewView,
  OrderTrackingSnapshot,
  OrderView,
  PaymentView,
  ReorderResult,
  RestaurantOrderCategory,
  RestaurantReadyResponse,
  SSEHandlers,
  User,
  UserProfile,
} from "../types";

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/$/, "") ?? "";

export class ApiError extends Error {
  code: string;
  status: number;
  details: unknown;

  constructor(message: string, status: number, code = "HTTP_ERROR", details: unknown = null) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

async function request<T>(
  path: string,
  token: string | null,
  init: RequestInit = {}
): Promise<T> {
  const headers = new Headers(init.headers);
  if (!headers.has("Content-Type") && init.body) {
    headers.set("Content-Type", "application/json");
  }
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  const resp = await fetch(`${API_BASE}${path}`, { ...init, headers });
  if (resp.status === 204) {
    return undefined as T;
  }

  const isJson = resp.headers.get("content-type")?.includes("application/json");
  const body = isJson ? await resp.json() : null;

  if (!resp.ok) {
    const err = body?.error;
    throw new ApiError(
      err?.message || `Request failed (${resp.status})`,
      resp.status,
      err?.code || "HTTP_ERROR",
      err?.details ?? null
    );
  }
  return body as T;
}

export const api = {
  // Auth
  signup: (payload: {
    email: string;
    password: string;
    full_name: string;
    city: string;
    diet: DietType;
    allergens: string[];
    address?: string | null;
    default_budget?: number | null;
  }) =>
    request<AuthResponse>("/api/auth/signup", null, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  login: (email: string, password: string) =>
    request<AuthResponse>("/api/auth/login", null, {
      method: "POST",
      body: JSON.stringify({ email, password }),
    }),

  me: (token: string) => request<{ user: User; profile: UserProfile }>("/api/auth/me", token),

  updateProfile: (
    token: string,
    payload: {
      full_name?: string;
      city?: string;
      address?: string | null;
      latitude?: number | null;
      longitude?: number | null;
      diet?: DietType;
      allergens?: string[];
      default_budget?: number | null;
    }
  ) =>
    request<UserProfile>("/api/profile", token, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),

  // Conversations
  listConversations: (token: string) =>
    request<ConversationSummary[]>("/api/agent/conversations", token),

  createConversation: (token: string, title?: string) =>
    request<ConversationDetail>("/api/agent/conversations", token, {
      method: "POST",
      body: JSON.stringify(title ? { title } : {}),
    }),

  getConversation: (token: string, id: string) =>
    request<ConversationDetail>(`/api/agent/conversations/${id}`, token),

  deleteConversation: (token: string, id: string) =>
    request<void>(`/api/agent/conversations/${id}`, token, { method: "DELETE" }),

  // Cart & Orders
  getCart: (token: string) => request<CartView>("/api/cart", token),

  addToCart: (token: string, dish_id: string, quantity = 1, replace_cart = false) =>
    request<CartView>("/api/cart/items", token, {
      method: "POST",
      body: JSON.stringify({ dish_id, quantity, replace_cart }),
    }),

  updateCartItem: (token: string, itemId: string, quantity: number) =>
    request<CartView>(`/api/cart/items/${itemId}`, token, {
      method: "PATCH",
      body: JSON.stringify({ quantity }),
    }),

  removeCartItem: (token: string, itemId: string) =>
    request<CartView>(`/api/cart/items/${itemId}`, token, { method: "DELETE" }),

  previewOrder: (token: string, maxBudget?: number) =>
    request<OrderPreviewView>("/api/orders/preview", token, {
      method: "POST",
      body: JSON.stringify(maxBudget ? { max_budget: maxBudget } : {}),
    }),

  // SECURITY: Invoke ONLY from explicit user interaction on the high-value approval card.
  confirmHighValueOrder: (token: string, confirmation_id: string, approved_total: string) =>
    request<ConfirmHighValueResponse>("/api/orders/confirm-high-value", token, {
      method: "POST",
      body: JSON.stringify({ confirmation_id, approved_total }),
    }),

  placeOrder: (
    token: string,
    confirmation_id: string,
    high_value_confirmation_id?: string | null
  ) =>
    request<OrderView>("/api/orders", token, {
      method: "POST",
      body: JSON.stringify({
        confirmation_id,
        ...(high_value_confirmation_id ? { high_value_confirmation_id } : {}),
      }),
    }),

  listOrders: (token: string) =>
    request<{ total: number; orders: OrderView[] }>("/api/orders", token),

  cancelOrder: (token: string, orderId: string, reason?: string) =>
    request<{ order_id: string; status: "CANCELLED"; cancelled_at: string; reason: string | null }>(
      `/api/orders/${orderId}/cancel`,
      token,
      {
        method: "POST",
        body: JSON.stringify(reason ? { reason } : {}),
      }
    ),

  advanceOrder: (token: string, orderId: string) =>
    request<OrderView>(`/api/orders/${orderId}/advance`, token, { method: "POST" }),

  // Payments (Phase 6 — Razorpay test mode; server owns amount, currency, and verification)
  createPayment: (token: string, order_id: string) =>
    request<CreatePaymentResponse>("/api/payments/create", token, {
      method: "POST",
      body: JSON.stringify({ order_id }),
    }),

  verifyPayment: (
    token: string,
    payload: {
      payment_id?: string;
      razorpay_order_id: string;
      razorpay_payment_id: string;
      razorpay_signature: string;
    }
  ) =>
    request<PaymentView>("/api/payments/verify", token, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  getPayment: (token: string, paymentId: string) =>
    request<PaymentView>(`/api/payments/${paymentId}`, token),

  // Restaurant operations (Phase 7 — requires restaurant_operator role)
  listRestaurantOrders: (token: string, category?: RestaurantOrderCategory) =>
    request<{ total: number; orders: OrderView[] }>(
      category ? `/api/restaurant/orders?category=${encodeURIComponent(category)}` : "/api/restaurant/orders",
      token
    ),

  acceptRestaurantOrder: (token: string, orderId: string) =>
    request<OrderView>(`/api/restaurant/orders/${orderId}/accept`, token, { method: "POST" }),

  rejectRestaurantOrder: (token: string, orderId: string, reason: string) =>
    request<OrderView>(`/api/restaurant/orders/${orderId}/reject`, token, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),

  prepareRestaurantOrder: (token: string, orderId: string) =>
    request<OrderView>(`/api/restaurant/orders/${orderId}/prepare`, token, { method: "POST" }),

  markRestaurantOrderReady: (token: string, orderId: string) =>
    request<RestaurantReadyResponse>(`/api/restaurant/orders/${orderId}/ready`, token, {
      method: "POST",
    }),

  // Delivery operations simulator (Phase 7 — requires delivery_operator role)
  getDeliveryDashboard: (token: string, opts?: { limit?: number; offset?: number }) => {
    const params = new URLSearchParams();
    if (opts?.limit !== undefined) params.set("limit", String(opts.limit));
    if (opts?.offset !== undefined) params.set("offset", String(opts.offset));
    const qs = params.toString();
    return request<DeliveryDashboardResponse>(`/api/deliveries${qs ? `?${qs}` : ""}`, token);
  },

  assignDelivery: (token: string, deliveryId: string, partnerId?: string) =>
    request<DeliveryView>(`/api/deliveries/${deliveryId}/assign`, token, {
      method: "POST",
      body: JSON.stringify(partnerId ? { partner_id: partnerId } : {}),
    }),

  pickupDelivery: (token: string, deliveryId: string) =>
    request<DeliveryView>(`/api/deliveries/${deliveryId}/pickup`, token, { method: "POST" }),

  startDelivery: (token: string, deliveryId: string) =>
    request<DeliveryView>(`/api/deliveries/${deliveryId}/start`, token, { method: "POST" }),

  advanceDeliveryLocation: (token: string, deliveryId: string) =>
    request<DeliveryView>(`/api/deliveries/${deliveryId}/advance-location`, token, {
      method: "POST",
    }),

  updateDeliveryLocation: (
    token: string,
    deliveryId: string,
    payload: {
      latitude: number;
      longitude: number;
      accuracy_meters?: number | null;
      source?: "gps" | "operator_reported" | "simulated";
    }
  ) =>
    request<DeliveryView>(`/api/deliveries/${deliveryId}/location`, token, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  stopDeliveryLocation: (token: string, deliveryId: string) =>
    request<DeliveryView>(`/api/deliveries/${deliveryId}/location/stop`, token, {
      method: "POST",
    }),

  completeDelivery: (token: string, deliveryId: string) =>
    request<DeliveryView>(`/api/deliveries/${deliveryId}/complete`, token, { method: "POST" }),

  // Customer live tracking & safe reorder (Phase 8)
  getOrderTracking: (token: string, orderId: string) =>
    request<OrderTrackingSnapshot>(`/api/orders/${orderId}/tracking`, token),

  reorderOrder: (token: string, orderId: string) =>
    request<ReorderResult>(`/api/orders/${orderId}/reorder`, token, { method: "POST" }),
};

export async function subscribeOrderTrackingStream(
  token: string,
  orderId: string,
  handlers: {
    onSnapshot: (snapshot: OrderTrackingSnapshot, eventId: string) => void;
    onConnectionChange?: (state: "connecting" | "live" | "reconnecting" | "closed") => void;
  },
  signal: AbortSignal
): Promise<void> {
  const seenEventIds = new Set<string>();
  let attempt = 0;

  while (!signal.aborted) {
    handlers.onConnectionChange?.(attempt === 0 ? "connecting" : "reconnecting");
    try {
      const resp = await fetch(`${API_BASE}/api/orders/${orderId}/events`, {
        method: "GET",
        headers: {
          Authorization: `Bearer ${token}`,
          Accept: "text/event-stream",
        },
        signal,
      });
      if (resp.status === 401 || resp.status === 403 || resp.status === 404) {
        handlers.onConnectionChange?.("closed");
        return;
      }
      if (!resp.ok || !resp.body) {
        throw new Error(`Stream unavailable (${resp.status})`);
      }

      attempt = 0;
      handlers.onConnectionChange?.("live");
      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let terminalReached = false;

      const handleFrame = (frame: string) => {
        let id = "";
        let eventName = "message";
        const dataLines: string[] = [];
        for (const line of frame.split("\n")) {
          if (line.startsWith(":")) continue;
          if (line.startsWith("id:")) id = line.slice(3).trim();
          else if (line.startsWith("event:")) eventName = line.slice(6).trim();
          else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
        }
        if (!dataLines.length) return;
        if (eventName !== "snapshot" && eventName !== "tracking") return;
        if (eventName === "tracking" && id && seenEventIds.has(id)) return;
        if (eventName === "tracking" && id) seenEventIds.add(id);
        try {
          const parsed = JSON.parse(dataLines.join("\n")) as OrderTrackingSnapshot;
          handlers.onSnapshot(parsed, id);
          if (["DELIVERED", "CANCELLED", "REJECTED"].includes(parsed.order_status)) {
            terminalReached = true;
          }
        } catch {
          // ignore malformed frame
        }
      };

      while (!signal.aborted) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let sep = buffer.indexOf("\n\n");
        while (sep !== -1) {
          const frame = buffer.slice(0, sep).trim();
          buffer = buffer.slice(sep + 2);
          if (frame) handleFrame(frame);
          sep = buffer.indexOf("\n\n");
        }
        if (terminalReached) {
          handlers.onConnectionChange?.("closed");
          return;
        }
      }
    } catch {
      if (signal.aborted) break;
    }

    if (signal.aborted) break;
    attempt += 1;
    const delayMs = Math.min(10000, 1000 * 2 ** Math.min(attempt - 1, 3));
    handlers.onConnectionChange?.("reconnecting");
    await new Promise((resolve) => {
      const timer = window.setTimeout(resolve, delayMs);
      signal.addEventListener("abort", () => {
        window.clearTimeout(timer);
        resolve(undefined);
      }, { once: true });
    });
  }
  handlers.onConnectionChange?.("closed");
}

export async function streamAgentMessage(
  token: string,
  conversationId: string,
  content: string,
  clientMessageId: string,
  handlers: SSEHandlers,
  signal?: AbortSignal,
  highValueConfirmationId?: string | null
): Promise<void> {
  const resp = await fetch(
    `${API_BASE}/api/agent/conversations/${conversationId}/messages/stream`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
        Accept: "text/event-stream",
      },
      body: JSON.stringify({
        content,
        client_message_id: clientMessageId,
        ...(highValueConfirmationId
          ? { high_value_confirmation_id: highValueConfirmationId }
          : {}),
      }),
      signal,
    }
  );

  if (!resp.ok) {
    let message = `Stream failed (${resp.status})`;
    let code = "STREAM_ERROR";
    try {
      const json = await resp.json();
      message = json?.error?.message || message;
      code = json?.error?.code || code;
    } catch {
      // ignore non-JSON body
    }
    throw new ApiError(message, resp.status, code);
  }

  if (!resp.body) {
    throw new ApiError("Missing streaming response body", 500, "STREAM_ERROR");
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  const dispatch = (rawEvent: string) => {
    let eventName = "message";
    const dataLines: string[] = [];
    for (const line of rawEvent.split("\n")) {
      if (line.startsWith("event:")) {
        eventName = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trim());
      }
    }
    if (!dataLines.length) return;
    let parsed: unknown;
    try {
      parsed = JSON.parse(dataLines.join("\n"));
    } catch {
      return;
    }

    switch (eventName) {
      case "message_start":
        handlers.onMessageStart?.(parsed as never);
        break;
      case "message_delta":
        handlers.onMessageDelta?.(parsed as never);
        break;
      case "tool_start":
        handlers.onToolStart?.(parsed as never);
        break;
      case "tool_result":
        handlers.onToolResult?.(parsed as never);
        break;
      case "tool_error":
        handlers.onToolError?.(parsed as never);
        break;
      case "cart_updated":
        handlers.onCartUpdated?.(parsed as never);
        break;
      case "order_preview":
        handlers.onOrderPreview?.(parsed as never);
        break;
      case "approval_required":
        handlers.onApprovalRequired?.(parsed as never);
        break;
      case "order_placed":
        handlers.onOrderPlaced?.(parsed as never);
        break;
      case "order_status":
        handlers.onOrderStatus?.(parsed as never);
        break;
      case "message_complete":
        handlers.onMessageComplete?.(parsed as never);
        break;
      case "error":
        handlers.onError?.(parsed as never);
        break;
      default:
        break;
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let separatorIdx = buffer.indexOf("\n\n");
    while (separatorIdx !== -1) {
      const frame = buffer.slice(0, separatorIdx).trim();
      buffer = buffer.slice(separatorIdx + 2);
      if (frame) dispatch(frame);
      separatorIdx = buffer.indexOf("\n\n");
    }
  }
  const trailing = buffer.trim();
  if (trailing) dispatch(trailing);
}
