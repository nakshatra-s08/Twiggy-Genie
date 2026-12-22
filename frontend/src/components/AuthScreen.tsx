import { useState, type FormEvent } from "react";
import { Sparkles, AlertCircle, ShieldCheck } from "lucide-react";
import { api, ApiError } from "../services/api";
import type { AuthResponse, DietType } from "../types";

const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const ALLERGENS = ["peanut", "dairy", "gluten", "soy", "tree_nut", "egg", "shellfish"];
const DIETS: { value: DietType; label: string }[] = [
  { value: "veg", label: "Vegetarian" },
  { value: "eggetarian", label: "Eggetarian" },
  { value: "jain", label: "Jain" },
  { value: "nonveg", label: "Non-veg" },
];

export function AuthScreen({ onAuthenticated }: { onAuthenticated: (auth: AuthResponse) => void }) {
  const [mode, setMode] = useState<"login" | "signup">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [city, setCity] = useState("Bengaluru");
  const [diet, setDiet] = useState<DietType>("veg");
  const [allergens, setAllergens] = useState<string[]>([]);
  const [budget, setBudget] = useState("500");
  const [address, setAddress] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const toggleAllergen = (item: string) => {
    setAllergens((prev) =>
      prev.includes(item) ? prev.filter((a) => a !== item) : [...prev, item]
    );
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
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
      setError(err instanceof ApiError ? err.message : "Unable to authenticate right now.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div
      className="flex min-h-screen flex-col items-center justify-center px-4 py-10"
      style={{ backgroundColor: "var(--bg)" }}
    >
      <div className="w-full max-w-md animate-fade-up">
        <div className="mb-8 text-center">
          <div
            className="mx-auto mb-4 flex h-11 w-11 items-center justify-center rounded-xl border"
            style={{
              backgroundColor: "var(--accent-soft)",
              borderColor: "var(--border)",
              color: "var(--accent)",
            }}
          >
            <Sparkles className="h-5 w-5" aria-hidden="true" />
          </div>
          <h1
            className="text-3xl font-medium tracking-tight"
            style={{ fontFamily: "var(--font-display)", color: "var(--ink)" }}
          >
            Twiggy Genie
          </h1>
          <p className="mt-1.5 text-sm" style={{ color: "var(--ink-secondary)" }}>
            Conversational food ordering with verified dietary & checkout guardrails.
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
                onClick={() => {
                  setMode(tab);
                  setError(null);
                }}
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

          <form onSubmit={handleSubmit} className="space-y-4">
            {mode === "signup" && (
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
                  autoComplete="name"
                  required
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
                autoComplete="email"
                spellCheck={false}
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
              <input
                id="auth-password"
                name="password"
                type="password"
                required
                minLength={mode === "signup" ? 8 : 1}
                autoComplete={mode === "login" ? "current-password" : "new-password"}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder={mode === "signup" ? "At least 8 characters" : "••••••••"}
                className="w-full rounded-lg border px-3 py-2 text-sm"
                style={{
                  backgroundColor: "var(--bg)",
                  borderColor: "var(--border)",
                  color: "var(--ink)",
                }}
              />
            </div>

            {mode === "signup" && (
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
                      autoComplete="address-level2"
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
                  <div className="flex flex-wrap gap-1.5">
                    {ALLERGENS.map((a) => {
                      const active = allergens.includes(a);
                      return (
                        <button
                          key={a}
                          type="button"
                          onClick={() => toggleAllergen(a)}
                          className="rounded-full border px-2.5 py-1 text-xs capitalize transition-colors"
                          style={{
                            backgroundColor: active ? "var(--danger-soft)" : "var(--bg)",
                            borderColor: active ? "var(--danger)" : "var(--border)",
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
                    name="street-address"
                    type="text"
                    autoComplete="street-address"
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
              className="w-full rounded-lg px-4 py-2.5 text-sm font-medium transition-opacity disabled:opacity-60"
              style={{ backgroundColor: "var(--accent)", color: "var(--accent-ink)" }}
            >
              {loading
                ? "Please wait…"
                : mode === "login"
                  ? "Sign in to Genie"
                  : "Create account & start ordering"}
            </button>
          </form>
        </div>

        <p
          className="mt-4 flex items-center justify-center gap-1.5 text-xs"
          style={{ color: "var(--ink-muted)" }}
        >
          <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
          Dietary, allergen, and checkout approvals enforced server-side.
        </p>
      </div>
    </div>
  );
}
