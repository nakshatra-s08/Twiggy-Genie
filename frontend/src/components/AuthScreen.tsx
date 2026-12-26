import { useEffect, useRef, useState, type FormEvent } from "react";
import { AlertCircle, Eye, EyeOff } from "lucide-react";
import { api } from "../services/api";
import type { AuthResponse, DietType } from "../types";
import {
  formatAuthError,
  getInitialAuthMode,
  validateAuthForm,
  type AuthMode,
} from "../utils/authValidation";
import { BrandMark } from "./BrandMark";

const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const ALLERGENS = ["peanut", "dairy", "gluten", "soy", "tree_nut", "egg", "shellfish"];
const DIETS: { value: DietType; label: string }[] = [
  { value: "veg", label: "Vegetarian" },
  { value: "eggetarian", label: "Eggetarian" },
  { value: "jain", label: "Jain" },
  { value: "nonveg", label: "Non-veg" },
];

export function AuthScreen({ onAuthenticated }: { onAuthenticated: (auth: AuthResponse) => void }) {
  const [mode, setMode] = useState<AuthMode>(() =>
    getInitialAuthMode(window.location.pathname, window.location.search)
  );
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [fullName, setFullName] = useState("");
  const [city, setCity] = useState("Bengaluru");
  const [diet, setDiet] = useState<DietType>("veg");
  const [allergens, setAllergens] = useState<string[]>([]);
  const [budget, setBudget] = useState("500");
  const [address, setAddress] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const submittingRef = useRef(false);

  useEffect(() => {
    const syncModeFromUrl = () => {
      setMode(getInitialAuthMode(window.location.pathname, window.location.search));
      setError(null);
    };
    window.addEventListener("popstate", syncModeFromUrl);
    return () => window.removeEventListener("popstate", syncModeFromUrl);
  }, []);

  const switchMode = (nextMode: AuthMode) => {
    setMode(nextMode);
    setError(null);
    setShowPassword(false);
    const url = new URL(window.location.href);
    if (nextMode === "signup") {
      if (!["/signup", "/register"].includes(url.pathname.replace(/\/+$/, "").toLowerCase())) {
        url.searchParams.set("mode", "signup");
      }
    } else {
      url.searchParams.delete("mode");
      if (["/signup", "/register"].includes(url.pathname.replace(/\/+$/, "").toLowerCase())) {
        url.pathname = "/";
      }
    }
    window.history.replaceState({}, "", `${url.pathname}${url.search}${url.hash}`);
  };

  const toggleAllergen = (item: string) => {
    setAllergens((prev) =>
      prev.includes(item) ? prev.filter((a) => a !== item) : [...prev, item]
    );
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (submittingRef.current) return;

    const validationError = validateAuthForm({
      mode,
      email,
      password,
      fullName,
      city,
      budget,
      address,
    });
    if (validationError) {
      setError(validationError);
      return;
    }

    submittingRef.current = true;
    setError(null);
    setLoading(true);
    try {
      if (mode === "login") {
        const res = await api.login(email.trim(), password);
        onAuthenticated(res);
      } else {
        const parsedBudget = budget.trim() ? Number(budget) : null;
        const res = await api.signup({
          email: email.trim(),
          password,
          full_name: fullName.trim(),
          city,
          diet,
          allergens,
          address: address.trim() || null,
          default_budget: parsedBudget && parsedBudget > 0 ? parsedBudget : null,
        });
        onAuthenticated(res);
      }
    } catch (err) {
      setError(formatAuthError(err));
    } finally {
      submittingRef.current = false;
      setLoading(false);
    }
  };

  // On Create Account, opt out of browser address/email-alias autofill popups to avoid
  // triggering Brave 158's CrBrowserMain EXC_BREAKPOINT/SIGTRAP crash in affected profiles.
  const isSignup = mode === "signup";
  const autofillGuardProps = isSignup
    ? {
        autoComplete: "off" as const,
        "data-lpignore": "true",
        "data-1p-ignore": "true",
        "data-bwignore": "true",
        "data-form-type": "other",
      }
    : {};

  return (
    <div
      className="flex min-h-screen flex-col items-center justify-center px-4 py-10"
      style={{ backgroundColor: "var(--bg)" }}
    >
      <div className="w-full max-w-md animate-fade-up">
        <div className="mb-8 text-center">
          <div className="mb-3 flex justify-center">
            <BrandMark className="h-7 w-7" color="var(--accent)" />
          </div>
          <h1
            className="text-3xl font-normal"
            style={{ fontFamily: "var(--font-display)", color: "var(--ink)" }}
          >
            Twiggy Genie
          </h1>
          <p className="mt-2 text-sm" style={{ color: "var(--ink-secondary)" }}>
            Order food with dietary, allergen, and checkout checks enforced server-side
          </p>
        </div>

        <div
          className="rounded-2xl border p-6"
          style={{
            backgroundColor: "var(--surface)",
            borderColor: "var(--border)",
            boxShadow: "var(--shadow-md)",
          }}
        >
          <div
            className="mb-5 grid grid-cols-2 rounded-lg p-1"
            style={{ backgroundColor: "var(--bg-subtle)" }}
            role="tablist"
            aria-label="Authentication mode"
          >
            {(["login", "signup"] as const).map((tab) => (
              <button
                key={tab}
                type="button"
                role="tab"
                aria-selected={mode === tab}
                onClick={() => switchMode(tab)}
                className="rounded-md py-2 text-sm font-medium transition-colors"
                style={{
                  backgroundColor: mode === tab ? "var(--surface)" : "transparent",
                  color: mode === tab ? "var(--ink)" : "var(--ink-muted)",
                  boxShadow: mode === tab ? "var(--shadow-sm)" : "none",
                }}
              >
                {tab === "login" ? "Sign in" : "Create account"}
              </button>
            ))}
          </div>

          {error && (
            <div
              role="alert"
              className="mb-4 flex items-start gap-2 rounded-lg border px-3 py-2.5 text-sm"
              style={{
                backgroundColor: "var(--danger-soft)",
                borderColor: "var(--danger)",
                color: "var(--danger)",
              }}
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{error}</span>
            </div>
          )}

          <form
            onSubmit={handleSubmit}
            noValidate
            autoComplete={isSignup ? "off" : "on"}
            className="space-y-4"
          >
            {isSignup && (
              <div>
                <label
                  htmlFor="auth-full-name"
                  className="mb-1 block text-xs font-medium"
                  style={{ color: "var(--ink-secondary)" }}
                >
                  Full name
                </label>
                <input
                  id="auth-full-name"
                  name="full_name"
                  type="text"
                  required
                  maxLength={150}
                  {...autofillGuardProps}
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  placeholder="Aarav Mehta"
                  className="w-full rounded-lg border px-3 py-2 text-sm"
                  style={{
                    backgroundColor: "var(--bg)",
                    borderColor: "var(--border)",
                    color: "var(--ink)",
                  }}
                />
              </div>
            )}

            <div>
              <label
                htmlFor="auth-email"
                className="mb-1 block text-xs font-medium"
                style={{ color: "var(--ink-secondary)" }}
              >
                Email
              </label>
              <input
                id="auth-email"
                name="email"
                type="email"
                required
                inputMode="email"
                autoComplete={isSignup ? "off" : "email"}
                spellCheck={false}
                autoCapitalize="none"
                {...(isSignup ? autofillGuardProps : {})}
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@example.com"
                className="w-full rounded-lg border px-3 py-2 text-sm"
                style={{
                  backgroundColor: "var(--bg)",
                  borderColor: "var(--border)",
                  color: "var(--ink)",
                }}
              />
            </div>

            <div>
              <label
                htmlFor="auth-password"
                className="mb-1 block text-xs font-medium"
                style={{ color: "var(--ink-secondary)" }}
              >
                Password
              </label>
              <div className="relative">
                <input
                  id="auth-password"
                  name="password"
                  type={showPassword ? "text" : "password"}
                  required
                  minLength={isSignup ? 8 : 1}
                  maxLength={128}
                  autoComplete={isSignup ? "off" : "current-password"}
                  {...(isSignup ? autofillGuardProps : {})}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder={isSignup ? "At least 8 characters" : "••••••••"}
                  className="w-full rounded-lg border py-2 pl-3 pr-10 text-sm"
                  style={{
                    backgroundColor: "var(--bg)",
                    borderColor: "var(--border)",
                    color: "var(--ink)",
                  }}
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((prev) => !prev)}
                  aria-label={showPassword ? "Hide password" : "Show password"}
                  aria-pressed={showPassword}
                  className="absolute inset-y-0 right-0 flex items-center px-3"
                  style={{ color: "var(--ink-muted)" }}
                >
                  {showPassword ? (
                    <EyeOff className="h-4 w-4" strokeWidth={1.5} aria-hidden="true" />
                  ) : (
                    <Eye className="h-4 w-4" strokeWidth={1.5} aria-hidden="true" />
                  )}
                </button>
              </div>
            </div>

            {isSignup && (
              <>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label
                      htmlFor="auth-city"
                      className="mb-1 block text-xs font-medium"
                      style={{ color: "var(--ink-secondary)" }}
                    >
                      City
                    </label>
                    <select
                      id="auth-city"
                      name="city"
                      autoComplete="off"
                      value={city}
                      onChange={(e) => setCity(e.target.value)}
                      className="w-full rounded-lg border px-3 py-2 text-sm"
                      style={{
                        backgroundColor: "var(--bg)",
                        borderColor: "var(--border)",
                        color: "var(--ink)",
                      }}
                    >
                      {CITIES.map((c) => (
                        <option key={c} value={c}>
                          {c}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label
                      htmlFor="auth-budget"
                      className="mb-1 block text-xs font-medium"
                      style={{ color: "var(--ink-secondary)" }}
                    >
                      Default budget (₹)
                    </label>
                    <input
                      id="auth-budget"
                      name="default_budget"
                      type="number"
                      min="1"
                      step="any"
                      {...autofillGuardProps}
                      value={budget}
                      onChange={(e) => setBudget(e.target.value)}
                      placeholder="500"
                      className="tabular-nums w-full rounded-lg border px-3 py-2 text-sm"
                      style={{
                        backgroundColor: "var(--bg)",
                        borderColor: "var(--border)",
                        color: "var(--ink)",
                      }}
                    />
                  </div>
                </div>

                <div>
                  <span className="mb-1.5 block text-xs font-medium" style={{ color: "var(--ink-secondary)" }}>
                    Dietary preference
                  </span>
                  <div className="grid grid-cols-2 gap-2">
                    {DIETS.map((d) => (
                      <button
                        key={d.value}
                        type="button"
                        onClick={() => setDiet(d.value)}
                        className="rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors"
                        style={{
                          backgroundColor: diet === d.value ? "var(--accent-soft)" : "var(--bg)",
                          borderColor: diet === d.value ? "var(--accent)" : "var(--border)",
                          color: diet === d.value ? "var(--accent)" : "var(--ink-secondary)",
                        }}
                      >
                        {d.label}
                      </button>
                    ))}
                  </div>
                </div>

                <div>
                  <span className="mb-1.5 block text-xs font-medium" style={{ color: "var(--ink-secondary)" }}>
                    Allergens to exclude
                  </span>
                  <div className="flex flex-wrap gap-2">
                    {ALLERGENS.map((a) => {
                      const active = allergens.includes(a);
                      return (
                        <button
                          key={a}
                          type="button"
                          onClick={() => toggleAllergen(a)}
                          className="rounded-[6px] border px-3 py-1 text-xs capitalize"
                          style={{
                            backgroundColor: active ? "var(--danger-soft)" : "var(--bg)",
                            borderColor: active ? "var(--border-strong)" : "var(--border)",
                            color: active ? "var(--danger)" : "var(--ink-secondary)",
                          }}
                        >
                          {a.replace("_", " ")}
                        </button>
                      );
                    })}
                  </div>
                </div>

                <div>
                  <label
                    htmlFor="auth-address"
                    className="mb-1 block text-xs font-medium"
                    style={{ color: "var(--ink-secondary)" }}
                  >
                    Delivery address (optional)
                  </label>
                  <input
                    id="auth-address"
                    name="delivery_address"
                    type="text"
                    maxLength={500}
                    {...autofillGuardProps}
                    value={address}
                    onChange={(e) => setAddress(e.target.value)}
                    placeholder="Street, area, landmark"
                    className="w-full rounded-lg border px-3 py-2 text-sm"
                    style={{
                      backgroundColor: "var(--bg)",
                      borderColor: "var(--border)",
                      color: "var(--ink)",
                    }}
                  />
                </div>
              </>
            )}

            <button
              type="submit"
              disabled={loading}
              className="btn-press h-10 w-full rounded-lg px-4 text-sm font-medium disabled:opacity-50"
              style={{ backgroundColor: "var(--btn-primary-bg)", color: "var(--btn-primary-ink)" }}
            >
              {loading
                ? "Please wait"
                : isSignup
                  ? "Create account"
                  : "Sign in"}
            </button>
          </form>
        </div>

        <p
          className="mt-4 text-center text-xs"
          style={{ color: "var(--ink-muted)" }}
        >
          Every order requires an explicit preview confirmation
        </p>
      </div>
    </div>
  );
}
