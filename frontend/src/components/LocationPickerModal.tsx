import { useEffect, useRef, useState } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { AlertCircle, CheckCircle2, Crosshair, Loader2, MapPin, X } from "lucide-react";
import { api, ApiError } from "../services/api";
import type { UserProfile } from "../types";

const CITY_DEFAULTS: Record<string, [number, number]> = {
  bengaluru: [12.968, 77.5871],
  chennai: [13.0689, 80.2747],
  delhi: [28.6225, 77.2146],
  hyderabad: [17.3892, 78.4804],
  mumbai: [19.059, 72.8782],
  pune: [18.5116, 73.8745],
};

function makeHomePin(): L.DivIcon {
  return L.divIcon({
    className: "twiggy-picker-pin",
    html: `<div style="display:flex;align-items:center;justify-content:center;width:30px;height:30px;border-radius:999px;background:#15803d;color:#fff;font-size:12px;font-weight:700;border:2px solid #fff;box-shadow:0 2px 10px rgba(0,0,0,0.3);">H</div>`,
    iconSize: [30, 30],
    iconAnchor: [15, 15],
  });
}

export function LocationPickerModal({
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
  const initialCenter: [number, number] =
    profile.latitude !== null && profile.longitude !== null
      ? [profile.latitude, profile.longitude]
      : CITY_DEFAULTS[profile.city.toLowerCase()] ?? [12.968, 77.5871];

  const [lat, setLat] = useState<number>(initialCenter[0]);
  const [lng, setLng] = useState<number>(initialCenter[1]);
  const [hasPickedPin, setHasPickedPin] = useState<boolean>(
    profile.latitude !== null && profile.longitude !== null
  );
  const [accuracy, setAccuracy] = useState<number | null>(null);
  const [address, setAddress] = useState<string>(profile.address || "");
  const [locating, setLocating] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [geoStatus, setGeoStatus] = useState<string | null>(null);

  const mapDivRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<L.Map | null>(null);
  const markerRef = useRef<L.Marker | null>(null);
  const circleRef = useRef<L.Circle | null>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  useEffect(() => {
    if (!mapDivRef.current || mapRef.current) return;
    const map = L.map(mapDivRef.current, {
      zoomControl: true,
      scrollWheelZoom: true,
    }).setView([lat, lng], hasPickedPin ? 16 : 12);

    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      attribution: "&copy; OpenStreetMap contributors",
      maxZoom: 19,
    }).addTo(map);

    const marker = L.marker([lat, lng], {
      icon: makeHomePin(),
      draggable: true,
    }).addTo(map);

    marker.on("dragend", () => {
      const p = marker.getLatLng();
      setLat(Number(p.lat.toFixed(6)));
      setLng(Number(p.lng.toFixed(6)));
      setHasPickedPin(true);
      setAccuracy(null);
      setGeoStatus("Pin adjusted manually. Confirm below to save.");
    });

    map.on("click", (ev: L.LeafletMouseEvent) => {
      const nextLat = Number(ev.latlng.lat.toFixed(6));
      const nextLng = Number(ev.latlng.lng.toFixed(6));
      marker.setLatLng([nextLat, nextLng]);
      setLat(nextLat);
      setLng(nextLng);
      setHasPickedPin(true);
      setAccuracy(null);
      setGeoStatus("Pin placed manually. Confirm below to save.");
    });

    mapRef.current = map;
    markerRef.current = marker;

    return () => {
      map.remove();
      mapRef.current = null;
      markerRef.current = null;
      circleRef.current = null;
    };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const map = mapRef.current;
    const marker = markerRef.current;
    if (!map || !marker) return;
    marker.setLatLng([lat, lng]);
    if (circleRef.current) {
      circleRef.current.remove();
      circleRef.current = null;
    }
    if (accuracy !== null && accuracy > 0) {
      circleRef.current = L.circle([lat, lng], {
        radius: Math.min(accuracy, 2000),
        color: "#15803d",
        fillColor: "#22c55e",
        fillOpacity: 0.14,
        weight: 1.5,
      }).addTo(map);
    }
  }, [lat, lng, accuracy]);

  // Triggered ONLY by explicit user click — never automatically on mount.
  const handleUseCurrentLocation = () => {
    setError(null);
    setGeoStatus(null);
    if (!navigator.geolocation) {
      setError("Your browser does not support location detection. Please adjust the pin manually.");
      return;
    }
    setLocating(true);
    navigator.geolocation.getCurrentPosition(
      (position) => {
        const detectedLat = Number(position.coords.latitude.toFixed(6));
        const detectedLng = Number(position.coords.longitude.toFixed(6));
        const detectedAcc = Math.round(position.coords.accuracy);
        setLat(detectedLat);
        setLng(detectedLng);
        setAccuracy(detectedAcc);
        setHasPickedPin(true);
        setLocating(false);
        setGeoStatus(
          `Detected location (±${detectedAcc} m accuracy). Drag the pin to fine-tune, then confirm below.`
        );
        mapRef.current?.setView([detectedLat, detectedLng], 16, { animate: true });
      },
      (geoErr) => {
        setLocating(false);
        if (geoErr.code === geoErr.PERMISSION_DENIED) {
          setError(
            "Location permission was denied. Enter your address manually and click or drag the map pin."
          );
        } else if (geoErr.code === geoErr.TIMEOUT) {
          setError("Location detection timed out. Please try again or set the pin manually.");
        } else {
          setError("Could not detect your location right now. Please place the pin manually.");
        }
      },
      { enableHighAccuracy: true, timeout: 12000, maximumAge: 0 }
    );
  };

  const handleConfirmSave = async () => {
    setError(null);
    if (!hasPickedPin) {
      setError("Please detect your location or place the pin on the map first.");
      return;
    }
    setSaving(true);
    try {
      // Preserve existing profile diet, allergens, city, name, and budget verbatim.
      const updated = await api.updateProfile(token, {
        full_name: profile.full_name || undefined,
        city: profile.city,
        diet: profile.diet,
        allergens: profile.allergens,
        default_budget: profile.default_budget ? Number(profile.default_budget) : null,
        address: address.trim() || profile.address || `Pinned location (${lat.toFixed(4)}, ${lng.toFixed(4)})`,
        latitude: lat,
        longitude: lng,
      });
      onSaved(updated);
      onClose();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save your delivery location.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4 backdrop-blur-[2px]"
      role="dialog"
      aria-modal="true"
      aria-label="Set delivery destination"
      onClick={(e) => e.target === e.currentTarget && onClose()}
    >
      <div
        className="w-full max-w-lg rounded-2xl border p-5 animate-fade-up"
        style={{
          backgroundColor: "var(--surface)",
          borderColor: "var(--border)",
          boxShadow: "var(--shadow-md)",
        }}
      >
        <div className="mb-3 flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <MapPin className="h-4 w-4" style={{ color: "var(--accent)" }} />
            <h2
              className="text-lg font-medium"
              style={{ fontFamily: "var(--font-display)", color: "var(--ink)" }}
            >
              Confirm delivery destination
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close location picker"
            className="rounded-lg p-1.5"
            style={{ color: "var(--ink-secondary)" }}
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <p className="mb-3 text-xs" style={{ color: "var(--ink-muted)" }}>
          We only ask for location permission when you click the button below. Nothing is saved until you confirm the pin.
        </p>

        <button
          type="button"
          onClick={handleUseCurrentLocation}
          disabled={locating}
          className="btn-press mb-3 inline-flex h-9 w-full items-center justify-center gap-2 rounded-lg border text-xs font-medium hover:bg-[var(--surface-hover)] disabled:opacity-50"
          style={{
            borderColor: "var(--border-strong)",
            backgroundColor: "var(--bg)",
            color: "var(--ink)",
          }}
        >
          {locating ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <Crosshair className="h-3.5 w-3.5" style={{ color: "var(--accent)" }} />
          )}
          {locating ? "Detecting location..." : "Use my current location"}
        </button>

        {error && (
          <div
            role="alert"
            className="mb-3 flex items-start gap-2 rounded-lg border px-3 py-2 text-xs"
            style={{
              backgroundColor: "var(--danger-soft)",
              borderColor: "var(--border)",
              color: "var(--danger)",
            }}
          >
            <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {geoStatus && !error && (
          <div
            role="status"
            className="mb-3 flex items-start gap-2 rounded-lg border px-3 py-2 text-xs"
            style={{
              backgroundColor: "var(--success-soft)",
              borderColor: "var(--border)",
              color: "var(--success)",
            }}
          >
            <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            <span>{geoStatus}</span>
          </div>
        )}

        <div
          className="mb-3 overflow-hidden rounded-xl border"
          style={{ borderColor: "var(--border)" }}
        >
          <div
            ref={mapDivRef}
            className="h-[240px] w-full"
            aria-label="Draggable destination map picker"
          />
          <div
            className="flex flex-wrap items-center justify-between gap-2 border-t px-3 py-1.5 text-[11px]"
            style={{
              backgroundColor: "var(--bg-subtle)",
              borderColor: "var(--border)",
              color: "var(--ink-muted)",
            }}
          >
            <span>Click map or drag pin to adjust</span>
            <span className="tabular-nums font-mono">
              {hasPickedPin
                ? `${lat.toFixed(5)}, ${lng.toFixed(5)}${accuracy !== null ? ` (±${accuracy}m)` : ""}`
                : "Pin not confirmed yet"}
            </span>
          </div>
        </div>

        <label
          htmlFor="picker-address"
          className="mb-1 block text-xs font-medium"
          style={{ color: "var(--ink-secondary)" }}
        >
          Delivery address / landmark
        </label>
        <input
          id="picker-address"
          type="text"
          value={address}
          onChange={(e) => setAddress(e.target.value)}
          placeholder="Flat / street / nearby landmark"
          className="mb-4 h-9 w-full rounded-lg border px-3 text-sm"
          style={{
            backgroundColor: "var(--bg)",
            borderColor: "var(--border-strong)",
            color: "var(--ink)",
          }}
        />

        <div className="flex gap-2">
          <button
            type="button"
            onClick={onClose}
            className="btn-press h-9 flex-1 rounded-lg border text-xs font-medium hover:bg-[var(--surface-hover)]"
            style={{ borderColor: "var(--border-strong)", color: "var(--ink)" }}
          >
            Cancel
          </button>
          <button
            type="button"
            disabled={saving || !hasPickedPin}
            onClick={() => void handleConfirmSave()}
            className="btn-press h-9 flex-1 rounded-lg text-xs font-medium disabled:opacity-40"
            style={{ backgroundColor: "var(--accent-btn-bg)", color: "var(--accent-ink)" }}
          >
            {saving ? "Saving..." : "Confirm & save location"}
          </button>
        </div>
      </div>
    </div>
  );
}
