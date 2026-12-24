import { useEffect, useState, type FormEvent } from "react";
import { AlertCircle, MapPin, X } from "lucide-react";
import { api, ApiError } from "../services/api";
import type { DietType, UserProfile } from "../types";
import { LocationPickerModal } from "./LocationPickerModal";

const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const ALLERGENS = ["peanut", "dairy", "gluten", "soy", "tree_nut", "egg", "shellfish"];
const DIETS: { value: DietType; label: string }[] = [
  { value: "veg", label: "Vegetarian" },
  { value: "eggetarian", label: "Eggetarian" },
  { value: "jain", label: "Jain" },
  { value: "nonveg", label: "Non-veg" },
];

export function ProfileModal({
  token,
  profile,
  onSaved,
  onClose,
}: {
  token: string;
  profile: UserProfile;
  onSaved: (updated: UserProfile) => void;
  onClose: () => void;
}) {
  const [fullName, setFullName] = useState(profile.full_name || "");
  const [city, setCity] = useState(profile.city);
  const [address, setAddress] = useState(profile.address || "");
  const [diet, setDiet] = useState<DietType>(profile.diet);
  const [allergens, setAllergens] = useState<string[]>(profile.allergens);
  const [budget, setBudget] = useState(profile.default_budget ? String(Number(profile.default_budget)) : "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showPicker, setShowPicker] = useState(false);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const toggleAllergen = (item: string) => {
    setAllergens((prev) =>
      prev.includes(item) ? prev.filter((a) => a !== item) : [...prev, item]
    );
  };

  const handleSave = async (e: FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const updated = await api.updateProfile(token, {
        full_name: fullName.trim() || undefined,
        city,
        address: address.trim() || null,
        diet,
        allergens,
        default_budget: budget.trim() ? Number(budget) : null,
      });
      onSaved(updated);
      onClose();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to save profile.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4 backdrop-blur-[2px]"
      role="dialog"
      aria-modal="true"
      aria-label="Edit dietary and delivery profile"
      onClick={(e) => e.target === e.currentTarget && onClose()}
    >
      <div
        className="w-full max-w-md rounded-2xl border p-5 animate-fade-up"
        style={{
          backgroundColor: "var(--surface)",
          borderColor: "var(--border)",
          boxShadow: "var(--shadow-md)",
        }}
      >
        <div className="mb-4 flex items-center justify-between">
          <h2 className="text-lg font-medium" style={{ fontFamily: "var(--font-display)", color: "var(--ink)" }}>
            Preferences & delivery
          </h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close profile dialog"
            className="rounded-lg p-1.5"
            style={{ color: "var(--ink-secondary)" }}
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <p className="mb-4 text-xs" style={{ color: "var(--ink-muted)" }}>
          Changing diet, allergens, city, or address invalidates active previews so restrictions are revalidated.
        </p>

        {error && (
          <div
            role="alert"
            className="mb-3 flex items-center gap-2 rounded-lg border px-3 py-2 text-xs"
            style={{
              backgroundColor: "var(--danger-soft)",
              borderColor: "var(--danger)",
              color: "var(--danger)",
            }}
          >
            <AlertCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>{error}</span>
          </div>
        )}

        <form onSubmit={handleSave} className="space-y-3.5">
          <div>
            <label className="mb-1 block text-xs font-medium" style={{ color: "var(--ink-secondary)" }}>
              Full name
            </label>
            <input
              type="text"
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
              className="w-full rounded-lg border px-3 py-2 text-sm"
              style={{ backgroundColor: "var(--bg)", borderColor: "var(--border)", color: "var(--ink)" }}
            />
          </div>

          <button
            type="button"
            onClick={() => setShowPicker(true)}
            className="btn-press inline-flex h-9 w-full items-center justify-center gap-2 rounded-lg border text-xs font-medium hover:bg-[var(--surface-hover)]"
            style={{
              borderColor: "var(--border-strong)",
              backgroundColor: "var(--bg)",
              color: "var(--ink)",
            }}
          >
            <MapPin className="h-3.5 w-3.5" style={{ color: "var(--accent)" }} />
            {profile.latitude !== null && profile.longitude !== null
              ? "Update confirmed delivery pin"
              : "Use my current location / Set map pin"}
          </button>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block text-xs font-medium" style={{ color: "var(--ink-secondary)" }}>
                City
              </label>
              <select
                value={city}
                onChange={(e) => setCity(e.target.value)}
                className="w-full rounded-lg border px-3 py-2 text-sm"
                style={{ backgroundColor: "var(--bg)", borderColor: "var(--border)", color: "var(--ink)" }}
              >
                {CITIES.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium" style={{ color: "var(--ink-secondary)" }}>
                Budget (₹)
              </label>
              <input
                type="number"
                min="1"
                value={budget}
                onChange={(e) => setBudget(e.target.value)}
                className="tabular-nums w-full rounded-lg border px-3 py-2 text-sm"
                style={{ backgroundColor: "var(--bg)", borderColor: "var(--border)", color: "var(--ink)" }}
              />
            </div>
          </div>

          <div>
            <label className="mb-1 block text-xs font-medium" style={{ color: "var(--ink-secondary)" }}>
              Delivery address
            </label>
            <input
              type="text"
              value={address}
              onChange={(e) => setAddress(e.target.value)}
              placeholder="Flat, street, landmark"
              className="w-full rounded-lg border px-3 py-2 text-sm"
              style={{ backgroundColor: "var(--bg)", borderColor: "var(--border)", color: "var(--ink)" }}
            />
          </div>

          <div>
            <span className="mb-1.5 block text-xs font-medium" style={{ color: "var(--ink-secondary)" }}>
              Diet
            </span>
            <div className="grid grid-cols-2 gap-2">
              {DIETS.map((d) => (
                <button
                  key={d.value}
                  type="button"
                  onClick={() => setDiet(d.value)}
                  className="rounded-lg border px-3 py-1.5 text-xs font-medium"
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
              Excluded allergens
            </span>
            <div className="flex flex-wrap gap-1.5">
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

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg border px-4 py-2 text-xs font-medium"
              style={{ borderColor: "var(--border)", color: "var(--ink-secondary)" }}
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={saving}
              className="btn-press h-9 rounded-lg px-4 text-xs font-medium disabled:opacity-50"
              style={{ backgroundColor: "var(--btn-primary-bg)", color: "var(--btn-primary-ink)" }}
            >
              {saving ? "Saving" : "Save preferences"}
            </button>
          </div>
        </form>
      </div>
      {showPicker && (
        <LocationPickerModal
          token={token}
          profile={profile}
          onSaved={(updated) => {
            setAddress(updated.address || "");
            onSaved(updated);
          }}
          onClose={() => setShowPicker(false)}
        />
      )}
    </div>
  );
}
