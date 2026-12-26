import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import {
  AlertCircle,
  LogOut,
  Menu,
  MessageSquarePlus,
  Moon,
  SendHorizontal,
  Settings2,
  ShoppingBag,
  Square,
  Sun,
  Trash2,
  X,
} from "lucide-react";
import { AuthScreen } from "./components/AuthScreen";
import { BrandMark } from "./components/BrandMark";
import { CartPanel } from "./components/CartPanel";
import { DeliveryDashboard } from "./components/DeliveryDashboard";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { MarkdownMessage } from "./components/MarkdownMessage";
import { OrderTrackingPage } from "./components/OrderTrackingPage";
import { ProfileModal } from "./components/ProfileModal";
import { RestaurantDashboard } from "./components/RestaurantDashboard";
import { ToolTimeline } from "./components/ToolTimeline";
import { api, ApiError, streamAgentMessage } from "./services/api";
import { getCustomerErrorMessage } from "./utils/customerCopy";
import { loadRazorpayCheckout } from "./utils/razorpay";
import type {
  AuthResponse,
  CartView,
  ChatMessage,
  ConfirmHighValueResponse,
  ConversationSummary,
  OrderPaymentUiState,
  OrderPreviewView,
  OrderView,
  ToolEvent,
  User,
  UserProfile,
} from "./types";

const TOKEN_KEY = "twiggy_genie_token";
const THEME_KEY = "twiggy_genie_theme";

const STARTER_PROMPTS = [
  "Find spicy vegetarian food under ₹300 that arrives in 30 minutes",
  "Show me Jain-friendly restaurants near me",
  "Check my cart and prepare a checkout preview",
  "Recommend highly rated desserts under ₹200",
];

function makeClientMsgId(): string {
  return `msg-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

export default function App() {
  const [token, setToken] = useState<string | null>(() => localStorage.getItem(TOKEN_KEY));
  const [pathname, setPathname] = useState<string>(() => window.location.pathname);
  const [user, setUser] = useState<User | null>(null);
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [bootstrapping, setBootstrapping] = useState<boolean>(!!token);

  const navigate = useCallback((nextPath: string) => {
    if (window.location.pathname !== nextPath) {
      window.history.pushState({}, "", nextPath);
    }
    setPathname(nextPath);
  }, []);

  useEffect(() => {
    const onPop = () => setPathname(window.location.pathname);
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  const [theme, setTheme] = useState<"light" | "dark">(() => {
    const saved = localStorage.getItem(THEME_KEY);
    if (saved === "light" || saved === "dark") return saved;
    return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  });

  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [activeConvId, setActiveConvId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [streamingText, setStreamingText] = useState("");
  const [streamingTools, setStreamingTools] = useState<ToolEvent[]>([]);
  const [chatError, setChatError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const chatEndRef = useRef<HTMLDivElement | null>(null);

  const [cart, setCart] = useState<CartView | null>(null);
  const [preview, setPreview] = useState<OrderPreviewView | null>(null);
  const [highValueApproval, setHighValueApproval] =
    useState<ConfirmHighValueResponse | null>(null);
  const [orders, setOrders] = useState<OrderView[]>([]);
  const [rightTab, setRightTab] = useState<"cart" | "orders">("cart");
  const [cartBusy, setCartBusy] = useState(false);
  const [busyOrderId, setBusyOrderId] = useState<string | null>(null);
  const [paymentStates, setPaymentStates] = useState<Record<string, OrderPaymentUiState>>({});
  const paymentLockRef = useRef<Set<string>>(new Set());
  const [cartError, setCartError] = useState<string | null>(null);

  const [showProfileModal, setShowProfileModal] = useState(false);
  const [mobileSidebarOpen, setMobileSidebarOpen] = useState(false);
  const [mobileCartOpen, setMobileCartOpen] = useState(false);

  // Apply theme token class to <html>
  useEffect(() => {
    const root = document.documentElement;
    if (theme === "dark") root.classList.add("dark");
    else root.classList.remove("dark");
    localStorage.setItem(THEME_KEY, theme);
  }, [theme]);

  // Keep chat scrolled to latest content
  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, streamingText, streamingTools]);

  const refreshCommerce = useCallback(async (authToken: string) => {
    try {
      const [cartData, ordersData] = await Promise.all([
        api.getCart(authToken),
        api.listOrders(authToken),
      ]);
      setCart(cartData);
      setOrders(ordersData.orders);
    } catch {
      // handled per-action
    }
  }, []);

  const refreshConversations = useCallback(async (authToken: string) => {
    const list = await api.listConversations(authToken);
    setConversations(list);
    return list;
  }, []);

  const loadConversation = useCallback(async (authToken: string, id: string) => {
    setChatError(null);
    const detail = await api.getConversation(authToken, id);
    setActiveConvId(detail.id);
    setMessages(detail.messages);
    setMobileSidebarOpen(false);
  }, []);

  // Bootstrap authenticated session
  useEffect(() => {
    if (!token) {
      setBootstrapping(false);
      return;
    }
    let cancelled = false;
    (async () => {
      try {
        const me = await api.me(token);
        if (cancelled) return;
        setUser(me.user);
        setProfile(me.profile);
        const [list] = await Promise.all([
          refreshConversations(token),
          refreshCommerce(token),
        ]);
        if (cancelled) return;
        if (list.length > 0) {
          await loadConversation(token, list[0].id);
        }
      } catch {
        if (cancelled) return;
        localStorage.removeItem(TOKEN_KEY);
        setToken(null);
        setUser(null);
        setProfile(null);
      } finally {
        if (!cancelled) setBootstrapping(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [token, refreshCommerce, refreshConversations, loadConversation]);

  const handleAuthenticated = async (auth: AuthResponse) => {
    localStorage.setItem(TOKEN_KEY, auth.access_token);
    setToken(auth.access_token);
    setUser(auth.user);
    setProfile(auth.profile);
    if (auth.user.role === "restaurant_operator") {
      navigate("/restaurant/dashboard");
    } else if (auth.user.role === "delivery_operator") {
      navigate("/delivery/dashboard");
    } else if (
      ["/signup", "/register"].includes(window.location.pathname.replace(/\/+$/, "").toLowerCase()) ||
      window.location.search.includes("mode=signup") ||
      window.location.search.includes("mode=register")
    ) {
      navigate("/");
    }
  };

  const handleLogout = () => {
    abortRef.current?.abort();
    localStorage.removeItem(TOKEN_KEY);
    setToken(null);
    setUser(null);
    setProfile(null);
    setConversations([]);
    setActiveConvId(null);
    setMessages([]);
    setCart(null);
    setPreview(null);
    setHighValueApproval(null);
    setOrders([]);
    setPaymentStates({});
    paymentLockRef.current.clear();
  };

  const handleNewConversation = async () => {
    if (!token) return;
    setChatError(null);
    try {
      const created = await api.createConversation(token);
      setActiveConvId(created.id);
      setMessages([]);
      await refreshConversations(token);
      setMobileSidebarOpen(false);
    } catch (err) {
      setChatError(err instanceof ApiError ? err.message : "Could not create conversation.");
    }
  };

  const handleDeleteConversation = async (id: string) => {
    if (!token) return;
    try {
      await api.deleteConversation(token, id);
      const updated = await refreshConversations(token);
      if (activeConvId === id) {
        if (updated.length > 0) {
          await loadConversation(token, updated[0].id);
        } else {
          setActiveConvId(null);
          setMessages([]);
        }
      }
    } catch (err) {
      setChatError(err instanceof ApiError ? err.message : "Could not delete conversation.");
    }
  };

  const clearPreviewState = () => {
    setPreview(null);
    setHighValueApproval(null);
  };

  const sendMessage = async (textOverride?: string) => {
    if (!token || streaming) return;
    const text = (textOverride ?? input).trim();
    if (!text) return;

    setChatError(null);
    setInput("");

    let convId = activeConvId;
    try {
      if (!convId) {
        const created = await api.createConversation(token, text.slice(0, 72));
        convId = created.id;
        setActiveConvId(created.id);
      }
    } catch (err) {
      setChatError(err instanceof ApiError ? err.message : "Failed to start conversation.");
      return;
    }

    const optimisticUser: ChatMessage = {
      id: makeClientMsgId(),
      conversation_id: convId,
      role: "user",
      content: text,
      tool_events: [],
      created_at: new Date().toISOString(),
    };
    setMessages((prev) => [...prev, optimisticUser]);
    setStreaming(true);
    setStreamingText("");
    setStreamingTools([]);

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      await streamAgentMessage(
        token,
        convId,
        text,
        optimisticUser.id,
        {
          onMessageDelta: ({ delta }) => {
            setStreamingText((prev) => prev + delta);
          },
          onToolStart: (ev) => {
            setStreamingTools((prev) => [...prev, { ...ev, status: "running" }]);
          },
          onToolResult: (ev) => {
            setStreamingTools((prev) =>
              prev.map((item) => (item.call_id === ev.call_id ? ev : item))
            );
          },
          onToolError: (ev) => {
            setStreamingTools((prev) =>
              prev.map((item) => (item.call_id === ev.call_id ? ev : item))
            );
          },
          onCartUpdated: ({ cart: updatedCart }) => {
            setCart(updatedCart);
            clearPreviewState();
          },
          onOrderPreview: ({ preview: nextPreview }) => {
            setPreview(nextPreview);
            setHighValueApproval(null);
            setRightTab("cart");
          },
          onOrderPlaced: ({ order }) => {
            setOrders((prev) => [order, ...prev.filter((o) => o.order_id !== order.order_id)]);
            clearPreviewState();
            setRightTab("orders");
            void refreshCommerce(token);
          },
          onOrderStatus: ({ order }) => {
            if (order) {
              setOrders((prev) =>
                prev.map((o) => (o.order_id === order.order_id ? order : o))
              );
            } else {
              void refreshCommerce(token);
            }
          },
          onMessageComplete: ({ message }) => {
            setMessages((prev) => [...prev, message]);
            setStreamingText("");
            setStreamingTools([]);
            void refreshConversations(token);
          },
          onError: (err) => {
            setChatError(getCustomerErrorMessage(err.code, err.message));
          },
        },
        controller.signal,
        highValueApproval?.high_value_confirmation_id ?? null
      );
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        setChatError(err instanceof ApiError ? err.message : "Streaming connection interrupted.");
      }
    } finally {
      setStreaming(false);
      abortRef.current = null;
      setStreamingText("");
      setStreamingTools([]);
      void refreshConversations(token);
    }
  };

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    void sendMessage();
  };

  // --- Direct Backend-Synced Commerce Handlers ---

  const handleQuickAddDish = async (dishId: string) => {
    if (!token) return;
    setCartError(null);
    setCartBusy(true);
    try {
      const updated = await api.addToCart(token, dishId, 1, false);
      setCart(updated);
      clearPreviewState();
      setRightTab("cart");
      setMobileCartOpen(true);
    } catch (err) {
      if (err instanceof ApiError && err.code === "DIFFERENT_RESTAURANT") {
        const confirmSwitch = window.confirm(
          `${err.message}\n\nReplace your current cart with this dish?`
        );
        if (confirmSwitch) {
          try {
            const replaced = await api.addToCart(token, dishId, 1, true);
            setCart(replaced);
            clearPreviewState();
            setRightTab("cart");
            setMobileCartOpen(true);
          } catch (retryErr) {
            setCartError(retryErr instanceof ApiError ? retryErr.message : "Failed to switch cart.");
          }
        }
      } else {
        setCartError(
          err instanceof ApiError
            ? getCustomerErrorMessage(err.code, err.message)
            : "Failed to add dish."
        );
      }
    } finally {
      setCartBusy(false);
    }
  };

  const handleUpdateQty = async (itemId: string, quantity: number) => {
    if (!token) return;
    setCartError(null);
    setCartBusy(true);
    try {
      const updated = await api.updateCartItem(token, itemId, quantity);
      setCart(updated);
      clearPreviewState();
    } catch (err) {
      setCartError(err instanceof ApiError ? err.message : "Failed to update quantity.");
    } finally {
      setCartBusy(false);
    }
  };

  const handleRemoveItem = async (itemId: string) => {
    if (!token) return;
    setCartError(null);
    setCartBusy(true);
    try {
      const updated = await api.removeCartItem(token, itemId);
      setCart(updated);
      clearPreviewState();
    } catch (err) {
      setCartError(err instanceof ApiError ? err.message : "Failed to remove item.");
    } finally {
      setCartBusy(false);
    }
  };

  const handleRequestPreview = async () => {
    if (!token) return;
    setCartError(null);
    setCartBusy(true);
    try {
      const p = await api.previewOrder(token);
      setPreview(p);
      setHighValueApproval(null);
    } catch (err) {
      setCartError(
        err instanceof ApiError
          ? getCustomerErrorMessage(err.code, err.message)
          : "Could not generate checkout preview."
      );
    } finally {
      setCartBusy(false);
    }
  };

  // SECURITY: Explicit user click on the high-value (> ₹2,000) approval card ONLY.
  const handleApproveHighValue = async () => {
    if (!token || !preview) return;
    setCartError(null);
    setCartBusy(true);
    try {
      const approval = await api.confirmHighValueOrder(
        token,
        preview.confirmation_id,
        Number(preview.total).toFixed(2)
      );
      setHighValueApproval(approval);
    } catch (err) {
      setCartError(
        err instanceof ApiError
          ? getCustomerErrorMessage(err.code, err.message)
          : "High-value approval failed."
      );
    } finally {
      setCartBusy(false);
    }
  };

  // Explicit final placement step.
  const handleConfirmPlaceOrder = async () => {
    if (!token || !preview) return;
    setCartError(null);
    setCartBusy(true);
    try {
      const placed = await api.placeOrder(
        token,
        preview.confirmation_id,
        highValueApproval?.high_value_confirmation_id ?? null
      );
      setOrders((prev) => [placed, ...prev]);
      clearPreviewState();
      const updatedCart = await api.getCart(token);
      setCart(updatedCart);
      setRightTab("orders");
    } catch (err) {
      setCartError(
        err instanceof ApiError
          ? getCustomerErrorMessage(err.code, err.message)
          : "Order placement failed."
      );
    } finally {
      setCartBusy(false);
    }
  };

  const setOrderPaymentUi = useCallback((orderId: string, state: OrderPaymentUiState) => {
    setPaymentStates((prev) => ({ ...prev, [orderId]: state }));
  }, []);

  const handlePayOrder = async (order: OrderView) => {
    if (!token || paymentLockRef.current.has(order.order_id)) return;
    paymentLockRef.current.add(order.order_id);
    setBusyOrderId(order.order_id);
    setCartError(null);
    setOrderPaymentUi(order.order_id, {
      phase: "initializing",
      message: "Preparing secure payment window...",
    });

    try {
      const paymentInit = await api.createPayment(token, order.order_id);
      await loadRazorpayCheckout();
      if (!window.Razorpay) {
        throw new Error("Payment window could not be opened.");
      }

      setOrderPaymentUi(order.order_id, {
        phase: "pending",
        message: "Complete payment in the Razorpay window.",
      });

      const checkout = new window.Razorpay({
        key: paymentInit.key_id,
        amount: paymentInit.amount_paise,
        currency: paymentInit.currency,
        name: "Twiggy Genie",
        description: `Order #${order.order_id.slice(0, 8)}`,
        order_id: paymentInit.gateway_order_id,
        prefill: {
          name: paymentInit.prefill?.name || undefined,
          email: paymentInit.prefill?.email || undefined,
        },
        theme: { color: "#C25934" },
        modal: {
          ondismiss: () => {
            paymentLockRef.current.delete(order.order_id);
            setBusyOrderId(null);
            setOrderPaymentUi(order.order_id, {
              phase: "dismissed",
              message: "Payment window closed before completion. You can retry anytime.",
            });
          },
        },
        handler: (response) => {
          void (async () => {
            setOrderPaymentUi(order.order_id, {
              phase: "verifying",
              message: "Verifying payment with the server...",
            });
            try {
              const verified = await api.verifyPayment(token, {
                payment_id: paymentInit.payment_id,
                razorpay_order_id: response.razorpay_order_id,
                razorpay_payment_id: response.razorpay_payment_id,
                razorpay_signature: response.razorpay_signature,
              });
              await refreshCommerce(token);
              if (verified.status === "CAPTURED" && verified.signature_verified) {
                setOrderPaymentUi(order.order_id, {
                  phase: "succeeded",
                  message: "Payment verified.",
                });
              } else if (verified.status === "AUTHORIZED") {
                setOrderPaymentUi(order.order_id, {
                  phase: "pending",
                  message: "Payment authorised and awaiting final capture.",
                });
              } else if (verified.status === "FAILED") {
                setOrderPaymentUi(order.order_id, {
                  phase: "failed",
                  message: "Payment failed. Please retry.",
                });
              } else {
                setOrderPaymentUi(order.order_id, {
                  phase: "pending",
                  message: "Payment is still being confirmed.",
                });
              }
            } catch (verifyErr) {
              setOrderPaymentUi(order.order_id, {
                phase: "verification_failed",
                message:
                  verifyErr instanceof ApiError
                    ? getCustomerErrorMessage(verifyErr.code, verifyErr.message)
                    : "Payment verification could not be completed. Please refresh or retry.",
              });
            } finally {
              paymentLockRef.current.delete(order.order_id);
              setBusyOrderId(null);
            }
          })();
        },
      });

      checkout.on("payment.failed", () => {
        paymentLockRef.current.delete(order.order_id);
        setBusyOrderId(null);
        setOrderPaymentUi(order.order_id, {
          phase: "failed",
          message: "Payment did not go through. You can retry safely.",
        });
      });

      checkout.open();
    } catch (err) {
      paymentLockRef.current.delete(order.order_id);
      setBusyOrderId(null);
      setOrderPaymentUi(order.order_id, {
        phase: "failed",
        message:
          err instanceof ApiError
            ? getCustomerErrorMessage(err.code, err.message)
            : "Could not start payment right now. Please try again.",
      });
    }
  };

  const handleCancelOrder = async (orderId: string) => {
    if (!token) return;
    setBusyOrderId(orderId);
    setCartError(null);
    try {
      await api.cancelOrder(token, orderId, "Cancelled by user");
      await refreshCommerce(token);
    } catch (err) {
      setCartError(err instanceof ApiError ? err.message : "Could not cancel order.");
    } finally {
      setBusyOrderId(null);
    }
  };

  const handleReorder = async (orderId: string) => {
    if (!token) return;
    setBusyOrderId(orderId);
    setCartError(null);
    try {
      const res = await api.reorderOrder(token, orderId);
      setCart(res.cart);
      clearPreviewState();
      setRightTab("cart");
      navigate("/");
      if (res.skipped_items.length > 0) {
        setCartError(
          `Added ${res.added_count} item(s). Skipped: ${res.skipped_items
            .map((s) => `${s.dish_name} (${s.reason})`)
            .join("; ")}`
        );
      }
    } catch (err) {
      setCartError(
        err instanceof ApiError
          ? getCustomerErrorMessage(err.code, err.message)
          : "Could not rebuild cart from past order."
      );
    } finally {
      setBusyOrderId(null);
    }
  };

  const handleAdvanceOrder = async (orderId: string) => {
    if (!token) return;
    setBusyOrderId(orderId);
    setCartError(null);
    try {
      const updated = await api.advanceOrder(token, orderId);
      setOrders((prev) => prev.map((o) => (o.order_id === updated.order_id ? updated : o)));
    } catch (err) {
      setCartError(
        err instanceof ApiError
          ? getCustomerErrorMessage(err.code, err.message)
          : "Could not advance order status."
      );
    } finally {
      setBusyOrderId(null);
    }
  };

  if (bootstrapping) {
    return (
      <div className="flex h-full items-center justify-center" style={{ backgroundColor: "var(--bg)" }}>
        <div className="flex items-center gap-2 text-sm" style={{ color: "var(--ink-muted)" }}>
          <BrandMark className="h-4 w-4" color="var(--ink-muted)" />
          <span>Loading Twiggy Genie</span>
        </div>
      </div>
    );
  }

  if (!token || !user || !profile) {
    return (
      <ErrorBoundary
        title="Sign-in screen ran into a problem"
        description="Reload to try signing in or creating your account again."
      >
        <AuthScreen onAuthenticated={handleAuthenticated} />
      </ErrorBoundary>
    );
  }

  if (pathname === "/restaurant/dashboard") {
    return (
      <RestaurantDashboard
        token={token}
        user={user}
        onNavigate={navigate}
        onLogout={handleLogout}
      />
    );
  }

  if (pathname === "/delivery/dashboard") {
    return (
      <DeliveryDashboard
        token={token}
        user={user}
        onNavigate={navigate}
        onLogout={handleLogout}
      />
    );
  }

  const trackingMatch = pathname.match(/^\/orders\/([^/]+)\/tracking$/);
  if (trackingMatch) {
    return (
      <OrderTrackingPage
        token={token}
        profile={profile}
        orderId={decodeURIComponent(trackingMatch[1])}
        onProfileUpdated={(updated) => {
          setProfile(updated);
          clearPreviewState();
        }}
        onBack={() => {
          setRightTab("orders");
          navigate("/");
        }}
        onReorder={(oid) => void handleReorder(oid)}
      />
    );
  }

  const cartItemCount = cart?.items.reduce((sum, i) => sum + i.quantity, 0) ?? 0;

  const sidebarContent = (
    <div
      className="flex h-full flex-col border-r"
      style={{ backgroundColor: "var(--bg-subtle)", borderColor: "var(--border)" }}
    >
      <div className="flex h-14 shrink-0 items-center justify-between border-b px-4" style={{ borderColor: "var(--border)" }}>
        <div className="flex items-center gap-2">
          <BrandMark className="h-5 w-5" color="var(--accent)" />
          <span
            className="text-lg font-medium leading-none"
            style={{ fontFamily: "var(--font-display)", color: "var(--ink)" }}
          >
            Twiggy Genie
          </span>
        </div>
        <button
          type="button"
          onClick={() => setMobileSidebarOpen(false)}
          aria-label="Close sidebar"
          className="rounded-lg p-2 lg:hidden"
          style={{ color: "var(--ink-secondary)" }}
        >
          <X className="h-4 w-4" strokeWidth={1.5} />
        </button>
      </div>

      <div className="px-4 pt-4">
        <button
          type="button"
          onClick={handleNewConversation}
          className="btn-press flex h-9 w-full items-center justify-center gap-2 rounded-lg border px-3 text-xs font-medium hover:bg-[var(--surface-hover)]"
          style={{
            backgroundColor: "var(--surface)",
            borderColor: "var(--border-strong)",
            color: "var(--ink)",
            boxShadow: "var(--highlight-inset)",
          }}
        >
          <MessageSquarePlus className="h-4 w-4" strokeWidth={1.5} aria-hidden="true" />
          New conversation
        </button>
      </div>

      <nav className="mt-6 flex-1 overflow-y-auto px-4" aria-label="Conversation history">
        <div
          className="mb-2 px-2 text-xs font-medium"
          style={{ color: "var(--ink-muted)" }}
        >
          History
        </div>
        {conversations.length === 0 ? (
          <p className="px-2 py-2 text-xs" style={{ color: "var(--ink-muted)" }}>
            No conversations yet
          </p>
        ) : (
          <ul className="space-y-1">
            {conversations.map((conv) => {
              const active = conv.id === activeConvId;
              return (
                <li
                  key={conv.id}
                  className="group flex h-9 items-center gap-1 rounded-lg px-2"
                  style={{
                    backgroundColor: active ? "var(--surface-hover)" : "transparent",
                    border: active ? "1px solid var(--border)" : "1px solid transparent",
                    boxShadow: active ? "var(--highlight-inset)" : "none",
                  }}
                >
                  <button
                    type="button"
                    onClick={() => void loadConversation(token, conv.id)}
                    className="min-w-0 flex-1 text-left"
                  >
                    <p
                      className="truncate text-xs font-medium"
                      style={{ color: active ? "var(--ink)" : "var(--ink-secondary)" }}
                    >
                      {conv.title}
                    </p>
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleDeleteConversation(conv.id)}
                    aria-label={`Delete conversation ${conv.title}`}
                    className="rounded p-1 opacity-0 transition-opacity group-hover:opacity-100 focus-visible:opacity-100"
                    style={{ color: "var(--ink-muted)" }}
                  >
                    <Trash2 className="h-3.5 w-3.5" strokeWidth={1.5} />
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </nav>

      <div className="space-y-2 border-t p-4" style={{ borderColor: "var(--border)" }}>
        <button
          type="button"
          onClick={() => setShowProfileModal(true)}
          className="flex w-full items-center justify-between gap-2 rounded-lg border px-3 py-2 text-left text-xs hover:bg-[var(--surface-hover)]"
          style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
        >
          <div className="min-w-0">
            <p className="truncate font-medium" style={{ color: "var(--ink)" }}>
              {user.full_name}
            </p>
            <p className="truncate text-xs capitalize" style={{ color: "var(--ink-muted)" }}>
              {profile.diet} · {profile.city}
              {profile.allergens.length > 0 ? ` · No ${profile.allergens.join(", ")}` : ""}
            </p>
          </div>
          <Settings2 className="h-4 w-4 shrink-0" strokeWidth={1.5} style={{ color: "var(--ink-muted)" }} />
        </button>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setTheme((prev) => (prev === "light" ? "dark" : "light"))}
            className="btn-press inline-flex h-8 flex-1 items-center justify-center gap-2 rounded-lg border text-xs font-medium hover:bg-[var(--surface-hover)]"
            style={{
              borderColor: "var(--border)",
              color: "var(--ink-secondary)",
              backgroundColor: "var(--surface)",
            }}
            aria-label="Toggle color theme"
          >
            {theme === "light" ? (
              <Moon className="h-3.5 w-3.5" strokeWidth={1.5} />
            ) : (
              <Sun className="h-3.5 w-3.5" strokeWidth={1.5} />
            )}
            {theme === "light" ? "Dark" : "Light"}
          </button>
          <button
            type="button"
            onClick={handleLogout}
            className="btn-press inline-flex h-8 flex-1 items-center justify-center gap-2 rounded-lg border text-xs font-medium hover:bg-[var(--surface-hover)]"
            style={{
              borderColor: "var(--border)",
              color: "var(--ink-secondary)",
              backgroundColor: "var(--surface)",
            }}
          >
            <LogOut className="h-3.5 w-3.5" strokeWidth={1.5} />
            Sign out
          </button>
        </div>
      </div>
    </div>
  );

  return (
    <div className="flex h-screen overflow-hidden" style={{ backgroundColor: "var(--bg)" }}>
      {/* Desktop Left Sidebar */}
      <div className="hidden w-64 shrink-0 lg:block">{sidebarContent}</div>

      {/* Mobile Left Drawer */}
      {mobileSidebarOpen && (
        <div
          className="fixed inset-0 z-40 flex bg-black/45 lg:hidden"
          onClick={(e) => e.target === e.currentTarget && setMobileSidebarOpen(false)}
        >
          <div className="w-64 max-w-[85vw]">{sidebarContent}</div>
        </div>
      )}

      {/* Main Chat Column */}
      <main className="flex min-w-0 flex-1 flex-col">
        <header
          className="flex h-14 shrink-0 items-center justify-between border-b px-4"
          style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
        >
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setMobileSidebarOpen(true)}
              aria-label="Open conversations"
              className="rounded-lg p-2 lg:hidden"
              style={{ color: "var(--ink-secondary)" }}
            >
              <Menu className="h-4 w-4" strokeWidth={1.5} />
            </button>
            <div>
              <h1 className="text-sm font-medium leading-tight" style={{ color: "var(--ink)" }}>
                Order desk
              </h1>
              <p className="text-xs capitalize tabular-nums" style={{ color: "var(--ink-muted)" }}>
                {profile.diet} · {profile.city}
                {profile.default_budget ? ` · Budget ₹${Number(profile.default_budget).toFixed(0)}` : ""}
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={() => setMobileCartOpen(true)}
            aria-label="Open cart drawer"
            className="btn-press inline-flex h-8 items-center gap-2 rounded-lg border px-3 text-xs font-medium lg:hidden"
            style={{ borderColor: "var(--border-strong)", color: "var(--ink)" }}
          >
            <ShoppingBag className="h-4 w-4" strokeWidth={1.5} />
            <span>Cart</span>
            {cartItemCount > 0 && (
              <span
                className="tabular-nums font-mono text-xs"
                style={{ color: "var(--ink-muted)" }}
              >
                ({cartItemCount})
              </span>
            )}
          </button>
        </header>

        {/* Scrollable Message Thread */}
        <div className="flex-1 overflow-y-auto px-6 py-6">
          <div className="mx-auto max-w-3xl space-y-6">
            {messages.length === 0 && !streaming && (
              <div className="py-12 text-center animate-fade-up">
                <div className="mb-4 flex justify-center">
                  <BrandMark className="h-8 w-8" color="var(--accent)" />
                </div>
                <h2
                  className="text-3xl font-normal"
                  style={{ fontFamily: "var(--font-display)", color: "var(--ink)" }}
                >
                  Order by preference, budget, and time
                </h2>
                <p
                  className="mx-auto mt-2 max-w-md text-sm"
                  style={{ color: "var(--ink-secondary)" }}
                >
                  Searches respect your dietary rules and excluded allergens. Nothing places until you approve the checkout preview.
                </p>

                <div className="mx-auto mt-8 grid max-w-xl gap-2 sm:grid-cols-2">
                  {STARTER_PROMPTS.map((prompt) => (
                    <button
                      key={prompt}
                      type="button"
                      onClick={() => void sendMessage(prompt)}
                      className="btn-press rounded-xl border px-4 py-3 text-left text-xs font-normal hover:bg-[var(--surface-hover)]"
                      style={{
                        backgroundColor: "var(--surface)",
                        borderColor: "var(--border)",
                        color: "var(--ink-secondary)",
                        boxShadow: "var(--shadow-sm)",
                      }}
                    >
                      {prompt}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {messages.map((msg) => (
              <div
                key={msg.id}
                className={`animate-fade-up flex ${msg.role === "user" ? "justify-end" : "justify-start"}`}
              >
                <div className={msg.role === "user" ? "max-w-[82%]" : "w-full"}>
                  {msg.role === "assistant" && msg.tool_events?.length > 0 && (
                    <ToolTimeline
                      events={msg.tool_events}
                      onQuickPrompt={(p) => void sendMessage(p)}
                      onQuickAddDish={(id) => void handleQuickAddDish(id)}
                    />
                  )}
                  <div
                    className="rounded-2xl border px-4 py-3 text-sm leading-relaxed"
                    style={
                      msg.role === "user"
                        ? {
                            backgroundColor: "var(--surface-hover)",
                            borderColor: "var(--border-strong)",
                            color: "var(--ink)",
                            boxShadow: "var(--highlight-inset)",
                          }
                        : {
                            backgroundColor: "var(--surface)",
                            color: "var(--ink)",
                            borderColor: "var(--border)",
                            boxShadow: "var(--shadow-sm)",
                          }
                    }
                  >
                    {msg.role === "assistant" ? (
                      <MarkdownMessage content={msg.content} />
                    ) : (
                      <span className="whitespace-pre-wrap">{msg.content}</span>
                    )}
                  </div>
                </div>
              </div>
            ))}

            {/* Active Streaming Turn */}
            {streaming && (
              <div className="w-full animate-fade-up" aria-live="polite">
                {streamingTools.length > 0 && (
                  <ToolTimeline
                    events={streamingTools}
                    onQuickPrompt={(p) => void sendMessage(p)}
                    onQuickAddDish={(id) => void handleQuickAddDish(id)}
                  />
                )}
                <div
                  className="rounded-2xl border px-4 py-3 text-sm leading-relaxed"
                  style={{
                    backgroundColor: "var(--surface)",
                    borderColor: "var(--border)",
                    color: "var(--ink)",
                  }}
                >
                  {streamingText ? (
                    <MarkdownMessage content={streamingText} />
                  ) : (
                    <span className="inline-flex items-center gap-1.5 text-xs" style={{ color: "var(--ink-muted)" }}>
                      <span>Thinking</span>
                      <span className="typing-dot h-1.5 w-1.5 rounded-full bg-current" />
                      <span className="typing-dot h-1.5 w-1.5 rounded-full bg-current" />
                      <span className="typing-dot h-1.5 w-1.5 rounded-full bg-current" />
                    </span>
                  )}
                </div>
              </div>
            )}

            {chatError && (
              <div
                role="alert"
                className="flex items-start gap-2 rounded-xl border px-4 py-3 text-xs"
                style={{
                  backgroundColor: "var(--danger-soft)",
                  borderColor: "var(--border)",
                  color: "var(--danger)",
                }}
              >
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" strokeWidth={1.5} aria-hidden="true" />
                <span>{chatError}</span>
              </div>
            )}

            <div ref={chatEndRef} />
          </div>
        </div>

        {/* Composer */}
        <div
          className="shrink-0 border-t px-6 py-3"
          style={{ backgroundColor: "var(--surface)", borderColor: "var(--border)" }}
        >
          <form onSubmit={handleSubmit} className="mx-auto flex max-w-3xl items-center gap-2">
            <input
              type="text"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              disabled={streaming}
              placeholder="Ask for a dish, cuisine, or budget"
              aria-label="Message Twiggy Genie"
              className="h-10 flex-1 rounded-lg border px-4 text-sm disabled:opacity-60"
              style={{
                backgroundColor: "var(--bg)",
                borderColor: "var(--border-strong)",
                color: "var(--ink)",
              }}
            />
            {streaming ? (
              <button
                type="button"
                onClick={() => abortRef.current?.abort()}
                aria-label="Stop generating"
                className="btn-press inline-flex h-10 items-center gap-2 rounded-lg border px-4 text-xs font-medium"
                style={{
                  borderColor: "var(--border-strong)",
                  backgroundColor: "var(--danger-soft)",
                  color: "var(--danger)",
                }}
              >
                <Square className="h-3.5 w-3.5 fill-current" strokeWidth={1.5} />
                Stop
              </button>
            ) : (
              <button
                type="submit"
                disabled={!input.trim()}
                aria-label="Send message"
                className="btn-press inline-flex h-10 items-center gap-2 rounded-lg px-4 text-xs font-medium disabled:opacity-40"
                style={{
                  backgroundColor: "var(--btn-primary-bg)",
                  color: "var(--btn-primary-ink)",
                }}
              >
                <SendHorizontal className="h-4 w-4" strokeWidth={1.5} />
                Send
              </button>
            )}
          </form>
        </div>
      </main>

      {/* Desktop Right Cart Panel */}
      <div className="hidden w-[352px] shrink-0 lg:block">
        <CartPanel
          activeTab={rightTab}
          onTabChange={setRightTab}
          cart={cart}
          preview={preview}
          highValueApproval={highValueApproval}
          orders={orders}
          busy={cartBusy}
          busyOrderId={busyOrderId}
          paymentStates={paymentStates}
          cartError={cartError}
          onUpdateQty={(id, qty) => void handleUpdateQty(id, qty)}
          onRemoveItem={(id) => void handleRemoveItem(id)}
          onRequestPreview={() => void handleRequestPreview()}
          onApproveHighValue={() => void handleApproveHighValue()}
          onConfirmPlaceOrder={() => void handleConfirmPlaceOrder()}
          onCancelPreview={clearPreviewState}
          onPayOrder={(order) => void handlePayOrder(order)}
          onTrackOrder={(id) => navigate(`/orders/${id}/tracking`)}
          onReorder={(id) => void handleReorder(id)}
          onCancelOrder={(id) => void handleCancelOrder(id)}
          onAdvanceOrder={(id) => void handleAdvanceOrder(id)}
        />
      </div>

      {/* Mobile Cart Drawer */}
      {mobileCartOpen && (
        <div
          className="fixed inset-0 z-40 flex justify-end bg-black/45 lg:hidden"
          onClick={(e) => e.target === e.currentTarget && setMobileCartOpen(false)}
        >
          <div className="w-[360px] max-w-[92vw]">
            <CartPanel
              activeTab={rightTab}
              onTabChange={setRightTab}
              cart={cart}
              preview={preview}
              highValueApproval={highValueApproval}
              orders={orders}
              busy={cartBusy}
              busyOrderId={busyOrderId}
              paymentStates={paymentStates}
              cartError={cartError}
              onUpdateQty={(id, qty) => void handleUpdateQty(id, qty)}
              onRemoveItem={(id) => void handleRemoveItem(id)}
              onRequestPreview={() => void handleRequestPreview()}
              onApproveHighValue={() => void handleApproveHighValue()}
              onConfirmPlaceOrder={() => void handleConfirmPlaceOrder()}
              onCancelPreview={clearPreviewState}
              onPayOrder={(order) => void handlePayOrder(order)}
              onTrackOrder={(id) => {
                setMobileCartOpen(false);
                navigate(`/orders/${id}/tracking`);
              }}
              onReorder={(id) => {
                setMobileCartOpen(false);
                void handleReorder(id);
              }}
              onCancelOrder={(id) => void handleCancelOrder(id)}
              onAdvanceOrder={(id) => void handleAdvanceOrder(id)}
              onCloseMobile={() => setMobileCartOpen(false)}
            />
          </div>
        </div>
      )}

      {showProfileModal && (
        <ProfileModal
          token={token}
          profile={profile}
          onSaved={(updated) => {
            setProfile(updated);
            clearPreviewState();
            void refreshCommerce(token);
          }}
          onClose={() => setShowProfileModal(false)}
        />
      )}
    </div>
  );
}
