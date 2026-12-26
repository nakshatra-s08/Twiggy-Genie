export type AuthMode = "login" | "signup";

export interface AuthFormValues {
  mode: AuthMode;
  email: string;
  password: string;
  fullName: string;
  city: string;
  budget: string;
  address: string;
}

const SIMPLE_EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;

export function getInitialAuthMode(pathname: string, search: string): AuthMode {
  const normalizedPath = pathname.replace(/\/+$/, "").toLowerCase();
  if (normalizedPath === "/signup" || normalizedPath === "/register") {
    return "signup";
  }
  const params = new URLSearchParams(search);
  const modeParam = params.get("mode")?.toLowerCase();
  if (modeParam === "signup" || modeParam === "register") {
    return "signup";
  }
  return "login";
}

export function validateAuthForm(values: AuthFormValues): string | null {
  const trimmedEmail = values.email.trim();
  const trimmedName = values.fullName.trim();
  const trimmedBudget = values.budget.trim();
  const trimmedAddress = values.address.trim();

  if (values.mode === "signup") {
    if (!trimmedName) {
      return "Please enter your full name.";
    }
    if (trimmedName.length > 150) {
      return "Full name must be 150 characters or fewer.";
    }
  }

  if (!trimmedEmail || !SIMPLE_EMAIL_RE.test(trimmedEmail)) {
    return "Please enter a valid email address.";
  }

  if (values.mode === "signup") {
    if (values.password.length < 8) {
      return "Password must be at least 8 characters long.";
    }
    if (values.password.length > 128) {
      return "Password must be 128 characters or fewer.";
    }
    if (trimmedBudget) {
      const parsed = Number(trimmedBudget);
      if (!Number.isFinite(parsed) || parsed <= 0) {
        return "Default budget must be a positive amount.";
      }
    }
    if (trimmedAddress.length > 500) {
      return "Delivery address must be 500 characters or fewer.";
    }
  } else {
    if (values.password.length < 1) {
      return "Please enter your password.";
    }
    if (values.password.length > 128) {
      return "Password must be 128 characters or fewer.";
    }
  }

  return null;
}

export function formatAuthError(
  err: unknown,
  fallback = "Unable to authenticate right now."
): string {
  if (err instanceof TypeError) {
    return "Unable to reach the server. Please check your connection and try again.";
  }

  if (err && typeof err === "object") {
    const apiErr = err as {
      code?: string;
      status?: number;
      message?: string;
      details?: unknown;
    };

    if (apiErr.status === 409 || apiErr.code === "CONFLICT") {
      return apiErr.message || "An account with this email already exists.";
    }

    if (apiErr.status === 429) {
      return apiErr.message || "Too many attempts. Please wait a moment and try again.";
    }

    if (apiErr.code === "VALIDATION_ERROR" && Array.isArray(apiErr.details) && apiErr.details.length > 0) {
      const first = apiErr.details[0] as { loc?: unknown[]; msg?: string };
      const rawMsg = typeof first?.msg === "string" ? first.msg : "";
      const field = Array.isArray(first?.loc) ? String(first.loc[first.loc.length - 1] ?? "") : "";
      const labels: Record<string, string> = {
        email: "Email",
        password: "Password",
        full_name: "Full name",
        city: "City",
        address: "Delivery address",
        default_budget: "Default budget",
      };
      const label = labels[field];
      if (rawMsg && label) {
        return `${label}: ${rawMsg}`;
      }
      if (rawMsg) {
        return rawMsg;
      }
    }

    if (typeof apiErr.message === "string" && apiErr.message.trim()) {
      return apiErr.message;
    }
  }

  return fallback;
}
