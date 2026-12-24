export type DietType = "veg" | "nonveg" | "jain" | "eggetarian";
export type VegType = "veg" | "egg" | "nonveg";
export type UserRole = "customer" | "restaurant_operator" | "delivery_operator";
export type OrderStatus =
  | "PLACED"
  | "ACCEPTED"
  | "PREPARING"
  | "READY_FOR_PICKUP"
  | "OUT_FOR_DELIVERY"
  | "DELIVERED"
  | "REJECTED"
  | "CANCELLED";
export type PartnerStatus = "AVAILABLE" | "ASSIGNED" | "ON_DELIVERY" | "OFFLINE";
export type PartnerVehicle = "bicycle" | "scooter" | "ev_bike" | "motorcycle";
export type DeliveryStatus =
  | "PENDING_ASSIGNMENT"
  | "ASSIGNED"
  | "PICKED_UP"
  | "IN_TRANSIT"
  | "DELIVERED"
  | "CANCELLED";
export type RestaurantOrderCategory =
  | "new"
  | "preparing"
  | "ready"
  | "completed"
  | "rejected";
export type PaymentStatus =
  | "CREATED"
  | "PENDING"
  | "AUTHORIZED"
  | "CAPTURED"
  | "FAILED"
  | "REFUNDED";
export type RefundStatus = "PENDING" | "PROCESSING" | "COMPLETED" | "FAILED";

export interface User {
  id: string;
  email: string;
  full_name: string;
  role?: UserRole;
  restaurant_id?: string | null;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface UserProfile {
  id: string;
  user_id: string;
  full_name: string | null;
  diet: DietType;
  allergens: string[];
  city: string;
  address: string | null;
  latitude: number | null;
  longitude: number | null;
  default_budget: string | null;
  created_at: string;
  updated_at: string;
}

export interface AuthResponse {
  access_token: string;
  token_type: "bearer";
  user: User;
  profile: UserProfile;
}

export interface RestaurantSummary {
  id: string;
  name: string;
  display_name?: string | null;
  city: string;
  cuisine: string;
  description: string;
  description_flagged_untrusted: boolean;
  rating: string;
  open_hours: string;
  is_open: boolean;
  price_band: number;
  distance_km: string | null;
  min_prep_minutes?: number | null;
  travel_minutes?: number | null;
  eta_minutes: number | null;
  eta_is_approximate: boolean | null;
  eta_note: string | null;
  matching_dish_count: number | null;
}

export interface DishSummary {
  id: string;
  restaurant_id: string;
  name: string;
  veg_type: VegType;
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[];
  price: string;
  prep_minutes: number;
  travel_minutes?: number | null;
  eta_minutes?: number | null;
  eta_is_approximate?: boolean | null;
  eta_note?: string | null;
  meets_max_eta?: boolean | null;
  rating: string;
  eligible: boolean;
  ineligibility_reasons: string[];
}

export interface CartItemView {
  item_id: string;
  dish_id: string;
  dish_name: string;
  veg_type: VegType;
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[];
  prep_minutes: number;
  quantity: number;
  unit_price: string;
  line_total: string;
  eligible: boolean;
  ineligibility_reasons: string[];
}

export interface CartView {
  cart_id: string | null;
  restaurant: RestaurantSummary | null;
  items: CartItemView[];
  subtotal: string;
  delivery_fee: string;
  total: string;
  currency: string;
  eta_minutes: number | null;
  eta_is_approximate: boolean | null;
  eta_note: string | null;
  warnings: string[];
}

export interface OrderPreviewView {
  confirmation_id: string;
  expires_at: string;
  restaurant: RestaurantSummary;
  items: CartItemView[];
  subtotal: string;
  delivery_fee: string;
  total: string;
  currency: string;
  distance_km: string;
  eta_minutes: number;
  eta_is_approximate: boolean;
  eta_note: string;
  delivery_address: string;
  delivery_city: string;
  requires_high_value_confirmation: boolean;
  high_value_threshold: string;
  warnings: string[];
}

export interface ConfirmHighValueResponse {
  confirmation_id: string;
  high_value_confirmation_id: string;
  approved_total: string;
  currency: string;
  expires_at: string;
  message: string;
}

export interface OrderItemView {
  id: string;
  dish_id: string | null;
  dish_name_snapshot: string;
  unit_price_snapshot: string;
  quantity: number;
  line_total: string;
  veg_type_snapshot: VegType;
  jain_friendly_snapshot: boolean;
  allergens_snapshot: string[];
}

export interface OrderTimelineStep {
  status: OrderStatus;
  reached: boolean;
}

export interface OrderView {
  order_id: string;
  restaurant_id: string;
  restaurant_name: string;
  status: OrderStatus;
  subtotal: string;
  delivery_fee: string;
  total: string;
  currency: string;
  distance_km: string;
  eta_minutes: number;
  eta_is_approximate: boolean;
  eta_note: string;
  delivery_address: string;
  delivery_city: string;
  can_cancel: boolean;
  timeline: OrderTimelineStep[];
  items: OrderItemView[];
  status_updated_at: string;
  cancelled_at: string | null;
  cancel_reason: string | null;
  rejected_at?: string | null;
  rejection_reason?: string | null;
  created_at: string;
  payment_id?: string | null;
  payment_status?: PaymentStatus | null;
  is_paid?: boolean;
  refund_id?: string | null;
  refund_status?: RefundStatus | null;
  refund_amount?: string | null;
  refund_failure_reason?: string | null;
  delivery_id?: string | null;
  delivery_status?: DeliveryStatus | null;
  delivery_partner_name?: string | null;
  delivery_partner_vehicle?: PartnerVehicle | null;
}

export interface DeliveryPartnerView {
  id: string;
  name: string;
  phone: string;
  vehicle_type: PartnerVehicle;
  city: string;
  status: PartnerStatus;
  current_latitude: number;
  current_longitude: number;
  is_demo: boolean;
  updated_at: string;
}

export interface DeliveryView {
  id: string;
  order_id: string;
  restaurant_id: string | null;
  restaurant_name: string | null;
  order_status: string | null;
  delivery_city: string | null;
  delivery_address: string | null;
  delivery_partner_id: string | null;
  partner: DeliveryPartnerView | null;
  status: DeliveryStatus;
  pickup_latitude: number;
  pickup_longitude: number;
  destination_latitude: number;
  destination_longitude: number;
  distance_km: string | null;
  estimated_delivery_time: string | null;
  progress_percent?: number;
  assigned_at: string | null;
  picked_up_at: string | null;
  in_transit_at: string | null;
  delivered_at: string | null;
  is_demo: boolean;
  created_at: string;
  updated_at: string;
}

export interface TrackingTimelineStep {
  key: string;
  label: string;
  state: "completed" | "current" | "pending" | "terminal";
  timestamp: string | null;
}

export interface OrderTrackingSnapshot {
  order_id: string;
  restaurant_id: string;
  restaurant_name: string;
  order_status: OrderStatus;
  payment_status: PaymentStatus | null;
  is_paid: boolean;
  refund_id?: string | null;
  refund_status?: RefundStatus | null;
  refund_amount?: string | null;
  subtotal: string;
  delivery_fee: string;
  total: string;
  currency: string;
  created_at: string;
  updated_at: string;
  cancellation_reason: string | null;
  rejection_reason: string | null;
  items: OrderItemView[];
  delivery_id: string | null;
  delivery_status: DeliveryStatus | null;
  partner_name: string | null;
  partner_vehicle: PartnerVehicle | null;
  pickup_latitude: number;
  pickup_longitude: number;
  destination_latitude: number;
  destination_longitude: number;
  destination_address?: string | null;
  destination_is_approximate?: boolean;
  simulated_latitude: number | null;
  simulated_longitude: number | null;
  route_waypoints?: [number, number][];
  progress_percent: number;
  remaining_distance_km: string | null;
  eta_min_minutes: number | null;
  eta_max_minutes: number | null;
  eta_label: string;
  estimated_delivery_time: string | null;
  timeline: TrackingTimelineStep[];
  timeline_is_legacy?: boolean;
  is_demo: boolean;
  is_live_gps?: boolean;
  location_source?: "simulated" | "operator_reported";
  location_stale?: boolean;
  location_accuracy_meters?: number | null;
  location_updated_at?: string | null;
  tracking_mode_label?: string;
  simulation_disclosure: string;
}

export interface ReorderResult {
  cart: CartView;
  added_count: number;
  skipped_items: { dish_id: string | null; dish_name: string; reason: string }[];
}

export interface RestaurantReadyResponse {
  order: OrderView;
  delivery: DeliveryView;
  assignment_pending: boolean;
  message: string;
}

export interface DeliveryDashboardResponse {
  partners: DeliveryPartnerView[];
  deliveries: DeliveryView[];
  pending_assignments: DeliveryView[];
  active_deliveries: DeliveryView[];
  completed_deliveries: DeliveryView[];
  total_partners?: number;
  total_deliveries?: number;
  limit?: number;
  offset?: number;
  has_more?: boolean;
  is_demo: boolean;
}

export interface CreatePaymentResponse {
  payment_id: string;
  order_id: string;
  gateway: string;
  gateway_order_id: string;
  key_id: string;
  amount: string;
  amount_paise: number;
  currency: string;
  status: PaymentStatus;
  prefill?: { name?: string | null; email?: string | null } | null;
  reused: boolean;
}

export interface PaymentView {
  id: string;
  order_id: string;
  gateway: string;
  gateway_order_id: string;
  gateway_payment_id: string | null;
  amount: string;
  currency: string;
  status: PaymentStatus;
  signature_verified: boolean;
  failure_reason: string | null;
  order_status: string | null;
  refund_id?: string | null;
  refund_status?: RefundStatus | null;
  refund_amount?: string | null;
  refund_failure_reason?: string | null;
  created_at: string;
  updated_at: string;
}

export type OrderPaymentUiPhase =
  | "idle"
  | "initializing"
  | "pending"
  | "verifying"
  | "verification_failed"
  | "failed"
  | "dismissed"
  | "succeeded";

export interface OrderPaymentUiState {
  phase: OrderPaymentUiPhase;
  message?: string | null;
}

export type ToolStatus = "pending" | "running" | "completed" | "failed";

export interface ToolEvent {
  call_id: string;
  name: string;
  label: string;
  status: ToolStatus;
  args: Record<string, unknown>;
  summary?: string | null;
  data?: Record<string, unknown> | null;
  error?: { code: string; message: string; details?: unknown } | null;
}

export interface ChatMessage {
  id: string;
  conversation_id: string;
  role: "user" | "assistant";
  content: string;
  tool_events: ToolEvent[];
  created_at: string;
}

export interface ConversationSummary {
  id: string;
  title: string;
  message_count: number;
  last_message_preview: string | null;
  created_at: string;
  updated_at: string;
}

export interface ConversationDetail {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  messages: ChatMessage[];
}

export interface SSEHandlers {
  onMessageStart?: (data: { conversation_id: string; message_id: string }) => void;
  onMessageDelta?: (data: { delta: string }) => void;
  onToolStart?: (data: ToolEvent) => void;
  onToolResult?: (data: ToolEvent) => void;
  onToolError?: (data: ToolEvent) => void;
  onCartUpdated?: (data: { cart: CartView }) => void;
  onOrderPreview?: (data: { preview: OrderPreviewView }) => void;
  onApprovalRequired?: (data: {
    confirmation_id: string;
    total: string;
    requires_high_value_confirmation: boolean;
    expires_at: string;
  }) => void;
  onOrderPlaced?: (data: { order: OrderView }) => void;
  onOrderStatus?: (data: { order_id: string; status: OrderStatus; order?: OrderView }) => void;
  onMessageComplete?: (data: { conversation_id: string; message: ChatMessage }) => void;
  onError?: (data: { code: string; message: string }) => void;
}
